"""A second SQLite connection holds real write contention, with zero wait in tests."""
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from paper_store import db, get, init, put
from research_consumers import run_consumer


class ConsumerContentionTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = init(Path(tmp.name) / 'research.sqlite')
        self.lock = sqlite3.connect(self.path, isolation_level=None)
        self.addCleanup(self.lock.close)
        connect = sqlite3.connect
        context = patch('paper_store.sqlite3.connect',
                        side_effect=lambda *a, **kw: connect(*a, **{**kw, 'timeout': 0}))
        self.addCleanup(context.stop)
        context.start()

    def test_work_and_status_busy_with_no_false_checkpoint_then_recovery(self):
        def work():
            with db(self.path, True) as c:
                put(c, 'processed', 'yes')
            return 1

        self.lock.execute('BEGIN IMMEDIATE')
        outcome = run_consumer(self.path, 'experience', work, clock=lambda: 1000)
        self.assertEqual(outcome, dict(state='store_unavailable', reason='sqlite_contention',
                                      stage='record_failure', status_persisted=False, work_returned=False))
        with db(self.path) as c:
            self.assertIsNone(get(c, 'research_consumer/experience'))
            self.assertIsNone(get(c, 'processed'))
        self.lock.rollback()
        self.assertEqual(run_consumer(self.path, 'experience', work, clock=lambda: 1060), 1)
        with db(self.path) as c:
            self.assertEqual(get(c, 'processed'), 'yes')

    def test_completed_work_with_busy_telemetry_preserves_only_its_own_receipt(self):
        def work():
            with db(self.path, True) as c:
                put(c, 'processed', 'yes')
            self.lock.execute('BEGIN IMMEDIATE')
            return 1

        outcome = run_consumer(self.path, 'experience', work)
        self.assertEqual(outcome['stage'], 'record_completion')
        self.assertTrue(outcome['work_returned'])
        self.assertFalse(outcome['status_persisted'])
        self.assertNotIn('last_completed_at', outcome)
        with db(self.path) as c:
            self.assertEqual(get(c, 'processed'), 'yes')
            self.assertIsNone(get(c, 'research_consumer/experience'))
        self.lock.rollback()
