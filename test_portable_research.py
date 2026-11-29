"""Exercise a real interrupted fixture worker and its independent research archive."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from portable_research import denied_network
from portable_session import ROOT, lease, location


@unittest.skipUnless(sys.platform.startswith("linux") and os.geteuid(), "unprivileged Linux fixture")
class PortableResearchTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.root = self.work / "session"
        self.cli("init")

    def command(self, action, *extra, root=None):
        return [sys.executable, str(ROOT / "portable_research.py"), action, str(root or self.root),
                "--disposable", *map(str, extra)]

    def cli(self, action, *extra, root=None, check=True):
        result = subprocess.run(self.command(action, *extra, root=root), text=True, capture_output=True,
                                env={**os.environ, "ALPACA_API_KEY": "fixture-never-use", "LLM_API_KEY": "fixture"},
                                timeout=30)
        if check:
            self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def read(self, query, *, root=None):
        database = (root or self.root) / "store/research.sqlite"
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as c:
            return c.execute(query).fetchall()

    def view(self, root=None):
        return json.loads(((root or self.root) / "status.json").read_bytes())

    def test_live_worker_interruption_archives_and_continues_same_research(self):
        with subprocess.Popen(self.command("run", "--steps", 13), stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True) as worker:
            try:
                line = worker.stdout.readline()
                self.assertTrue(line, worker.stderr.read() if not line else "")
                first = json.loads(line)
            finally:
                worker.kill()
                worker.wait(timeout=10)
        self.assertEqual(first["checkpoint"], 1)
        before = self.read("SELECT id FROM research_jobs WHERE terminal_seq IS NOT NULL")
        self.assertGreaterEqual(len(before), 7)
        self.assertEqual(self.view()["origin"], "synthetic")
        self.assertEqual(self.view()["statistical_release"], "F16 hold")
        self.assertEqual(self.read("SELECT count(*) FROM intents"), [(0,)])

        original = self.work / "archive"
        pin = self.cli("export", "--archive", original).stdout.strip()
        failed = self.work / "bad-restore"
        wrong = self.cli("restore", "--archive", original, "--pin", "0" * 64, root=failed, check=False)
        self.assertNotEqual(wrong.returncode, 0)
        self.assertFalse(failed.exists())
        restored = self.work / "restored"
        self.cli("restore", "--archive", original, "--pin", pin, root=restored)
        self.assertEqual(self.view(restored)["session"], self.view()["session"])
        self.assertEqual(self.read("SELECT id FROM research_jobs WHERE terminal_seq IS NOT NULL", root=restored), before)
        self.cli("run", "--steps", 2, root=restored)
        view = self.view(restored)
        self.assertEqual(view["checkpoint"], 3)
        self.assertEqual(view["learning_sequence"], 14)
        self.assertEqual(view["learning_health"], "observed")
        self.assertEqual(view["learning_progress"]["missing_batch"], 0)
        self.assertEqual(view["learning_progress"]["features_unavailable"], 0)
        self.assertTrue(view["features"] and view["hypotheses"] and view["outcomes"]["supports"]
                        and view["outcomes"]["challenges"])
        self.assertEqual(view["resources"]["ingested_rows"], 21)
        self.assertLessEqual(view["resources"]["allowed_cpus"], 2)
        self.assertEqual(view["resources"]["address_limit_bytes"], 900 * 1024**2)
        self.assertGreater(view["resources"]["phases"]["director"]["cpu_seconds"], 0)
        self.assertGreater(view["resources"]["jobs_per_minute"], 0)
        self.assertFalse(set(before) - set(self.read("SELECT id FROM research_jobs", root=restored)))
        self.assertNotEqual(self.cli("restore", "--archive", original, "--pin", pin, root=restored, check=False).returncode, 0)

        with (original / "learning_loop.sqlite").open("ab") as data:
            data.write(b"damaged bytes")
        report = self.cli("restore", "--archive", original, "--pin", pin, root=failed, check=False)
        self.assertIn("store checksum mismatch", report.stderr)
        self.assertFalse(failed.exists())

    def test_portable_archive_rejects_protected_or_historical_experiment_records(self):
        from experiment_store import append

        self.cli("run")
        archive = self.work / "original"
        pin = self.cli("export", "--archive", archive).stdout.strip()
        for kind, identity, body in (
                ("adaptive_hypothesis", "foreign", {"origin": "historical"}),
                ("legacy_diagnostic_question", "forged", {"origin": "synthetic"}),
                ("partition", "equity/2025-01-02", {"role": "reserved", "origin": "synthetic"})):
            with self.subTest(kind=kind):
                fork = self.work / f"state-{kind}"
                self.cli("restore", "--archive", archive, "--pin", pin, root=fork)
                with sqlite3.connect(fork / "store" / "research.sqlite") as conn:
                    append(conn, kind, identity, body)
                found = self.cli("export", "--archive", self.work / f"out-{kind}", root=fork, check=False)
                self.assertNotEqual(found.returncode, 0)
                self.assertIn("non-fixture or protected", found.stderr)

    def test_isolation_and_read_only_projection_server(self):
        with self.assertRaises(ValueError):
            location(Path("/var/lib/phoenix/research/example"))
        self.assertNotEqual(self.cli("init", check=False).returncode, 0)
        with lease(self.root):
            self.assertNotEqual(self.cli("run", check=False).returncode, 0)
        with self.assertRaises(PermissionError):
            denied_network("socket.__new__", ())
        with self.assertRaises(PermissionError):
            denied_network("subprocess.Popen", ("/bin/sh", ["/bin/sh"], None, {}))

        self.cli("run")
        with subprocess.Popen(self.command("dashboard", "--port", 0), stdout=subprocess.PIPE) as server:
            try:
                announcement = server.stdout.readline().decode().strip()
                self.assertIn("dashboard", announcement)
                url = announcement.split()[-1]
                with urlopen(url + "/status.json", timeout=3) as response:
                    self.assertEqual(json.load(response)["origin"], "synthetic")
                with self.assertRaises(HTTPError) as write:
                    urlopen(Request(url + "/status.json", method="POST"), timeout=3)
                self.assertIn(write.exception.code, (405, 501))
                with self.assertRaises(HTTPError) as private:
                    urlopen(url + "/store/research.sqlite", timeout=3)
                self.assertEqual(private.exception.code, 404)
            finally:
                server.terminate()
                server.wait(timeout=10)

    def test_portable_backup_restores_quarantined_legacy_diagnostics(self):
        from legacy_research import import_archive
        from research_diagnostics import KIND, stage_questions
        from test_legacy_research import legacy_fixture

        archive = import_archive(legacy_fixture(self.work / "legacy.sqlite"), self.work / "diagnostics.json")
        with lease(self.root):
            staged = stage_questions(self.root / "store/research.sqlite", archive, "synthetic", "trend_up")
        self.assertTrue(staged["staged"])
        self.cli("run")
        portable = self.work / "archive"
        pin = self.cli("export", "--archive", portable).stdout.strip()
        restored = self.work / "restored"
        self.cli("restore", "--archive", portable, "--pin", pin, root=restored)
        rows = self.read(f"SELECT id,body FROM experiment_records WHERE kind='{KIND}'", root=restored)
        self.assertEqual({identity for identity, _ in rows}, set(staged["staged"]))
        self.assertTrue(all(json.loads(body)["archive_sha256"] == archive["archive_sha256"] for _, body in rows))
