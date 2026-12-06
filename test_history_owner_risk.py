"""Independent V2.5 synthetic sequences and durable assessment checkpoints."""
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import history_discovery as engine
import history_discovery_inputs as inputs
import history_discovery_search as search
import history_owner_baselines as baselines
import history_owner_integrity as integrity
import history_owner_risk as risk
from history_features import DAY, np
from history_inputs import SYMBOLS, encode


def replay(gross, step=20):
    rows = [(i * step, 'BTCUSDT', i * step + 1, i * step + 10, result) for i, result in enumerate(gross)]
    return risk.replay(rows, set(range(len(rows))), rows[-1][3] + 1)


class AdaptiveReplayCases(unittest.TestCase):
    def test_isolated_profit_cannot_trigger_recovery(self):
        old_window = [55] * 10 + [10] * 5 + [2900]
        stressed = [risk._net(risk.amount(value), 40) for value in old_window]
        self.assertGreaterEqual(sum(stressed) / 16, 25)
        self.assertGreaterEqual(sum(value > 0 for value in stressed), 9)
        outcome, _ = replay([-70] * 25 + old_window + [-130] * 9)
        self.assertEqual([event['transition'] for event in outcome['events']], ['pause'])

    def test_settled_loss_budget_shrinks_size_before_a_second_shock(self):
        outcome, receipts = replay([420] * 22 + [-3600, -6800, 180])
        sized = receipts[23 * 20, 'BTCUSDT']
        self.assertTrue(sized['adaptive_taken'])
        self.assertLess(float(sized['adaptive_fraction']), .04)
        self.assertLess(float(sized['adaptive_notional_usd']['40']), float(sized['fixed_notional_usd']['40']))
        self.assertEqual(outcome['state'], 'halted')
        self.assertGreater(float(outcome['adaptive_accounts']['40']['worst_settled_drawdown_bps']), 200)

    def test_gradual_deterioration_and_evidence_based_recovery(self):
        first = [160 + (i * 3) % 17 for i in range(61)]
        deterioration = [155 - i * 5 for i in range(62)]
        last = [140 + i % 11 for i in range(57)]
        report, receipts = replay(first + deterioration + last)
        pause, resume = report['events']
        self.assertEqual((pause['transition'], resume['transition']), ('pause', 'resume'))
        self.assertGreaterEqual(pause['decision'], len(first) * 20)
        for event in (pause, resume):
            receipt = receipts[event['decision'], event['symbol']]
            self.assertEqual(receipt['shadow_count'], 16)
            self.assertGreater(event['observed_at'], event['decision'])
        resumed = receipts[resume['decision'], resume['symbol']]
        self.assertGreaterEqual(float(resumed['window_mean_bps']), 25)
        self.assertGreaterEqual(resumed['window_positive'], 9)
        self.assertFalse(resumed['adaptive_taken'])
        self.assertTrue(receipts[resume['decision'] + 20, 'BTCUSDT']['adaptive_taken'])

    def test_unseen_reversal_reduces_drawdown_and_is_prefix_causal(self):
        prefix = [200 + i % 23 for i in range(71)]
        outcomes = prefix + [-165 - i % 19 for i in range(136)]
        report, receipts = replay(outcomes)
        _, all_rising = replay(prefix + [180] * 136)
        before = len(prefix) * 20
        for key, receipt in receipts.items():
            if key[0] <= before:
                self.assertEqual(receipt['adaptive_taken'], all_rising[key]['adaptive_taken'])
        self.assertEqual(report['state'], 'paused')
        fixed, adaptive = (report[name]['40'] for name in ('fixed_accounts', 'adaptive_accounts'))
        self.assertGreater(float(adaptive['profit_usd']), 0)
        self.assertLess(float(fixed['profit_usd']), 0)
        self.assertLess(float(adaptive['worst_settled_drawdown_bps']), float(fixed['worst_settled_drawdown_bps']))

    def test_extreme_settlement_can_overshoot_halt(self):
        report, receipts = replay([115] * 26 + [-6800] + [250] * 32)
        self.assertEqual(report['state'], 'halted')
        event, = report['events']
        self.assertEqual(event['transition'], 'hold_settled_capital')
        account = report['adaptive_accounts']['40']
        self.assertGreater(float(account['worst_settled_drawdown_bps']), 200)
        self.assertEqual(account['trades'], 27)
        self.assertFalse(receipts[27 * 20, 'BTCUSDT']['adaptive_taken'])
        self.assertEqual(receipts[28 * 20, 'BTCUSDT']['settlement'], 'observed')

    def test_missing_exposed_settlement_never_becomes_zero_profit(self):
        report, receipts = replay([120] * 18 + [None] + [270] * 30)
        self.assertTrue(report['adaptive_unresolved'])
        self.assertIsNone(report['adaptive_accounts'])
        self.assertIsNone(report['fixed_accounts'])
        self.assertEqual(receipts[18 * 20, 'BTCUSDT']['transition'], 'hold_missing_settlement')
        self.assertFalse(receipts[19 * 20, 'BTCUSDT']['adaptive_taken'])
        self.assertEqual(receipts[20 * 20, 'BTCUSDT']['shadow_count'], 16)

    def test_pending_outcome_is_not_used_before_its_clock(self):
        report, receipts = replay([100, -9000, 100, -9000, 100], step=6)
        for decision in (6, 18):
            record = receipts[decision, 'BTCUSDT']
            self.assertFalse(record['common_eligible'])
            self.assertFalse(record['fixed_taken'])
            self.assertFalse(record['adaptive_taken'])
        self.assertEqual(report['state'], 'active')
        self.assertEqual(report['adaptive_accounts'], report['fixed_accounts'])
        # Entry is 4% of $10,000. A 100 bps gain costs 40.2 bps at stress.
        with_one, _ = replay([100])
        self.assertAlmostEqual(float(with_one['fixed_accounts']['40']['profit_usd']), 2.392)

    def test_partition_boundary_is_exclusive_and_duplicate_clock_is_refused(self):
        rows = [(2, 'BTCUSDT', 3, 5, 190), (2, 'ETHUSDT', 3, 6, 190)]
        with self.assertRaisesRegex(ValueError, 'closed partition'):
            risk.replay(rows, {0}, 5)
        with self.assertRaisesRegex(ValueError, 'chronological'):
            risk.replay(rows, {0, 1}, 7)


class AssessmentCheckpointCases(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.db, self.older = root / 'current.sqlite', root / 'older.sqlite'
        (root / 'witness').mkdir()
        self.directory = root / 'witness'
        self.retained = root / 'external-anchor'
        self.retained.mkdir()
        self.registry, self.key = 'f' * 64, b't' * 32
        self.witness = integrity.Witness(self.directory, self.registry, self.key, retained=self.retained)
        with engine.store(self.db, create=True) as connection:
            integrity.install(connection, self.registry)
            self.witness.genesis(integrity.projection(connection))
            with sqlite3.connect(self.older) as backup:
                connection.backup(backup)

    def record(self, connection):
        connection.execute('INSERT INTO legacy_recovery VALUES(?,?,?)',
                           ('fixture', encode(dict(transitions=['pause', 'resume'])), '{}'))

    def test_restart_recovers_exact_commit_and_rejects_rollback(self):
        original_append = self.witness._append

        def interrupted(seq, kind, **body):
            if kind == 'head':
                raise OSError('lost connection to retained storage after commit')
            return original_append(seq, kind, **body)

        with engine.store(self.db) as connection, patch.object(self.witness, '_append', side_effect=interrupted):
            with self.assertRaisesRegex(OSError, 'after commit'):
                self.witness.atomic_research(connection, 'adaptive_assessment_finalize', 'fixture',
                                               lambda: self.record(connection))
        restarted = integrity.Witness(self.directory, self.registry, self.key, retained=self.retained)
        with engine.store(self.older) as stale:
            pending = restarted.recover_committed(stale)
            self.assertEqual(pending['operation'], 'adaptive_assessment_finalize')
            with self.assertRaisesRegex(integrity.Hold, 'differs from the prepared'):
                restarted.atomic_research(stale, pending['operation'], pending['identity'], lambda: stale.execute(
                    "INSERT INTO legacy_recovery VALUES('different','{}','{}')"))
        with engine.store(self.db) as current:
            restarted.recover_committed(current)
            sequence = restarted.head()['sequence']
            restarted.recover_committed(current)
            self.assertEqual(restarted.head()['sequence'], sequence)
            self.assertEqual(json.loads(current.execute('SELECT body FROM legacy_recovery').fetchone()[0]),
                             {'transitions': ['pause', 'resume']})
            with self.assertRaises(sqlite3.IntegrityError):
                current.execute("INSERT OR REPLACE INTO legacy_recovery VALUES('fixture','{}','{}')")
        with engine.store(self.older) as stale:
            with self.assertRaisesRegex(integrity.Hold, 'differs'):
                restarted.recover_committed(stale)

    def test_failure_before_intent_rolls_back_without_receipt(self):
        def interrupted(connection):
            self.record(connection)
            raise OSError('interrupted write before prepare')

        with engine.store(self.db) as connection:
            with self.assertRaises(OSError):
                self.witness.atomic_research(connection, 'adaptive_assessment_finalize', 'fixture',
                                               lambda: interrupted(connection))
            self.assertEqual(connection.execute('SELECT count(*) FROM legacy_recovery').fetchone()[0], 0)
            self.assertEqual(self.witness.head()['sequence'], 0)
            self.witness.atomic_research(connection, 'adaptive_assessment_finalize', 'fixture',
                                           lambda: self.record(connection))
            self.assertEqual(self.witness.head()['sequence'], 1)

    def test_replay_after_prepare_before_database_commit(self):
        append = self.witness._append

        def interrupt(sequence, kind, **body):
            append(sequence, kind, **body)
            raise OSError('interrupted after prepare before database commit')

        with engine.store(self.db) as c, patch.object(self.witness, '_append', side_effect=interrupt):
            with self.assertRaisesRegex(OSError, 'before database commit'):
                self.witness.atomic_research(c, 'campaign_screen_commit', 'fixture', lambda: self.record(c))
        with engine.store(self.db) as c:
            self.assertEqual(c.execute('SELECT count(*) FROM legacy_recovery').fetchone()[0], 0)
            self.assertEqual(self.witness.recover_committed(c)['operation'], 'campaign_screen_commit')
            self.witness.atomic_research(c, 'campaign_screen_commit', 'fixture', lambda: self.record(c))
            self.assertEqual(self.witness.head()['sequence'], 1)
            self.assertEqual(c.execute('SELECT count(*) FROM legacy_recovery').fetchone()[0], 1)

    def test_old_database_and_matching_old_witness_cannot_pass_startup(self):
        with self.assertRaisesRegex(integrity.Hold, 'outside the local witness tree'):
            integrity.Witness(self.directory, self.registry, self.key, retained=self.directory)
        (self.directory/'000000000000.head.json').write_bytes((self.retained/'000000000000.head.json').read_bytes())
        untrusted = integrity.Witness(self.directory, self.registry, self.key)
        with engine.store(self.older) as stale, engine.store(self.db) as current:
            self.assertEqual(untrusted.verify(integrity.projection(stale))['sequence'], 0)
            self.witness.atomic_research(current, 'campaign_screen_commit', 'fixture', lambda: self.record(current))
            with self.assertRaisesRegex(integrity.Hold, 'independently retained'):
                untrusted.recover_committed(stale)
            with self.assertRaisesRegex(integrity.Hold, 'latest head'):
                untrusted.recover_committed(stale, retained_head=integrity.digest(self.witness.head()))
            with self.assertRaisesRegex(integrity.Hold, 'differs'):
                self.witness.recover_committed(stale)


class ComparatorCases(unittest.TestCase):
    def test_rising_stable_and_reversal_share_the_four_original_controls(self):
        start = inputs.EARLIEST
        stop = start + 196 * DAY
        terms = [('buy_share', 'high', 60)]

        def panel(connection, first, days, phase, scenario):
            clocks, symbols, labels, features = [], [], [], []
            for slot in range(days * 6):
                decision = first + slot * 14_400 + 1
                for asset, symbol in enumerate(SYMBOLS):
                    signal = slot % 2 == 0 and asset == 0
                    gross = (205 + slot % 27 if signal else -120 + slot % 13)
                    if scenario == 'rising':
                        gross = 135 + slot % 17
                    elif scenario == 'fixed_pass_adaptive_loss' and phase == 'assessment' and signal:
                        ordinal = slot // 2
                        gross = -105 if ordinal < 16 else 1450 if ordinal % 18 == 0 else 58 + slot % 7
                    elif scenario == 'reversal' and phase == 'assessment' and slot >= days * 3 and signal:
                        gross = -230 + slot % 11
                    vector = [None] * len(inputs.FEATURES)
                    vector[search.INDEX['buy_share']] = .82 if signal else .23
                    vector[search.INDEX['momentum']] = 1 if asset else -1
                    clocks.append(decision)
                    symbols.append(symbol)
                    labels.append(gross)
                    features.append(vector)
                    if phase == 'assessment':
                        entry = decision + 300
                        connection.execute('INSERT INTO observations VALUES(?,?,?,?,?,?,?,?,?,?)',
                                           ('fixture', phase, decision, symbol, entry, entry + 13_800, gross,
                                            encode([[entry, 100, 100 + gross / 100]]), 'fixture-pin', None))
            return search.Panel(np.asarray(clocks), tuple(symbols), np.asarray(labels), np.asarray(features, dtype=float))

        for scenario, expected in (('rising', 'rejected'), ('stable', 'development_candidate'), ('reversal', 'rejected'),
                                   ('fixed_pass_adaptive_loss', 'development_candidate')):
            with self.subTest(scenario=scenario), sqlite3.connect(':memory:') as connection:
                connection.execute('CREATE TABLE observations(dataset,phase,decision,symbol,entry,settled,actual,path,bar_receipt,book_receipt)')
                fit = panel(connection, start - 57 * DAY, 56, 'fit', scenario)
                future = panel(connection, start, 196, 'assessment', scenario)
                body, _, comparisons = baselines.assess(connection, 'fixture', terms, fit, future,
                                                        search.thresholds(fit), (start, stop), 5)
                self.assertEqual(set(body['primary']), set(baselines.CONTROLS))
                self.assertEqual(body['comparison_family'], 20)
                self.assertEqual(body['status'], expected)
                self.assertEqual(body['verdict_arm'], 'fixed')
                self.assertEqual(body['risk_replay']['scope'], 'exploratory_shadow_only')
                adaptive = body['adaptive_verdict']
                self.assertEqual(adaptive['comparison_family'], 45)
                self.assertEqual(set(adaptive['primary']), set(baselines.CONTROLS) | {'fixed_strategy'})
                self.assertNotEqual(adaptive['status'], 'development_candidate')
                self.assertTrue(any('risk_replay' in row for _, _, row in comparisons))
                if scenario == 'rising':
                    self.assertTrue(body['cash_gate']['passed'])
                    self.assertEqual(body['primary']['matched_spot_basket']['adjusted_p'], 1)
                if scenario == 'reversal':
                    self.assertTrue(any(event['transition'] == 'pause' for event in body['risk_replay']['events']))
                if scenario == 'fixed_pass_adaptive_loss':
                    self.assertGreater(float(body['risk_replay']['fixed_accounts']['40']['profit_usd']), 0)
                    self.assertLess(float(body['risk_replay']['adaptive_accounts']['40']['profit_usd']), 0)
