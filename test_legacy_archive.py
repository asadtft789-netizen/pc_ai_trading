"""Synthetic hourly and older-memory schema fixtures for the read-only archive tools."""
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import sqlite3
import tempfile
import unittest

from legacy_archive import ACQUISITION, inspect_archive, preserve_archive, stage_reacquisition
from strategy_worker import SEED
from market_observations import record_observation
from paper_store import db, init

END = "2025-07-01T15:30:00+00:00"
NOW = datetime(2026, 7, 1, tzinfo=timezone.utc)


class LegacyArchiveTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "original.sqlite"
        with sqlite3.connect(self.path) as c:
            c.executescript("""CREATE TABLE bars(symbol TEXT,t TEXT,o REAL,h REAL,l REAL,c REAL,v REAL);
                              CREATE TABLE strategies(id TEXT,source TEXT,rule_ids TEXT,regime TEXT);""")
            c.executemany("INSERT INTO bars VALUES(?,?,100,101,99,100,?)",
                          [("AAPL", END, 0), ("MSFT", END, 1), ("SPY", END, 500)])
            c.executemany("INSERT INTO strategies VALUES(?,?,?,'trend_up')",
                          [("original-a", SEED, '["volume"]'), ("revision-a", SEED, '["volume"]'),
                           ("other-source", SEED.replace("trend and momentum", "momentum and trend"), '["volume"]'),
                           ("unknown", SEED, None)])

    def test_preserves_bytes_and_reports_identity_groups(self):
        original = self.path.read_bytes()
        report = inspect_archive(self.path)
        self.assertEqual(report["observations"]["binary_volume"], 2)
        self.assertEqual(report["observations"]["missing_provenance"], 3)
        self.assertIn("unverified_legacy_binary_volume", report["observations"]["issues"][0]["reasons"])
        strategies = report["strategy_inventory"]
        self.assertEqual(strategies["distinct_source_guard"], 2)
        self.assertEqual(strategies["unknown_guards"], ["unknown"])
        self.assertEqual(strategies["duplicate_source_guard"][0]["ids"], ["original-a", "revision-a"])
        self.assertEqual(strategies["duplicate_bounded_behavior"][0]["ids"],
                         ["original-a", "other-source", "revision-a"])
        self.assertEqual(strategies["regimes"], {"trend_up": 4})
        backup = self.root / "copy.sqlite"
        self.assertEqual(preserve_archive(self.path, backup), report["archive_sha256"])
        self.assertEqual(backup.read_bytes(), original)
        with self.assertRaises(FileExistsError):
            preserve_archive(self.path, backup)
        self.assertEqual(self.path.read_bytes(), original)

    def test_stage_versions_without_filling_unknown_provenance(self):
        original = self.path.read_bytes()
        inspection = inspect_archive(self.path)
        receipts = self.root / "receipts"
        receipts.mkdir()
        raw = b"synthetic operator-supplied receipt"
        receipt = hashlib.sha256(raw).hexdigest()
        (receipts / receipt).write_bytes(raw)
        row = dict(symbol="AAPL", original_time=END, interval_end=END,
                   interval_start="2025-07-01T14:30:00Z", source_id="provider:raw:12", feed="operator-fixture-v1",
                   provider_published_at=None, received_at="2026-01-01T14:31:00+00:00", receipt_sha256=receipt,
                   open=100, high=101, low=99, close=100, volume=731)
        request = dict(version=ACQUISITION, archive_sha256=inspection["archive_sha256"], rows=[row])
        bundle = self.root / "bundle.json"
        bundle.write_text(json.dumps(request))
        output = self.root / "stage-1.json"
        first = stage_reacquisition(self.path, bundle, output, receipts=receipts, clock=lambda: NOW)
        self.assertEqual(first["observations"][0]["observation"], row)
        self.assertIsNone(first["observations"][0]["observation"]["provider_published_at"])
        self.assertEqual(first["observations"][0]["original"], [inspection["archive_sha256"], "AAPL", END])
        changed = dict(row, source_id="provider:raw:15", volume=826)
        request["rows"] = [changed]
        bundle.write_text(json.dumps(request))
        second = stage_reacquisition(self.path, bundle, self.root / "stage-2.json", receipts=receipts, clock=lambda: NOW)
        self.assertNotEqual(first["observations"][0]["version"], second["observations"][0]["version"])
        for invalid, reason in ((dict(row, received_at=None), "source timestamp"),
                                (dict(row, received_at="2025-07-01T15:29:00Z"), "event/receipt order"),
                                (dict(row, receipt_sha256="unverified"), "retained receipt"),
                                (dict(row, receipt_sha256="1" * 64), "missing or invalid retained receipt"),
                                (dict(row, source_id=""), "source and receipt"),
                                (dict(row, volume=None), "OHLCV")):
            request["rows"] = [invalid]
            bundle.write_text(json.dumps(request))
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                stage_reacquisition(self.path, bundle, self.root / "invalid.json", receipts=receipts, clock=lambda: NOW)
        (receipts / receipt).write_bytes(b"tampered")
        request["rows"] = [row]
        bundle.write_text(json.dumps(request))
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            stage_reacquisition(self.path, bundle, self.root / "invalid.json", receipts=receipts, clock=lambda: NOW)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertFalse((self.root / "invalid.json").exists())

    def test_valid_original_binary_volume_and_quarantine_stay_distinct(self):
        source = init(self.root / "newer.sqlite")
        event = datetime.fromisoformat(END)
        fields = dict(open=100., high=101., low=99., close=100., volume=1.,
                      interval_start=datetime.fromisoformat("2025-07-01T14:30:00+00:00"),
                      interval_end=event, interval_kind="XNYS_1m", feed="synthetic-source",
                      received_at="2025-07-01T15:30:02+00:00")
        with db(source, True) as c:
            record_observation(c, "AAPL", END, fields)
            record_observation(c, "MSFT", END, fields)
            c.execute("INSERT INTO bar_quarantine VALUES(?,?,?,?)",
                      ("MSFT", END, "synthetic quarantine", fields["received_at"]))
        report = inspect_archive(source)["observations"]
        self.assertEqual((report["bars"], report["binary_volume"], report["missing_provenance"]), (2, 2, 0))
        self.assertEqual(report["issues"][0]["symbol"], "MSFT")
        self.assertIn("source_quarantined", report["issues"][0]["reasons"])
        self.assertEqual(len(report["issues"]), 1)

    def test_refuses_archive_with_active_wal_or_unknown_schema(self):
        self.path.with_name(self.path.name + "-wal").write_bytes(b"committed data may be in the WAL")
        with self.assertRaisesRegex(ValueError, "self-contained"):
            inspect_archive(self.path)
        empty = self.root / "unknown.sqlite"
        sqlite3.connect(empty).close()
        with self.assertRaisesRegex(ValueError, "unsupported legacy bars shape"):
            inspect_archive(empty)
