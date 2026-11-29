"""Independent installed-path learning admission tests.

Run explicitly against the assembled Agent 3 writer changes. Disposable files
use the installed-path admission model without booting or starting services.
"""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from learning_loop import Ledger
from learning_runtime import observe_new_bars, record_shadow_quotes
import recovery_cutover as recovery
from recovery_cutover import file_identities, open_lease, record
from shadow_campaign import CampaignLedger
from sqlite_snapshot import copy_verified
import test_learning_runtime as fixtures
import test_recovery_cutover as cutover_fixtures


class LearningRecoveryAcceptance(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.LearningRuntimeTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.fixture.tick()
        self.path = self.fixture.path
        self.side = self.fixture.side
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.control = Path(temp.name)
        (self.control / "lock").touch()
        self.at = datetime(2025, 11, 28, 15, tzinfo=timezone.utc)
        self.ready = {"state": "ready", "attempt": "next", "generation": 2,
                      "files": file_identities({"research": self.path, "learning": self.side})}

    @contextmanager
    def admitted(self, **override):
        record(self.control, self.ready)
        with (patch("recovery_admission.CONTROL", self.control),
              patch("recovery_admission.PRIVATE", (self.path.parent,)),
              open_lease(self.control, exclusive=False) as lock):
            identity = {"PHOENIX_RECOVERY_LEASE_FD": str(lock.fileno()),
                        "PHOENIX_RECOVERY_ATTEMPT": "next", "PHOENIX_RECOVERY_GENERATION": "2"}
            with patch.dict(os.environ, {**identity, **override}):
                yield

    def quote(self):
        return record_shadow_quotes(self.path, self.at, ())

    def constructor(self, cls, path=None):
        with closing(cls(path or self.side)):
            pass

    def assert_public_entries_blocked(self):
        for name, operation in {
            "legacy-init": lambda: self.constructor(Ledger),
            "legacy-create": lambda: self.constructor(Ledger, self.side.with_name("new.sqlite")),
            "campaign-init": lambda: self.constructor(CampaignLedger),
            "runtime": self.fixture.tick,
            "direct-quote": self.quote,
        }.items():
            with self.subTest(writer=name), self.assertRaises(PermissionError):
                operation()
        self.assertFalse(self.side.with_name("new.sqlite").exists())

    def test_blocked_and_retired_entries(self):
        with self.admitted():
            record(self.control, {"state": "blocked", "attempt": "interrupted"})
            self.assert_public_entries_blocked()
        with self.admitted(PHOENIX_RECOVERY_ATTEMPT="previous"):
            self.assert_public_entries_blocked()
        with self.admitted(PHOENIX_RECOVERY_GENERATION="1"):
            self.assert_public_entries_blocked()

    def test_compatible_active_ledger_and_late_lesson_survive_rejected_old_sidecar(self):
        older_path = self.control / "older.sqlite"
        later_path = self.control / "later.sqlite"
        copy_verified(self.side, older_path)
        self.assertEqual(self.fixture.t, fixtures.instant("2025-11-28T13:00Z"))
        with self.admitted():
            self.assertTrue(self.quote())
            self.assertFalse(self.quote())  # Retry keeps the initial receipt.
            with closing(Ledger(self.side)) as ledger:
                config = ledger.state()["config"]
                ledger.note("retained", "lesson", {"value": "after snapshot"})
                self.side.rename(later_path)
                older_path.rename(self.side)
                # The live handle is bound to its original inode. The new file
                # carries the right logical identities but predates the lesson.
                with self.assertRaises(PermissionError):
                    ledger.note("must-not-write", "lesson", {})
                self.assert_public_entries_blocked()
        (self.control / "rejected.sqlite").write_bytes(self.side.read_bytes())
        self.side.unlink()
        later_path.rename(self.side)
        with self.admitted(), closing(Ledger(self.side)) as ledger:
            self.assertIn("note:retained", ledger.state())
            self.assertNotIn("note:must-not-write", ledger.state())
            self.assertEqual(ledger.state()["config"], config)

    def test_long_lived_handle_revalidates_before_transaction(self):
        with self.admitted(), closing(Ledger(self.side)) as ledger:
            for state in ({"state": "blocked", "attempt": "interrupted"},
                          {**self.ready, "attempt": "newer"}, {**self.ready, "generation": 3}):
                record(self.control, state)
                with self.assertRaises(PermissionError):
                    with ledger.tx():
                        ledger._set("forbidden-test-value", True)
                with self.assertRaises(PermissionError):
                    ledger.note("forbidden-note", "lesson", {})
            self.assertNotIn("forbidden-test-value", ledger.state())
            self.assertNotIn("note:forbidden-note", ledger.state())

    def test_valid_write_after_full_stopped_authority_cutover(self):
        case = cutover_fixtures.RecoveryCutover()
        self.addCleanup(case.doCleanups)
        case.setUp()
        pin = case.later_authority()
        case.prepare(pin)
        case.move_originals()
        recovery.install(case.control, case.stores, case.expected)
        case.completed_fence_advance()
        recovery.finish(case.control, case.stores, case.expected)
        ready = recovery.status(case.control)
        with (patch("recovery_admission.CONTROL", case.control),
              patch("recovery_admission.PRIVATE", (case.research.parent,)),
              open_lease(case.control, exclusive=False) as lock,
              patch.dict(os.environ, {
                  "PHOENIX_RECOVERY_LEASE_FD": str(lock.fileno()),
                  "PHOENIX_RECOVERY_ATTEMPT": ready["attempt"],
                  "PHOENIX_RECOVERY_GENERATION": str(ready["generation"]),
              }),
              closing(Ledger(case.stores["learning_loop.sqlite"])) as ledger):
            ledger.note("post-cutover", "lesson", {"verified": True})
            self.assertIn("note:post-cutover", ledger.state())
