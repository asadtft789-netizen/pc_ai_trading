"""Fault scenarios for latched entry stops, cancellation and continued protection."""
import os
import unittest
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D
from unittest.mock import Mock, patch

import test_hourly as fixtures
from executor import StrategyExecutor
from operational_account import allocated_funds
from paper_order_policy import instant
from paper_store import db, get, now


class ExecutionRisk(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.Hourly()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.e, self.b, self.p, self.s = fixture.e, fixture.b, fixture.p, fixture.s
        self.bar = fixture.seed_decision()
        env = patch.dict(os.environ, {'PAPER_ENTRIES_ENABLED': 'YES'})
        env.start()
        self.addCleanup(env.stop)
        snapshot = self.b.snapshot
        self.equity = D(100)

        def marked_snapshot():
            account, _, cash, positions, orders, blocked = snapshot()
            return account, self.equity, cash, positions, orders, blocked

        self.b.snapshot = marked_snapshot

    def enter(self):
        return self.e._open_position('AAPL', '.01', 's', '2', self.bar)

    def restart(self):
        self.e.close()
        self.e = StrategyExecutor.for_simulation(self.p, self.b, self.s)
        self.addCleanup(self.e.close)

    def meta(self, key):
        with db(self.p) as c:
            return get(c, key)

    def test_exact_daily_limit_latches_cancels_entry_and_recovers_on_next_utc_day(self):
        order = self.enter()
        def cancel(oid):
            self.assertEqual(oid, order.id)
            order.status = 'canceled'
        self.b.cancel = Mock(side_effect=cancel)
        self.equity -= D('.4999')
        self.e.sync_positions()
        self.b.cancel.assert_not_called()
        self.equity -= D('.0001')
        self.e.sync_positions()
        self.b.cancel.assert_called_once_with(order.id)
        self.assertEqual(self.meta('daily_halt_utc'), now()[:10])
        self.equity = D(100)
        self.restart()
        self.assertTrue(self.e.reconcile_trades()[1])
        with db(self.p) as c:
            self.assertTrue(self.e._risk_halted(c))
        tomorrow = instant(now()) + timedelta(days=1)
        with patch.object(self.e, 'clock', return_value=tomorrow):
            self.assertTrue(self.e.reconcile_trades()[1])
            with db(self.p) as c:
                self.assertEqual(allocated_funds(c, self.s.risk, tomorrow), (10, 10))

    def test_drawdown_breach_latched_across_restart_recovery_and_rollover(self):
        self.assertTrue(self.e.reconcile_trades()[1])
        self.equity = D(90)
        self.assertTrue(self.e.reconcile_trades()[1])
        self.equity = D(110)
        self.restart()
        self.assertTrue(self.e.reconcile_trades()[1])
        self.assertEqual(self.meta('drawdown_halt_reason'), 'broker_equity_drawdown')
        with patch.object(self.e, 'clock', return_value=instant(now()) + timedelta(days=3)):
            with db(self.p, True) as c:
                self.assertTrue(self.e._risk_halted(c))
        self.assertIsNone(self.enter())
        self.assertFalse(self.b.submits)

    def test_confirmed_loss_latches_against_canonical_marks(self):
        order = self.enter()
        self.b.fill(order.client_order_id, '.01', 100, now())
        self.b.bid = D(50)
        self.assertEqual(self.e.sync_positions(), 'exit submitted')
        close = self.b.orders[self.b.submits[-1]]
        self.b.fill(close.client_order_id, '.01', 50, now())
        self.restart()
        self.assertTrue(self.e.reconcile_trades()[1])
        self.assertEqual(self.meta('daily_halt_utc'), now()[:10])
        with db(self.p) as c:
            self.assertTrue(self.e._risk_halted(c))

    def test_cancel_lost_response_reconciles_final_partial_without_duplicate(self):
        order = self.enter()
        self.b.fill(order.client_order_id, '.003', 100, now())
        def cancel(_):
            self.b.fill(order.client_order_id, '.002', 100, now())
            order.status = 'canceled'
            raise TimeoutError
        self.b.cancel = Mock(side_effect=cancel)
        self.equity -= D('.50')
        self.assertIn('unresolved', self.e.sync_positions())
        self.restart()
        self.e.sync_positions()
        lots, ok = self.e.reconcile_trades()
        self.assertTrue(ok)
        self.assertEqual(D(lots[0]['qty']), D('.005'))
        self.b.cancel.assert_called_once_with(order.id)
        self.assertEqual(sum(self.b.orders[cid].side == 'buy' for cid in self.b.submits), 1)
        self.assertEqual(self.b.orders[self.b.submits[-1]].qty, D('.005'))

    def test_cancel_requires_current_original_asset_binding(self):
        order = self.enter()
        self.b.cancel = Mock()
        original = self.b.order_capabilities
        self.b.order_capabilities = lambda symbol: replace(original(symbol), asset_id='different')
        self.equity -= D(1)
        self.assertIn('unresolved', self.e.sync_positions())
        self.b.cancel.assert_not_called()
        self.assertEqual(order.status, 'new')

    def test_quote_outage_preserves_protection_and_clock_outage_allows_stop(self):
        order = self.enter()
        self.b.fill(order.client_order_id, '.01', '100', now())
        with patch.object(self.b, 'quote', side_effect=TimeoutError):
            self.assertEqual(self.e.sync_positions(), 'entries paused or exposure held')
            self.assertEqual(len(self.b.submits), 1)
        self.assertEqual(len(self.b.brackets), 1)
        self.b.bid = D(95)
        self.b.session_close = Mock(side_effect=TimeoutError)
        self.assertEqual(self.e.sync_positions(), 'exit submitted')
