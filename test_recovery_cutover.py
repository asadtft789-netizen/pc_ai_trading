from contextlib import closing
from datetime import datetime, timezone
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import recovery_cutover as recovery
from recovery_admission import require_installed_writer
from campaign_registry import register
from experiment_store import append, needed
from execution_transfer import Channel, acknowledge, pending, receive, reissue_pending, stage
from historical_validation import inspect_holdout
from learning_loop import Ledger, digest
from learning_runtime import bind_store
from paper_store import db, get, init, now, put
import test_experiment_validation as fixtures


class RecoveryCutover(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for name in ("auth", "research", "fence", "control"):
            (self.root / name).mkdir(mode=0o700)
        self.control = self.root / "control"
        (self.control / "lock").touch()
        self.supervisor = init(self.root / "auth" / "operational.sqlite", role="supervisor")
        self.research = init(self.root / "research" / "research.sqlite", role="research")
        self.registry = self.root / "fence" / "accounts.sqlite"
        self.stores = recovery.live_stores(self.supervisor, self.research, self.registry)
        self.stage = self.root / "restored"
        self.stale = self.root / "stale"
        self.authority = self.root / "authoritative"
        self.account = hashlib.sha256(b"fixture-account").hexdigest()
        with db(self.supervisor, True) as connection:
            for key, value in (("writer_account_hash", self.account),
                               ("writer_ledger_identity", "fixture-ledger"), ("writer_generation", 1)):
                put(connection, key, value)
            connection.execute("INSERT INTO order_transitions VALUES(1,'fake-1','reserved','fixture')")
        with closing(sqlite3.connect(self.registry)) as connection, connection:
            connection.execute("""CREATE TABLE ownership (
                account text primary key, ledger text not null, path text not null,
                generation integer not null, pending integer)""")
            connection.execute("INSERT INTO ownership VALUES(?,?,?,?,NULL)",
                               (self.account, "fixture-ledger", str(self.supervisor), 1))
        with closing(Ledger(self.stores["learning_loop.sqlite"])) as learning:
            bind_store(self.research, learning)
        self.expected = recovery.inspect(self.stores, self.supervisor)["schemas"]
        self.stale_pin = recovery.snapshot(self.stores, self.stale, "a" * 40)

    def later_authority(self):
        history = fixtures.History()
        self.addCleanup(history.doCleanups)
        history.setUp()
        history.path = self.research
        dataset = history.enroll()
        family = {digest(history.candidate): history.candidate}

        def interrupted(*args):
            raise RuntimeError("fixture interruption after consumption")

        result = inspect_holdout(self.research, dataset, history.frame, family, interrupted, None)
        self.assertEqual(result["status"], "inconclusive")
        campaign = fixtures.Tournament()
        self.addCleanup(campaign.doCleanups)
        campaign.setUp()
        campaign.path = self.research
        campaign.kw["dataset"] = dataset
        self.campaign = register(self.research, **campaign.kw)
        self.resume_campaign = campaign.kw
        self.resume_holdout = (dataset, history.frame, {**history.candidate, "specification": "retry family"})
        with db(self.supervisor, True) as connection:
            connection.execute("INSERT INTO order_transitions VALUES(2,'fake-1','reconciled','fixture')")
            put(connection, "activation_consumed_fake-certificate", "fixture")
        approval = self.supervisor.parent / "approved-evidence"
        approval.mkdir(mode=0o700)
        certificate = {"type": "test only"}
        artifact = approval / (digest(certificate) + ".json")
        artifact.write_text(json.dumps({"certificate": certificate}))
        artifact.chmod(0o600)
        recovery.begin(self.control, self.stores)
        return recovery.seal_terminal(self.control, self.stores, self.authority, "a" * 40)

    def prepare(self, pin):
        recovery.prepare(self.control, self.stale, self.authority, pin, self.stage, self.expected)

    def move_originals(self):
        kept = self.root / "preserved"
        kept.mkdir()
        for name, path in self.stores.items():
            path.rename(kept / name)
            for suffix in ("-wal", "-shm", "-journal"):
                sidecar = path.with_name(path.name + suffix)
                if sidecar.exists():
                    sidecar.rename(kept / (name + suffix))
        if (self.supervisor.parent / "approved-evidence").exists():
            (self.supervisor.parent / "approved-evidence").rename(kept / "approved-evidence")
        return kept

    def completed_fence_advance(self):
        with patch("supervisor_fence.fence_root", return_value=self.registry.parent):
            recovery.advance_fence(self.control, self.supervisor, "fixture-account")
            recovery.advance_fence(self.control, self.supervisor, "fixture-account")
    def assert_blocked(self):
        with self.assertRaisesRegex(ValueError, "protected writes blocked"):
            recovery.admit(self.control, 1)

    def test_stale_valid_backup_requires_later_coverage_and_fence(self):
        self.assertEqual(recovery.load_bundle(self.stale, self.stale_pin)["state"]["generation"], 1)
        pin = self.later_authority()
        stale_restored = self.root / "stale-restored"
        recovery.restore_isolated(self.stale, stale_restored, self.stale_pin)
        with db(stale_restored / "research.sqlite") as connection:
            self.assertEqual(connection.execute(
                "SELECT count(*) FROM experiment_records WHERE kind='consumption'").fetchone()[0], 0)
        self.stale = stale_restored
        self.assert_blocked()
        self.prepare(pin)
        self.assert_blocked()
        kept = self.move_originals()
        recovery.install(self.control, self.stores, self.expected)
        with self.assertRaisesRegex(ValueError, "required recovery generation"):
            recovery.finish(self.control, self.stores, self.expected)
        self.completed_fence_advance()
        recovery.finish(self.control, self.stores, self.expected)
        recovery.admit(self.control, 2)
        self.assert_blocked()
        with patch("recovery_admission.PRIVATE", (self.supervisor.parent, self.research.parent)), \
                patch("recovery_admission.CONTROL", self.control):
            with self.assertRaises(PermissionError), db(self.research, True):
                self.fail("managed store accepted an ungated writer")
            with recovery.open_lease(self.control, exclusive=False) as lock:
                env = {"PHOENIX_RECOVERY_LEASE_FD": str(lock.fileno()),
                       "PHOENIX_RECOVERY_ATTEMPT": recovery.status(self.control)["attempt"],
                       "PHOENIX_RECOVERY_GENERATION": "2"}
                with patch.dict(os.environ, env):
                    require_installed_writer(self.research)
                    with db(self.research, True) as connection:
                        put(connection, "recovery_test", "verified")
                    with patch.dict(os.environ, {"PHOENIX_RECOVERY_GENERATION": "1"}), \
                            self.assertRaises(PermissionError):
                        require_installed_writer(self.research)

        with db(self.research) as connection:
            self.assertEqual(connection.execute(
                "SELECT count(*) FROM experiment_records WHERE kind='consumption'").fetchone()[0], 30)
            self.assertEqual(needed(connection, "budget", "2025/1")["campaign"], self.campaign)
        self.assertEqual(register(self.research, **self.resume_campaign), self.campaign)
        dataset, frame, other = self.resume_holdout
        with self.assertRaisesRegex(ValueError, "consumed"):
            inspect_holdout(self.research, dataset, frame, {digest(other): other}, None, None)
        with db(self.supervisor) as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM order_transitions").fetchone()[0], 2)
            self.assertEqual(connection.execute(
                "SELECT v FROM meta WHERE k='activation_consumed_fake-certificate'").fetchone()[0], "fixture")
        self.assertTrue((kept / "supervisor.sqlite").is_file())
        self.assertTrue((self.stale / "supervisor.sqlite").is_file())
        with self.assertRaisesRegex(ValueError, "no installed recovery"):
            recovery.finish(self.control, self.stores, self.expected)
        with recovery.open_lease(self.control, exclusive=False), self.assertRaises(BlockingIOError):
            recovery.begin(self.control, self.stores)
        recovery.begin(self.control, self.stores)
        with self.assertRaises(ValueError):
            recovery.admit(self.control, 2)
        with self.assertRaisesRegex(ValueError, "no matching terminal seal"):
            self.prepare(pin)
        self.assertTrue((self.stage / "manifest.json").is_file())

    def test_terminal_restore_preserves_unacknowledged_and_acknowledged_transfer_facts(self):
        with db(self.supervisor) as c:
            source = get(c, 'operational_store_id')
        with db(self.research) as c:
            destination = get(c, 'operational_store_id')
        initial = Channel('execution_fact', source, destination, self.account, digest('policy'), 1, 0,
                          b'fixture transfer authentication!' * 2)
        sent_at = now()

        def enqueue(channel, n):
            with db(self.supervisor, True) as c:
                return stage(c, channel, fact=digest(n), event_at=sent_at, published_at=now(),
                             routing_generation=7, payload={'test_fact': n})

        def intake(channel, packet):
            with db(self.research, True) as c:
                return receive(c, channel, packet, lambda c, event: append(
                    c, 'fixture_transfer_effect', event['fact'], event['payload']), checked_at=now())

        first, second = enqueue(initial, 1), enqueue(initial, 2)
        committed_ack = intake(initial, first)
        lost_ack = intake(initial, second)
        with db(self.supervisor, True) as c:
            acknowledge(c, initial, committed_ack)
            put(c, 'pending_activation', '{"certificate":"fixture","writer_generation":"1"}')
        pin = self.later_authority()
        self.prepare(pin)
        self.move_originals()
        recovery.install(self.control, self.stores, self.expected)
        self.completed_fence_advance()
        recovery.finish(self.control, self.stores, self.expected)
        successor = replace(initial, owner_generation=2, recovery_generation=2)
        with db(self.supervisor) as c:
            self.assertTrue(get(c, 'activation_consumed_fake-certificate'))
            self.assertIn('writer_generation', get(c, 'pending_activation'))
            self.assertEqual(c.execute("""SELECT count(*) FROM experiment_records
                                          WHERE kind='transfer_ack'""").fetchone()[0], 1)
        with patch.dict(os.environ, {'PHOENIX_RECOVERY_GENERATION': '2'}):
            with self.assertRaisesRegex(ValueError, 'generation'):
                intake(initial, second)
            with db(self.supervisor, True) as c, self.assertRaisesRegex(ValueError, 'fence'):
                acknowledge(c, initial, lost_ack)
            with db(self.supervisor, True) as c:
                reissue_pending(c, successor, published_at=now())
                replayed, = pending(c, successor)
            self.assertEqual(replayed['body']['fact'], second['body']['fact'])
            ack = intake(successor, replayed)
            with db(self.supervisor, True) as c:
                acknowledge(c, successor, ack)
                self.assertEqual(list(pending(c, successor)), [])
        with db(self.research) as c:
            self.assertEqual(c.execute("""SELECT count(*) FROM experiment_records
                                          WHERE kind='fixture_transfer_effect'""").fetchone()[0], 2)

    def test_stopped_read_only_wal_source_can_be_archived(self):
        work = self.root / "read-only"
        work.mkdir()
        source = init(work / "stopped.sqlite", role="research")
        with db(source, True) as connection:
            put(connection, "fixture", "committed")
        work.chmod(0o500)
        try:
            restored = self.root / "captured.sqlite"
            recovery.copy_quiescent(source, restored)
            with db(restored) as connection:
                self.assertEqual(connection.execute("SELECT v FROM meta WHERE k='fixture'").fetchone()[0],
                                 "committed")
        finally:
            work.chmod(0o700)

    def test_scheduled_backup_coexists_with_running_service_lease(self):
        gate = {"state": "ready", "files": recovery.file_identities(self.stores)}
        recovery.record(self.control, gate)
        output = self.root / "backup-status.json"
        with recovery.open_lease(self.control, exclusive=False):
            self.assertEqual(recovery.scheduled(self.control, self.stores, self.root, output, "a" * 40), 0)
        report = json.loads(output.read_text())
        self.assertEqual(report["state"], "verified")
        bundle = recovery.load_bundle(self.root / report["snapshot"], report["manifest_sha256"])
        self.assertEqual(bundle["boundary"], "online")

    def test_retention_only_expires_timer_archives(self):
        for day in range(1, 9):
            path = self.root / f"202511{day:02d}T120000000000Z"
            path.mkdir()
            (path / "manifest.json").write_text('{"format": 2, "boundary": "online"}')
        terminal = self.root / "20251001T120000000000Z"
        terminal.mkdir()
        (terminal / "manifest.json").write_text('{"format": 2}')
        recovery.prune_scheduled(self.root, datetime(2025, 11, 8, 14, tzinfo=timezone.utc))
        self.assertFalse((self.root / "20251101T120000000000Z").exists())
        self.assertTrue((self.root / "20251102T120000000000Z").is_dir())
        self.assertTrue(terminal.is_dir())

    def test_four_store_backup_refuses_uncovered_replay(self):
        from replay_scheduler import BATCH, _state_path
        from research_jobs import install_jobs, register_job

        sidecar = _state_path(self.research)
        sidecar.touch()
        recovery.record(self.control, {"state": "ready", "files": recovery.file_identities(self.stores)})
        output = self.root / "backup-status.json"
        self.assertEqual(recovery.scheduled(self.control, self.stores, self.root, output, "a" * 40), 1)
        self.assertEqual(json.loads(output.read_text())["reason"], "replay_archive_coverage_missing")
        recovery.begin(self.control, self.stores)
        with self.assertRaisesRegex(ValueError, "replay"):
            recovery.seal_terminal(self.control, self.stores, self.authority, "a" * 40)
        self.assertEqual(recovery.status(self.control)["state"], "blocked")
        sidecar.unlink()
        with db(self.research, True) as c:
            install_jobs(c)
            register_job(c, "scheduled-replay", {}, batch=BATCH, lane=0, priority=0, deadline=10, now=0)
        with self.assertRaisesRegex(ValueError, "replay"):
            recovery.seal_terminal(self.control, self.stores, self.authority, "a" * 40)

    def test_online_backup_defers_on_commit_during_common_boundary(self):
        recovery.record(self.control, {"state": "ready", "files": recovery.file_identities(self.stores)})
        copy = recovery.copy_connection
        interrupted = False

        def commit(reader, target, **options):
            nonlocal interrupted
            if not interrupted:
                interrupted = True
                with db(self.supervisor, True) as connection:
                    put(connection, "new_commit", "fixture")
            return copy(reader, target, **options)

        with patch("recovery_cutover.copy_connection", side_effect=commit):
            with self.assertRaisesRegex(ValueError, "changed while pinning"):
                recovery.online_snapshot(self.control, self.stores, self.stage, "a" * 40)
        self.assertFalse(self.stage.exists())

    def test_later_wal_commit_does_not_change_the_pinned_archive(self):
        recovery.record(self.control, {"state": "ready", "files": recovery.file_identities(self.stores)})
        real_copy = recovery.copy_connection

        def after_pin(reader, target, **options):
            if target.name == "supervisor.sqlite":
                with db(self.supervisor, True) as connection:
                    put(connection, "post_pin", "retained live")
            return real_copy(reader, target, **options)

        with patch("recovery_cutover.copy_connection", side_effect=after_pin):
            recovery.online_snapshot(self.control, self.stores, self.stage, "a" * 40)
        with db(self.stage / "supervisor.sqlite") as archived, db(self.supervisor) as live:
            self.assertIsNone(archived.execute("SELECT v FROM meta WHERE k='post_pin'").fetchone())
            self.assertEqual(live.execute("SELECT v FROM meta WHERE k='post_pin'").fetchone()[0], "retained live")

    @unittest.skipUnless(shutil.which("rclone"), "local encrypted transport requires rclone")
    def test_local_encrypted_transport_requires_pin_and_restores_only_in_isolation(self):
        from recovery_transport import fetch, send

        config = self.root / "rclone.conf"
        remote = self.root / "encrypted"
        password = subprocess.check_output(["rclone", "obscure", "disposable-test-only"], text=True).strip()
        config.write_text(f"[fixture]\ntype = crypt\nremote = {remote}\npassword = {password}\n")
        config.chmod(0o600)
        extra = self.stale / "unexpected.txt"
        extra.touch()
        with self.assertRaisesRegex(ValueError, "unexpected transport contents"):
            send(self.stale, "fixture:archive", config, self.stale_pin)
        extra.unlink()
        send(self.stale, "fixture:archive", config, self.stale_pin)
        with self.assertRaisesRegex(ValueError, "coverage pin"):
            fetch("fixture:archive", config, self.stale.name, self.stage, "b" * 64)
        self.assertFalse(self.stage.exists())
        fetch("fixture:archive", config, self.stale.name, self.stage, self.stale_pin)
        self.assertEqual(recovery.load_bundle(self.stage)["state"], recovery.load_bundle(self.stale)["state"])
        self.assertFalse((self.control / "status.json").exists())

    def test_missing_or_corrupted_authoritative_coverage_never_admits(self):
        recovery.begin(self.control, self.stores)
        with self.assertRaisesRegex(ValueError, "coverage pin required"):
            self.prepare(None)
        with self.assertRaisesRegex(ValueError, "no matching terminal seal"):
            self.prepare("b" * 64)
        pin = self.later_authority()
        with self.assertRaisesRegex(ValueError, "no matching terminal seal"):
            self.prepare(self.stale_pin)
        with (self.authority / "research.sqlite").open("ab") as stream:
            stream.write(b"corruption")
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.prepare(pin)
        self.assert_blocked()
        self.assertFalse(self.stage.exists())

    def test_altered_prior_event_or_incompatible_learning_shape_is_refused(self):
        with db(self.supervisor, True) as connection:
            trigger = connection.execute("SELECT sql FROM sqlite_schema WHERE name=?",
                                         ("immutable_order_transitions_UPDATE",)).fetchone()[0]
            connection.execute("DROP TRIGGER immutable_order_transitions_UPDATE")
            connection.execute("UPDATE order_transitions SET state='different' WHERE seq=1")
            connection.execute(trigger)
        pin = self.later_authority()
        with self.assertRaisesRegex(ValueError, "omitted earlier evidence"):
            self.prepare(pin)
        with closing(sqlite3.connect(self.stores["learning_loop.sqlite"])) as connection:
            connection.execute("CREATE TABLE extra_learning_table(x)")
        with self.assertRaisesRegex(ValueError, "exact all-store schema"):
            recovery.compatible(recovery.inspect(self.stores, self.supervisor), self.expected)
        self.assert_blocked()

    def test_terminal_seal_cannot_omit_earlier_learning_history(self):
        learning = self.stores["learning_loop.sqlite"]
        with closing(Ledger(learning)) as ledger:
            ledger.note("retained", "lesson", {"observed": True})
        self.stale = self.root / "with-lesson"
        recovery.snapshot(self.stores, self.stale, "a" * 40)
        with closing(sqlite3.connect(learning)) as connection, connection:
            trigger = connection.execute("SELECT sql FROM sqlite_schema WHERE name='ll_events_DELETE'").fetchone()[0]
            connection.execute("DROP TRIGGER ll_events_DELETE")
            connection.execute("DELETE FROM ll_events WHERE kind='lesson'")
            connection.execute(trigger)
        pin = self.later_authority()
        self.assertEqual(recovery.load_bundle(self.authority, pin)["state"]["learning_sequence"], 0)
        with self.assertRaisesRegex(ValueError, "omitted earlier evidence"):
            self.prepare(pin)
        self.assert_blocked()
        self.assertFalse(self.stage.exists())

    def test_interrupted_install_retries_once_without_overwriting(self):
        pin = self.later_authority()
        self.prepare(pin)
        self.move_originals()
        first = recovery.copy_verified

        def stop_after_first(source, destination):
            if destination == self.research:
                raise InterruptedError("fixture cutover stop")
            return first(source, destination)

        with patch("recovery_cutover.copy_verified", side_effect=stop_after_first):
            with self.assertRaises(InterruptedError):
                recovery.install(self.control, self.stores, self.expected)
        self.assert_blocked()
        result = recovery.digest(self.supervisor)
        recovery.install(self.control, self.stores, self.expected)
        self.assertEqual(result, recovery.digest(self.supervisor))
        with closing(sqlite3.connect(self.registry)) as connection, connection:
            connection.execute("UPDATE ownership SET pending=2 WHERE account=?", (self.account,))
        self.completed_fence_advance()
        with db(self.research, True) as connection:
            put(connection, "unexpected_change", "fixture")
        with self.assertRaisesRegex(ValueError, "live data differs"):
            recovery.finish(self.control, self.stores, self.expected)
        self.assert_blocked()
