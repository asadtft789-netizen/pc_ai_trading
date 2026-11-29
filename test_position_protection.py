"""Offline independent protection, fill races and restart recovery."""
from dataclasses import replace
from decimal import Decimal as D
import unittest

import test_hourly as fixtures
from executor import StrategyExecutor
from paper_store import db, get, now


class PositionProtection(unittest.TestCase):
    def setUp(self):
        f = fixtures.Hourly()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.b, self.e, self.p, self.s = f.b, f.e, f.p, f.s
        self.order = f.start()
        self.assertIsNotNone(self.order)
        self.cid = self.order.client_order_id

    def test_partial_fill_protects_exact_quantity_without_widening(self):
        self.b.fill(self.cid, '.004', 100, now())
        first, = self.b.protection_snapshot()
        self.assertEqual((first.quantity, first.stop, first.target), (D('.004'), D(98), D(104)))
        self.assertTrue(self.e.reconcile_trades()[1])
        self.b.fill(self.cid, '.006', 99, now())
        second, = self.b.protection_snapshot()
        self.assertEqual((second.quantity, second.stop, second.target), (D('.01'), D(98), D('103.4')))
        self.e.close()
        restarted = StrategyExecutor.for_simulation(self.p, self.b, self.s)
        self.assertTrue(restarted.reconcile_trades()[1])
        self.b.brackets[second.lot] = replace(second, stop=D('97.4'))
        self.assertFalse(restarted.reconcile_trades()[1])
        self.b.brackets[second.lot] = second
        self.b.bid, self.b.ask = D('97.9'), D('98')
        self.assertEqual(restarted.sync_positions(), 'exit submitted')

    def test_unverified_protection_persists_fill_and_incident(self):
        self.b.fill(self.cid, '.003', 100, now())
        item, = self.b.protection_snapshot()
        for changed in ({'account': 'foreign'}, {'asset_id': 'other'}, {'symbol': 'MSFT'}, {'quantity': D('.004')},
                        {'parent':'foreign'}, {'reduce_only_oco': False}, {'target': D(101)}):
            with self.subTest(change=changed):
                self.b.brackets[item.lot] = replace(item, **changed)
                self.assertFalse(self.e.reconcile_trades()[1])
        with db(self.p) as c:
            self.assertEqual(c.execute('select count(*) from fills').fetchone()[0], 1)
            self.assertEqual(get(c, 'protection_status'), 'unknown')
            self.assertIsNotNone(get(c, 'protection_incident_at'))
        self.b.brackets[item.lot] = item
        self.assertTrue(self.e.reconcile_trades()[1])

    def test_native_target_with_application_offline(self):
        self.b.fill(self.cid, '.004', 100, now())
        item, = self.b.protection_snapshot()
        self.b.trigger_native(item.lot, D(105), now())
        self.assertEqual(self.order.status, 'canceled')
        self.assertEqual(self.b.protection_snapshot(), ())
        self.assertEqual(self.b.native_exits[0].kind, 'target')
        self.assertEqual(self.b.hold, {})
        self.e.close()
        new = StrategyExecutor.for_simulation(self.p, self.b, self.s)
        self.assertEqual(new.reconcile_trades(), ([], True))
        self.assertEqual(new.reconcile_trades(), ([], True))
        with db(self.p) as c:
            self.assertEqual(c.execute('select count(*) from outcomes').fetchone()[0], 1)
        with self.assertRaises(ValueError):
            self.b.fill(self.cid, '.006', 100, now())

    def test_gap_stop_wins_race_with_supervisor_partial_exit(self):
        self.b.fill(self.cid, '.01', 100, now())
        lots, ok = self.e.reconcile_trades()
        self.assertTrue(ok)
        self.assertTrue(self.e._close_position(lots[0], 'manual'))
        sell = self.b.submits[-1]
        self.b.fill(sell, '.002', 100, now())
        self.b.trigger_native(lots[0]['id'], D(90), now())
        self.b.trigger_native(lots[0]['id'], D(110), now())
        self.assertEqual(len(self.b.native_exits), 1)
        self.assertEqual(self.b.native_exits[0].quantity, D('.008'))
        self.assertEqual(self.b.native_exits[0].kind, 'stop')
        self.assertEqual(self.b.lookup(sell).status, 'canceled')
        with self.assertRaises(ValueError):
            self.b.fill(sell, '.008', 90, now())
        self.assertEqual(self.e.reconcile_trades(), ([], True))
        with db(self.p) as c:
            self.assertEqual(c.execute('select count(*) from outcomes').fetchone()[0], 2)

    def test_foreign_native_exit_is_quarantined(self):
        self.b.fill(self.cid, '.01', 100, now())
        item, = self.b.protection_snapshot()
        self.b.trigger_native(item.lot, D(97), now())
        self.b.native_exits[0] = replace(self.b.native_exits[0], parent_broker_id='foreign')
        self.assertFalse(self.e.reconcile_trades()[1])
        with db(self.p) as c:
            self.assertEqual(c.execute("select count(*) from intents where side='sell'").fetchone()[0], 0)

    def test_fake_buy_limit_is_a_hard_execution_ceiling(self):
        with self.assertRaises(ValueError):
            self.b.fill(self.cid, '.01', 101, now())
        self.assertEqual(self.b.hold, {})
        self.assertEqual(self.b.protection_snapshot(), ())
