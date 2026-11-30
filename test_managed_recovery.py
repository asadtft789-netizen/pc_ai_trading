"""Stopped v3 recovery through the real replay, collector, and paper fixtures."""
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import unittest

from adaptive_episodes import RECEIPT, checkpoint
from backup_sets import digest as digest_file
from equity_intake import EquityInbox
from execution_transfer import Channel
from experiment_store import append
from learning_loop import digest, encode
from market_data_collector import CALENDAR_VERSION
import managed_recovery as archive
import managed_recovery_transport as transport
from paper_store import db, get, put
import recovery_cutover as recovery
from replay_scheduler import advance, DELIVERED
from research_outcomes import PAPER_CONFIRMATION
import test_market_data_collector as collectors
import test_paper_learning as paper
import test_recovery_cutover as fixtures
import test_replay_scheduler as replays


class ManagedRecovery(unittest.TestCase):
    def setUp(self):
        self.case = fixtures.RecoveryCutover()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.root = self.case.root
        self.artifacts = self.root / "pins"
        self.artifacts.mkdir(mode=0o700)
        self.pins = {}

        data, assumptions = replays.scenario()
        original = encode(["independent-test-source", data.archive, "catalog"]).encode()
        catalog, experiment, _ = replays.scheduled_fixture(self.case.research, data, assumptions)
        entry, = catalog.entries().values()
        self.assertEqual(self.add("replay_source", original), entry["archive"])
        self.assertEqual(self.add("replay_catalog", catalog.path.read_bytes()), catalog.pin)
        self.assertEqual(self.add("replay_tape", (catalog.path.parent / (entry["tape"] + ".json")).read_bytes()),
                         entry["tape"])
        self.replay = advance(self.case.research, catalog, admission=replays.ADMITTED)
        self.assertEqual(self.replay["state"], "delivered")
        self.experiment = experiment

        self.feed = collectors.CollectorTests()
        self.addCleanup(self.feed.doCleanups)
        self.feed.setUp()
        self.add("collector_calendar", encode({"version": CALENDAR_VERSION,
                                              "dates": [collectors.DAY.isoformat()]}).encode())
        with db(self.case.research, True) as c:
            append(c, "partition", "equity/" + collectors.DAY.isoformat(), {"role": "development"})
        self.feed.tick()
        self.feed.fixture.at = self.feed.fixture.at.replace(second=35)
        self.feed.tick()
        import os
        inbox = EquityInbox(self.feed.inbox, os.geteuid(), collectors.SOURCE, synthetic=True)
        observed = inbox.poll(self.case.research, replays.ADMITTED, clock=self.feed.fixture.at.timestamp)
        self.assertEqual(observed["state"], "accepted", observed)

        learning = paper.PaperLearningTests()
        self.addCleanup(learning.doCleanups)
        learning.setUp()
        learning.source, learning.research = self.case.supervisor, self.case.research
        with db(learning.source) as c:
            owner = get(c, "operational_store_id")
        with db(learning.research) as c:
            researcher = get(c, "operational_store_id")
        learning.channel = Channel("execution_fact", owner, researcher, self.case.account,
                                   digest("fixture-policy"), 1, 0, bytes(32))
        event = learning.fill("archive-test", "buy", "100", 0)
        confirmation = learning.catalog()
        claim = learning.claims[event["body"]["fact"]]
        self.assertEqual(self.add("paper_source", encode(["independent-source-fixture",
                                                         event["body"]["payload"]]).encode()),
                         claim["source_sha256"])
        self.confirmation = self.add("paper_confirmation", confirmation.path.read_bytes())
        learning.consume(event, confirmation)
        self.stores = archive.live_paths(self.case.supervisor, self.case.research, self.case.registry,
                                         self.feed.journal)
        self.terminal = self.root / "terminal"

    def add(self, kind, raw):
        from hashlib import sha256
        pin = sha256(raw).hexdigest()
        path = self.artifacts / pin
        path.write_bytes(raw)
        path.chmod(0o600)
        self.pins[pin] = kind
        return pin

    def plan(self):
        attempt = recovery.begin(self.case.control, self.stores)
        path = self.root / "plan.json"
        path.write_text(encode({"format": archive.PLAN, "attempt": attempt,
                                "revision": "a" * 40, "artifacts": self.pins}))
        return path

    def seal(self, plan, destination=None):
        return archive.seal(self.case.control, self.stores, self.feed.inbox, self.artifacts,
                            plan, digest_file(plan), destination or self.terminal)

    def test_complete_archive_preserves_producers_and_keeps_managed_gate_closed(self):
        with db(self.case.supervisor, True) as c:
            put(c, "allocated_drawdown_halt", "YES")
            put(c, "daily_halt_utc", datetime(2025, 11, 28, tzinfo=timezone.utc).date().isoformat())
        pin = self.seal(self.plan())
        state = archive.load_archive(self.terminal, pin)["state"]
        self.assertEqual(state["collector"]["received_through"], 1)
        self.assertGreater(state["collector"]["counts"]["observations"], 0)
        self.assertEqual(state["replay"]["completed"], 1)
        self.assertEqual(state["paper_confirmations"], 1)
        restored = self.root / "isolated"
        archive.restore_isolated(self.case.control, self.terminal, restored, pin)
        self.assertEqual(digest_file(restored / "manifest.json"), pin)
        with db(restored / "supervisor.sqlite") as c:
            self.assertEqual(get(c, "allocated_drawdown_halt"), "YES")
        with db(restored / "research.sqlite") as c:
            self.assertEqual(c.execute("SELECT count(*) FROM experiment_records WHERE kind=?",
                                       (PAPER_CONFIRMATION,)).fetchone()[0], 1)
            self.assertEqual(c.execute("SELECT count(*) FROM experiment_records WHERE kind=?",
                                       (DELIVERED,)).fetchone()[0], 1)
            self.assertTrue(c.execute("SELECT 1 FROM meta WHERE k GLOB 'development_reserved/*'").fetchone())
        self.case.assert_blocked()
        with self.assertRaisesRegex(ValueError, "unsupported|incomplete"):
            recovery.load_bundle(self.terminal, pin)
        self.assertTrue(Path(self.stores["experience.sqlite"]).is_file())

    def test_stale_same_generation_and_corrupt_archive_are_refused(self):
        stale = self.seal(self.plan())
        with db(self.case.supervisor, True) as c:
            put(c, "allocated_drawdown_halt", "YES")
        current = self.seal(self.plan(), self.root / "successor")
        self.assertNotEqual(stale, current)
        self.assertEqual(archive.load_archive(self.terminal, stale)["state"]["core"]["generation"], 1)
        blocked = self.root / "blocked-restore"
        with self.assertRaisesRegex(ValueError, "current stopped terminal"):
            archive.restore_isolated(self.case.control, self.terminal, blocked, stale)
        self.assertFalse(blocked.exists())
        path = self.root / "successor" / "artifacts" / self.confirmation
        with path.open("ab") as out:
            out.write(b"corruption")
        with self.assertRaisesRegex(ValueError, "pinned original"):
            archive.restore_isolated(self.case.control, self.root / "successor", blocked, current)
        self.assertFalse(blocked.exists())
        self.case.assert_blocked()

    def test_v3_admits_only_surviving_terminal_set_after_fence_advance(self):
        with db(self.case.supervisor, True) as c:
            put(c, "allocated_drawdown_halt", "YES")
        pin = self.seal(self.plan())
        manifest = archive.load_archive(self.terminal, pin)
        compatibility = self.root / "compatibility.json"
        schemas = {**manifest["state"]["core"]["schemas"], **manifest["state"]["extra_schemas"]}
        compatibility.write_text(encode({"attempt": manifest["attempt"], "revision": "b" * 40,
                                        "rollback_revision": "a" * 40, "forward": schemas, "rollback": schemas}))
        arguments = (self.case.control, self.stores, self.feed.inbox, self.terminal,
                     pin, compatibility, digest_file(compatibility))
        isolated = self.root / "isolated"
        archive.restore_isolated(self.case.control, self.terminal, isolated, pin)
        replacement = {**self.stores, "supervisor.sqlite": isolated / "supervisor.sqlite"}
        with self.assertRaisesRegex(ValueError, "identities changed"):
            archive.admit_surviving(arguments[0], replacement, *arguments[2:])
        archive.admit_surviving(*arguments)
        with self.assertRaisesRegex(ValueError, "unexpected v3 host fence"):
            archive.admit_surviving(*arguments, finish=True)
        self.case.completed_fence_advance()
        archive.admit_surviving(*arguments, finish=True)
        gate = recovery.status(self.case.control)
        self.assertEqual((gate["format"], gate["generation"], gate["admitted_revision"]),
                         (archive.FORMAT, 2, "b" * 40))
        recovery.admit(self.case.control, 2)
        with db(self.case.supervisor) as c:
            self.assertEqual(get(c, "allocated_drawdown_halt"), "YES")

    def test_v3_refuses_a_changed_risk_latch_after_seal(self):
        pin = self.seal(self.plan())
        manifest = archive.load_archive(self.terminal, pin)
        schemas = {**manifest["state"]["core"]["schemas"], **manifest["state"]["extra_schemas"]}
        compatibility = self.root / "compatibility.json"
        compatibility.write_text(encode({"attempt": manifest["attempt"], "revision": "b" * 40,
                                        "rollback_revision": "a" * 40, "forward": schemas, "rollback": schemas}))
        with db(self.case.supervisor, True) as c:
            put(c, "allocated_drawdown_halt", "YES")
        with self.assertRaisesRegex(ValueError, "live data differs"):
            archive.admit_surviving(self.case.control, self.stores, self.feed.inbox, self.terminal,
                                    pin, compatibility, digest_file(compatibility))
        self.case.assert_blocked()

    def test_explicit_experimental_revocation_requires_its_original_artifact(self):
        from experimental_paper_authority import PROFILE, REVOKED

        ident = "d" * 64
        raw = encode({"profile": PROFILE, "permits": [ident]}).encode()
        proof = self.add("policy", raw)
        self.pins.pop(proof)
        with db(self.case.supervisor, True) as c:
            append(c, REVOKED, ident, {"pin": proof, "at": "2025-11-28T14:40:00Z"})
        with self.assertRaisesRegex(ValueError, "pinned policy"):
            self.seal(self.plan())
        self.pins[proof] = "policy"
        pin = self.seal(self.plan())
        self.assertEqual(archive.load_archive(self.terminal, pin)["state"]["experimental_permits"],
                         {"attempts": 0, "revocations": 1})

    def test_consumed_experiment_requires_original_feature_and_quote_witness(self):
        from datetime import timedelta
        from experimental_paper_authority import ATTEMPT, PERMIT, PROFILE, derive_feature
        from hourly_features import FEATURE_VERSION
        from strategy_worker import FEATURES, SEED

        self.feed.fixture.at += timedelta(seconds=8)
        self.feed.fixture.override_quote["AAPL"] = {"ap": 100, "bp": 99.99}
        self.feed.tick()
        poll = json.loads((self.feed.inbox / "quote-poll.json").read_bytes())
        member = poll["quotes"]["AAPL"]
        witness = {k: member[k] for k in ("sequence", "event_at", "receipt", "payload_sha256",
                                         "observation_sha256")}
        witness["poll_receipt"] = poll["poll_receipt"]
        spec = {"source": SEED, "guard": None, "parameters": {}, "weights": {}}
        collector = {"source": poll["source"], "generation": poll["generation"], "uid": 123}
        qualification = {"revision": "a" * 40, "account": self.case.account, "risk": "b" * 64,
                         "recovery_generation": 1, "collector": collector,
                         "evidence": {"runtime_fixture": self.add("policy", b"synthetic runtime")}}
        permit = {k: qualification[k] for k in ("revision", "account", "risk", "recovery_generation", "collector")}
        permit.update({"profile": PROFILE, "session": poll["session"], "symbols": ["AAPL"],
                       "qualification": self.add("policy", encode(qualification).encode()),
                       "spec": spec, "strategy": digest(spec)})
        permit_pin = self.add("permit", encode(permit).encode())
        original_pin = self.add("experimental_source", b"independently retained synthetic feature source")
        feature = {"permit": digest(permit), "symbol": "AAPL", "source": poll["source"],
                   "generation": poll["generation"], "version": FEATURE_VERSION, "original": original_pin,
                   "interval_start": "2025-11-28T14:30:00Z", "interval_end": "2025-11-28T15:30:00Z",
                   "published_at": "2025-11-28T15:30:01Z", "decided_at": "2025-11-28T15:30:02Z",
                   "atr": "1", "flags": dict.fromkeys(FEATURES, True)}
        feature_pin = self.add("experimental_feature", encode(feature).encode())
        proof = {"profile": PROFILE, "permit": digest(permit), "original": original_pin,
                 "feature_artifact": feature_pin, "feature": digest(derive_feature(feature, feature_pin, "AAPL", permit)),
                 "quote_witness": witness}
        with db(self.case.supervisor, True) as c:
            append(c, PERMIT, digest(permit), {"body": permit, "pin": permit_pin})
            append(c, ATTEMPT, digest([PROFILE, permit["account"], permit["session"]]),
                   {"client_order_id": "experimental-fixture-order", "permit": digest(permit)})
            c.execute("""INSERT INTO intents(id,lot,symbol,strategy,side,qty,stop_gap,state,created)
                       VALUES ('experimental-fixture-order','fixture-lot','AAPL',?,'buy','.01','2',
                               'submission_unknown','2025-11-28T15:30:42Z')""", (digest(spec),))
            c.execute("INSERT INTO execution_limits VALUES (?,?,?,?,?)",
                      ("experimental-fixture-order", "fixture-account", "fixture-asset", encode(proof), "100"))
        self.pins.pop(original_pin)
        with self.assertRaisesRegex(ValueError, "experimental_source"):
            self.seal(self.plan())
        self.pins[original_pin] = "experimental_source"
        pin = self.seal(self.plan())
        self.assertEqual(archive.load_archive(self.terminal, pin)["state"]["experimental_permits"],
                         {"attempts": 1, "revocations": 0})

    def test_plan_requires_original_pins_and_an_exclusive_collector_boundary(self):
        no_source = next(pin for pin, kind in self.pins.items() if kind == "replay_source")
        plan = self.plan()
        with self.feed.collector.open(), self.assertRaises(BlockingIOError):
            self.seal(plan)
        self.pins.pop(no_source)
        with self.assertRaisesRegex(ValueError, "replay_source"):
            self.seal(self.plan())
        self.assertFalse(self.terminal.exists())
        self.case.assert_blocked()

    def test_prefix_with_missing_early_learning_receipt_is_refused(self):
        experiment = self.experiment
        with db(self.case.research, True) as c:
            terminal = checkpoint(c, experiment)
            self.assertGreater(terminal, 1)
            c.execute("DROP TRIGGER experiment_no_DELETE")
            removed = c.execute("DELETE FROM experiment_records WHERE kind=? AND id=?",
                                (RECEIPT, f"{experiment}/{1:020d}"))
            self.assertEqual(removed.rowcount, 1)
            self.assertEqual(checkpoint(c, experiment), terminal)
        with self.assertRaisesRegex(ValueError, "unregistered adaptive_episode_receipt"):
            self.seal(self.plan())
        self.assertFalse(self.terminal.exists())
        self.case.assert_blocked()

    @unittest.skipUnless(shutil.which("rclone"), "rclone required for disposable encrypted transport")
    def test_local_encrypted_roundtrip_does_not_admit_writes(self):
        pin = self.seal(self.plan())
        secret = subprocess.check_output(["rclone", "obscure", "temporary-test-fixture"], text=True).strip()
        config = self.root / "rclone.conf"
        remote = self.root / "encrypted"
        config.write_text(f"[test]\ntype = crypt\nremote = {remote}\npassword = {secret}\n")
        config.chmod(0o600)
        transport.send(self.terminal, "test:fixture", config, pin)
        received = self.root / "received"
        transport.fetch("test:fixture", config, self.terminal.name, received, pin)
        self.assertEqual(digest_file(received / "manifest.json"), pin)
        archive.restore_isolated(self.case.control, received, self.root / "isolated", pin)
        self.case.assert_blocked()
