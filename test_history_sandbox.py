"""Exercise the inventoried Binance exports and durable chronological investigations."""
import calendar
from datetime import datetime, timezone
from hashlib import file_digest
import json
from math import exp
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

import history_evaluation as evaluation
import history_inputs as source
import history_sandbox as lab


def sha(path):
    with path.open('rb') as handle:
        return file_digest(handle, 'sha256').hexdigest()


def write_json(path, body):
    path.write_text(source.encode(body), encoding='utf-8')


def make_exports(root, *, full=False, reversal=False, rule=None):
    rule = [24, 12] if rule is None else rule
    roots = {version: root / version for version in source.LABS}
    for version, path in roots.items():
        path.mkdir()
        (path / source.SCRIPTS[version]).write_text("raise AssertionError('lab scripts are never executed')")
    pins = {'V1': {}, 'V3': {}}
    for symbol in source.SYMBOLS:
        for number, month in enumerate(source.MONTHS, start=1):
            version = 'V1' if number <= 6 else 'V3'
            target = roots[version] / f'{symbol}-5m-{month}.zip'
            start, stop = source._month_bounds(month)
            extent = calendar.monthrange(2025, number)[1] if full else 3
            with ZipFile(target, 'w', ZIP_DEFLATED) as archive, archive.open(target.with_suffix('.csv').name, 'w') as member:
                for stamp in range(start, min(stop, start + 86400 * extent), 300):
                    price = 100 * exp((stamp - start) * .0002 / 300)
                    close = price * exp(.0002)
                    row = (stamp * 10**6, price, close + .1, price - .1, close, 20,
                           (stamp + 300) * 10**6 - 1, 2000, 10, 10, 1000, 0)
                    member.write((','.join(map(str, row)) + '\n').encode())
            pin = sha(target)
            pins[version][target.name] = pin
            target.with_name(target.name + '.CHECKSUM').write_text(f'{pin}  {target.name}\n')
    for version, path in roots.items():
        months = source.MONTHS[6:] if version == 'V3' else source.MONTHS[:6]
        with (path / 'trials.jsonl').open('w') as stream:
            for symbol in source.SYMBOLS:
                for month in months:
                    gross = .1 if version != 'V1' else None
                    net = (.02 if version == 'V2' else -.04) if reversal else -.03
                    row = dict(symbol=symbol, month=month, rule=rule,
                               gross_sum=gross, net_sum=net if gross is not None else None,
                               stressed_sum=-.05 if gross is not None else None,
                               status='inconclusive' if version == 'V1' else 'completed')
                    stream.write(source.encode(row) + '\n')
        write_json(path / 'report.json', dict(profile=version, selected_walkforward_months=[{'selection': None}],
                                              results={'BTCUSDT': {'screen': 'failed'}}))
    write_json(roots['V1'] / 'manifest.json', dict(archive_sha256=pins['V1']))
    write_json(roots['V2'] / 'plan.json', dict(archives=pins['V1'], cost=.002, stress=.004,
        prior_manifest_sha256=sha(roots['V1'] / 'manifest.json'), prior_trials_sha256=sha(roots['V1'] / 'trials.jsonl')))
    for symbol in source.SYMBOLS:
        write_json(roots['V2'] / f'{symbol}-all-rules.json', [dict(rule=rule, net_sum=-.1)])
    write_json(roots['V3'] / 'plan.json', dict(months=list(source.MONTHS[6:]), cost=.002, stress=.004,
                                            rules={symbol: rule for symbol in source.SYMBOLS}))
    write_json(roots['V3'] / 'manifest.json', dict(archives=pins['V3'], plan_sha256=sha(roots['V3'] / 'plan.json'),
                                                 prior_report_sha256=sha(roots['V2'] / 'report.json')))
    return roots


class HistoricalSandboxTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / 'sandbox.sqlite'
        # This suite exercises the original archived inputs without the later operator report.
        self.enterContext(patch('history_sandbox._record_turnover_report'))

    def test_import_retains_every_outcome_and_informs_the_next_experiment(self):
        roots = make_exports(self.root)
        initialized = lab.initialize(self.path, roots)
        self.assertEqual(initialized['history']['unique_bars'], 24 * 3 * 288)
        self.assertEqual(initialized['history']['window']['boundary'], source.BOUNDARY)
        self.assertEqual(initialized['imported_prior']['monthly_rows_by_lab'], dict(V1=12, V2=12, V3=12))
        self.assertEqual(initialized['imported_prior']['retained_records_by_kind']['rule_summary'], 2)
        self.assertEqual(initialized['next_experiment'], 'short_cost')
        measured = lab.tick(self.path)
        self.assertEqual(measured['next_experiment'], 'turnover')
        self.assertIn('cost_erosion', next(iter(measured['outcomes'].values()))['causes'])
        with lab.storage(self.path) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM occurrences WHERE kind='monthly_trial'").fetchone()[0], 36)
            self.assertEqual(c.execute("SELECT count(*) FROM prior WHERE json_extract(body,'$.status')='inconclusive'").fetchone()[0], 12)
            self.assertEqual(len(json.loads(c.execute('SELECT raw FROM bars LIMIT 1').fetchone()[0])), 12)
        self.assertEqual(lab.tick(self.path)['jobs']['completed'], 2)
        for _ in range(5):
            final = lab.tick(self.path)
        self.assertEqual(final['state'], 'examined_hypotheses_exhausted')
        self.assertEqual(final['validated_strategies'], 0)
        self.assertEqual(final['learning_receipts'], lab.tick(self.path)['learning_receipts'])

    def test_fixed_rule_extension_compares_the_same_settings_and_reversal_selects_regime(self):
        rule = [3, 0.005, 'momentum', 12]
        roots = make_exports(self.root, reversal=True, rule=rule)
        status = lab.initialize(self.path, roots)
        self.assertTrue(status['imported_prior']['diagnoses']['fixed_monthly_costs_match'])
        self.assertEqual(status['imported_prior']['diagnoses']['temporal_reversal']['rows'], 24)
        self.assertEqual(status['next_experiment'], 'temporal_regimes')
        with lab.storage(self.path) as c:
            retained = c.execute("""SELECT DISTINCT json_extract(p.body,'$.rule') FROM prior p
                JOIN occurrences o ON o.prior=p.id WHERE o.kind IN ('monthly_trial','rule_summary')""").fetchall()
            self.assertEqual(retained, [(source.encode(rule),)])
        actual = evaluation.evaluate
        def measured_reversal(c, request):
            result = actual(c, request)
            result['causes'] = ['temporal_reversal']
            return result
        with patch('history_evaluation.evaluate', side_effect=measured_reversal):
            self.assertEqual(lab.tick(self.path)['next_experiment'], 'regime_match')

    def test_mixed_parameters_reject_nonfinite_and_nested_values(self):
        for parameter in (float('inf'), float('nan'), ['momentum'], {}, True):
            with self.subTest(parameter=parameter):
                self.assertFalse(source.valid_rule([3, 0.005, parameter, 12]))

    def test_restart_reuses_preregistration_and_lesson_is_immutable(self):
        roots = make_exports(self.root)
        lab.initialize(self.path, roots)
        with patch('history_evaluation.evaluate', side_effect=OSError('fixture interruption')):
            with self.assertRaises(OSError):
                lab.tick(self.path)
        with lab.storage(self.path) as c:
            pending = c.execute('SELECT id,request,status,attempts FROM jobs').fetchone()
            self.assertEqual(pending[2:], ('queued', 1))
            self.assertEqual(c.execute('SELECT count(*) FROM lessons').fetchone()[0], 0)
        for path in roots.values():
            for artifact in path.iterdir():
                artifact.unlink()
        self.assertEqual(lab.tick(self.path)['jobs'], {'completed': 1})
        with lab.storage(self.path, write=True) as c:
            self.assertEqual(c.execute('SELECT id,request,status,attempts FROM jobs').fetchone(),
                             (*pending[:2], 'completed', 2))
            with self.assertRaisesRegex(sqlite3.IntegrityError, 'immutable'):
                c.execute('DELETE FROM lessons')

    def test_archive_sidecar_cross_pin_and_foreign_database_fail_closed(self):
        roots = make_exports(self.root)
        foreign = self.path.with_name('foreign.sqlite')
        with sqlite3.connect(foreign) as c:
            c.execute('CREATE TABLE authority(marker TEXT)')
        with self.assertRaisesRegex(ValueError, 'outside the historical sandbox'):
            lab.tick(foreign)
        self.assertFalse(foreign.with_suffix('.worker.lock').exists())
        zip_path = roots['V3'] / 'BTCUSDT-5m-2025-07.zip'
        zip_path.with_name(zip_path.name + '.CHECKSUM').write_text(f'{"0" * 64}  {zip_path.name}\n')
        with self.assertRaisesRegex(ValueError, 'sidecar mismatch'):
            lab.initialize(self.path, roots)
        with lab.storage(self.path) as c:
            self.assertFalse(c.execute('SELECT 1 FROM bars').fetchone())
        with (roots['V1'] / 'trials.jsonl').open('a') as stream:
            stream.write('\n')
        with self.assertRaisesRegex(ValueError, 'prior_trials_sha256'):
            lab.initialize(self.path.with_name('fresh.sqlite'), roots)

    def test_regular_clock_rejects_hidden_gaps_and_purges_month_boundaries(self):
        begin = int(datetime(2025, 1, 1, tzinfo=timezone.utc).timestamp())
        rows = [(begin + n * 3600, 100 + n / 10, 100 + n / 10) for n in range(1700)]
        window = dict(first=begin, last=rows[-1][0], boundary=rows[1000][0])
        request = evaluation.plan('short_cost', 'fixture', window)
        full = list(evaluation._episodes(rows, request, window['boundary']))
        entry = full[10][0]
        changed = [(t + (600 if t == entry + 3600 else 0), o, close) for t, o, close in rows]
        self.assertNotIn(entry, {r[0] for r in evaluation._episodes(changed, request, window['boundary'])})
        self.assertTrue(all(evaluation.month(r[0] - 7200) == evaluation.month(r[0] + 6 * 3600) for r in full))
        self.assertFalse(any(r[0] - 7200 < window['boundary'] <= r[0] + 6 * 3600 for r in full))
