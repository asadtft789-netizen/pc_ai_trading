"""Independent admission and recovery regressions using synthetic archived observations."""
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

import discovery_scheduler as scheduler
from config import Settings, UniverseConfig
from experiment_store import ExperimentIntegrityError, append
from feature_discovery import MIN_ROWS, MIN_COVERAGE
from feature_discovery_panel import MarketPanel, freeze_panel, read_panel
from feature_expression import READY
from legacy_archive import ACQUISITION, inspect_archive, stage_reacquisition
from market_observations import record_observation
from paper_store import db, get, init
from research import REGIMES
from research_admission import reserve_variants
from research_jobs import BATCH_SECONDS, heavy_worker, install_jobs, job_record
from test_feature_discovery import AS_OF, FIRST, LAST, NOW, PEERS, bar, equity_grid, fixture, ts


def record_equity(c, symbol, end, close, width, volume, receipt):
    record_observation(c, symbol, ts(end).isoformat(),
                       dict(open=close, high=close + width, low=close - width, close=close,
                            volume=volume, feed="synthetic-closeout",
                            interval_start=ts(end - 3600), interval_end=ts(end),
                            interval_kind="XNYS_1m", received_at=ts(receipt).isoformat()))


class DiscoveryCloseout(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_target_label_coverage_counts_missing_slots_in_fit_and_validation(self):
        grid = equity_grid()
        days = sorted({day for _, day in grid})
        blocks = np.array_split(days, 4)
        for name, affected, keep, coverage in (
            ("fit", blocks[0][:-1], 3, 0.4),
            ("validation", blocks[1], 3, 0.4),
            ("threshold", days, 4, 0.6),
        ):
            with self.subTest(case=name):
                path = init(self.folder / (name + ".sqlite"))
                fixture(path)
                with db(path, True) as c:
                    install_jobs(c)
                    c.executemany("INSERT INTO bar_quarantine VALUES('AAPL',?,'fixture_gap',?)",
                                  [(ts(end).isoformat(), AS_OF.isoformat()) for i, (end, day) in enumerate(grid)
                                   if day in affected and i % 6 >= keep])
                identity = freeze_panel(path, "AAPL", PEERS, FIRST, LAST, AS_OF, clock=lambda: NOW)
                panel = MarketPanel(read_panel(path, identity))
                expected = np.isin(panel.days, affected) & panel.expected_labels
                usable = expected & np.isfinite(panel.labels)
                self.assertGreaterEqual(usable.sum(), MIN_ROWS)
                self.assertEqual(usable.sum() / expected.sum(), coverage)
                self.assertTrue((panel.input("BTC/USD", "close").status[expected] == READY).all())
                with patch("discovery_scheduler._regimes", side_effect=lambda p: np.full(len(p.ends), "trend_up")):
                    result = scheduler.advance_regime_discovery(path, identity, origin="synthetic", clock=lambda: NOW)
                with db(path) as c:
                    if coverage < MIN_COVERAGE:
                        self.assertEqual((result["state"], result["reason"]),
                                         ("abstained", "insufficient_paired_regime_data"))
                        self.assertIsNone(get(c, "development_reserved/2025-04-05"))
                        for table in ("research_jobs", "research_candidate_slots"):
                            self.assertEqual(c.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)
                    else:
                        self.assertEqual(result["state"], "completed", result)
                        self.assertEqual(get(c, "development_reserved/2025-04-05"), "1")

    def test_historical_adapter_runs_each_regime_with_missing_delayed_and_protected_peers(self):
        grid = equity_grid(FIRST, FIRST + timedelta(days=126))
        clocks = np.arange(len(grid))
        missing_cut, late_cut = grid[320][0], grid[330][0]
        protected = grid[370][1]
        cutoff = ts(grid[-1][0]) + pd.Timedelta(days=1)
        now = cutoff.timestamp()
        settings = replace(Settings.load(), universe=UniverseConfig(["AAPL", "BTC/USD", "SPY"]))
        training = pd.DataFrame({"interval_kind": ["XNYS_1m"]},
                                index=pd.MultiIndex.from_tuples([("AAPL", ts(grid[-1][0]))],
                                                               names=["symbol", "timestamp"]))
        rng = np.random.default_rng(119)
        btc = 500 * np.exp(np.cumsum(rng.normal(0, .003, len(grid))))
        target = 100 * np.exp(np.cumsum(np.r_[0, np.diff(np.log(btc), prepend=np.log(btc[0]))[:-1]]))
        for scope in REGIMES:
            with self.subTest(scope=scope):
                path = init(self.folder / (scope + ".sqlite"))
                slope = {"trend_up": .0008, "trend_down": -.0008}.get(scope, 0)
                anchor = 100 * np.exp(slope * clocks)
                width = anchor * (.000001 * np.exp(clocks / 75) if scope == "vol_expansion"
                                  else .008 * np.exp(-clocks / 1600))
                with db(path, True) as c:
                    append(c, "partition", "crypto/" + protected, {"role": "reserved"})
                    for i, (end, _) in enumerate(grid):
                        bar(c, "AAPL", end, target[i], 2000 + i)
                        record_equity(c, "SPY", end, anchor[i], width[i], 1000., end + 8)
                        peer_end = end - end % 3600
                        if end != missing_cut:
                            bar(c, "BTC/USD", peer_end, btc[i], 1000.,
                                receipt=end + 121 if end == late_cut else None)
                result = scheduler.discovery_tick(path, settings, training, clock=lambda: now)
                self.assertEqual((result["scope"], result["state"]), (scope, "completed"), result)
                self.assertEqual(scheduler.discovery_tick(path, settings, training, clock=lambda: now), result)
                panel = MarketPanel(read_panel(path, result["panel"]))
                self.assertIn(protected, panel.body["protected"]["crypto"])
                readiness = panel.input("BTC/USD", "close").status
                for cut in (missing_cut, late_cut, grid[370][0]):
                    self.assertIn(cut, panel.ends)
                    self.assertNotEqual(readiness[panel.ends == cut].item(), READY)
                receipts = {(s, end): receipt for s, end, receipt, *_ in panel.body["observations"]}
                self.assertNotIn(("BTC/USD", missing_cut - missing_cut % 3600), receipts)
                self.assertEqual(receipts[("BTC/USD", late_cut - late_cut % 3600)], (late_cut + 121) * 10**9)
                with db(path) as c:
                    job = job_record(c, result["job"])
                    self.assertIn("BTC/USD", json.dumps(job["request"]["definition"]))
                    self.assertEqual(job["attempts"], 1)
                    self.assertEqual(get(c, "development_reserved/" + cutoff.date().isoformat()), "1")

    def test_scoped_worker_resumes_the_last_shared_slot_without_extra_spend(self):
        path = init(self.folder / "shared.sqlite")
        fixture(path)
        panel = freeze_panel(path, "AAPL", PEERS, FIRST, LAST, AS_OF, clock=lambda: NOW)
        with db(path, True) as c:
            for count in [5] * 19 + [4]:
                self.assertTrue(reserve_variants(c, count, "2025-04-05"))
        with patch("discovery_scheduler._regimes", side_effect=lambda p: np.full(len(p.ends), "trend_up")):
            with heavy_worker(path):
                queued = scheduler.advance_regime_discovery(path, panel, origin="synthetic", clock=lambda: NOW)
            self.assertEqual(queued["state"], "queued")
            finished = scheduler.advance_regime_discovery(path, panel, origin="synthetic", clock=lambda: NOW + 1)
            self.assertEqual((finished["state"], finished["job"]), ("completed", queued["job"]))
            exhausted = scheduler.advance_regime_discovery(path, panel, origin="synthetic", clock=lambda: NOW + 3600)
            self.assertEqual((exhausted["state"], exhausted["reason"]), ("waiting", "shared_research_budget"))
        with db(path) as c:
            self.assertEqual(get(c, "development_reserved/2025-04-05"), "100")
            job = job_record(c, queued["job"])
            self.assertEqual((job["attempts"], job["deadline"] - NOW), (1, BATCH_SECONDS))
            self.assertEqual(c.execute("SELECT count(*) FROM research_candidate_slots").fetchone()[0], 1)

    def test_declared_peer_without_available_observations_abstains_before_debit(self):
        grid = equity_grid()
        for receipt_delay in (None, 1930):
            with self.subTest(receipt_delay=receipt_delay):
                path = init(self.folder / f"peer-{receipt_delay}.sqlite")
                with db(path, True) as c:
                    install_jobs(c)
                    for i, (end, _) in enumerate(grid):
                        bar(c, "AAPL", end, 100 + i * .01, 800.)
                        bar(c, "SPY", end, 500 + i * .01, 900.)
                        if receipt_delay is not None:
                            peer = end - end % 3600
                            bar(c, "BTC/USD", peer, 1000 + i, 1500., receipt=peer + receipt_delay)
                panel = freeze_panel(path, "AAPL", PEERS, FIRST, LAST, AS_OF, clock=lambda: NOW)
                with patch("discovery_scheduler._regimes", side_effect=lambda p: np.full(len(p.ends), "trend_up")):
                    result = scheduler.advance_regime_discovery(path, panel, origin="synthetic", clock=lambda: NOW)
                self.assertEqual((result["state"], result["reason"]), ("abstained", "insufficient_paired_regime_data"))
                with db(path) as c:
                    self.assertIsNone(get(c, "development_reserved/2025-04-05"))
                    self.assertEqual(c.execute("SELECT count(*) FROM research_candidate_slots").fetchone()[0], 0)

    def test_staged_recovery_respects_protected_periods_and_its_actual_receipt(self):
        grid = equity_grid()
        consumed_cut, consumed_day = grid[100]
        reserved_cut = grid[130][0] // 3600 * 3600
        late_cut = grid[151][0] // 3600 * 3600
        reserved_day = ts(reserved_cut).date().isoformat()
        cases = [("AAPL", consumed_cut), ("BTC/USD", reserved_cut), ("BTC/USD", late_cut)]
        archive = self.folder / "legacy.sqlite"
        with sqlite3.connect(archive) as c:
            c.executescript("CREATE TABLE bars(symbol TEXT,t TEXT,o REAL,h REAL,l REAL,c REAL,v REAL);"
                            "CREATE TABLE strategies(id TEXT,source TEXT);")
            c.executemany("INSERT INTO bars VALUES(?,?,100,101,99,100,1)",
                          [(symbol, ts(end).isoformat()) for symbol, end in cases])
        receipts = self.folder / "receipts"
        receipts.mkdir()
        original = b"explicitly synthetic provider response"
        receipt_hash = sha256(original).hexdigest()
        (receipts / receipt_hash).write_bytes(original)
        bundle = self.folder / "bundle.json"
        rows = [dict(symbol=symbol, original_time=ts(end).isoformat(), interval_end=ts(end).isoformat(),
                     interval_start=ts(end - 3600).isoformat(), feed="synthetic-recovery",
                     source_id=f"fixture-{i}", received_at=AS_OF.isoformat(), provider_published_at=None,
                     receipt_sha256=receipt_hash, open=100, high=101, low=99, close=100, volume=472)
                for i, (symbol, end) in enumerate(cases)]
        bundle.write_text(json.dumps(dict(version=ACQUISITION, archive_sha256=inspect_archive(archive)["archive_sha256"],
                                          rows=rows)))
        staged = stage_reacquisition(archive, bundle, self.folder / "staged.json", receipts=receipts,
                                     clock=lambda: AS_OF)
        path = init(self.folder / "research.sqlite")
        with db(path, True) as c:
            append(c, "partition", "crypto/" + reserved_day, {"role": "reserved"})
            append(c, "consumption", "equity/" + consumed_day, {"fixture": True})
            for item in staged["observations"]:
                row = item["observation"]
                end = pd.Timestamp(row["interval_end"])
                record_observation(c, row["symbol"], row["original_time"], {
                    **row, "interval_start": pd.Timestamp(row["interval_start"]), "interval_end": end,
                    "interval_kind": "UTC_1h" if "/" in row["symbol"] else "XNYS_1m",
                })
            self.assertEqual(c.execute("SELECT count(*) FROM usable_bars").fetchone()[0], len(cases))
        ident = freeze_panel(path, "AAPL", PEERS, FIRST, LAST, AS_OF, clock=lambda: NOW)
        sealed = MarketPanel(read_panel(path, ident))
        self.assertIn(consumed_day, sealed.body["protected"]["equity"])
        self.assertIn(reserved_day, sealed.body["protected"]["crypto"])
        self.assertNotIn(("AAPL", consumed_cut), sealed.observations)
        self.assertNotIn(("BTC/USD", reserved_cut), sealed.observations)
        self.assertEqual(sealed.observations[("BTC/USD", late_cut)][0], pd.Timestamp(AS_OF).value)
        self.assertNotEqual(sealed.input("BTC/USD", "volume").status[sealed.ends == grid[151][0]].item(), READY)
        with db(path, True) as c:
            append(c, "consumption", "crypto/" + ts(late_cut).date().isoformat(), {"fixture": True})
        with self.assertRaisesRegex(ExperimentIntegrityError, "protected discovery partitions changed"):
            read_panel(path, ident)
