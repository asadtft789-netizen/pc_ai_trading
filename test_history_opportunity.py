"""Deterministic V2.3 software evidence, including a full 210,240-bar planted signal."""
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import history_features as features
import history_forecast as forecast
import history_opportunity as opportunity
import history_sandbox as sandbox
import history_evaluation as legacy
from history_inputs import BOUNDARY, SYMBOLS, digest, encode

np = features.np


def sealed_fixture(path, *, seed=819):
    """Generate original-shaped, aligned five-minute bars without a network or broker."""
    rng = np.random.default_rng(seed)
    identity = digest(['deterministic-fixture', seed])
    window = dict(first=features.START, last=features.STOP - features.SPAN, boundary=BOUNDARY)

    def bars():
        for asset, symbol in enumerate(SYMBOLS):
            sign = rng.choice([-1, 1], features.BARS // 12 + 1)
            price = 100.0 + 20 * asset
            for i in range(features.BARS):
                stamp = features.START + i * features.SPAN
                hour, minute = divmod(i, 12)
                close = price * (1 + .00095 * sign[hour] + rng.normal(0, .00005))
                # Before each hourly UTC entry, flow reveals the next invented label.
                taker = 19 if sign[hour + 1] > 0 else 1
                original = (stamp * 10**6, price, max(price, close), min(price, close), close, 20,
                            (stamp + features.SPAN) * 10**6 - 1, 2000, 10,
                            taker if minute in (9, 10) else 10, 1500, 0)
                yield symbol, stamp, price, close, encode(list(map(str, original))), 'synthetic'
                price = close

    with sandbox.storage(path, write=True, create=True) as connection, connection:
        connection.executemany('INSERT INTO bars VALUES(?,?,?,?,?,?)', bars())
        # A retained disagreement makes a target unavailable without fabricating a bar.
        disputed = features.FOLDS[-2][0] + 10 * features.DAY + 1200
        connection.execute('INSERT INTO conflicts VALUES(?,?,?,?)', (SYMBOLS[1], disputed, 'synthetic-v2', 'fixture'))
        sandbox.set_metadata(connection, 'history', dict(fingerprint=identity, window=window,
                             scope='already_examined_exploratory', unique_bars=2 * features.BARS))
        sandbox.set_metadata(connection, 'state', 'ready')
        sandbox._record_turnover_report(connection)
        # Preserve an already-run sandbox containing both older jobs and evidence.
        for action in ('abstention', 'selective'):
            request = legacy.plan(action, identity, window)
            job = digest(request)
            question = digest(['earlier-question', action])
            connection.execute('INSERT INTO hypotheses VALUES(?,?)', (question, encode(dict(frozen=action))))
            connection.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?)',
                               (job, question, encode(request), 'completed', 1, '2025-07-01', '2025-07-01', None))
            connection.execute('INSERT INTO lessons VALUES(?,?)',
                               (job, encode(dict(action=action, status='cash_preserved' if action == 'abstention'
                                                else 'no_economic_edge', causes=[]))))


class OpportunityMethods(unittest.TestCase):
    def test_future_mutation_and_gaps_do_not_change_prior_features(self):
        panel = np.ones((2, features.BARS, 7), dtype=float)
        panel[:, :, 2] = .99
        panel[:, :, 1] = 1.01
        panel[:, :, 6] = .5
        base = features.samples(panel, 24)
        point = int(base.entry[20])
        loc = (point - features.START) // features.SPAN
        panel[0, loc:loc + 288, 1:4] *= 2
        panel[1, loc + 6] = np.nan
        mutated = features.samples(panel, 24)
        before = base.entry <= point
        after = mutated.entry <= point
        np.testing.assert_equal(base.features[before], mutated.features[after])
        np.testing.assert_equal(base.gross[base.entry < point], mutated.gross[mutated.entry < point])
        self.assertEqual(mutated.gross[mutated.entry == point][0], 10_000)
        self.assertTrue(np.isnan(mutated.gross[mutated.entry == point][1]))
        self.assertFalse(np.any(mutated.entry == point + features.DAY))

    def test_temporal_cutoffs_prevent_test_labels_and_preprocessing_leakage(self):
        rng = np.random.default_rng(114)
        count = (features.STOP - features.START) // (3600 * 4)
        cut = features.START + np.arange(count) * 3600 * 4
        x = rng.normal(size=(count, len(features.NAMES)))
        y = 30 + x[:, 0] * 150 + rng.normal(size=count) * 10
        sample = features.Sample(cut, cut + 300, cut + 14400, np.arange(count) % 2, x, y.copy())
        first = forecast.forecast(sample, 'core')
        for fold in first.models.values():
            self.assertLessEqual(fold['train_label_cutoff'], fold['calibration_start'] - features.EMBARGO)
            self.assertLessEqual(fold['calibration_stop'], fold['test_start'] - features.EMBARGO)
        # Mutating unseen outcomes cannot affect first-fold predictions or scaler.
        sample.gross[cut >= features.FOLDS[0][0]] += 9_000
        sample.features[cut >= features.FOLDS[0][1], :] *= 10_000
        second = forecast.forecast(sample, 'core')
        np.testing.assert_equal(first.gross[first.fold == 1], second.gross[second.fold == 1])
        self.assertEqual(first.models[1], second.models[1])
        self.assertTrue(np.all(first.probabilities[:, 1] <= first.probabilities[:, 0]))

    def test_dependence_missing_calendar_and_drift_are_reported(self):
        rng = np.random.default_rng(448)
        start = features.FOLDS[0][0]
        length = (features.FOLDS[-1][1] - start) // features.DAY
        clock = start + np.arange(length) * features.DAY
        ar = np.zeros(length)
        for i, shock in enumerate(rng.normal(size=length)[1:], 1):
            ar[i] = .8 * ar[i-1] + shock
        self.assertGreater(forecast.contrast(clock, ar - ar.mean())['adjusted_p'], .05)
        self.assertEqual(forecast.contrast(clock, np.ones(length))['adjusted_p'], 1)
        self.assertIsNone(forecast.contrast(clock[::7], ar[::7])['adjusted_p'])
        gain = forecast.contrast(clock, ar + 7)
        self.assertEqual(set(gain['block_p']), {'2', '4'})
        self.assertLess(gain['adjusted_p'], .05)
        deterioration = np.where(np.arange(length) >= length - 45, -10, 10)
        self.assertEqual(forecast.performance_drift(clock, deterioration, deterioration > 0)['status'], 'detected')


class OpportunitySandbox(unittest.TestCase):
    def test_durable_scheduler_rejects_the_weak_control_and_advances_to_planted_flow(self):
        with TemporaryDirectory() as work:
            path = Path(work) / 'lab.sqlite'
            sealed_fixture(path)
            admitted = sandbox.enable_opportunities(path)
            self.assertEqual(sum(admitted['archive']['counts'].values()), 210_240)
            with sandbox.storage(path) as connection:
                self.assertEqual(sandbox._status(connection)['opportunity']['next_candidate'],
                                 dict(horizon_hours=1, group='core'))
                old = connection.execute('SELECT id,body FROM lessons ORDER BY id').fetchall()
                assumptions = dict(cost_erosion=dict(rows=1, examples=['old-cost-failure']))
                alternate = opportunity.select(connection, sandbox.metadata(connection, 'history'),
                                               admitted['archive'], assumptions)
                self.assertEqual(alternate[0][1]['horizon_hours'], 12)
                self.assertEqual(alternate[0][2]['supporting_records'], ['old-cost-failure'])

            # Crash after emitting a prediction so the whole attempt, receipt and lesson must roll back together.
            evaluate = opportunity.evaluate

            def interrupted(connection, request, identity):
                lesson, predictions = evaluate(connection, request, identity)

                def write_then_fail():
                    yield next(predictions)
                    raise OSError('fixture interrupted after first insert')
                return lesson, write_then_fail()

            with patch('history_opportunity.evaluate', interrupted):
                with self.assertRaisesRegex(OSError, 'after first insert'):
                    sandbox.tick(path)
            with sandbox.storage(path) as connection:
                queued = connection.execute("SELECT id,attempts FROM jobs WHERE status='queued'").fetchone()
                self.assertEqual(queued[1], 1)
                self.assertFalse(connection.execute('SELECT 1 FROM opportunity_predictions').fetchone())
            recovered = sandbox.tick(path)
            self.assertEqual(recovered['outcomes'][queued[0]]['status'], 'rejected')
            self.assertEqual(recovered['opportunity']['next_candidate'], dict(horizon_hours=1, group='flow'))
            flow = sandbox.tick(path)
            self.assertGreater(flow['opportunity']['settled'], 20_000)
            self.assertGreater(flow['opportunity']['predictions'], flow['opportunity']['settled'])
            self.assertEqual(flow['opportunity']['fresh_evidence'], 'not_registered')
            self.assertEqual(flow['validated_strategies'], 0)
            with sandbox.storage(path, write=True) as connection:
                rows = connection.execute("""SELECT j.id,l.body FROM jobs j JOIN lessons l USING (id)
                    WHERE json_extract(j.request,'$.group')='flow'""").fetchall()
                self.assertEqual(len(rows), 1)
                job, lesson = rows[0]
                result = json.loads(lesson)
                self.assertEqual(result['incremental']['core']['parent'], queued[0])
                self.assertGreater(result['incremental']['core']['matched_predictions'], 10_000)
                self.assertGreater(result['incremental']['core']['mean'], 500)
                self.assertEqual(result['validation'], 'unvalidated_previously_examined')
                self.assertEqual(result['status'], 'exploratory_cost_adjusted_candidate')
                self.assertEqual(result['family_tests'], 96)
                self.assertEqual(result['decision_quality']['reference'], 'cash')
                self.assertGreater(result['selected_signals'], 20)
                pred = connection.execute('''SELECT decision,entry,settlement,gross_forecast,actual_gross,body
                    FROM opportunity_predictions WHERE job=? LIMIT 1''', (job,)).fetchone()
                self.assertEqual(pred[1] - pred[0], 300)
                self.assertEqual(pred[2] - pred[1], 3600)
                self.assertAlmostEqual(json.loads(pred[-1])['actual_net_bps']['40'], forecast.net(pred[4], 40))
                self.assertEqual(connection.execute("SELECT attempts FROM jobs WHERE id=?", (queued[0],)).fetchone()[0], 2)
                for old_job, old_lesson in old:
                    self.assertEqual(connection.execute('SELECT body FROM lessons WHERE id=?',
                                                        (old_job,)).fetchone()[0], old_lesson)
                with self.assertRaisesRegex(sqlite3.IntegrityError, 'immutable'):
                    connection.execute('DELETE FROM opportunity_predictions WHERE job=?', (job,))
            self.assertEqual(sandbox.enable_opportunities(path), admitted)
            predict = forecast.forecast
            # An alternative that emits the same decisions cannot qualify twice.
            with patch('history_forecast.forecast', side_effect=lambda sample, _: predict(sample, 'flow')):
                duplicate = sandbox.tick(path)
            with sandbox.storage(path, write=True) as connection, connection:
                body, = connection.execute("""SELECT l.body FROM jobs j JOIN lessons l USING(id)
                    WHERE json_extract(j.request,'$.group')='relative'""").fetchone()
                repeated = json.loads(body)
                self.assertEqual(repeated['duplicate_of'], [job])
                self.assertIn('duplicate_economic_decisions', repeated['causes'])
                self.assertEqual(repeated['status'], 'rejected')
                self.assertEqual(duplicate['jobs']['completed'], 5)
                connection.execute('INSERT INTO conflicts VALUES(?,?,?,?)',
                                   (SYMBOLS[0], features.START + 300, 'restored-source-difference', 'fixture'))
            with self.assertRaisesRegex(ValueError, 'archive identity changed'):
                sandbox.enable_opportunities(path)
