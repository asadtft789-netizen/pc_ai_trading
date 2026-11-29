"""Challenge published Agent 3 intake with actual Agent 2 replay receipts."""
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from adaptive_episodes import RECEIPT, pull_replay, receive_rows
from discovery_claims import audit_episode, audit_pair
from experiment_store import ExperimentIntegrityError
from experience_replay import read_evidence, read_manifest, run_replay
from learning_loop import digest
from paper_store import db, init
from research_memory import retrieve
from research_report import render, snapshot
from handoffs.v2_experience_independent import ARMS, COSTS, tape, tick

SCOPE = "trend_up"


def evidence(directory):
    replay = directory / "replay.sqlite"
    observations = tape(tick(1, "99.80", "99.90", cut=True, feature=True), tick(2, "99.80", "99.90"),
                        tick(3), tick(4, "94", "94.10"), tick(5, "94", "94.10"))
    run = run_replay(replay, observations, ARMS, COSTS)
    identity = run["id"]
    return replay, identity, read_evidence(replay, identity)


def rehash(packet, **changes):
    packet["body"].update(changes)
    packet["body_hash"] = digest(packet["body"])


def characterize(directory):
    """Reproduce unsafe first-admission cases on the pinned owner commit."""
    _, identity, original = evidence(directory)
    findings = 0
    for case in ("episode", "pair", "claim"):
        changed = deepcopy(original)
        candidate = next(p for p in changed if p["body"].get("arm") == "a-model")
        paired = next(p for p in changed if p["body"]["kind"] == "paired/v2")
        if case == "episode":
            rehash(candidate, net_usd="0.50")
        elif case == "pair":
            rehash(paired, left_minus_right_usd="0.50")
        else:
            rehash(paired, claim="The strategy causes gains with 99% confidence.")
        ledger = init(directory / f"unverified-{case}.sqlite", role="research")
        try:
            receive_rows(ledger, identity, "synthetic", SCOPE, changed)
        except ExperimentIntegrityError:
            print(f"PASS direct first admission rejected the altered {case}")
            continue
        with db(ledger) as c:
            if case == "episode":
                subject = f"experimental_episode/{candidate['body']['strategy']}"
                lesson, = retrieve(c, "synthetic", SCOPE, subject)
                print(f"FAIL rehashed fabricated net created a supporting receipt: {lesson['supporting']}")
            else:
                lesson, = retrieve(c, "synthetic", SCOPE, "experimental_episode/paired")
                body = lesson["evidence"][0]["facts"]["episode"]
                field = "claim" if case == "claim" else "left_minus_right_usd"
                print(f"FAIL unverified {field} persisted: {body[field]}")
        findings += 1
    return int(bool(findings))



class PublishedLearningReplay(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.replay, self.identity, self.packets = evidence(self.root)
        self.ledger = init(self.root / "learning.sqlite", role="research")

    def test_producer_read_path_stays_descriptive_and_rejects_replay_revision(self):
        from test_replay_scheduler import scheduled_fixture

        observations = tape(tick(1, "99.80", "99.90", cut=True, feature=True), tick(2, "99.80", "99.90"),
                            tick(3), tick(4, "94", "94.10"), tick(5, "94", "94.10"))
        catalog, identity, store = scheduled_fixture(self.ledger, observations, COSTS)

        def pull():
            return pull_replay(self.ledger, store, identity, "synthetic", SCOPE, catalog=catalog)

        self.assertEqual(pull(), {"checkpoint": 3, "applied": 3})
        self.assertEqual(pull(), {"checkpoint": 3, "applied": 0})
        with self.assertRaisesRegex(ValueError, "origin"):
            pull_replay(self.ledger, store, identity, "retained_development", SCOPE, catalog=catalog)
        packets = read_evidence(store, identity)
        packet = deepcopy(next(p for p in packets if p["body"].get("arm") == "candidate"))
        rehash(packet, net_usd="0.50")
        with self.assertRaisesRegex(ExperimentIntegrityError, "independent source proof"):
            receive_rows(self.ledger, identity, "synthetic", SCOPE, [packet])
        with db(self.ledger) as c:
            loss, = retrieve(c, "synthetic", SCOPE, f"experimental_episode/{packet['body']['strategy']}")
            self.assertEqual(loss["status"], "tentative_challenge")
            self.assertEqual((loss["supporting"], loss["challenging"]), (0, 1))
            self.assertEqual(loss["evidence"][0]["facts"]["episode"]["net_usd"], "-0.0639695")
            self.assertFalse(retrieve(c, "paper", SCOPE))
            report = render(snapshot(c, "synthetic", SCOPE))
            self.assertIn("Overlapping windows are dependent.", report)
            self.assertIn("failure_investigation", report)
            self.assertIn("paired_contrast", report)

    def test_real_first_delivery_rejects_wrong_scope_and_rehashed_pair_claims(self):
        from test_replay_scheduler import overwrite, scheduled_fixture

        observations = tape(tick(1, "99.80", "99.90", cut=True, feature=True), tick(2, "99.80", "99.90"),
                            tick(3), tick(4, "94", "94.10"), tick(5, "94", "94.10"))
        changes = ({"left_minus_right_usd": "0.50"}, {"claim": "Causal gains at 99% confidence."})
        for i, fields in enumerate(changes):
            with self.subTest(fields=fields):
                ledger = init(self.root / f"first-delivery-{i}.sqlite", role="research")
                catalog, identity, store = scheduled_fixture(ledger, observations, COSTS, name=f"fixture-{i}")
                with self.assertRaisesRegex(ValueError, "origin or endpoint mismatch"):
                    pull_replay(ledger, store, identity, "synthetic", "trend_down", catalog=catalog)
                packet = next(row for row in read_evidence(store, identity) if row["body"]["kind"] == "paired/v2")
                rehash(packet, **fields)
                overwrite(store, [packet])
                with self.assertRaisesRegex(ValueError, "independent pre-learning"):
                    pull_replay(ledger, store, identity, "synthetic", SCOPE, catalog=catalog)
                with db(ledger) as c:
                    applied, = c.execute("SELECT count(*) FROM experiment_records WHERE kind=?", (RECEIPT,)).fetchone()
                    self.assertEqual(applied, 0)

    def test_independent_attribution_rejects_rehashed_new_net_and_wrong_decisions(self):
        manifest = read_manifest(self.replay, self.identity)
        episodes = {p["id"]: p["body"] for p in self.packets if p["body"]["kind"] == "episode/v2"}
        pair = next(p["body"] for p in self.packets if p["body"]["kind"] == "paired/v2")
        left, right = (episodes[pair[f"{side}_episode"]] for side in ("left", "right"))
        binding = dict(tape=manifest["tape"], assumptions=digest(manifest["assumptions"]), origin=manifest["origin"])
        self.assertEqual(audit_pair(pair, left, right, **binding), Decimal("-.0639695"))
        changed = deepcopy(next(p for p in self.packets if p["id"] == left["id"]))
        rehash(changed, net_usd="0.50")
        with self.assertRaisesRegex(ValueError, "disagrees with attributed fills"):
            audit_episode(changed["body"])
        with self.assertRaisesRegex(ValueError, "decisions"):
            audit_pair(dict(pair, left_decision="abstain"), left, right, **binding)
        with self.assertRaisesRegex(ValueError, "disagrees with retained"):
            audit_pair(dict(pair, left_minus_right_usd="0.50"), left, right, **binding)
        with self.assertRaisesRegex(ValueError, "unsupported paired replay claim"):
            audit_pair(dict(pair, claim="Causal with 99% confidence."), left, right, **binding)


if __name__ == "__main__":
    if sys.argv[1:] == ["--characterize"]:
        with TemporaryDirectory() as work:
            sys.exit(characterize(Path(work)))
    unittest.main()
