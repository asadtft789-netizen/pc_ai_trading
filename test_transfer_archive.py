"""Compare retained transfer publications with real committed transfer receipts."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import execution_transfer as transport
from learning_loop import digest
from paper_store import db, get
import recovery_cutover as recovery
import test_recovery_cutover as fixtures
import transfer_archive
from transfer_service import configured_research


class TransferArchiveTests(unittest.TestCase):
    def setUp(self):
        self.case = fixtures.RecoveryCutover()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.source = self.case.supervisor
        self.receiver = self.case.research
        with db(self.source) as c:
            source_id = get(c, "operational_store_id")
        with db(self.receiver) as c:
            destination_id = get(c, "operational_store_id")
        self.channel = transport.Channel("execution_fact", source_id, destination_id,
                                         self.case.account, "a" * 64, 1, 0, b"1" * 32)
        self.at = "2025-11-28T15:30:00+00:00"
        self.wire = self.case.root / "transfer"
        self.provision()

    def provision(self):
        self.wire.mkdir(mode=0o750)
        for name in transfer_archive.MAILBOX:
            folder = self.wire / name
            folder.mkdir(mode=0o750)
            folder.chmod(0o2750)

    def send_and_receive(self):
        with db(self.source, True) as c:
            packet = transport.stage(c, self.channel, fact=digest("fixture"),
                                     event_at=self.at, published_at=self.at,
                                     routing_generation=0, payload={"price": "1.0000000001"})
        transport.publish(self.wire / "execution-facts", packet, mode=0o640)
        with db(self.receiver, True) as c:
            ack = transport.receive(c, self.channel, packet, lambda *_: None, checked_at=self.at)
        # Interrupt before recording the acknowledgment on the sender. Both
        # committed sides and the published acknowledgment must survive.
        target = transport.publish(self.wire / "execution-acks", ack, mode=0o640)
        # Model native publication interrupted after link and a second,
        # unfinished publication interrupted before link.
        os.link(target, target.parent / ".pending-afterabc")
        pending = target.parent / ".pending-before02"
        pending.write_text("partial unpublished bytes")
        pending.chmod(0o600)
        return packet, ack

    def test_cutover_retains_publications_and_rejects_uncovered_bytes(self):
        packet, ack = self.send_and_receive()
        case = self.case
        recovery.begin(case.control, case.stores)
        pin = recovery.seal_terminal(case.control, case.stores, case.authority, "a" * 40)
        manifest = recovery.load_bundle(case.authority, pin)
        self.assertEqual(len(manifest["transfers"]), 2)
        recovery.prepare(case.control, case.stale, case.authority, pin, case.stage, case.expected)
        kept = case.move_originals()
        self.wire.rename(kept / "transfer")
        self.provision()
        recovery.install(case.control, case.stores, case.expected)
        case.completed_fence_advance()
        recovery.finish(case.control, case.stores, case.expected)
        with db(self.receiver) as c:
            identity = f"{self.channel.identity}/00000000000000000001"
            saved = c.execute("SELECT body FROM experiment_records WHERE kind='transfer_inbox' AND id=?",
                              (identity,)).fetchone()
            self.assertEqual(json.loads(saved[0])["ack"], ack)
        retained = transfer_archive.inventory(self.wire)
        self.assertIn(transport.canonical(packet), retained.values())
        self.assertIn(transport.canonical(ack), retained.values())
        forged = {**packet, "mac": "0" * 64}
        transport.publish(self.wire / "execution-facts", forged, mode=0o640)
        recovery.begin(case.control, case.stores)
        with self.assertRaisesRegex(ValueError, "not covered by its receipt"):
            recovery.seal_terminal(case.control, case.stores, case.root / "refused", "a" * 40)
        self.assertEqual(recovery.status(case.control)["state"], "blocked")

    def test_provisioned_keys_must_be_separate_and_binding_round_trips(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "transfer.json"
            fields = self.channel.binding()
            fields.pop("version")
            fields["key"] = self.channel.key.hex()
            reverse = {**fields, "kind": "decision", "source": fields["destination"],
                       "destination": fields["source"]}
            config = {"decisions": reverse, "execution": fields, "decision_out": str(self.wire / "decisions"),
                      "decision_ack_in": str(self.wire / "decision-acks"),
                      "execution_in": str(self.wire / "execution-facts"),
                      "execution_ack_out": str(self.wire / "execution-acks")}
            with patch.dict(os.environ, {"PHOENIX_RESEARCH_TRANSFER_CONFIG": str(path)}):
                path.write_text(json.dumps(config))
                path.chmod(0o640)
                with self.assertRaisesRegex(ValueError, "invalid transfer file"):
                    configured_research()
                path.chmod(0o600)
                with self.assertRaisesRegex(ValueError, "mismatched research mailbox channels"):
                    configured_research()
                reverse["key"] = (b"2" * 32).hex()
                path.write_text(json.dumps(config))
                self.assertEqual(configured_research().execution.identity, self.channel.identity)
