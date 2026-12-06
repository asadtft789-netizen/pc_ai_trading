"""Cash and opportunity gates run without modifying prior sandbox evidence."""
from decimal import Decimal
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import history_evaluation as evaluation
import history_quality as quality
import history_sandbox as sandbox
from test_history_sandbox import make_exports


def episode(index, half, close=102, hidden_mark=None, active=True):
    start = 1800 * index
    path = [(start, 100, hidden_mark if hidden_mark is not None else close)]
    if hidden_mark is not None:
        path.append((start + 300, hidden_mark, close))
    return (start, '2025-01', half, 'trend_up', active, True, (close / 100 - 1) * 10000, tuple(path), 300)


class QualityGateTests(unittest.TestCase):
    def test_reported_positive_but_immaterial_gain_fails_cash_hurdle(self):
        policy = quality.policy()
        base = dict(completed_trades=20, return_vs_cash_bps='1.51', net_vs_cash_usd='1.51',
                    net_per_entry_notional_bps='5', net_excluding_best_trade_usd='0.5',
                    minimum_equity_usd='10000', maximum_drawdown_bps='1', sizing_breach=False,
                    max_marked_gross_exposure_bps='500')
        issues = quality._meet({'20': base, '40': dict(base, net_vs_cash_usd='0.05')}, policy)
        self.assertEqual(issues, ['cash_hurdle_not_met'])

    def test_trading_less_can_improve_the_pair_and_still_lose_to_cash(self):
        with TemporaryDirectory() as root:
            root = Path(root)
            ledger = root / 'sandbox.sqlite'
            sandbox.initialize(ledger, make_exports(root))
            with sandbox.storage(ledger) as c:
                history = sandbox.metadata(c, 'history')
                window = dict(history['window'], first=int(datetime(2025, 6, 1, tzinfo=timezone.utc).timestamp()),
                              last=int(datetime(2025, 7, 31, tzinfo=timezone.utc).timestamp()))
                request = evaluation.plan('turnover', history['fingerprint'], window)
                result = evaluation.evaluate(c, request)
        for half in quality.HALVES:
            self.assertGreater(result['by_half'][half]['effect_bps_per_path']['20'], 0)
            absolute = result['decision_quality']['by_half'][half]['by_round_trip_cost_bps']['20']
            self.assertLess(Decimal(absolute['net_vs_cash_usd']), 0)
            self.assertGreater(Decimal(absolute['fees_usd']), 0)
        self.assertEqual(result['status'], 'no_economic_edge')
        self.assertFalse(result['decision_quality']['passed'])

    def test_observed_drawdown_rejects_a_profitable_finish(self):
        market = {symbol: [episode(index, half, close=102, hidden_mark=5 if index == 0 else None)
                           for half in quality.HALVES for index in range(30)] for symbol in ('BTC', 'ETH')}
        result = quality.assess(market, quality.policy(), 'selective')
        self.assertEqual(result['status'], 'capital_risk_rejected')
        self.assertTrue({'drawdown_limit_exceeded', 'capital_floor_breached'} <= set(result['reasons']))
        base = result['by_half']['earlier']['by_round_trip_cost_bps']['20']
        self.assertGreater(Decimal(base['net_vs_cash_usd']), 0)
        self.assertGreater(Decimal(base['maximum_drawdown_bps']), 500)

    def test_opportunity_quality_and_stress_can_pass_only_with_matched_cash_gain(self):
        market = {'BTC': [episode(index, half) for half in quality.HALVES for index in range(30)]}
        outcome = quality.assess(market, quality.policy(), 'selective')
        self.assertEqual(outcome['status'], 'exploratory_economic_candidate')
        self.assertTrue(outcome['passed'])
        too_few = quality.assess({'BTC': market['BTC'][:1] + market['BTC'][30:31]}, quality.policy(), 'selective')
        self.assertFalse(too_few['passed'])
        self.assertIn('insufficient_quality_sample', too_few['reasons'])

    def test_simultaneous_entries_keep_cash_and_position_caps(self):
        market = {symbol: [episode(0, 'earlier', close=100)] for symbol in ('A', 'B', 'C', 'D')}
        base = quality._portfolio(market, quality.policy())['20']
        self.assertEqual(base['completed_trades'], 3)
        self.assertEqual(base['sizing_abstentions'], 1)
        self.assertFalse(base['sizing_breach'])
        self.assertLess(Decimal(base['max_entry_position_bps']), 500)
        self.assertLessEqual(Decimal(base['max_marked_gross_exposure_bps']), 1000)

    def test_existing_ledger_keeps_prior_identity_and_adds_abstention_then_selectivity(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            ledger = root / 'sandbox.sqlite'
            # Emulate an installed ledger and its legacy completed turnover study.
            with patch('history_sandbox._record_turnover_report'):
                sandbox.initialize(ledger, make_exports(root))
            with sandbox.storage(ledger, write=True) as c, c:
                history = sandbox.metadata(c, 'history')
                request = evaluation.plan('turnover', history['fingerprint'], history['window'], legacy=True)
                identity = sandbox.source.digest(request)
                frozen = sandbox.source.encode(request)
                legacy = sandbox.source.encode(dict(action='turnover', status='exploratory_only', causes=[]))
                c.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?)',
                          (identity, 'old-question', frozen, 'completed', 1, '2025-12-31', '2025-12-31', None))
                c.execute('INSERT INTO lessons VALUES(?,?)', (identity, legacy))
            result = sandbox.tick(ledger)
            self.assertFalse(result['outcomes'][identity]['economic_gate_passed'])
            self.assertEqual(result['reported_turnover_failure']['net_profit_usd'], '1.51')
            self.assertEqual(result['next_experiment'], 'selective')
            self.assertIn('cash_preserved', {row['status'] for row in result['outcomes'].values()})
            result = sandbox.tick(ledger)
            self.assertEqual(result['jobs']['completed'], 3)
            self.assertEqual(result['capital_default'], 'cash')
            self.assertEqual(sandbox.tick(ledger)['state'], 'decision_quality_tests_exhausted')
            with sandbox.storage(ledger) as c:
                self.assertEqual(c.execute('SELECT request FROM jobs WHERE id=?', (identity,)).fetchone()[0], frozen)
                self.assertEqual(c.execute('SELECT body FROM lessons WHERE id=?', (identity,)).fetchone()[0], legacy)
                incidents = c.execute('SELECT body FROM prior WHERE id=?', (sandbox.TURNOVER_REPORT_ID,)).fetchall()
                self.assertEqual(len(incidents), 1)
                self.assertIn('drawdown', json.loads(incidents[0][0])['unreported'])
