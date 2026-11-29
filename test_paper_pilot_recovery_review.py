"""Independent recovery check for same-generation research debits and risk latches."""
from datetime import datetime, timezone
import unittest

import recovery_cutover as recovery
from experiment_store import needed
from paper_store import db, get, put
from research_jobs import candidate_slot, install_jobs, register_job, reserve_candidate
import test_recovery_cutover as fixtures


class PilotRecoveryReview(unittest.TestCase):
    def test_same_generation_stale_snapshot_cannot_erase_risk_and_pending_research(self):
        fixture = fixtures.RecoveryCutover()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        with db(fixture.research, True) as c:
            install_jobs(c)
        fixture.expected = recovery.inspect(fixture.stores, fixture.supervisor)["schemas"]
        fixture.stale = fixture.root / "stale-with-job-schema"
        fixture.stale_pin = recovery.snapshot(fixture.stores, fixture.stale, "a" * 40)

        day = "2025-06-16"
        current = datetime(2025, 6, 16, 14, tzinfo=timezone.utc).timestamp()
        with db(fixture.research, True) as c:
            self.assertTrue(reserve_candidate(c, "reserved-pilot-fixture", now=current))
            self.assertTrue(reserve_candidate(c, "queued-pilot-fixture", now=current))
            self.assertTrue(register_job(c, "job-pilot-fixture", {"fixture": "frozen speculative test"},
                                         batch="pilot-recovery-fixture", lane=2, priority=0,
                                         now=current, deadline=current + 45, slot_id="queued-pilot-fixture"))
        with db(fixture.supervisor, True) as c:
            put(c, "allocated_drawdown_halt", "YES")
            put(c, "daily_halt_utc", day)
        with db(fixture.stale / "supervisor.sqlite") as c:
            self.assertIsNone(get(c, "allocated_drawdown_halt"))
            self.assertEqual(get(c, "writer_generation"), "1")

        # Use the real stopped-authority seal including a later holdout debit.
        pin = fixture.later_authority()
        fixture.assert_blocked()
        with self.assertRaisesRegex(ValueError, "no matching terminal seal"):
            recovery.prepare(fixture.control, fixture.stale, fixture.stale, fixture.stale_pin,
                             fixture.stage, fixture.expected)
        fixture.assert_blocked()
        fixture.prepare(pin)
        fixture.move_originals()
        recovery.install(fixture.control, fixture.stores, fixture.expected)
        fixture.assert_blocked()
        with self.assertRaisesRegex(ValueError, "required recovery generation"):
            recovery.finish(fixture.control, fixture.stores, fixture.expected)
        fixture.completed_fence_advance()
        recovery.finish(fixture.control, fixture.stores, fixture.expected)
        recovery.admit(fixture.control, 2)

        with db(fixture.supervisor) as c:
            self.assertEqual(get(c, "writer_generation"), "2")
            self.assertEqual(get(c, "allocated_drawdown_halt"), "YES")
            self.assertEqual(get(c, "daily_halt_utc"), day)
        with db(fixture.research, True) as c:
            self.assertEqual(get(c, "development_reserved/" + day), "2")
            self.assertEqual(candidate_slot(c, "reserved-pilot-fixture")["state"], "reserved")
            self.assertEqual(candidate_slot(c, "queued-pilot-fixture")["job"], "job-pilot-fixture")
            self.assertFalse(reserve_candidate(c, "reserved-pilot-fixture", now=current + 1))
            self.assertEqual(needed(c, "budget", "2025/1")["campaign"], fixture.campaign)
            self.assertEqual(c.execute("SELECT count(*) FROM experiment_records WHERE kind='consumption'").fetchone()[0], 30)
