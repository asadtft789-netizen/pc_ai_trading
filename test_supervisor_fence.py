"""Exercise the process-lifetime fence across process exit, ledger copies and threads."""
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from paper_order_policy import WriterBusy
from paper_store import db, init, put
from supervisor_fence import SupervisorFence


class SupervisorOwnership(unittest.TestCase):
    def setUp(self):
        state = tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        self.root = Path(state.name)
        self.path = init(self.root / "ledger.sqlite")
        self.locks = self.root / "locks"
        setting = patch("supervisor_fence.fence_root", return_value=self.locks)
        setting.start()
        self.addCleanup(setting.stop)

    def new(self, path=None):
        lease = SupervisorFence(path or self.path, "paper-fixture")
        self.addCleanup(lease.close)
        return lease

    def test_lifetime_fence_and_stale_generation(self):
        first, second = self.new(), self.new()
        with first.operation(), db(self.path) as c:
            self.assertTrue(first.current(c))
        with db(self.path) as c:
            self.assertFalse(first.current(c))
        with self.assertRaises(WriterBusy), second.operation():
            self.fail("second supervisor admitted during idle interval")
        first.close()
        with second.operation():
            self.assertGreater(second.generation, first.generation)
            with db(self.path, True) as c:
                put(c, "writer_generation", first.generation)
                self.assertFalse(second.current(c))
        with self.assertRaises(WriterBusy), second.operation():
            self.fail("stale generation admitted")
        with self.assertRaises(WriterBusy), first.operation():
            self.fail("retired supervisor reactivated")

    def test_competing_ledgers_even_after_first_exit(self):
        first = self.new()
        with first.operation():
            pass
        foreign = self.new(init(self.root / "foreign.sqlite"))
        with self.assertRaises(WriterBusy), foreign.operation():
            self.fail("different ledger permitted a concurrent account writer")
        first.close()
        copied = self.root / "copy.sqlite"
        shutil.copyfile(self.path, copied)
        for substitute in (foreign, self.new(copied)):
            with self.assertRaises(WriterBusy), substitute.operation():
                self.fail("substitute ledger acquired a previously bound account")

    def test_only_operation_thread_and_pinned_account(self):
        lease = self.new()
        result = []
        def probe():
            with db(self.path) as c:
                result.append(lease.current(c))
        with lease.operation():
            thread = threading.Thread(target=probe)
            thread.start()
            thread.join()
        self.assertEqual(result, [False])
        lease.close()
        for account in ("", "paper-other"):
            with self.assertRaises(WriterBusy), SupervisorFence(self.path, account).operation():
                self.fail("unapproved account")

    def test_abrupt_process_exit_releases_os_handle(self):
        script = """
import os, sys
from pathlib import Path
import supervisor_fence
supervisor_fence.fence_root = lambda: Path(sys.argv[2])
lease = supervisor_fence.SupervisorFence(sys.argv[1], 'paper-fixture')
with lease.operation():
    print(lease.generation, flush=True)
    sys.stdin.readline()
    os._exit(72)
"""
        with subprocess.Popen([sys.executable, "-c", script, str(self.path), str(self.locks)],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as child:
            try:
                generation = int(child.stdout.readline())
                contender = self.new()
                with self.assertRaises(WriterBusy), contender.operation():
                    self.fail("second process admitted")
            finally:
                child.communicate("\n", timeout=10)
        self.assertEqual(child.returncode, 72)
        with contender.operation():
            self.assertGreater(contender.generation, generation)

    def test_restart_finishes_interrupted_generation_claim(self):
        first = self.new()
        with first.operation():
            pass
        first.close()
        for update_reached_ledger in (False, True):
            with sqlite3.connect(self.locks / "accounts.sqlite") as registry:
                registry.execute("update ownership set pending=generation+1")
                pending = registry.execute("select pending from ownership").fetchone()[0]
            if update_reached_ledger:
                with db(self.path, True) as c:
                    put(c, "writer_generation", pending)
            replacement = self.new()
            with replacement.operation():
                self.assertEqual(replacement.generation, pending)
            replacement.close()
        with db(self.path, True) as c:
            put(c, "writer_generation", 1)
        with self.assertRaises(WriterBusy), self.new().operation():
            self.fail("restored generation was silently accepted")

    def test_private_dispatch_path_requires_active_current_fence(self):
        import test_hourly as fixtures
        from decimal import Decimal
        from paper_store import key
        from unittest.mock import patch

        fixture = fixtures.Hourly()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        bar = fixture.seed_decision()
        executor = fixture.e
        args = ('AAPL', 'buy', Decimal('.01'), key('lot', 'AAPL', bar),
                's', Decimal(2), bar)
        with patch.dict('os.environ', {'PAPER_ENTRIES_ENABLED': 'YES'}):
            self.assertIsNone(executor._order_locked(*args))
            self.assertEqual(fixture.b.submits, [])
            evidence = fixture.b.entry_evidence

            def revoke(*facts):
                with db(fixture.p, True) as c:
                    if c.execute("select 1 from intents where state='reserved_local'").fetchone():
                        put(c, "writer_generation", executor._fence.generation + 1)
                return evidence(*facts)

            with patch.object(fixture.b, "entry_evidence", side_effect=revoke):
                self.assertIsNone(executor._order(*args))
            with db(fixture.p) as c:
                # The former writer cannot alter the never-dispatched reservation.
                self.assertEqual(c.execute("select state from intents").fetchone()[0], "reserved_local")
            self.assertEqual(fixture.b.submits, [])
