from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from collector_alpaca import AlpacaData
from distributed_research import BINDING, CURSOR, PAGE, admit_next, publish_next_report
from distributed_transfer import checksum, export, name
from experiment_store import needed, read
from future_authority import Authority, PRINCIPAL, VERSION
from future_collector import FutureCollector, next_bar_slot
from future_research import FutureInputs, initialize_empty
from future_transfer import verified_batch
from market_data_collector import _get, _regular
from paper_store import db, get
from sqlite_snapshot import copy_verified
from test_market_data_collector import Fixture, SOURCE
from test_replay_scheduler import ADMITTED


DAY = date(2026, 12, 7)
ADMISSION = datetime(2026, 12, 6, 12, tzinfo=timezone.utc)
OPEN = datetime.fromtimestamp(_regular(DAY).opened, timezone.utc)


class FutureResearchTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = self.root / 'authority'
        self.store.mkdir(mode=0o750)
        self.key = self.root / 'test-review-key'
        subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(self.key)], check=True)
        public = self.key.with_suffix('.pub').read_text().split()
        self.signers = self.root / 'signers'
        self.signers.write_text(' '.join([PRINCIPAL, *public[:2]]) + '\n')
        self.pin = checksum(self.signers.read_bytes())
        self.authority = Authority(self.store, self.signers, self.pin, owner=os.geteuid())

    def sign(self, blob):
        record = self.root / 'record'
        record.write_bytes(blob)
        signature = record.with_suffix('.sig')
        signature.unlink(missing_ok=True)
        subprocess.run(['ssh-keygen', '-Y', 'sign', '-f', str(self.key), '-n', VERSION, str(record)],
                       check=True, capture_output=True)
        return signature.read_bytes()

    def add(self, kind, body, now=ADMISSION):
        blob = self.authority.draft(kind, body, now)
        return self.authority.append(json.loads(blob), self.sign(blob), now)

    def boundary(self, generation='b' * 32):
        self.add('boundary', {'generation': generation, 'source': SOURCE, 'first_session': DAY.isoformat(),
                              'commitments': 'a' * 64, 'decision': 'reviewed_future_non_overlap'})

    def approve(self):
        self.add('development', {'session': DAY.isoformat(), 'opens_at': OPEN.isoformat(), 'review': 'c' * 64})

    def test_historical_and_late_approvals_are_refused_and_no_unsigned_admission(self):
        without = self.authority.load(ADMISSION)
        self.assertFalse(without.eligible())
        self.boundary()
        old = {'session': '2026-12-04', 'opens_at': '2026-12-04T14:30:00+00:00', 'review': 'c' * 64}
        with self.assertRaisesRegex(ValueError, 'historical'):
            self.authority.draft('development', old, ADMISSION)
        body = {'session': DAY.isoformat(), 'opens_at': OPEN.isoformat(), 'review': 'c' * 64}
        proposed = self.authority.draft('development', body, ADMISSION)
        with self.assertRaisesRegex(ValueError, 'signature'):
            self.authority.append(json.loads(proposed), b'not a signature', ADMISSION)
        with self.assertRaisesRegex(ValueError, 'actual market open'):
            self.authority.append(json.loads(proposed), self.sign(proposed), OPEN)
        self.approve()
        copied = self.root / 'replica'
        copied.mkdir()
        mirror = Authority(copied, self.signers, self.pin, owner=os.geteuid())
        first = (self.store / '00000001.json').read_bytes()
        second = (self.store / '00000002.json').read_bytes()
        with self.assertRaisesRegex(ValueError, 'predecessor'):
            mirror.mirror_record(second, ADMISSION)
        mirror.mirror_record(first, ADMISSION)
        head = mirror.mirror_record(second, ADMISSION)
        self.assertEqual(mirror.mirror_record(first, ADMISSION), head)
        self.assertEqual(mirror.load(ADMISSION).eligible(), [DAY.isoformat()])
        (self.store / '00000002.json').unlink()  # Disposable test of a truncated source.
        with self.assertRaisesRegex(ValueError, 'truncated'):
            mirror.mirror(self.store, ADMISSION)
        self.assertEqual(mirror.load(ADMISSION).head, head)

    def test_minute_schedule_has_no_cumulative_drift(self):
        first = int(OPEN.timestamp())
        for offset in (15.1, 16, 20, 41, 74.999):
            self.assertEqual(next_bar_slot(first + offset), first + 75)
        self.assertEqual(next_bar_slot(first + 77), first + 135)

    def test_real_intake_pipeline_uses_one_signed_batch_and_persistent_receipts(self):
        paths = [self.root / sub for sub in ('journal', 'identity', 'outbox', 'research', 'reports')]
        for path in paths:
            path.mkdir(mode=0o750)
        journal, inbox, spool, ledger_dir, reports = paths
        fixture = Fixture()
        fixture.at = OPEN + timedelta(seconds=80)
        journal = journal / 'collector.sqlite'
        worker = FutureCollector(journal, inbox, AlpacaData(fixture, 'iex', clock=fixture.clock))
        with worker.open():
            self.boundary(worker.generation)
        self.approve()
        load = self.authority.load
        with patch.object(self.authority, 'load', side_effect=lambda now=None: load(now or fixture.at)), \
                patch('future_collector.available_mib', return_value=512):
            with worker.open() as (c, fd):
                first = worker.tick_future(c, fd, self.authority)
                self.assertEqual(first['bars']['state'], 'observed')
                self.assertEqual(_get(c, 'bars')['next_at'], OPEN.timestamp() + 135)
            one = export(journal, spool, worker.generation, 0, allowed_sessions=[DAY.isoformat()])
            self.assertEqual(one['sequence'], 1)
            fixture.at = OPEN + timedelta(seconds=140)
            with worker.open() as (c, fd):
                worker.tick_future(c, fd, self.authority)
            self.assertEqual(export(journal, spool, worker.generation, 0)['sequence'], 2)
            self.assertTrue(all(lane == 'bars' for lane, _ in fixture.requests))

            sealed = self.root / 'detached.sqlite'
            copy_verified(journal, sealed)
            now = fixture.at
            with self.assertRaisesRegex(ValueError, 'independent retained journal pin'):
                verified_batch(self.authority, sealed, 'f' * 64, spool, 64, now)
            record = verified_batch(self.authority, sealed, checksum(sealed.read_bytes()), spool, 64, now)
            self.assertEqual(len(json.loads(record)['body']['pages']), 2)
            path = ledger_dir / 'research.sqlite'
            initialize_empty(path)
            with db(path) as c:
                self.assertIsNone(read(c, BINDING, 'source'))
            inputs = FutureInputs(spool, os.geteuid(), self.authority)
            inputs.refresh(path)
            self.assertEqual(admit_next(path, inputs, ADMITTED, now)['reason'], 'independent_page_pin')

            self.authority.append(json.loads(record), self.sign(record), now)
            inputs.refresh(path)
            restarted = FutureInputs(spool, os.geteuid(), self.authority)
            # CI has one UID; production uses the installed fetch/research pair.
            with patch('equity_intake.os.geteuid', return_value=inputs.owner + 1):
                first = admit_next(path, inputs, ADMITTED, now)
                self.assertEqual(first['state'], 'accepted', first)
                restarted.refresh(path)
                second = admit_next(path, restarted, ADMITTED, now)
                self.assertEqual(second['state'], 'accepted', second)
            with db(path) as c:
                self.assertEqual(json.loads(get(c, CURSOR))['sequence'], 2)
                self.assertEqual(needed(c, PAGE, '2')['sha256'], checksum((spool / name(2)).read_bytes()))
            publish_next_report(path, reports, now.date() + timedelta(days=1), ADMITTED)
            self.assertTrue((reports / (DAY.isoformat() + '.txt')).is_file())

            hold_head = self.add('hold', {'session': DAY.isoformat(), 'review': 'd' * 64}, now)
            with self.assertRaisesRegex(ValueError, 'no independently signed development|placed on hold'):
                restarted.refresh(path)
            with worker.open() as (c, fd):
                self.assertEqual(worker.tick_future(c, fd, self.authority)['state'], 'awaiting_independent_development_approval')
                self.assertEqual(tuple(_get(c, 'future_authority_head/v1')), hold_head)
            with db(path) as c:
                self.assertEqual(json.loads(get(c, CURSOR))['sequence'], 2)
                self.assertEqual(tuple(json.loads(get(c, 'future_authority_head/v1'))), hold_head)
            (self.store / f'{hold_head[0]:08d}.json').unlink()  # Disposable, stale replica rehearsal.
            with self.assertRaisesRegex(ValueError, 'truncated'):
                restarted.refresh(path)


if __name__ == '__main__':
    unittest.main()
