"""Fault-injection tests for replay of broker order and execution evidence."""
from datetime import timedelta
from decimal import Decimal
import unittest

from paper_order_policy import instant
from paper_store import db, get, now, put
import test_hourly as fixtures


class Reconciliation(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.Hourly()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.e, self.b, self.path = fixture.e, fixture.b, fixture.p
        self.order = fixture.start()
        self.assertIsNotNone(self.order)
        self.cid = self.order.client_order_id

    def meta(self, field):
        with db(self.path) as c:
            return get(c, field)

    def test_open_order_missing_duplicate_or_foreign(self):
        snapshot = self.b.snapshot()
        for ids in ([], [self.cid, self.cid], [self.cid, 'external']):
            with self.subTest(ids=ids):
                self.b.snapshot = lambda: (*snapshot[:4], ids, snapshot[5])
                self.assertFalse(self.e.reconcile_trades()[1])
                self.assertEqual(self.meta('snapshot_reason'), 'open_order_set_mismatch')
        self.assertEqual(self.b.submits, [self.cid])

    def test_terminal_late_fill_requires_broker_cumulative_confirmation(self):
        self.b.fill(self.cid, '.003', '100', now())
        self.order.status = 'canceled'
        self.assertTrue(self.e.reconcile_trades()[1])
        # The earlier snapshot omitted a fill that raced cancellation.
        self.order.status = 'partially_filled'
        self.b.fill(self.cid, '.002', '100', now())
        self.order.status = 'canceled'
        self.order.filled_qty = '.003'
        self.assertFalse(self.e.reconcile_trades()[1])
        self.assertEqual(self.meta('snapshot_reason'), 'order_fill_total_mismatch')
        with db(self.path) as c:
            self.assertEqual(c.execute('select count(*) from fills').fetchone()[0], 1)
        self.order.filled_qty = '.005'
        for _ in range(2):
            lots, ok = self.e.reconcile_trades()
            self.assertTrue(ok)
            self.assertEqual(Decimal(lots[0]['qty']), Decimal('.005'))
        self.assertEqual(self.b.submits, [self.cid])

    def test_broker_id_changes_or_state_contradicts_fill(self):
        identifier = self.order.id
        self.order.id = 'foreign'
        self.assertFalse(self.e.reconcile_trades()[1])
        self.assertEqual(self.meta('snapshot_reason'), 'order_identity_mismatch')
        self.order.id = identifier
        self.b.fill(self.cid, '.004', '100', now())
        for state in ('rejected', 'filled', 'new', 'accepted'):
            with self.subTest(state=state):
                self.order.status = state
                self.assertFalse(self.e.reconcile_trades()[1])
                self.assertEqual(self.meta('snapshot_reason'), 'order_state_quantity_mismatch')

    def test_wrong_instrument_or_changed_limit_does_not_confirm_fill(self):
        self.b.fill(self.cid, '.004', '100', now())
        for asset_id, limit in (('foreign-instrument', '100'), (None, '100'), ('asset-AAPL', '101')):
            with self.subTest(asset=asset_id, limit=limit):
                self.order.asset_id = asset_id
                self.order.limit_price = limit
                self.assertFalse(self.e.reconcile_trades()[1])
                self.assertEqual(self.meta('snapshot_reason'), 'order_identity_mismatch')
                with db(self.path) as c:
                    self.assertEqual(c.execute('select count(*) from fills').fetchone()[0], 0)
        self.order.asset_id, self.order.limit_price = 'asset-AAPL', '100'
        for _ in range(2):
            lots, ok = self.e.reconcile_trades()
            self.assertTrue(ok)
            self.assertEqual(Decimal(lots[0]['qty']), Decimal('.004'))
        self.assertEqual(self.b.submits, [self.cid])

    def test_preorder_fill_quarantined(self):
        time = (instant(now()) - timedelta(minutes=1)).isoformat()
        self.b.fill(self.cid, '.01', '100', time)
        self.assertFalse(self.e.reconcile_trades()[1])
        self.assertEqual(self.meta('snapshot_reason'), 'invalid_execution_time')

    def test_cancel_pending_does_not_rewind_on_stale_open_status(self):
        self.b.fill(self.cid, '.004', '100', now())
        self.assertTrue(self.e.reconcile_trades()[1])
        with db(self.path, True) as c:
            put(c, 'cancel_requested_' + self.cid, now())
            c.execute("update intents set state='cancel_requested' where id=?", (self.cid,))
        for _ in range(2):
            lots, ok = self.e.reconcile_trades()
            self.assertTrue(ok)
            self.assertEqual(Decimal(lots[0]['qty']), Decimal('.004'))
            with db(self.path) as c:
                self.assertEqual(c.execute('select state from intents').fetchone()[0], 'cancel_requested')
        self.b.fill(self.cid, '.006', '100', now())
        self.assertTrue(self.e.reconcile_trades()[1])
        with db(self.path) as c:
            self.assertEqual(c.execute('select state from intents').fetchone()[0], 'filled')

    def test_execution_above_limit_keeps_confirmed_lot_and_persists_incident(self):
        # Simulate a broken gateway accepting a worse price than the reserved limit.
        lot, gap, _ = self.b.attachments[self.cid]
        self.b.attachments[self.cid] = (lot, gap, Decimal('101'))
        self.b.fill(self.cid, '.01', '101', now())
        for _ in range(2):
            lots, ok = self.e.reconcile_trades()
            self.assertFalse(ok)
            self.assertEqual(self.meta('execution_limit_breach'), self.cid)
            self.assertEqual(Decimal(lots[0]['qty']), Decimal('.01'))
            self.assertEqual(Decimal(lots[0]['basis']), Decimal('1.01'))
        self.assertEqual(self.b.submits, [self.cid])
