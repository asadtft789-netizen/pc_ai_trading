"""Independent V2.1 first-admission tests with a small retained fixture."""
from contextlib import closing
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from adaptive_episodes import SCHEDULED, checkpoint, pull_replay, receive_rows
from discovery_claims import audit_episode, audit_pair
from experiment_store import ExperimentIntegrityError, append, read
from experience_replay import read_evidence, read_manifest, resume_replay, run_replay
from handoffs.v2_experience_independent import ARMS, COSTS, tape, tick
from learning_loop import digest, encode
from paper_store import db, init
from replay_admission import ReplayApproval
from research_jobs import WorkerBusy, heavy_worker


class RetainedReplayTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ledger = init(self.root / "research.sqlite", role="research")
        self.day = "2025-03-11"
        with db(self.ledger, True) as c:
            append(c, "partition", f"equity/{self.day}", {"role": "development"})
        self.source = self.root / "sim.sqlite"
        original = tape(tick(1, "99.80", "99.90", cut=True, feature=True), tick(2, "99.80", "99.90"),
                        tick(3), tick(4, "94", "94.10"), tick(5, "94", "94.10"))

        def verified(t):
            return replace(t, quotes=tuple((q, replace(s, quality="verified")) for q, s in t.quotes),
                           features=tuple(replace(s, stamp=replace(s.stamp, quality="verified")) for s in t.features))

        archive = digest("independently retained fixture archive")
        self.replay = replace(original, origin="retained_development", archive=archive,
                              ticks=tuple(map(verified, original.ticks)))
        run = run_replay(self.source, self.replay, ARMS, COSTS)
        self.experiment = run["id"]
        manifest = read_manifest(self.source, self.experiment)
        self.approval = ReplayApproval(self.experiment, archive, manifest["tape"], "trend_up",
                                       (("equity", self.day),))

    def pull(self, *, scope="trend_up", approval=None, limit=100, expected_archive=None):
        return pull_replay(self.ledger, self.source, self.experiment, "retained_development", scope,
                           approval=approval or self.approval, limit=limit, expected_archive=expected_archive)

    def assert_untouched(self):
        with db(self.ledger) as c:
            self.assertEqual(checkpoint(c, self.experiment), 0)
            self.assertIsNone(read(c, "adaptive_episode_stream", self.experiment))

    def change(self, table, fields, values, where="experiment=?", suffix=()):
        # Corrupt a disposable archive copy underneath the writer contracts.
        with closing(sqlite3.connect(self.source)) as c:
            with c:
                c.execute(f"DROP TRIGGER freeze_{table}_UPDATE")
                c.execute(f"UPDATE {table} SET {fields} WHERE {where}", (*values, self.experiment, *suffix))

    def test_pinned_source_scope_replay_pages_and_holdout_recheck(self):
        for scope in ("trend_down", "equity", "invented"):
            with self.subTest(scope=scope), self.assertRaisesRegex(ExperimentIntegrityError, "scope"):
                self.pull(scope=scope)
        self.assert_untouched()
        with self.assertRaisesRegex(ExperimentIntegrityError, "approved source"):
            receive_rows(self.ledger, self.experiment, "retained_development", "trend_up",
                         read_evidence(self.source, self.experiment))
        archive = self.approval.archive
        with self.assertRaisesRegex(ExperimentIntegrityError, "scheduled replay archive mismatch"):
            self.pull(expected_archive=digest("alien archive"))
        self.assertEqual(self.pull(limit=2, expected_archive=archive), {"applied": 2, "checkpoint": 2})
        with self.assertRaisesRegex(ExperimentIntegrityError, "approved retained scope"):
            pull_replay(self.ledger, self.source, self.experiment, "retained_development", "trend_up",
                        expected_archive=archive)
        self.assertEqual(self.pull(), {"applied": 1, "checkpoint": 3})
        self.assertEqual(self.pull(expected_archive=archive), {"applied": 0, "checkpoint": 3})
        with db(self.ledger) as c:
            self.assertEqual(read(c, SCHEDULED, self.experiment)["archive"], archive)
        with db(self.ledger, True) as c:
            append(c, "consumption", f"equity/{self.day}", {"fixture": True})
        with self.assertRaisesRegex(ValueError, "consumed"):
            self.pull()

    def test_producer_restart_and_worker_fence_precede_learning(self):
        self.source = self.root / "interrupted.sqlite"
        checkpoint_run = run_replay(self.source, self.replay, ARMS, COSTS, through=1)
        self.assertFalse(checkpoint_run["complete"])
        self.assertEqual(checkpoint_run["id"], self.experiment)
        with self.assertRaisesRegex(ExperimentIntegrityError, "regenerated checkpoints"):
            self.pull()
        self.assert_untouched()
        restarted = resume_replay(self.source, self.experiment)
        self.assertTrue(restarted["complete"])
        with heavy_worker(self.ledger), self.assertRaises(WorkerBusy):
            self.pull()
        self.assert_untouched()
        self.assertEqual(self.pull(), {"applied": 3, "checkpoint": 3})
        self.assertEqual(self.pull(), {"applied": 0, "checkpoint": 3})

    def test_consumption_between_reconstruction_and_intake_closes_the_write(self):
        def verify_then_consume(*args, **kwargs):
            result = run_replay(*args, **kwargs)
            with db(self.ledger, True) as c:
                append(c, "consumption", f"equity/{self.day}", {"fixture": True})
            return result

        with patch("replay_admission.run_replay", side_effect=verify_then_consume):
            with self.assertRaisesRegex(ValueError, "consumed"):
                self.pull()
        self.assert_untouched()

    def test_changed_source_manifest_and_rebased_approval(self):
        manifest = read_manifest(self.source, self.experiment)
        changed = dict(manifest, archive=digest("different provider archive"))
        self.change("replay_experiments", "manifest=?", (encode(changed),), where="id=?")
        with self.assertRaisesRegex(ExperimentIntegrityError, "source manifest"):
            self.pull()
        with self.assertRaisesRegex(ExperimentIntegrityError, "exact approved experiment"):
            self.pull(approval=replace(self.approval, experiment=digest(changed)))
        self.assert_untouched()

    def test_internally_coherent_fabricated_fill_fails_independent_replay(self):
        packets = read_evidence(self.source, self.experiment)
        candidate = next(p for p in packets if p["body"].get("arm") == "a-model")
        cash = next(p["body"] for p in packets if p["body"].get("arm") == "cash")
        pair = next(p for p in packets if p["body"]["kind"] == "paired/v2")
        body = deepcopy(candidate["body"])
        sell, = (event for event in body["execution"] if "fill_id" in event and event["side"] == "sell")
        sell.update(price="105", bid="105.11", ask="105.21", estimated_fee=".001525",
                    spread_cost_vs_mid=".0005", slippage_cost=".0011")
        body["net_usd"] = ".046975"
        body["costs"].update(estimated_fees=".003025", slippage=".0021")
        self.assertEqual(str(audit_episode(body)["net"]), "0.046975")
        revised_pair = dict(pair["body"], left_minus_right_usd=".046975")
        self.assertEqual(audit_pair(revised_pair, body, cash, tape=self.approval.tape,
                                    assumptions="same-replay-rules", origin="retained_development"),
                         Decimal(".046975"))
        with closing(sqlite3.connect(self.source)) as c:
            with c:
                c.execute("DROP TRIGGER freeze_replay_evidence_UPDATE")
                for packet, replacement in ((candidate, body), (pair, revised_pair)):
                    c.execute("UPDATE replay_evidence SET body=?,body_hash=? WHERE experiment=? AND sequence=?",
                              (encode(replacement), digest(replacement), self.experiment, packet["sequence"]))
        self.assertEqual(len(read_evidence(self.source, self.experiment)), 3)
        with self.assertRaisesRegex(ExperimentIntegrityError, "regenerated checkpoints or evidence"):
            self.pull()
        self.assert_untouched()
