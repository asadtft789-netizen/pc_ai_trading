"""Operator-report integrity and prospective event-study contracts."""
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import history_alpha as alpha
import history_diagnosis as diagnosis
import history_sandbox as sandbox
from history_inputs import SPAN, SYMBOLS, digest, encode
from test_history_opportunity import sealed_fixture

DAY = alpha.DAY
START = 1_798_761_600


def fixture(window, path):
    random = alpha.np.random.default_rng(59396)
    count = (window['stop'] - window['start']) // alpha.HORIZON
    extent = alpha.HORIZON // SPAN
    histories = {}
    signals = {}
    for asset, symbol in enumerate(SYMBOLS):
        flow = random.choice([-1, 1], count + 1)
        book = random.choice([-1, 1], count + 1)
        returns = (flow[:count] * 105 + book[:count] * 75 + random.normal(0, 9, count)) / 10_000
        bars, price = [], 100.0 + asset * 40
        for slot in range(count):
            for bar_index in range(extent):
                stamp = window['start'] + (slot * extent + bar_index) * SPAN
                close = price * (1 + returns[slot] / extent)
                activity = bar_index in range(extent - 14, extent - 2)
                volume, trades = (40, 30) if activity else (20, 10)
                taker = volume * ((.82 if flow[slot + 1] > 0 else .18) if activity else .5)
                bars.append([stamp, stamp + SPAN + 30, price, max(price, close), min(price, close),
                             close, volume, trades, taker, 0])
                price = close
        histories[symbol] = bars
        signals[symbol] = book

    with path.open('w', encoding='ascii') as out:
        for slot in range(1, count):
            entry = window['start'] + slot * alpha.HORIZON
            decision = entry - SPAN
            idx = slot * extent
            for symbol in SYMBOLS:
                bars = histories[symbol]
                positive = signals[symbol][slot] > 0
                row = dict(symbol=symbol, decision=decision, bar_source=window['bar_source'],
                           book_source=window['book_source'], bar_receipt=digest(['bars', symbol, entry]),
                           book_receipt=digest(['quote', symbol, entry]), warmup=bars[idx-26:idx-2],
                           quote=[decision - 45, decision - 15, bars[idx-1][5], 1.0005 * bars[idx-1][5],
                                  8, 2] if positive else
                                 [decision - 45, decision - 15, bars[idx-1][5], 1.0005 * bars[idx-1][5], 2, 8],
                           target=bars[idx:idx + extent])
                out.write(encode(row) + '\n')


class AlphaDiagnosisTests(unittest.TestCase):
    def test_operator_benchmark_freezes_archive_without_creating_receipts_or_consuming_jobs(self):
        with TemporaryDirectory() as folder:
            lab = Path(folder) / 'lab.sqlite'
            sealed_fixture(lab)
            sandbox.enable_opportunities(lab)
            with sandbox.storage(lab, write=True) as connection, connection:
                history = sandbox.metadata(connection, 'history')
                job, request, attempt = sandbox._reserve(connection, history, '2026-12-06')
                self.assertIsNone(diagnosis.benchmark(connection))
                self.assertEqual(attempt, 0)
            viewed = sandbox.tick(lab, freeze_examined=True)
            with sandbox.storage(lab, write=True) as connection, connection:
                self.assertIsNotNone(diagnosis.benchmark(connection))
                first = diagnosis.record(connection)
                self.assertEqual(first, diagnosis.record(connection))
                self.assertEqual(first['report']['model_predictions'], 66144)
                self.assertEqual(first['report']['elapsed_seconds'], '87.312')
                self.assertEqual(first['report']['peak_ram_mib'], '98.18')
                self.assertFalse(first['report']['committed_autonomous_cycle'])
            self.assertTrue(viewed['examined_search_frozen'])
            self.assertEqual(viewed['state'], 'examined_archive_frozen')
            self.assertEqual(viewed['jobs'], {'completed': 2, 'queued': 1})
            self.assertEqual(viewed['learning_receipts'], 2)
            self.assertIsNone(viewed['opportunity']['next_candidate'])
            with sandbox.storage(lab) as connection:
                self.assertEqual(connection.execute('SELECT request,attempts FROM jobs WHERE id=?', (job,)).fetchone(),
                                 (request, 0))
                report = diagnosis.diagnose(connection)
                self.assertEqual(report['status'], 'forecast_receipts_unavailable')
                self.assertEqual(report['measured_by_job'], {})

    def test_committed_forecasts_support_conditional_diagnostics_without_refitting(self):
        with TemporaryDirectory() as folder:
            lab = Path(folder) / 'lab.sqlite'
            sealed_fixture(lab)
            sandbox.enable_opportunities(lab)
            sandbox.tick(lab)
            with sandbox.storage(lab, write=True) as connection, connection:
                diagnosis.record(connection)
            with sandbox.storage(lab) as connection, patch('history_forecast.forecast', side_effect=AssertionError):
                report = diagnosis.diagnose(connection)
            measured, = report['measured_by_job'].values()
            self.assertEqual(report['status'], 'separate_retained_forecasts_measured')
            self.assertEqual(measured['settled'], 12023)
            self.assertEqual(measured['missing'], 1)
            self.assertEqual(set(measured['conditional']), set(diagnosis.CONDITIONS))
            self.assertIn('retrospective_zero_origin_slope', measured['overall'])
            self.assertIn('brier', measured['overall']['costs']['20'])
            self.assertGreater(measured['ranking']['pairs'], 0)


class FreshAlphaTests(unittest.TestCase):
    def test_registration_rejects_late_overlap_edit_and_other_stores(self):
        with TemporaryDirectory() as folder:
            registry = Path(folder) / 'fresh.sqlite'
            plan = alpha.plan(START, 'bars-v1', 'quote-v1', 'review-fixture')
            identity = digest(plan)
            with self.assertRaisesRegex(ValueError, 'approved SHA'):
                alpha.register(registry, plan, '0' * 64, now=START - 1)
            with self.assertRaisesRegex(ValueError, 'precede fitting'):
                alpha.register(registry, plan, identity, now=START)
            self.assertEqual(alpha.register(registry, plan, identity, now=START - 1), identity)
            self.assertEqual(alpha.register(registry, plan, identity, now=START + 1), identity)
            second = alpha.plan(START + DAY, 'bars-v1', 'quote-v1', 'second')
            with self.assertRaisesRegex(ValueError, 'overlaps'):
                alpha.register(registry, second, digest(second), now=START - 1)
            altered = dict(plan, horizon_seconds=3600)
            with self.assertRaisesRegex(ValueError, 'fixed study'):
                alpha.register(registry, altered, digest(altered), now=START - 1)
            sandbox_path = registry.with_name('historical.sqlite')
            with sandbox.storage(sandbox_path, write=True, create=True):
                pass
            with self.assertRaisesRegex(ValueError, 'separate alpha'):
                alpha.register(sandbox_path, plan, identity, now=START - 1)

    def test_future_book_is_ineligible_and_disagreement_is_rejected(self):
        with TemporaryDirectory() as folder:
            plan = alpha.plan(START, 'bars-v1', 'quote-v1', 'review-fixture')
            packet = Path(folder) / 'input.jsonl'
            fixture(plan, packet)
            with packet.open() as source:
                first, second, after = (json.loads(next(source)) for _ in range(3))
            self.assertIn(alpha._episode(first, plan).book, (-1, 1))
            future = dict(first, quote=first['quote'].copy())
            future['quote'][1] = future['decision'] + 1
            self.assertIsNone(alpha._episode(future, plan).book)
            late = dict(first, warmup=[bar.copy() for bar in first['warmup']])
            late['warmup'][-1][1] = late['decision'] + 1
            self.assertIsNone(alpha._episode(late, plan).flow)
            after['warmup'][0][7] += 1
            raw = '\n'.join(encode(row) for row in (first, second, after)).encode()
            packet.write_bytes(raw)
            with self.assertRaisesRegex(ValueError, 'conflicts with an earlier'):
                alpha._packet(packet, sha256(raw).hexdigest(), plan)

    def test_complete_approved_fresh_cycle_and_consumption_on_interruption(self):
        with TemporaryDirectory() as folder:
            plan = alpha.plan(START, 'bars-v1', 'quote-v1', 'review-fixture')
            registry = Path(folder) / 'fresh.sqlite'
            packet = registry.with_name('input.jsonl')
            fixture(plan, packet)
            pin = sha256(packet.read_bytes()).hexdigest()
            study = alpha.register(registry, plan, digest(plan), now=START - 1)
            now = plan['stop'] + alpha.EMBARGO
            with self.assertRaisesRegex(ValueError, 'not settled'):
                alpha.run(registry, study, packet, pin, now=now - 1)
            with patch('history_alpha._measure', side_effect=OSError('interrupted after consumption')):
                with self.assertRaisesRegex(OSError, 'interrupted'):
                    alpha.run(registry, study, packet, pin, now=now)
            with self.assertRaisesRegex(ValueError, 'different packet'):
                alpha.run(registry, study, packet, '9' * 64, now=now)
            result = alpha.run(registry, study, packet, pin, now=now)
            self.assertEqual(result['evidence'], 'fresh_research_unvalidated')
            self.assertEqual(result['authorization'], 'none')
            self.assertGreater(result['diagnostics']['matched_test'], 2_000)
            self.assertTrue(result['forecast_receipts'])
            flow, book = result['event_tests']
            self.assertGreater(flow['tests']['mse']['mean'], 0)
            self.assertEqual(flow['status'], 'rejected')
            self.assertFalse(flow['cash']['passed'])
            self.assertGreater(book['tests']['mse']['mean'], 0)
            self.assertLess(book['tests']['mse']['adjusted_p'], .05)
            self.assertTrue(book['beats_zero'])
            self.assertGreater(book['cash']['by_half']['later']['signals'], 20)
            self.assertTrue(result['forecast_receipts'][0]['book_receipt'])
            self.assertEqual(alpha.run(registry, study, packet, pin, now=now), result)
            with alpha.store(registry) as connection:
                self.assertEqual(connection.execute('SELECT count(*) FROM attempts').fetchone()[0], 2)
                self.assertEqual(connection.execute('SELECT count(*) FROM findings').fetchone()[0], 1)
                with self.assertRaisesRegex(sqlite3.IntegrityError, 'immutable'):
                    connection.execute('DELETE FROM findings')
