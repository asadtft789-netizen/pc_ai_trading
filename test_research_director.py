"""End-to-end WP5 tests. Prices, regime labels and provider fixtures are synthetic."""
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from config import Settings, UniverseConfig
from hourly_features import enrich
from paper_store import db, init
from research_director import direct, install
from research_memory import open_questions, remember, retrieve
from research_proposal import MockProposalProvider
from research_spec import StrategySpec


def tape(start="2025-01-01", peak_phase=2):
    times = pd.date_range(start, periods=540, freq="h", tz="UTC")
    phase = np.arange(len(times)) % 4
    prices = np.where(phase == peak_phase, 104., 100.)
    volume = np.take([350., 30., 150., 150.], phase)
    idx = pd.MultiIndex.from_product([["AAPL"], times], names=["symbol", "timestamp"])
    frame = pd.DataFrame(dict(open=prices, close=prices, high=prices+1, low=prices-1, volume=volume,
                              feed="synthetic:volume-pulse"), index=idx)
    return enrich(frame), {t.isoformat(): "trend_up" for t in times}


def pulse(operator, threshold):
    return StrategySpec({"all": [{"feature": "relative_volume20", "op": operator, "value": threshold},
                                 {"feature": "flag_breakout", "op": "eq", "value": False}]})


class DirectorCycleTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = init(Path(folder.name) / "isolated.sqlite")
        self.settings = replace(Settings.load(), universe=UniverseConfig(["AAPL", "SPY"]))
        self.frame, self.routing = tape()
        self.winner = pulse("ge", 1.25)
        self.loser = pulse("lt", 0.75)

    def run_director(self, **kwargs):
        return direct(self.path, self.settings, self.frame, self.routing, origin="synthetic", **kwargs)

    def jobs(self, c, batch):
        return [(row["id"], json.loads(row["request"]), json.loads(row["result"]))
                for row in c.execute("SELECT * FROM research_jobs WHERE batch=? ORDER BY rowid", (batch,))]

    def test_cycle_known_winner_failed_hypothesis_outage_and_next_experiment(self):
        with db(self.path, True) as c:
            install(c)
            prior = remember(c, origin="synthetic", scope="trend_up", subject="prior coverage",
                             source_id="older-fixture", direction="unknown", kind="observation",
                             facts={"ready_events": 0}, retest="Require complete synthetic coverage.")
        provider = MockProposalProvider([self.winner.to_dict(), self.loser.to_dict(),
                                         {"error": "timeout"}, {"error": "unavailable"}])
        cycle = self.run_director(provider=provider)
        self.assertEqual(cycle["jobs"], {"completed": 6}, cycle)
        self.assertEqual(cycle["lessons"], 6)
        with db(self.path) as c:
            jobs = self.jobs(c, cycle["batch"])
            by_job = {ident: (req, result) for ident, req, result in jobs}
            screens = {req["candidate_id"]: (req, result)
                       for _, req, result in jobs if req["experiment"] == "screen"}
            self.assertEqual({req["lane"] for req, _ in screens.values()}, set(range(5)))
            self.assertEqual(screens[self.winner.identity][1]["direction"], "supports")
            self.assertEqual(screens[self.loser.identity][1]["direction"], "challenges")
            self.assertGreater(screens[self.winner.identity][1]["net_difference_usd"], 0)
            self.assertLess(screens[self.loser.identity][1]["net_difference_usd"], 0)
            for req, result in screens.values():
                self.assertTrue(req["hypothesis"])
                self.assertEqual(req["observation"], cycle["observation"])
                self.assertIn(prior, [cid for lesson in req["context"]["lessons"] for cid in lesson["citations"]])
                self.assertEqual(result["origin"], "synthetic")
                self.assertEqual(req["proposal"]["cost_usd"], 0)
            fallback = [req["proposal"] for req, _ in screens.values() if req["proposal"]["failure_class"]]
            self.assertTrue(any(p["provider"] == "deterministic" and p["attempts"] == 2 for p in fallback))
            _, follow, outcome = next(job for job in jobs if job[1]["parent_job"] is not None)
            parent, parent_result = by_job[follow["parent_job"]]
            self.assertEqual(follow["candidate_id"], parent["candidate_id"])
            self.assertEqual(follow["experiment"], "delay" if parent_result["direction"] == "supports" else "ablation")
            self.assertIsNotNone(outcome["counterfactual"])
            evidence = c.execute("SELECT * FROM research_evidence WHERE id=?",
                                 (follow["context"]["parent_evidence"],)).fetchone()
            self.assertEqual(evidence["source_id"], follow["parent_job"])
            self.assertEqual(evidence["direction"], parent_result["direction"])
            self.assertTrue(evidence["uncertainty"] and evidence["retest"])
            self.assertFalse(retrieve(c, "historical", "trend_up"))
            self.assertEqual(c.execute("SELECT count(*) FROM intents").fetchone()[0], 0)
            self.assertEqual(c.execute("SELECT count(*) FROM strategies").fetchone()[0], 0)

        # A new call has no in-memory fixtures and must reproduce exactly the recorded batch.
        self.assertEqual(self.run_director(), cycle)
        with db(self.path) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM research_job_events WHERE state='completed'").fetchone()[0], 6)
            self.assertEqual(c.execute("SELECT count(*) FROM research_evidence WHERE kind='experiment'").fetchone()[0], 6)

    def test_measured_reversal_creates_a_contradiction_across_disjoint_inputs(self):
        first = self.run_director(provider=MockProposalProvider([self.winner.to_dict()] * 5))
        with db(self.path) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM research_candidate_slots WHERE state='duplicate'").fetchone()[0], 4)
            old = next(job for job in self.jobs(c, first["batch"]) if job[1]["experiment"] == "screen")
            self.assertEqual(old[2]["direction"], "supports")
            subject = c.execute("SELECT subject FROM research_evidence WHERE source_id=?", (old[0],)).fetchone()[0]
        self.frame, self.routing = tape(start="2025-07-01", peak_phase=1)
        second = self.run_director(provider=MockProposalProvider([self.winner.to_dict()] * 5))
        self.assertNotEqual(first["batch"], second["batch"])
        with db(self.path) as c:
            lesson, = retrieve(c, "synthetic", "trend_up", subject)
            self.assertEqual(lesson["status"], "mixed")
            self.assertEqual(len(lesson["supports"]), 1)
            self.assertEqual(len(lesson["counterexamples"]), 1)
            self.assertEqual(len({e["evidence_set"] for e in lesson["evidence"]}), 2)
            questions = open_questions(c, "synthetic", "trend_up")
            self.assertTrue(any(q["subject"] == subject and q["reason"] == "contradiction" for q in questions))

    def test_restart_between_committed_result_and_lesson(self):
        import research_director
        receive = research_director._receive
        def interrupt(c):
            if c.execute("SELECT 1 FROM research_jobs WHERE state='completed'").fetchone():
                raise RuntimeError("synthetic interruption after terminal event")
            receive(c)
        with patch.object(research_director, "_receive", interrupt):
            with self.assertRaisesRegex(RuntimeError, "synthetic interruption"):
                self.run_director()
        with db(self.path) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM research_jobs WHERE state='completed'").fetchone()[0], 1)
            self.assertEqual(c.execute("SELECT count(*) FROM director_receipts").fetchone()[0], 0)
        cycle = self.run_director()
        self.assertEqual(cycle["jobs"], {"completed": 6})
        with db(self.path) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM director_receipts").fetchone()[0], 6)
            self.assertEqual(c.execute("SELECT count(*) FROM research_job_events WHERE state='running'").fetchone()[0], 6)

    def test_missing_observations_and_anchor_record_an_open_question(self):
        for frame, routes in ((self.frame.iloc[:0], {}), (self.frame, {})):
            result = direct(self.path, self.settings, frame, routes, origin="synthetic")
            self.assertEqual(result["state"], "waiting")
            self.assertTrue(result["reason"] and result["observation"] and result["question"])
        with db(self.path) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM research_jobs").fetchone()[0], 0)
            self.assertEqual(len(open_questions(c, "synthetic", "unknown")), 1)

    def test_missing_configured_peer_cannot_generate_positive_findings(self):
        self.settings = replace(self.settings, universe=UniverseConfig(["AAPL", "MSFT", "SPY"]))
        cycle = self.run_director(provider=MockProposalProvider([self.winner.to_dict()] * 5))
        with db(self.path) as c:
            observations = c.execute("SELECT facts FROM research_evidence WHERE id=?", (cycle["observation"],)).fetchone()
            self.assertIn("MSFT", json.loads(observations[0])["unavailable_symbols"])
            self.assertEqual(c.execute("SELECT count(*) FROM research_evidence WHERE direction='supports'").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
