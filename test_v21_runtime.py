"""Focused V2.1 inspection, readiness, admission and import regressions."""
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from paper_store import db, init, now, put
from phoenix_inspect import backup_paths, inspect_db, processes
from portable_migration import import_legacy
from portable_research import initialize, run
from research_director import install
from research_memory import remember
from research_signals import ALERTS, WATCHED, observe
from research_status import report
from review_progress import advance_review
from small_host import AdmissionPaused, LabAdmission, cgroup_spare_mib


class V21Runtime(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_inventory_is_read_only_redacts_content_and_verifies_detached_pin(self):
        path = init(self.root / "legacy.sqlite", role="supervisor")
        secret = "supervisor-fixture-account"
        with db(path, True) as c:
            put(c, "account_identity", secret)
            put(c, "sync_at", now())
            put(c, "snapshot", "ok")
            put(c, "supervise_revision", "a" * 40)
        before = path.read_bytes()
        pin = sha256(before).hexdigest()
        row = inspect_db(path, verify=True, pin=pin)
        self.assertEqual(row["state"], "verified_copy")
        self.assertEqual(row["reconciliation"], {"status": "ok", "freshness": "current"})
        self.assertNotIn(secret, json.dumps(row))
        self.assertEqual(inspect_db(path, verify=True, pin="0" * 64)["state"], "pin_mismatch")
        with closing(sqlite3.connect(path)) as writer:
            writer.execute("PRAGMA journal_mode=WAL")
            writer.execute("CREATE TABLE newer(id)")
            journal = path.with_name(path.name + "-wal")
            prior_wal = journal.read_bytes()
            row = inspect_db(path)
            self.assertEqual(row["state"], "active_journal_metadata_only")
            self.assertNotIn("reconciliation", row)
            self.assertEqual(journal.read_bytes(), prior_wal)
        self.assertIn(inspect_db(path, verify=True)["state"], ("readable", "active_journal_metadata_only"))
        with self.assertRaises(ValueError):
            list(backup_paths(self.root, ["../legacy.sqlite"]))

        proc = self.root / "proc"
        pid = proc / "123"
        (pid / "fd").mkdir(parents=True)
        (pid / "cwd").symlink_to(self.root)
        (pid / "fd" / "5").symlink_to(path)
        (pid / "cmdline").write_bytes(b"python\0main.py\0supervise\0" + secret.encode() + b"\0")
        with patch("phoenix_inspect.started", return_value="time"):
            inspected, = processes(self.root, {0: row["identity"]}, proc=proc)
        self.assertIsNone(inspected["loaded_revision"])
        self.assertEqual(inspected["open_database_indexes"], [0])
        self.assertNotIn(secret, json.dumps(inspected))

    def test_small_host_pause_precedes_the_fixture_and_cgroup_reserve_can_recover(self):
        session = self.root / "session"
        old = os.umask(0o077)
        self.addCleanup(os.umask, old)
        initialize(session)
        path = session / "store/research.sqlite"
        with patch("small_host.available_mib", return_value=242):
            with self.assertRaisesRegex(AdmissionPaused, "host_memory_reserve"):
                run(session, 1, {}, small=True)
        self.assertEqual(json.loads((session / "admission.json").read_text())["state"], "paused")
        self.assertFalse((session / "store/learning_loop.sqlite").exists())
        with db(path) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM research_jobs").fetchone()[0], 0)
        governor = LabAdmission(path, session, lambda: True, small=True)
        with (patch("small_host.available_mib", return_value=462),
              patch("small_host.cgroup_spare_mib", return_value=100),
              patch("small_host.os.getloadavg", return_value=(0, 0, 0)),
              patch("small_host.time.monotonic", side_effect=range(0, 301, 30))):
            self.assertEqual([governor.eligible() for _ in range(11)], [False] * 10 + [True])
        with patch("small_host.available_mib", return_value=462), patch("small_host.cgroup_spare_mib", return_value=32):
            self.assertFalse(governor.eligible())
            self.assertEqual(governor.reason, "cgroup_memory_reserve")
        with (patch("small_host.available_mib", return_value=462), patch("small_host.cgroup_spare_mib", return_value=100),
              patch("small_host.os.getloadavg", return_value=(2, 0, 0)), patch("small_host.os.cpu_count", return_value=2)):
            self.assertFalse(governor.eligible())
            self.assertEqual(governor.reason, "host_cpu_busy")

    def test_finite_nested_cgroup_headroom(self):
        mount = self.root / "cgroup"
        unit = mount / "lab"
        unit.mkdir(parents=True)
        proc = self.root / "proc"
        proc.write_text("0::/lab\n")
        for directory, ceiling, current in ((mount, 952, 673), (unit, 256, 110)):
            (directory / "memory.max").write_text(str(ceiling * 1024**2))
            (directory / "memory.current").write_text(str(current * 1024**2))
        self.assertEqual(cgroup_spare_mib(proc, mount), 146)

    def test_learning_alerts_with_current_heartbeat_and_recovery(self):
        path = init(self.root / "research.sqlite", role="research")
        wall = time.time()
        cut = "2025-12-03T16:00:00+00:00"
        with db(path, True) as c:
            install(c)
            put(c, "research_heartbeat", now())
            put(c, "learning_progress", '{"campaign":"fixture","missing_batch":1}')
            observe(c, cut, "trend_up", ["AAPL"], at=wall)
            evidence = remember(c, origin="synthetic", scope="trend_up", subject="observation",
                source_id="fixture", kind="observation", direction="unknown", facts={"bars": 1}, retest="Check again")
            for batch in ("b1", "b2"):
                c.execute("INSERT INTO director_batches VALUES(?,?,?,?,?,?)",
                          (batch, "synthetic", "trend_up", wall + 500, evidence, "{}"))
                for i in range(2):
                    slot = f"{batch}-{i}"
                    c.execute("INSERT INTO research_candidate_slots VALUES(?,?,?,?,?,NULL)",
                              (slot, wall, wall + 400, "duplicate", "duplicate"))
                    c.execute("""INSERT INTO director_proposals(slot,batch,ordinal,lane,mode,variant,
                               experiment,context,priority) VALUES(?,?,?,?,?,?,?,?,?)""",
                              (slot, batch, i, i, "exploration", 1, "screen", "{}", 5))
        with db(path) as c:
            self.assertNotIn("learning_consumer_stalled", report(c)["learning_alerts"])
        with db(path, True) as c:
            put(c, "research_completed_review_tick", cut)
        with db(path) as c:
            self.assertEqual(set(report(c)["learning_alerts"]), ALERTS)
        with db(path, True) as c:
            put(c, "learning_progress", '{"campaign":"fixture"}')
            for consumer in WATCHED:
                put(c, f"research_consumer/{consumer}",
                    json.dumps({"state": "completed", "last_completed_at": time.time()}))
            advance_review(c, "trend_up", "AAPL", cut)
            remember(c, origin="synthetic", scope="trend_up", subject="experiment",
                     source_id="fixture-test", kind="experiment", direction="unknown",
                     facts={"jobs": 1}, retest="Run on different evidence")
        with db(path) as c:
            self.assertEqual(report(c)["learning_alerts"], ["learning_candidates_repeated"])

    def test_legacy_import_is_idempotent_unattributed_and_copy_only(self):
        old = os.umask(0o077)
        self.addCleanup(os.umask, old)
        session = self.root / "session"
        initialize(session)
        staging = self.root / "imports"
        staging.mkdir(mode=0o700)
        source = staging / "legacy.sqlite"
        with closing(sqlite3.connect(source)) as c, c:
            c.execute("CREATE TABLE rules(id TEXT,rule_text TEXT)")
            c.execute("INSERT INTO rules VALUES('old','Legacy unverified observation')")
        original = source.read_bytes()
        pin = sha256(original).hexdigest()
        with self.assertRaises(ValueError):
            import_legacy(session, source, "0" * 64)
        self.assertEqual(import_legacy(session, source, pin)["state"], "imported")
        self.assertEqual(import_legacy(session, source, pin)["state"], "already_imported")
        self.assertEqual(source.read_bytes(), original)
        with db(session / "store/research.sqlite") as c:
            self.assertEqual(tuple(c.execute("SELECT text,state FROM rules").fetchone()),
                             ("Legacy unverified observation", "unattributed"))
            self.assertFalse(c.execute("SELECT 1 FROM strategies").fetchone())
