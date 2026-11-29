"""Explicitly synthetic source receipts exercise the offline equity inbox."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from config import Settings
from data_ingestor import DataIngestor
from equity_intake import BATCH, CORRECTION, CURSOR, ORIGINAL, VERSION, EquityInbox, configured
from experiment_store import append, needed
from learning_loop import digest
from paper_store import db, get, init
from research_jobs import heavy_worker
from test_replay_scheduler import ADMITTED, WAIT

START = datetime(2026, 11, 27, 14, 30, tzinfo=timezone.utc)
DAY = START.date().isoformat()
SOURCE = "explicit-fixture"


class EquityIntakeTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.inbox = root / "collector"
        self.inbox.mkdir(mode=0o750)
        self.path = init(root / "research.sqlite", role="research")
        self.reader = EquityInbox(self.inbox, os.geteuid(), SOURCE, synthetic=True)
        self.clock = START + timedelta(hours=1, seconds=15)
        with db(self.path, True) as c:
            append(c, "partition", "equity/" + DAY, {"role": "development"})

    def row(self, minute):
        start = START + timedelta(minutes=minute)
        end = start + timedelta(minutes=1)
        values = {"symbol": "AAPL", "start": start.isoformat(), "event_at": end.isoformat(),
                  "available_at": (end + timedelta(seconds=2)).isoformat(),
                  "acquired_at": (end + timedelta(seconds=3)).isoformat(),
                  "open": 10, "high": 11, "low": 9, "close": 10, "volume": 5}
        return dict(values, receipt=digest(values))

    def publish(self, seq, rows, **overrides):
        packet = dict(version=VERSION, origin="synthetic", source=SOURCE, sequence=seq, session=DAY, rows=rows)
        packet.update(overrides)
        path = self.inbox / f"{seq:016d}.json"
        path.write_text(json.dumps(packet))
        return path

    def poll(self, admission=ADMITTED):
        return self.reader.poll(self.path, admission, clock=self.clock.timestamp)

    def test_incomplete_early_close_correction_and_restart_keep_original_receipts(self):
        self.publish(1, [self.row(i) for i in range(59)])
        self.assertEqual(self.poll()["intervals"], 0)
        with db(self.path) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM bars").fetchone()[0], 0)
        self.assertEqual(self.poll()["reason"], "intake_rate_limit")
        self.clock += timedelta(minutes=1)
        self.publish(2, [self.row(59)])
        adapter = DataIngestor(Settings.load(), None, observation_path=self.path,
                               equity_inbox=self.reader, admission=ADMITTED)
        with patch.object(adapter, "fetch_bars", side_effect=AssertionError("external client must stay unused")):
            _, panel = adapter.get_train_test_split(as_of=self.clock)
        self.assertEqual(len(panel), 1)
        self.assertEqual(float(panel.iloc[0]["volume"]), 300)
        self.assertEqual(panel.iloc[0]["received_at"], self.clock.isoformat())
        self.clock += timedelta(minutes=1)
        changed = self.row(0)
        changed.update(volume=25, receipt=digest("synthetic correction"), acquired_at=self.clock.isoformat())
        self.publish(3, [changed])
        self.reader = EquityInbox(self.inbox, os.geteuid(), SOURCE, synthetic=True)
        self.assertEqual(self.poll()["corrections"], 1)
        with db(self.path) as c:
            initial = needed(c, ORIGINAL, "AAPL/" + START.isoformat())
            self.assertEqual(initial, self.row(0))
            self.assertEqual(c.execute("SELECT count(*) FROM experiment_records WHERE kind=?", (CORRECTION,)).fetchone()[0], 1)
            self.assertEqual(c.execute("SELECT count(*) FROM usable_bars").fetchone()[0], 0)
            self.assertEqual(c.execute("SELECT v FROM bars").fetchone()[0], 300)
            self.assertEqual(int(get(c, CURSOR)), 3)
        self.clock += timedelta(minutes=1)
        self.assertEqual(self.poll()["reason"], "awaiting_collector")
        with db(self.path) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM experiment_records WHERE kind=?", (BATCH,)).fetchone()[0], 3)

    def test_protection_and_invalid_time_abstain_with_bounded_attempts(self):
        self.clock = START + timedelta(hours=4)
        late = self.row(210)  # 13:00 America/New_York on an early close
        path = self.publish(1, [late])
        self.assertEqual(self.poll(WAIT)["reason"], "resource_admission")
        with heavy_worker(self.path):
            self.assertEqual(self.poll()["reason"], "worker_busy")
        self.assertEqual(self.poll()["attempts"], 1)
        self.clock += timedelta(minutes=1)
        with db(self.path, True) as c:
            append(c, "consumption", "equity/" + DAY, {"fixture": True})
        self.publish(1, [self.row(0)])
        self.assertEqual(self.poll()["attempts"], 2)
        self.clock += timedelta(minutes=2)
        path.chmod(0o666)
        self.assertEqual(self.poll()["state"], "blocked")
        self.clock += timedelta(hours=2)
        self.assertEqual(self.poll()["attempts"], 3)
        with db(self.path) as c:
            self.assertIsNone(get(c, CURSOR))
            self.assertEqual(c.execute("SELECT count(*) FROM experiment_records WHERE kind=?", (ORIGINAL,)).fetchone()[0], 0)

    def test_production_configuration_rejects_self_owned_collector_and_broker_credentials(self):
        with patch.dict(os.environ, {"PHOENIX_EQUITY_INBOX": str(self.inbox),
                                    "PHOENIX_EQUITY_SOURCE": SOURCE,
                                    "PHOENIX_EQUITY_COLLECTOR_UID": str(os.geteuid())}):
            with self.assertRaisesRegex(ValueError, "independent collector UID"):
                configured()
        with patch.dict(os.environ, {"ALPACA_API_KEY": "fixture-not-a-key"}):
            with self.assertRaisesRegex(ValueError, "without broker credentials"):
                self.poll()
