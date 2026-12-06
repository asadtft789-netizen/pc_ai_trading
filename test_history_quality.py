"""Cash and opportunity gates run without modifying prior sandbox evidence."""
from decimal import Decimal
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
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
    def test_reported_ending_balance_and_loss_are_distinct(self):
        report = quality.REPORTED_TURNOVER
        start = Decimal(report['capital_usd'])
        net = Decimal(report['ending_balance_usd']) - start
        self.assertEqual(report['ending_balance_usd'], '1.51')
        self.assertEqual(net, Decimal('-9998.49'))
        self.assertEqual(Decimal(report['net_profit_usd']), net)
        self.assertEqual(Decimal(report['net_return_percent']), net / start * 100)
        self.assertEqual(Decimal(report['net_return_bps']), net / start * 10_000)
        self.assertEqual(report['zero_cost_profit_usd'], '2077.80')
        self.assertEqual((report['stress_round_trip_cost_bps'], report['stress_ending_balance_rounded_usd']), (40, '0.00'))
        self.assertEqual((report['phoenix_trades'], report['original_strategy_trades'], report['historical_paths']),
                         (8973, 17801, 34976))
        self.assertEqual(report['execution_seconds'], '2.519')
        self.assertEqual(report['position_sizing'], 'full available capital in each of two equal initial asset allocations')
        self.assertIsNone(report['maximum_drawdown_bps'])
        self.assertLess(Decimal(report['ending_balance_usd']), start * quality.policy()['minimum_equity_bps'] / 10_000)

    def test_small_positive_synthetic_gain_fails_cash_hurdle(self):
        policy = quality.policy()
        base = dict(completed_trades=20, return_vs_cash_bps='12', net_vs_cash_usd='12',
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
                superseded = sandbox.source.encode(dict(action='turnover', capital_usd='10000', gross_return_percent='20.78',
                    kind='operator_reported_simulation', net_profit_usd='1.51', net_return_bps='1.51',
                    round_trip_cost_bps=20, scope='previously_examined_exploratory', status='economic_edge_not_established',
                    unreported=['drawdown', 'position_sizes', 'episode_count', 'stress_profit', 'source_job_id']))
                self.assertEqual(sandbox.source.digest(json.loads(superseded)), sandbox.SUPERSEDED_TURNOVER_REPORT_ID)
                c.execute('INSERT INTO prior VALUES(?,?)', (sandbox.SUPERSEDED_TURNOVER_REPORT_ID, superseded))
                preflight = sandbox._status(c)
                self.assertIsNone(preflight['reported_turnover_failure'])
                self.assertEqual(preflight['turnover_correction']['status'], 'correction_pending')
            old_copy = root / 'pre-upgrade.sqlite'
            entrypoint = ['/usr/bin/env', sys.executable, '-B', str(Path(sandbox.__file__))]
            subprocess.run([*entrypoint, 'backup', str(ledger), '--destination', str(old_copy)],
                           capture_output=True, check=True)
            subprocess.run([*entrypoint, 'correct-turnover', str(ledger)], capture_output=True, check=True)
            with sandbox.storage(old_copy) as c:
                self.assertEqual(c.execute('SELECT count(*) FROM jobs').fetchone()[0], 1)
                self.assertIsNone(sandbox._turnover_report(c))
            with sandbox.storage(ledger) as c:
                self.assertEqual(c.execute('SELECT count(*) FROM jobs').fetchone()[0], 1)
                self.assertEqual(sandbox._status(c)['next_experiment'], 'abstention')
            result = sandbox.tick(ledger)
            self.assertFalse(result['outcomes'][identity]['economic_gate_passed'])
            self.assertEqual(result['reported_turnover_failure']['net_profit_usd'], '-9998.49')
            self.assertEqual(result['turnover_correction']['status'], 'corrected')
            self.assertTrue(result['turnover_correction']['superseded_record_retained'])
            self.assertEqual(result['next_experiment'], 'selective')
            self.assertIn('cash_preserved', {row['status'] for row in result['outcomes'].values()})
            result = sandbox.tick(ledger)
            self.assertEqual(result['jobs']['completed'], 3)
            self.assertEqual(result['capital_default'], 'cash')
            self.assertEqual(sandbox.tick(ledger)['state'], 'decision_quality_tests_exhausted')
            with sandbox.storage(ledger) as c:
                self.assertEqual(c.execute('SELECT request FROM jobs WHERE id=?', (identity,)).fetchone()[0], frozen)
                self.assertEqual(c.execute('SELECT body FROM lessons WHERE id=?', (identity,)).fetchone()[0], legacy)
                self.assertEqual(c.execute('SELECT body FROM prior WHERE id=?',
                                           (sandbox.SUPERSEDED_TURNOVER_REPORT_ID,)).fetchone()[0], superseded)
                incidents = c.execute('SELECT body FROM prior WHERE id=?', (sandbox.TURNOVER_REPORT_ID,)).fetchall()
                self.assertEqual(len(incidents), 1)
                self.assertIn('maximum_drawdown', json.loads(incidents[0][0])['unreported'])
