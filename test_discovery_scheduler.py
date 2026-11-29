"""Point-in-time and shared budget contracts for the autonomous cross-market consumer."""
from dataclasses import replace
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from behavior_revision import seen_revision
from config import Settings, UniverseConfig
import discovery_scheduler as scheduler
from experiment_store import append
from feature_discovery_panel import MarketPanel, freeze_panel, read_panel
from main import research_tick
from paper_store import db, get, init
from research import REGIMES
from research_jobs import install_jobs, job_record, register_job
from test_feature_discovery import AS_OF, FIRST, LAST, NOW, PEERS, fixture, input_node, op


def cycling_regimes(panel):
    return np.resize(np.asarray(REGIMES), len(panel.ends))


class RegimeDiscovery(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = init(folder / "source.sqlite")
        self.settings = replace(Settings.load(), universe=UniverseConfig(["AAPL", "BTC/USD", "SPY"]))
        fixture(self.path)
        self.panel = freeze_panel(self.path, "AAPL", PEERS, FIRST, LAST, AS_OF, clock=lambda: NOW)

    def tick(self, hours, panel=None):
        return scheduler.advance_regime_discovery(self.path, self.panel if panel is None else panel,
                                                   origin="synthetic", clock=lambda: NOW + 3600 * hours)

    def test_independent_scopes_share_budget_and_preserve_hourly_replay(self):
        with patch("discovery_scheduler._regimes", side_effect=cycling_regimes):
            results = [self.tick(i) for i in range(4)]
            self.assertEqual([r["scope"] for r in results], REGIMES)
            self.assertEqual(self.tick(0), results[0])
            self.assertEqual(self.tick(3), results[3])
        self.assertTrue(all(r["state"] == "completed" and r["outcome"] == "promising" for r in results), results)
        self.assertEqual(len({r["batch"] for r in results}), 4)
        with db(self.path) as conn:
            self.assertEqual(int(get(conn, "development_reserved/2025-04-05")), 4)
            jobs = [job_record(conn, r["job"]) for r in results]
            self.assertEqual(len({j["request"]["candidate"] for j in jobs}), 1)
            self.assertTrue(all("BTC/USD" in str(j["request"]["definition"]) for j in jobs))
            self.assertTrue(all(j["result"]["labeled_rows"] < 110 for j in jobs))

    def test_incomplete_data_abstains_without_spending(self):
        with patch("discovery_scheduler._regimes", side_effect=lambda p: np.full(len(p.ends), "unknown")):
            result = self.tick(0)
        self.assertEqual(result["reason"], "insufficient_paired_regime_data")
        no_peer = freeze_panel(self.path, "AAPL", ["SPY"], FIRST, LAST, AS_OF, clock=lambda: NOW)
        self.assertEqual(self.tick(0, no_peer)["reason"], "missing_cross_market_cohort")
        with db(self.path) as conn:
            self.assertIsNone(get(conn, "development_reserved/2025-04-05"))

    def test_reuses_queued_job_after_interruption_and_retests_new_window(self):
        with patch("discovery_scheduler._regimes", side_effect=cycling_regimes):
            with patch("discovery_scheduler.run_next", return_value=None):
                queued = self.tick(0)
            settled = self.tick(0)
            self.assertEqual(queued["job"], settled["job"])
            self.assertEqual(settled["state"], "completed")
            new_panel = freeze_panel(self.path, "AAPL", PEERS, FIRST, LAST.replace(day=3), AS_OF,
                                     clock=lambda: NOW)
            retest = self.tick(1, new_panel)
            self.assertEqual(retest["scope"], settled["scope"])
            self.assertNotEqual(retest["batch"], settled["batch"])
        with db(self.path) as conn:
            first, second = [job_record(conn, r["job"]) for r in (settled, retest)]
            self.assertEqual(first["request"]["candidate"], second["request"]["candidate"])
            self.assertEqual(int(get(conn, "development_reserved/2025-04-05")), 2)

    def test_expression_equivalence_and_failed_hypothesis_are_local_to_window(self):
        with patch("discovery_scheduler._regimes", side_effect=lambda p: np.full(len(p.ends), "trend_down")):
            first = self.tick(0)
            with db(self.path) as conn:
                root = job_record(conn, first["job"])["request"]["definition"]["expression"]
            affine = op("multiply", root, {"op": "literal", "value": 2})
            with patch("discovery_scheduler._choose_expression", return_value=(4, "mutation", affine, [])):
                duplicate = self.tick(1)
            self.assertEqual(duplicate["reason"], "duplicate_behavior")
            btc = input_node("BTC/USD", "close")
            failure = op("difference", btc, btc)
            with patch("discovery_scheduler._choose_expression", return_value=(0, "enumeration", failure, [])):
                rejected = self.tick(2)
                new_panel = freeze_panel(self.path, "AAPL", PEERS, FIRST, LAST.replace(day=3), AS_OF,
                                         clock=lambda: NOW)
                retried = self.tick(3, new_panel)
            self.assertEqual((rejected["reason"], retried["reason"]), ("constant_behavior", "constant_behavior"))
            self.assertNotEqual(rejected["batch"], retried["batch"])
            with db(self.path) as conn:
                self.assertEqual(int(get(conn, "development_reserved/2025-04-05")), 4)

    def test_anchor_classifier_uses_original_readiness(self):
        panel = MarketPanel(read_panel(self.path, self.panel))
        series = scheduler._regimes(panel)
        self.assertTrue((series[:300] == "unknown").all())
        self.assertTrue(np.isin(series[300:], REGIMES).any())
        # A missing original anchor close in the warmup chain cannot be replaced by another instrument.
        body = dict(panel.body, observations=[row for row in panel.body["observations"]
                                             if not (row[0] == "SPY" and row[1] == panel.ends[150])])
        self.assertTrue((scheduler._regimes(MarketPanel(body)) == "unknown").all())

    def test_scheduled_daemon_adapter_pins_previous_training_week(self):
        when = pd.Timestamp("2025-04-04T19:30:00Z")
        training = pd.DataFrame({"interval_kind": ["XNYS_1m"]},
                                index=pd.MultiIndex.from_tuples([("AAPL", when)], names=["symbol", "timestamp"]))

        def ready_labels(panel):
            return np.where(panel.input("SPY", "close").status == 0, cycling_regimes(panel), "unknown")

        with patch("discovery_scheduler._regimes", side_effect=ready_labels):
            result = scheduler.discovery_tick(self.path, self.settings, training, clock=lambda: NOW)
            replay = scheduler.discovery_tick(self.path, self.settings, training, clock=lambda: NOW)
        self.assertEqual(result, replay)
        self.assertEqual(result["origin"], "historical")
        panel = read_panel(self.path, result["panel"])
        self.assertEqual(panel["last"], "2025-03-30")
        self.assertTrue(all(pd.Timestamp(item[1], unit="s", tz="UTC") < when for item in panel["observations"]))
        with db(self.path) as conn:
            self.assertEqual(int(get(conn, "development_reserved/2025-04-05")), 1)

    def test_historical_research_tick_wires_consumer_and_synthetic_tick_isolated(self):
        ingest = SimpleNamespace(get_train_test_split=lambda: (pd.DataFrame(), pd.DataFrame()), diagnostics={})
        results = {"state": "abstained", "reason": "fixture"}
        with (patch("main.observe_new_bars", return_value={}),
              patch("campaign_evidence.expire_campaigns", return_value={}),
              patch("research_experience.sync_experience", return_value={}),
              patch("research_director.direct", return_value={}),
              patch("discovery_scheduler.discovery_tick", return_value=results) as consume):
            historical = research_tick(self.path, self.settings, ingest, None)
            portable = research_tick(self.path, self.settings, ingest, None, research_origin="synthetic")
        self.assertEqual(historical["cross_market_discovery"], results)
        self.assertNotIn("cross_market_discovery", portable)
        consume.assert_called_once()


class StrategyRevisionTests(unittest.TestCase):
    def test_window_scoped_behavior_ignores_proposal_revision_and_keeps_context(self):
        with tempfile.TemporaryDirectory() as folder:
            path = init(Path(folder) / "research.sqlite")
            request = {"registration_id": "first", "scope": "trend_up", "origin": "historical",
                       "experiment": "refinement", "behavior": "ordered-probe-pair",
                       "input_id": "old-planner-envelope", "candidate_id": "old-rule",
                       "protocol": dict(start="2025-06-01", end="2025-07-01", symbols=["AAPL"], risk={"capital": 10},
                                        endpoint={"delay": 0}, market_observation={"train_hash": "raw-01",
                                            "routing_hash": "route-01", "receipt_hash": "receipt-01",
                                            "development_window": {"protected": []}})}
            with db(path, True) as conn:
                install_jobs(conn)
                self.assertTrue(register_job(conn, "first", request, batch="prior", lane=0,
                                             priority=0, deadline=NOW + 60, now=NOW))
                append(conn, "exploratory_registration", "first", request)
                new = {**request, "candidate_id": "new-rule", "input_id": "new-planner-envelope"}
                self.assertTrue(seen_revision(conn, new))
                self.assertFalse(seen_revision(conn, {**new, "scope": "trend_down"}))
                self.assertFalse(seen_revision(conn, {**new, "behavior": "different-control"}))
                for change in ({"start": "2025-07-02", "end": "2025-08-01"},
                               {"endpoint": {"delay": 1}},
                               {"market_observation": {**request["protocol"]["market_observation"],
                                                       "receipt_hash": "receipt-02"}}):
                    self.assertFalse(seen_revision(conn, {**new, "protocol": {**new["protocol"], **change}}))
