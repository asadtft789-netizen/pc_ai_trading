"""Disposable cross-host transport tests without a network or real market approvals."""
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from collector_alpaca import AlpacaData
from distributed_research import (ACTIVE, ALLOWED, CURSOR, PAGE, Inputs, admit_next, daily_report, initialize,
                                  publish_next_report, publish_status, tick)
from distributed_transfer import (POLICY, SOURCE, TransferWaiting, checksum, encode, export, fetch, name,
                                  review, verify, write_file)
from experiment_store import append, read
from market_data_collector import Collector
from market_observations import record_observation
from market_time import equity_sessions
from paper_store import db, get
from research_consumers import ResearchRetry
from test_market_data_collector import DAY, Fixture, START
from test_replay_scheduler import ADMITTED, approved, scenario


class DistributedTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.capture, self.source_outbox, self.exported, self.inbox, self.approvals, self.reports = [
            self.root / part for part in ("capture", "collector-outbox", "exported", "received", "approvals", "reports")]
        for directory in (self.capture, self.source_outbox, self.exported, self.inbox, self.approvals, self.reports):
            directory.mkdir(mode=0o700)
        self.journal = self.capture / "collector.sqlite"
        self.transport = Fixture()
        self.collector = Collector(self.journal, self.source_outbox,
                                   AlpacaData(self.transport, "iex", clock=self.transport.clock))
        self._capture()
        self.generation = self.collector.generation
        self.ledger = self.root / "research.sqlite"
        self.wall = START + timedelta(days=1)
        self.owner = os.geteuid()
        self.inputs = self._approval([DAY.isoformat()])
        initialize(self.ledger, self.inputs)

    def _capture(self):
        with self.collector.open() as (c, fd):
            result = self.collector.tick(c, fd)
            self.assertIn(result["bars"]["state"], ("observed", "incomplete"))

    def _approval(self, days):
        data = encode(dict(version=POLICY, source=SOURCE, generation=self.generation, after=0,
                           development=sorted(days)))
        write_file(self.approvals / "development.json", data, replace=True)
        return Inputs(self.inbox, self.owner, self.approvals, checksum(data), self.owner)

    def _fetch(self, seq):
        result = self._export()
        self.assertEqual(result["sequence"], seq)
        blob = (self.exported / name(seq)).read_bytes()
        self._approve_artifact(seq, blob)
        with patch("distributed_transfer.download", return_value=blob):
            result = fetch(self.inbox, self.approvals, self.root / "ssh_config", approval_owner=self.owner)
        self.assertEqual(result["sha256"], checksum(blob))
        return blob

    def _approve_artifact(self, sequence, blob):
        write_file(self.approvals / name(sequence).replace(".json", ".sha256"), checksum(blob).encode(), replace=True)

    def _export(self):
        return export(self.journal, self.exported, self.generation, 0)

    def _intake(self):
        # Installed accounts differ. The fixture stands in for the separate reader.
        with patch("equity_intake.os.geteuid", return_value=self.owner + 1):
            return admit_next(self.ledger, self.inputs, ADMITTED, self.wall)

    def test_full_transfer_from_capture_only_restart_and_derived_source_clock(self):
        for _ in range(3):
            self.transport.at += timedelta(minutes=1)
            self._capture()
        source_before = checksum(self.journal.read_bytes())
        self.assertFalse(list(self.source_outbox.glob("[0-9]*.json")))
        one = self._fetch(1)
        self.assertEqual(self._intake()["sequence"], 1)
        self.assertEqual(self._intake()["reason"], "independent_page_pin")
        self.assertEqual(self._export()["sequence"], 2)
        second = (self.exported / name(2)).read_bytes()
        self._approve_artifact(2, second)
        with self.assertRaises(ResearchRetry):
            self._intake()
        with patch("distributed_transfer.download", return_value=second):
            self.assertEqual(fetch(self.inbox, self.approvals, self.root / "ssh_config",
                                   approval_owner=self.owner)["sequence"], 2)
        self.assertEqual(self._intake()["sequence"], 2)
        with db(self.ledger) as c:
            self.assertEqual(read(c, PAGE, "1")["sha256"], checksum(one))
            self.assertEqual(read(c, PAGE, "2")["sha256"], checksum(second))
            self.assertEqual(json.loads(get(c, CURSOR))["sequence"], 2)
            bar, = c.execute("SELECT received_at FROM usable_bars WHERE symbol='AAPL'").fetchall()
            self.assertLess(datetime.fromisoformat(bar[0]), self.wall)
            self.assertEqual(read(c, PAGE, "2")["received_at"], self.wall.isoformat())
            self.assertEqual(c.execute("SELECT count(*) FROM intents").fetchone()[0], 0)
        self.assertEqual(checksum(self.journal.read_bytes()), source_before)

    def test_page_pin_does_not_replace_original_receipt_verification(self):
        first = self._fetch(1)
        changed = json.loads(first)
        changed["observations"][0]["fields"]["close"] = 98
        counterfeit = encode(changed)
        with self.assertRaisesRegex(ValueError, "independent pin"):
            verify(counterfeit, checksum(first), 1, 0, self.inputs.approval(), self.wall)
        self._approve_artifact(1, counterfeit)
        write_file(self.inbox / name(1), counterfeit, replace=True)
        status = self._intake()
        self.assertIn("differs from original", status["reason"])
        with db(self.ledger) as c:
            self.assertIsNone(read(c, PAGE, "1"))
            self.assertEqual(json.loads(get(c, CURSOR))["sequence"], 0)

    def test_independent_journal_review_and_forced_page_command(self):
        result = self._export()
        page = self.exported / name(1)
        retained = self.root / "independent.sqlite"
        self.transport.at += timedelta(minutes=1)
        self._capture()
        retained.write_bytes(self.journal.read_bytes())
        pin = checksum(retained.read_bytes())
        self.assertEqual(review(page, retained, pin, self.generation, 1, 0)["sha256"], result["sha256"])
        with self.assertRaisesRegex(ValueError, "pin mismatch"):
            review(page, retained, "0" * 64, self.generation, 1, 0)
        with self.assertRaisesRegex(ValueError, "differs from independently retained"):
            review(page, retained, pin, self.generation, 1, 1)

        command = [sys.executable, "-IB", str(Path(__file__).with_name("distributed_transfer.py")), "serve", str(self.exported)]
        allowed = subprocess.run(command, env={"SSH_ORIGINAL_COMMAND": name(1)}, capture_output=True, check=True)
        self.assertEqual(allowed.stdout, page.read_bytes())
        rejected = subprocess.run(command, env={"SSH_ORIGINAL_COMMAND": "../capture/collector.sqlite"}, capture_output=True)
        self.assertEqual((rejected.returncode, rejected.stdout), (2, b""))

    def test_protected_or_unapproved_data_never_advances_intake(self):
        self._fetch(1)
        self.inputs = self._approval([])
        self.assertIn("no independent", self._intake()["reason"])
        self.inputs = self._approval([DAY.isoformat()])
        with db(self.ledger, True) as c:
            append(c, "partition", f"equity/{DAY}", {"role": "reserved"})
        self.assertIn("unapproved or consumed", self._intake()["reason"])
        with db(self.ledger) as c:
            self.assertEqual(json.loads(get(c, CURSOR))["sequence"], 0)
            self.assertIsNone(read(c, PAGE, "1"))

    def test_export_restart_after_page_publication_preserves_exact_bytes(self):
        from distributed_transfer import write_file as write

        def interrupt(path, data, **kwargs):
            if path.name == "cursor.json":
                raise InterruptedError("fixture stopped after publication")
            return write(path, data, **kwargs)

        with patch("distributed_transfer.write_file", side_effect=interrupt), self.assertRaises(InterruptedError):
            self._export()
        first = (self.exported / name(1)).read_bytes()
        self.transport.at += timedelta(minutes=1)
        self._capture()
        self.assertEqual(self._export()["sha256"], checksum(first))
        self.assertEqual((self.exported / name(1)).read_bytes(), first)

    def test_source_correction_keeps_original_minute_and_receipt(self):
        from equity_intake import CORRECTION, ORIGINAL

        self._fetch(1)
        self._intake()
        with db(self.ledger) as c:
            original = read(c, ORIGINAL, "AAPL/" + START.isoformat())
            self.assertIsNotNone(original)
        self.transport.volume[("AAPL", int(START.timestamp()))] = 30
        self.transport.at += timedelta(minutes=1)
        with self.collector.open() as (c, fd):
            self.collector.reconcile(c, fd, DAY, int(START.timestamp()))
        self._fetch(2)
        self.assertEqual(self._intake()["corrections"], 1)
        with db(self.ledger) as c:
            self.assertEqual(read(c, ORIGINAL, "AAPL/" + START.isoformat()), original)
            self.assertEqual(c.execute("SELECT count(*) FROM experiment_records WHERE kind=?", (CORRECTION,)).fetchone()[0], 1)

    def test_does_not_open_a_live_rollback_or_wal_as_a_snapshot(self):
        marker = Path(str(self.journal) + "-journal")
        marker.write_bytes(b"fixture publication in progress")
        with self.assertRaises(TransferWaiting):
            self._export()
        self.assertFalse((self.exported / name(1)).exists())

    def test_distributed_director_uses_the_existing_budget_and_ignores_unchanged_weekend(self):
        days = equity_sessions(date(2025, 7, 1), date(2025, 9, 13))
        self.inputs = self._approval([day.label for day in days])
        wall = datetime(2025, 9, 13, 13, tzinfo=timezone.utc)  # Saturday
        tick_id = 0
        with db(self.ledger, True) as c:
            for day in days:
                append(c, "partition", f"equity/{day.label}", {"role": "development"})
                for begin, end in zip((day.opened, *day.cuts[:-1]), day.cuts):
                    tick_id += 1
                    start, cut = (datetime.fromtimestamp(x, timezone.utc) for x in (begin, end))
                    for index, symbol in enumerate(ALLOWED):
                        price = 100 + 0.1 * tick_id + (0 if symbol == "SPY" else (tick_id % 5) * index / 10)
                        record_observation(c, symbol, cut.isoformat(), dict(open=price, close=price,
                            high=price+1, low=price-1, volume=100 * (1 + tick_id % 5), interval_kind="XNYS_1m",
                            interval_start=start, interval_end=cut, feed="authorized_equity/" + SOURCE,
                            received_at=(cut + timedelta(seconds=15)).isoformat()))
        with patch("research_director._materialize", side_effect=SystemExit(75)), self.assertRaises(SystemExit):
            tick(self.ledger, self.inputs, ADMITTED, wall)
        with db(self.ledger) as c:
            self.assertTrue(get(c, ACTIVE))
            original_slots = dict(c.execute("SELECT ordinal,slot FROM director_proposals"))
            self.assertEqual(len(original_slots), 5)
        first = tick(self.ledger, self.inputs, ADMITTED, wall)
        self.assertEqual(first["director"]["state"], "development", first)
        self.assertEqual(first["intake"]["reason"], "resuming_frozen_panel")
        self.assertGreater(sum(first["director"]["jobs"].values()), 0)
        self.assertIsNotNone(first["director"]["batch"])
        with db(self.ledger) as c:
            jobs = c.execute("SELECT count(*) FROM research_jobs").fetchone()[0]
            budgets = c.execute("SELECT k,v FROM meta WHERE k LIKE 'development_reserved/%'").fetchall()
            self.assertTrue(budgets)
            self.assertEqual(dict(c.execute("SELECT ordinal,slot FROM director_proposals WHERE ordinal<5")), original_slots)
        second = tick(self.ledger, self.inputs, ADMITTED, wall + timedelta(days=1))
        self.assertEqual(second["director"]["state"], "unchanged", second)
        with db(self.ledger) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM research_jobs").fetchone()[0], jobs)
            self.assertEqual(c.execute("SELECT k,v FROM meta WHERE k LIKE 'development_reserved/%'").fetchall(), budgets)
            self.assertEqual(c.execute("SELECT count(*) FROM strategies WHERE status='champion'").fetchone()[0], 0)
        publish_status(self.ledger, second, wall + timedelta(days=1))
        report = daily_report(self.ledger, self.reports, wall.date())
        self.assertIn("What to test next", report.read_text())
        self.assertIn("F16 hold", report.read_text())
        initial = report.read_bytes()
        self.assertEqual(daily_report(self.ledger, self.reports, wall.date()).read_bytes(), initial)

    def test_memory_paused_can_report_without_researching(self):
        class Pressured:
            reason = "host_memory_reserve"

            def eligible(self):
                return False

        result = tick(self.ledger, self.inputs, Pressured(), self.wall)
        self.assertEqual(result, {"memory": "host_memory_reserve"})
        publish_status(self.ledger, result, self.wall)
        report = daily_report(self.ledger, self.reports, DAY, admitted=False)
        self.assertIn("Detailed analysis was deferred", report.read_text())

    def test_missed_utc_report_dates_resume_one_per_poll(self):
        publish_next_report(self.ledger, self.reports, DAY + timedelta(days=1), ADMITTED)
        tomorrow = DAY + timedelta(days=4)
        for _ in range(4):
            publish_next_report(self.ledger, self.reports, tomorrow, ADMITTED)
        self.assertEqual(sorted(p.stem for p in self.reports.glob("*.txt")),
                         [(DAY + timedelta(days=i)).isoformat() for i in range(4)])

    def test_replay_requires_retained_quotes_and_keeps_its_independent_receipts(self):
        from dataclasses import replace
        from adaptive_episodes import RECEIPT

        tape, rules = scenario()
        catalog, _ = approved(self.root, tape, rules)
        self.assertEqual(tick(self.ledger, self.inputs, ADMITTED, self.wall, catalog)["replay"]["state"], "blocked")
        verified = tuple(replace(t, quotes=tuple((q, replace(s, quality="verified")) for q, s in t.quotes),
                                 features=tuple(replace(f, stamp=replace(f.stamp, quality="verified"))
                                                for f in t.features)) for t in tape.ticks)
        tape = replace(tape, origin="retained_development", ticks=verified)
        day = tape.ticks[0].at.date().isoformat()
        with db(self.ledger, True) as c:
            append(c, "partition", "equity/" + day, {"role": "development"})
        self.inputs = self._approval([DAY.isoformat(), day])
        catalog, _ = approved(self.root, tape, rules, name="retained", dependencies=[("equity", day)])
        now = datetime.fromisoformat(day).replace(tzinfo=timezone.utc) + timedelta(days=1)
        states = [tick(self.ledger, self.inputs, ADMITTED, now, catalog)["replay"]["state"] for _ in range(3)]
        self.assertEqual(states, ["registered", "completed", "delivered"])
        with db(self.ledger) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM experiment_records WHERE kind=?", (RECEIPT,)).fetchone()[0], 3)
            self.assertFalse(c.execute("SELECT 1 FROM research_evidence WHERE origin='paper'").fetchone())
