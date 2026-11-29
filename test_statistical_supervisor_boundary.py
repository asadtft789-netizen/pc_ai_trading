"""Independent checks of the exact private supervisor's statistical boundary."""
from contextlib import closing
import sqlite3
from unittest import TestCase
from unittest.mock import patch

import campaign_evidence
from experiment_store import read
from paper_store import db
import test_supervisor_activation


class SupervisorEvidenceBoundary(TestCase):
    def setUp(self):
        self.f = test_supervisor_activation.SupervisorActivation()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def test_missing_verification_is_refused_after_successful_private_admission(self):
        f = self.f
        f.approve()
        with f.release():
            self.assertEqual(f.e.admit_activation_evidence(f.cid),"admitted")
            self.assertEqual(f.e.advance_activation(f.cid),"scheduled")
            with db(f.e.path,True) as c:
                c.execute("DROP TRIGGER experiment_no_delete")
                c.execute("DELETE FROM experiment_records WHERE kind='verification'")
            f.checked = f.boundary
            self.assertEqual(f.e.advance_activation(f.cid),"blocked")
        f.unchanged()

    def test_verification_reads_uncommitted_bundle_in_fenced_transaction_under_real_contention(self):
        f = self.f
        f.approve()
        seen = []
        def verify(path, cert, **kwargs):
            # An independent SQLite connection cannot see the uncommitted
            # admission and cannot acquire another write lock.
            with closing(sqlite3.connect(path,timeout=0,isolation_level=None)) as other:
                row = other.execute("SELECT id FROM experiment_records WHERE kind='certificate' AND id=?",
                                    (cert,)).fetchone()
                self.assertIsNone(row)
                with self.assertRaises(sqlite3.OperationalError) as blocked:
                    other.execute("BEGIN IMMEDIATE")
                self.assertEqual(blocked.exception.sqlite_errorcode,sqlite3.SQLITE_BUSY)
            with db(path) as borrowed:
                self.assertIsNotNone(read(borrowed,"certificate",cert))
            seen.append(cert)
            return campaign_evidence.verify_eligibility(path,cert,**kwargs)
        with f.release(), patch("supervisor_activation.verify_eligibility",side_effect=verify):
            self.assertEqual(f.e.admit_activation_evidence(f.cid),"admitted")
        self.assertEqual(seen,[f.cid])
        f.unchanged()
