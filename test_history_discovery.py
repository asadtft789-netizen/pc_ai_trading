"""Synthetic evidence for scalable development discovery and partition protection."""
from hashlib import file_digest, sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import itertools
import sqlite3
import unittest
from unittest.mock import patch

import history_alpha as prospective
import history_discovery as engine
import history_discovery_inputs as inputs
import history_discovery_search as search
import history_sandbox as sandbox
from history_inputs import SPAN, SYMBOLS, digest, encode

START = inputs.EARLIEST
PIN = '0' * 64


def review(registry):
    return dict(version=inputs.VERSION, scope='development_only', start=START, packet_sha256=PIN,
                bar_source='fixture-bars', book_source='fixture-book',
                rights={source: dict(grant_sha256=digest(source), allow=['development', 'retain'],
                                     **{'from': START, 'through': START + 400 * inputs.DAY})
                        for source in ('fixture-bars', 'fixture-book')},
                provenance=dict(reviewer='synthetic-reviewer', receipt_catalog_sha256=PIN,
                                acquisition_clocks='verified', origin='synthetic'),
                protected_partitions=[], validation_registry=str(registry))


def write_packet(path, *, planted):
    random = prospective.np.random.default_rng(7737)
    stop = inputs.calendar(START)['assessment'][1]
    count = (stop - START) // prospective.HORIZON
    size = prospective.HORIZON // SPAN
    histories, book_signals = {}, {}
    for asset, symbol in enumerate(SYMBOLS):
        flow = random.uniform(-1, 1, count + 1)
        book = random.uniform(-1, 1, count + 1)
        noise = random.normal(0, 11 if planted else 105, count)
        effect = noise + 230 * flow[:count] + 145 * book[:count] if planted else noise
        bars, price = [], 100 + 30 * asset
        for slot in range(count):
            for offset in range(size):
                stamp = START + (slot * size + offset) * SPAN
                close = price * (1 + effect[slot] / (size * 10_000))
                last_hour = size - 14 <= offset < size - 2
                trades, volume = (27, 30.0) if last_hour else (11, 20.0)
                fraction = .5 + .43 * flow[slot + 1] if last_hour else .5
                bars.append([stamp, stamp + SPAN + 30, price, max(price, close), min(price, close),
                             close, volume, trades, volume * fraction, 0])
                price = close
        histories[symbol] = bars
        book_signals[symbol] = book
    with path.open('w', encoding='ascii') as packet:
        for slot in range(1, count):
            entry = START + slot * prospective.HORIZON
            decision, i = entry - SPAN, slot * size
            for symbol in SYMBOLS:
                bars = histories[symbol]
                bid, tilt = bars[i - 3][5], book_signals[symbol][slot]
                packet.write(encode(dict(decision=decision, symbol=symbol, bar_source='fixture-bars',
                                         book_source='fixture-book', bar_receipt=digest(['bar', entry, symbol]),
                                         book_receipt=digest(['book', entry, symbol]), warmup=bars[i-26:i-2],
                                         quote=[decision-40, decision-20, bid, bid*1.0005, 8+tilt*5, 8-tilt*5],
                                         target=bars[i:i + size])) + '\n')
    with path.open('rb') as packet:
        return file_digest(packet, 'sha256').hexdigest()


class DiscoveryTests(unittest.TestCase):
    def arrange(self, folder, *, planted):
        root = Path(folder)
        registry, validation = root / engine.DB_NAME, root / 'validation.sqlite'
        with prospective.store(validation, create=True):
            pass
        manifest = review(validation)
        packet = root / 'packet.jsonl'
        manifest['packet_sha256'] = write_packet(packet, planted=planted)
        dataset = engine.register(registry, manifest, digest(manifest))
        counts = engine.ingest(registry, dataset, packet)
        self.assertTrue(all(count >= 600 for count in counts.values()))
        return root, registry, validation, manifest, dataset

    def test_null_stops_after_finite_directional_checks(self):
        with TemporaryDirectory() as folder:
            _, registry, _, _, dataset = self.arrange(folder, planted=False)
            campaign = engine.start(registry, dataset, hypothesis_limit=10_000, family=8)
            seen_phases = []
            load = search.panel

            def check(connection, dataset, phase):
                seen_phases.append(phase)
                return load(connection, dataset, phase)

            with patch('history_discovery_search.panel', side_effect=check):
                for _ in range(8):
                    if engine.work(registry)['state'] == 'idle':
                        break
            result = engine.report(registry, campaign)
            self.assertEqual(result['stop'], 'useful_directions_exhausted')
            self.assertLess(result['hypotheses'], 100)
            self.assertEqual(result['assessment_slots_frozen'], 0)
            self.assertEqual(result['experiments'], {})
            self.assertNotIn('assessment', seen_phases)
            self.assertTrue(any(counts.get('cost_erosion') for counts in result['mechanisms'].values()))
            self.assertEqual(result['origin'], 'synthetic')

    def test_planted_signal_evolves_freezes_and_records_predictions(self):
        with TemporaryDirectory() as folder:
            root, registry, _, _, dataset = self.arrange(folder, planted=True)
            campaign = engine.start(registry, dataset, hypothesis_limit=10_000, family=5)
            lab = root / 'lab.sqlite'
            with sandbox.storage(lab, write=True, create=True) as connection, connection:
                sandbox.diagnosis.record(connection)
            with patch('history_discovery_search.screen', side_effect=OSError('interrupted')):
                with self.assertRaisesRegex(OSError, 'interrupted'):
                    engine.tick(registry, lab)
            self.assertEqual(engine.report(registry, campaign)['hypotheses'], 30)
            phases, load = [], search.panel

            def check(connection, dataset, phase):
                phases.append(phase)
                if phase == 'assessment':
                    self.assertIsNotNone(connection.execute('SELECT 1 FROM slates WHERE campaign=?', (campaign,)).fetchone())
                return load(connection, dataset, phase)

            with patch('history_discovery_search.panel', side_effect=check):
                for _ in range(100):
                    if engine.tick(registry, lab)['state'] == 'idle':
                        break
            result = engine.report(registry, campaign)
            self.assertEqual(result['hypotheses'], 10_000)
            self.assertGreater(result['proposals']['cross_mechanism_confirmation'], 0)
            self.assertGreater(result['proposals']['interaction_refinement'], 0)
            self.assertEqual(result['stop'], 'frozen_assessment_complete')
            self.assertEqual(result['per_test_limit'], .01)
            self.assertLessEqual(len(result['experiments']), 5)
            self.assertTrue(any(row['status'] == 'development_candidate' for row in result['experiments'].values()))
            self.assertGreater(result['predictions'], 2_000)
            self.assertIn('assessment', phases)
            self.assertEqual(engine.tick(registry, lab), {'state': 'idle'})
            self.assertEqual(engine.start(registry, dataset, hypothesis_limit=10_000, family=5), campaign)
            with self.assertRaisesRegex(ValueError, 'already spent'):
                engine.start(registry, dataset, hypothesis_limit=10_000, family=6)
            with engine.store(registry) as connection:
                self.assertEqual(connection.execute('SELECT count(*) FROM screen_attempts WHERE batch=1').fetchone()[0], 2)
                with self.assertRaisesRegex(sqlite3.IntegrityError, 'immutable'):
                    connection.execute('DELETE FROM predictions')

    def test_source_rights_hash_and_live_validation_reservation_are_required(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            validation, registry = root / 'validation.sqlite', root / engine.DB_NAME
            with prospective.store(validation, create=True):
                pass
            valid = review(validation)
            with self.assertRaisesRegex(ValueError, 'approved SHA'):
                engine.register(registry, valid, '1' * 64)
            denied = dict(valid, rights={})
            with self.assertRaisesRegex(ValueError, 'rights'):
                engine.register(registry, denied, digest(denied))
            older = dict(valid, start=START - inputs.DAY)
            with self.assertRaisesRegex(ValueError, '2027'):
                engine.register(registry, older, digest(older))
            blocked = dict(valid, protected_partitions=[dict(start=START, stop=START + inputs.DAY, ref='reviewed-holdout')])
            with self.assertRaisesRegex(ValueError, 'protected'):
                engine.register(registry, blocked, digest(blocked))
            dataset = engine.register(registry, valid, digest(valid))
            later = prospective.plan(START + inputs.DAY, 'bars', 'book', 'reserved')
            prospective.register(validation, later, digest(later), now=START)
            with self.assertRaisesRegex(ValueError, 'V2.4 prospective reservation'):
                # Calendar is checked before an evaluator can even open the packet.
                engine.ingest(registry, dataset, root / 'never-opened.jsonl')
            with self.assertRaisesRegex(ValueError, 'separate alpha'):
                with engine.store(validation):
                    pass
            validation.rename(root / 'saved-protection.sqlite')
            with prospective.store(validation, create=True):
                pass
            with self.assertRaisesRegex(ValueError, 'file identity changed'):
                engine.ingest(registry, dataset, root / 'never-opened.jsonl')

    def test_packet_failure_rolls_back_and_registry_enforces_ten_thousand_distinct_slots(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            validation, registry = root / 'validation.sqlite', root / engine.DB_NAME
            with prospective.store(validation, create=True):
                pass
            valid = review(validation)
            dataset = engine.register(registry, valid, digest(valid))
            packet = root / 'wrong.jsonl'
            packet.write_text('{}\n')
            with self.assertRaisesRegex(ValueError, 'episode fields'):
                engine.ingest(registry, dataset, packet)
            with engine.store(registry) as connection, connection:
                self.assertEqual(connection.execute('SELECT count(*) FROM observations').fetchone()[0], 0)
                connection.execute('INSERT INTO imports VALUES(?,?)', (dataset, '{}'))
            campaign = engine.start(registry, dataset)
            terms = [(name, side, cutoff) for name, side, cutoff in
                     itertools.product(inputs.FEATURES, ('high', 'low'), search.Q)]
            pairs = (sorted((one, two)) for one, two in itertools.combinations(terms, 2)
                     if inputs.MECHANISMS[one[0]] != inputs.MECHANISMS[two[0]])
            with engine.store(registry) as connection, connection:
                connection.execute('INSERT INTO batches VALUES(?,1)', (campaign,))
                connection.executemany('INSERT INTO hypotheses VALUES(?,?,?,?,?,?,?)',
                                       ((search.identity(campaign, pair), campaign, 1, slot, encode(pair), 'fixture', None)
                                        for slot, pair in enumerate(itertools.islice(pairs, 10_000), 1)))
                self.assertEqual(connection.execute('SELECT count(DISTINCT id) FROM hypotheses').fetchone()[0], 10_000)
                with self.assertRaisesRegex(sqlite3.IntegrityError, 'budget exhausted'):
                    connection.execute('INSERT INTO hypotheses VALUES(?,?,?,?,?,?,?)',
                                       (sha256(b'next').hexdigest(), campaign, 1, 10_001, '[]', 'fixture', None))
