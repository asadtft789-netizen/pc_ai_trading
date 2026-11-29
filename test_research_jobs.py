import os
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from paper_store import db, get, init
from research_admission import reserve_lanes
from research_jobs import (
    WorkerBusy, candidate_slot, close_candidate, heavy_worker, install_jobs, job_record, register_job,
    reserve_candidate, run_next, terminal_records,
)


class JobTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = init(Path(temp.name) / "paper.sqlite")
        with db(self.path, True) as c:
            install_jobs(c)
        self.now = time.time()
        self.clock = lambda: self.now

    def add(self, name, *, priority=0, batch="dev", seconds=85):
        with db(self.path, True) as c:
            return register_job(c, name, {"candidate": name}, batch=batch, lane=1, priority=priority,
                                deadline=self.now + seconds, now=self.now)

    def work(self, fn, batch=None):
        return run_next(self.path, fn, clock=self.clock, batch=batch)

    def test_registration_and_budget_share_one_transaction(self):
        for _ in range(19):
            self.assertTrue(reserve_lanes(self.path, 5))
        with ThreadPoolExecutor(4) as pool:
            self.assertTrue(all(pool.map(self.add, ["same"] * 8)))
        self.assertTrue(all(self.add(str(i)) for i in range(4)))
        self.assertFalse(self.add("over"))
        self.assertFalse(reserve_lanes(self.path, 1))
        self.assertTrue(self.add("same", seconds=500))
        with db(self.path, True) as c:
            self.assertEqual(job_record(c, "same")["deadline"], self.now + 85)
            day = datetime.fromtimestamp(self.now, timezone.utc).date().isoformat()
            self.assertEqual(get(c, "development_reserved/" + day), "100")
            with self.assertRaisesRegex(ValueError, "collision"):
                register_job(c, "same", {"candidate": "changed"}, batch="dev", lane=1,
                             priority=0, deadline=self.now + 4)
            self.assertIsNone(job_record(c, "over"))

    def test_issued_slots_charge_before_proposal_and_survive_interruption(self):
        def reserve(slot):
            with db(self.path, True) as c:
                return reserve_candidate(c, slot, now=self.now, deadline=self.now + 5)
        with ThreadPoolExecutor(4) as pool:
            self.assertEqual(sum(pool.map(reserve, ["same"] * 8)), 1)
        for name in ("invalid", "duplicate", "crashed", "unavailable"):
            self.assertTrue(reserve(name))
        with db(self.path, True) as c:
            for disposition in ("invalid", "duplicate", "unavailable"):
                close_candidate(c, disposition, disposition)
                close_candidate(c, disposition, disposition)
                self.assertFalse(reserve_candidate(c, disposition, now=self.now))
            self.assertTrue(register_job(c, "request", {}, batch="b", lane=4, priority=1,
                                         now=self.now, deadline=self.now+200, slot_id="same"))
            self.assertTrue(register_job(c, "request", {}, batch="b", lane=4, priority=1,
                                         now=self.now, deadline=self.now+200, slot_id="same"))
            self.assertEqual(job_record(c, "request")["deadline"], self.now + 5)
            with self.assertRaisesRegex(ValueError, "spent"):
                register_job(c, "identity2", {}, batch="b", lane=4, priority=1, now=self.now,
                             deadline=self.now+90, slot_id="same")
            day = datetime.fromtimestamp(self.now, timezone.utc).date().isoformat()
            self.assertEqual(get(c, "development_reserved/" + day), "5")
        self.now += 6
        self.assertIsNone(self.work(lambda req: {}))
        with db(self.path, True) as c:
            crash = candidate_slot(c, "crashed")
            self.assertEqual((crash["state"], crash["reason"]), ("expired", "proposal_deadline"))
            self.assertFalse(reserve_candidate(c, "crashed", now=self.now))
            self.assertFalse(register_job(c, "late", {}, batch="b", lane=0, priority=1,
                                         deadline=self.now+90, slot_id="crashed"))

    def test_priorities_retries_and_isolated_failure_receipts(self):
        self.add("low")
        self.add("broken", priority=10)
        self.add("outage", priority=4)
        def evaluate(request):
            if request["candidate"] == "broken":
                raise ValueError("mock provider text must never be retained in job diagnostics")
            if request["candidate"] == "outage":
                raise ConnectionError("mock network")
            return {"usable": True}
        outputs = [self.work(evaluate) for _ in range(4)]
        self.assertEqual([(r["id"], r["state"], r["attempts"]) for r in outputs],
                         [("broken", "failed", 1), ("outage", "retry", 1),
                          ("outage", "failed", 2), ("low", "completed", 1)])
        self.assertEqual(outputs[0]["reason"], "ValueError")
        self.assertIsNone(self.work(evaluate))
        with db(self.path) as c:
            before = terminal_records(c, limit=1)
            after = terminal_records(c, after=before[0]["terminal_seq"])
            self.assertEqual([r["id"] for r in before + after], ["broken", "outage", "low"])
            self.assertEqual(after[-1]["result"], {"usable": True})

    def test_deadlines_before_claim_across_batches_and_after_callback(self):
        self.add("late", batch="old", seconds=2)
        self.add("slow")
        self.now += 5
        def slow(request):
            self.now += 90
            return {"unusable": True}
        output = self.work(slow, batch="dev")
        self.assertEqual((output["state"], output["result"]), ("expired", None))
        with db(self.path) as c:
            late = job_record(c, "late")
            self.assertEqual((late["state"], late["attempts"], late["reason"]), ("expired", 0, "deadline"))
            self.assertEqual(len(terminal_records(c, batch="old")), 1)

    def test_process_dies_while_running_recover_under_lock_once(self):
        self.add("replay")
        source = """import os, sys
from research_jobs import run_next
run_next(sys.argv[1], lambda req: os._exit(17))
"""
        proc = subprocess.run([sys.executable, "-c", source, str(self.path)], timeout=10, check=False)
        self.assertEqual(proc.returncode, 17)
        with db(self.path) as c:
            self.assertEqual(job_record(c, "replay")["state"], "running")
        recovered = self.work(lambda r: {"checked": r["candidate"]})
        self.assertEqual((recovered["state"], recovered["attempts"]), ("completed", 2))
        self.assertIsNone(self.work(lambda r: {"unexpected": True}))
        with db(self.path) as c:
            self.assertEqual([tuple(r) for r in c.execute(
                "SELECT state,reason FROM research_job_events WHERE job='replay' ORDER BY seq")],
                [("queued", None), ("running", None), ("retry", "worker_interrupted"),
                 ("running", None), ("completed", None)])

    def test_two_interruptions_exhaust_retries_without_starving_sibling(self):
        self.add("unlucky", priority=5)
        self.add("healthy")
        def crash(request):
            raise SystemExit
        for _ in range(2):
            with self.assertRaises(SystemExit):
                self.work(crash)
        self.assertEqual(self.work(lambda req: {})["id"], "healthy")
        with db(self.path) as c:
            lost = job_record(c, "unlucky")
            self.assertEqual((lost["state"], lost["attempts"], lost["reason"]),
                             ("failed", 2, "worker_interrupted"))

    def test_legacy_and_durable_evaluation_share_a_process_lock(self):
        self.add("isolated")
        with heavy_worker(self.path):
            with self.assertRaises(WorkerBusy):
                with heavy_worker(self.path):
                    self.fail("duplicate lock")
            proc = subprocess.run([sys.executable, "-c",
                "import sys; from research_jobs import run_next; "
                "assert run_next(sys.argv[1], lambda r: {}) is None", str(self.path)],
                timeout=10, check=False)
            self.assertEqual(proc.returncode, 0)
        with db(self.path) as c:
            self.assertEqual(job_record(c, "isolated")["attempts"], 0)
        self.assertEqual(self.work(lambda r: {})["state"], "completed")

    @unittest.skipUnless(os.name == "posix", "Linux main-thread evaluator alarm")
    def test_oracle_worker_interrupts_overdue_python_callback(self):
        self.add("stalled", seconds=0.25)
        returned = []
        def stalled(request):
            time.sleep(3)
            returned.append(request)
            return {"late": True}
        record = run_next(self.path, stalled)
        self.assertEqual((record["state"], record["result"]), ("expired", None))
        self.assertEqual(returned, [])
