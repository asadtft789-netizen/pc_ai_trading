"""Executable characterizations. A passing characterization reproduces an open gap."""
from contextlib import closing
import json
import os
import sqlite3
from unittest import TestCase
from unittest.mock import patch

from learning_loop import Ledger
from paper_store import db, get, put
from recovery_admission import require_installed_writer
from recovery_cutover import file_identities, open_lease, record
from research_consumers import run_consumer, sqlite_contended
from sqlite_snapshot import copy_verified
import test_recovery_cutover as recovery_fixtures


class PendingWriterBoundaries(TestCase):
    def setUp(self):
        self.f = recovery_fixtures.RecoveryCutover()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.path = self.f.research

    def test_sidecar_replacement_and_stale_handle_bypass_current_admission(self):
        """The explicit admission check refuses a write the sidecar can still perform."""
        f = self.f
        sidecar = f.stores["learning_loop.sqlite"]
        replacement = copy_verified(sidecar,f.root/"unexpected.sqlite")
        gate = {"state":"ready","attempt":"fixture-attempt","generation":1,
                "files":file_identities(f.stores)}
        record(f.control,gate)
        with (patch("recovery_admission.PRIVATE",(self.path.parent,)),
              patch("recovery_admission.CONTROL",f.control), open_lease(f.control,exclusive=False) as lock,
              patch.dict(os.environ,PHOENIX_RECOVERY_LEASE_FD=str(lock.fileno()),
                         PHOENIX_RECOVERY_ATTEMPT=gate["attempt"],PHOENIX_RECOVERY_GENERATION="1")):
            # A lifetime lease normally prevents managed cutover. Simulate an
            # unexpected external file replacement, then an invalidated attempt.
            replacement.replace(sidecar)
            with self.assertRaises(PermissionError):
                require_installed_writer(sidecar)
            with closing(Ledger(sidecar)) as journal:
                journal.note("replaced","process_fault",{"fixture":True})
                restored_gate = {**gate,"attempt":"new-attempt","generation":2,
                                 "files":file_identities(f.stores)}
                record(f.control,restored_gate)
                with self.assertRaises(PermissionError), db(self.path,True):
                    self.fail("stale operational writer admitted")
                journal.note("stale-handle","process_fault",{"fixture":True})
                self.assertTrue(journal._get("note:replaced"))
                self.assertTrue(journal._get("note:stale-handle"))

    def test_operational_file_replacement_is_rejected_by_installed_admission(self):
        f = self.f
        replacement = copy_verified(self.path,f.root/"other-operational.sqlite")
        gate = {"state":"ready","attempt":"fixture-attempt","generation":1,
                "files":file_identities(f.stores)}
        record(f.control,gate)
        with (patch("recovery_admission.PRIVATE",(self.path.parent,)),
              patch("recovery_admission.CONTROL",f.control), open_lease(f.control,exclusive=False) as lock,
              patch.dict(os.environ,PHOENIX_RECOVERY_LEASE_FD=str(lock.fileno()),
                         PHOENIX_RECOVERY_ATTEMPT=gate["attempt"],PHOENIX_RECOVERY_GENERATION="1")):
            with db(self.path,True):
                pass
            replacement.replace(self.path)
            with self.assertRaises(PermissionError), db(self.path,True):
                self.fail("unexpected operational inode was admitted")

    def test_retry_checkpoint_contends_against_the_same_real_sqlite_writer(self):
        """BUSY status cannot persist while another writer holds the same ledger."""
        connect = sqlite3.connect
        def no_wait(*args,**kwargs):
            return connect(*args,**{**kwargs,"timeout":0})
        seen = []
        def contested_consumer():
            try:
                with db(self.path,True):
                    self.fail("expected competing write lock")
            except sqlite3.OperationalError as error:
                seen.append(sqlite_contended(error))
                raise
        with closing(connect(self.path)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            with patch("paper_store.sqlite3.connect",side_effect=no_wait),                     self.assertRaises(sqlite3.OperationalError) as failure:
                run_consumer(self.path,"expiry-fixture",contested_consumer,clock=lambda:100.)
            self.assertTrue(sqlite_contended(failure.exception))
            self.assertEqual(seen,[True])
            writer.rollback()
        with db(self.path) as c:
            self.assertEqual(json.loads(get(c,"research_consumer/expiry-fixture","{}")),{})


    def test_invalid_research_projection_can_leave_supervisor_learning_detail_visible(self):
        """A fresh supervisor packet can supply stale detail when research is unavailable."""
        from dashboard.posted_view import publish, publish_research, read
        from operational import write_status

        f = self.f
        old = {"state":"legacy fixture"}
        current = {"state":"current research"}
        with db(f.supervisor,True) as c:
            put(c,"learning_progress",json.dumps(old))
        with db(f.research,True) as c:
            put(c,"learning_progress",json.dumps(current))
            put(c,"learning_consumed_seq",5)
        packet, routing, research = (f.root/name for name in ("posted.json","route.json","research.json"))
        revision = "b"*40
        write_status(f.control/"status.json",{"state":"ready","attempt":"accepted"})
        with (patch("recovery_admission.CONTROL",f.control), patch.dict(os.environ,
               PHOENIX_REVISION=revision,PHOENIX_RESEARCH_PROJECTION=str(research),
               PHOENIX_ROUTING_STATUS_FILE=str(routing))):
            publish(f.supervisor,packet,routing,revision,"accepted")
            publish_research(f.research,research,revision,"accepted")
            fresh = read(packet,"health")
            self.assertEqual((fresh["learning_sequence"],fresh["learning_progress"]),(5,current))
            publish_research(f.research,research,revision,"rejected")
            stale = read(packet,"health")
            self.assertIsNone(stale["learning_sequence"])
            self.assertEqual(stale["research_liveness"],"unknown")
            self.assertEqual(stale["learning_progress"],old)
