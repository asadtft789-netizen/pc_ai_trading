"""Verify the timing-only path against original disposable collector receipts."""
from datetime import timedelta
from hashlib import file_digest
from pathlib import Path
from tempfile import TemporaryDirectory
import tarfile
import unittest
from unittest.mock import patch

from collector_alpaca import AlpacaData
from collector_receipt_diagnostics import _measure, diagnose
from market_data_collector import Collector
from market_time import equity_sessions
from test_market_data_collector import DAY, Fixture, OPEN, START


def sha(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


class CollectorDiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        private = self.root / 'private'
        inbox = self.root / 'inbox'
        for folder in (private, inbox):
            folder.mkdir(mode=0o700)
        self.snapshot = private / 'collector.sqlite'
        fixture = Fixture()
        fixture.missing.add(('TSLA', OPEN + 70 * 60))
        provider = AlpacaData(fixture, 'iex', clock=fixture.clock)
        collector = Collector(self.snapshot, inbox, provider, synthetic=True)
        for minute in range(1, 75):
            fixture.at = START + timedelta(minutes=minute, seconds=20)
            with collector.open() as (c, fd):
                collector.tick(c, fd)
        fixture.volume[('TSLA', OPEN + 65 * 60)] = 30
        fixture.at = START + timedelta(minutes=90, seconds=20)
        with collector.open() as (c, fd):
            collector.reconcile(c, fd, DAY, OPEN + 65 * 60)
        self.pin = sha(self.snapshot)

    def make_archive(self, *, extra=False):
        archive = self.root / 'verified.tar.gz'
        with tarfile.open(archive, 'w:gz') as target:
            target.add(self.snapshot, arcname='../../collector.sqlite')
            if extra:
                target.add(self.snapshot, arcname='collector-copy.sqlite')
        return archive

    def test_pinned_archive_reports_timing_without_ledger_or_strategy(self):
        archive = self.make_archive()
        with (
            patch('paper_store.init', side_effect=AssertionError('ledger creation')),
            patch('research_receipt.prepare', side_effect=AssertionError('strategy preprocessing')),
            patch('research_receipt.evaluate', side_effect=AssertionError('strategy evaluation')),
        ):
            result = diagnose(archive, self.pin, DAY, archive_pin=sha(archive))
        self.assertEqual(result['development_admission'], 'not_requested')
        self.assertEqual(result['input_origin'], 'synthetic')
        self.assertEqual(result['coverage']['disputed'], 1)
        self.assertGreater(result['preprocessing']['horizons']['5']['receipt_ready_with_complete_path'], 0)
        self.assertEqual((result['experiments_completed'], result['learning_receipts_written']), (0, 0))
        self.assertEqual(sha(self.snapshot), self.pin)
        self.assertFalse((self.root / 'collector.sqlite').exists())

    def test_rejects_bad_pins_and_ambiguous_archive(self):
        archive = self.make_archive()
        with self.assertRaisesRegex(ValueError, 'input SHA-256'):
            diagnose(archive, self.pin, DAY, archive_pin='0' * 64)
        with self.assertRaisesRegex(ValueError, 'extracted SQLite SHA-256'):
            diagnose(archive, '0' * 64, DAY, archive_pin=sha(archive))
        archive = self.make_archive(extra=True)
        with self.assertRaisesRegex(ValueError, 'exactly one'):
            diagnose(archive, self.pin, DAY, archive_pin=sha(archive))

    def test_late_minutes_are_separated_at_the_request_boundary(self):
        day, = equity_sessions(DAY, DAY + timedelta(days=1))
        rows = []
        for i, (until_request, elapsed) in enumerate(((65, 1), (59, 1), (15, 1), (40, 30))):
            cut = START + timedelta(minutes=i + 1)
            requested = cut + timedelta(seconds=until_request)
            rows.append(dict(symbol='AAPL', event=(OPEN + i * 60) * 10**9, receipt=str(i),
                             requested=requested.isoformat(), acquired=(requested + timedelta(seconds=elapsed)).isoformat(),
                             disputed=i == 3))
        result = _measure(day, rows)
        self.assertEqual(result['timing']['before_60s'], 1)
        self.assertEqual(result['timing']['late_at_request'], 1)
        self.assertEqual(result['timing']['crossed_cutoff_during_request'], 1)
        self.assertEqual(result['coverage']['disputed'], 1)
        self.assertEqual(result['timing']['distinct_source_requests'], 3)
