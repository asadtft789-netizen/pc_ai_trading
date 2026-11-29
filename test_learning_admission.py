from contextlib import closing
import fcntl
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from config import Settings
from learning_loop import Ledger
from learning_runtime import bind_store, observe_new_bars, record_shadow_quotes
from paper_store import db, init, put
from shadow_campaign import CampaignLedger, save_quotes


class LearningAdmissionTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.control = self.root / 'recovery'
        self.control.mkdir()
        self.lock = self.control / 'lock'
        self.lock.touch()
        self.research = init(self.root / 'private' / 'research.sqlite', role='research')
        self.sidecar = self.research.with_name('learning_loop.sqlite')
        with closing(CampaignLedger(self.sidecar)) as ledger:
            bind_store(self.research, ledger)
        self.backup = self.root / 'old.sqlite'
        with closing(sqlite3.connect(self.sidecar)) as source, closing(sqlite3.connect(self.backup)) as destination:
            source.backup(destination)
        self.lease = self.lock.open('rb')
        self.addCleanup(self.lease.close)
        self.maintenance = self.lock.open('rb')
        self.addCleanup(self.maintenance.close)
        self.status = dict(state='ready', attempt='attempt-a', generation=3,
                           files={str(p): [p.stat().st_dev, p.stat().st_ino]
                                  for p in (self.research, self.sidecar)})
        self.write_status()
        self.enterContext(patch('recovery_admission.PRIVATE', (self.research.parent,)))
        self.enterContext(patch('recovery_admission.CONTROL', self.control))
        self.enterContext(patch.dict(os.environ, {'PHOENIX_RECOVERY_LEASE_FD': str(self.lease.fileno()),
                                                  'PHOENIX_RECOVERY_ATTEMPT': 'attempt-a',
                                                  'PHOENIX_RECOVERY_GENERATION': '3'}))

    def write_status(self):
        (self.control / 'status.json').write_text(json.dumps(self.status))

    def test_initializer_and_long_lived_note_refuse_exclusive_recovery(self):
        with closing(Ledger(self.sidecar)) as ledger:
            fcntl.flock(self.lease, fcntl.LOCK_UN)
            fcntl.flock(self.maintenance, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.status['state'] = 'blocked'
            self.write_status()
            with self.assertRaises(PermissionError):
                ledger.note('fixture', 'lesson', {'origin':'synthetic'})
            for journal in (Ledger, CampaignLedger):
                with self.assertRaises(PermissionError):
                    with closing(journal(self.sidecar)):
                        pass

    def test_same_logical_binding_and_cursor_cannot_admit_replaced_sidecar(self):
        with closing(CampaignLedger(self.sidecar)) as ledger:
            ledger.note('new-lesson', 'lesson', {'origin':'synthetic'})
            self.sidecar.rename(self.root / 'newer.sqlite')
            self.backup.rename(self.sidecar)
            with closing(sqlite3.connect(self.sidecar)) as old:
                self.assertIsNone(old.execute("SELECT v FROM ll_meta WHERE k='note:new-lesson'").fetchone())
            with self.assertRaises(PermissionError):
                ledger.note('stale-handle', 'lesson', {'origin':'synthetic'})
        with self.assertRaises(PermissionError):
            observe_new_bars(self.research, Settings.load())

    def test_attempt_change_and_direct_quote_boundary(self):
        with db(self.research, True) as c:
            put(c, 'shadow_quote_capture', 'v3')
        with closing(CampaignLedger(self.sidecar)) as ledger:
            self.status['generation'] = 4
            self.write_status()
            os.environ['PHOENIX_RECOVERY_GENERATION'] = '4'
            with self.assertRaises(PermissionError):
                with ledger.tx():
                    pass
            self.status['state'] = 'blocked'
            self.write_status()
            from datetime import datetime, timezone
            with self.assertRaises(PermissionError):
                record_shadow_quotes(self.research, datetime.now(timezone.utc), [])

    def test_write_rolls_back_if_admission_changes_before_commit(self):
        with closing(CampaignLedger(self.sidecar)) as ledger:
            with self.assertRaises(PermissionError):
                with ledger.tx():
                    ledger._set('test-incomplete', True)
                    self.status['state'] = 'blocked'
                    self.write_status()
            self.assertIsNone(ledger._get('test-incomplete'))

    def test_unguarded_quote_connection_cannot_write_the_installed_sidecar(self):
        from datetime import datetime, timezone
        with closing(sqlite3.connect(self.sidecar)) as raw:
            with self.assertRaises(PermissionError):
                save_quotes(raw, datetime.now(timezone.utc), [])

    def test_exact_prior_engines_remain_compatible(self):
        from learning_compatibility import _TRANSITIONS
        from learning_loop import encode
        with closing(CampaignLedger(self.sidecar)) as ledger:
            for match, field, engine in ((ledger._engine_matches, 'engine_sha256', 'legacy'),
                                         (ledger._matches, 'quote_engine_sha256', 'quotes')):
                with ledger.tx():
                    ledger.db.execute("INSERT INTO ll_meta VALUES('config',?) "
                                      "ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                                      (encode({'model_policy': {field: _TRANSITIONS[engine][0]}}),))
                self.assertTrue(match())
                with ledger.tx():
                    ledger.db.execute("UPDATE ll_meta SET v=? WHERE k='config'",
                                      (encode({'model_policy': {field: 'a'*64}}),))
                self.assertFalse(match())
