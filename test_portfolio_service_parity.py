"""Exercise the accounting read boundary after canceled and late broker receipts."""
from dataclasses import replace
from decimal import Decimal
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from dashboard.paper_view import read_view
from dashboard.posted_view import publish, read
from operational import write_status
from executor import StrategyExecutor
from portfolio_events import MarketFrame
import test_portfolio_parity as parity

D = Decimal


class PortfolioServiceParity(unittest.TestCase):
    def test_partial_cancel_late_fee_and_stale_mark_across_supervisor_restart(self):
        fixture = parity.PortfolioParity()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        at = parity.OPEN + parity.HOUR + parity.SECOND
        entry = parity.decision("AAPL", at - parity.SECOND)
        initial = MarketFrame(at, parity.OPEN, parity.CLOSE, (entry,),
                              (parity.quote("AAPL", at, "99.90", "100"),))
        broker = parity.TapeBroker()
        work = self.enterContext(tempfile.TemporaryDirectory())
        path = Path(work) / "paper.sqlite"
        parity.prepare_store(path)
        parity.publish_decisions(path, [entry])
        self.enterContext(patch("supervisor_fence.fence_root", return_value=Path(work) / "fence"))

        def reconcile(frame):
            broker.advance(frame)
            supervisor = StrategyExecutor.for_simulation(path, broker, fixture.settings, clock=lambda: frame.at)
            try:
                if not broker.submits:
                    self.assertEqual(supervisor.sync_positions(), "entry submitted")
                self.assertTrue(supervisor.reconcile_trades()[1])
            finally:
                supervisor.close()
            return read_view("metrics", path=path)

        first = reconcile(initial)
        self.assertEqual(D(first["reserved_cash"]), D("1.002"))
        intent, = broker.submits
        broker.fill(intent, ".004", "99.8", at.isoformat())
        partial = reconcile(initial)
        self.assertEqual(D(partial["reserved_cash"]), D(".6012"))
        self.assertEqual(D(partial["estimated_fees"]), D(".0008"))
        broker.orders[intent].status = "canceled"
        broker.activity[0]["fee"] = ".003"
        stale_at = at + 11 * parity.SECOND
        stale = reconcile(replace(initial, at=stale_at, decisions=()))
        self.assertEqual(D(stale["reserved_cash"]), D(0))
        self.assertEqual(D(stale["confirmed_fees"]), D(".003"))
        self.assertEqual(D(stale["estimated_fees"]), D(0))
        self.assertIsNone(stale["marked_allocated_equity"])
        current_at = stale_at + parity.SECOND
        current = reconcile(replace(initial, at=current_at, decisions=(),
                                    quotes=(parity.quote("AAPL", current_at, "99.90", "100"),)))
        self.assertEqual(D(current["marked_allocated_equity"]), D("9.9974"))
        self.assertEqual(D(current["unrealized_gross"]), D(".0004"))
        self.assertEqual(len(broker.submits), 1)

        root = Path(work)
        packet, routing = root / "view.json", root / "routing.json"
        revision, attempt = "b" * 40, "fixture"
        write_status(root / "status.json", {"state": "ready", "attempt": attempt})
        publish(path, packet, routing, revision, attempt)
        with patch("recovery_admission.CONTROL", root), patch.dict(os.environ, {"PHOENIX_REVISION": revision}):
            path.unlink()  # The read-only consumer can rely only on the posted payload.
            projection = read(packet, "metrics")
            for field in ("marked_allocated_equity", "reserved_cash", "confirmed_fees",
                          "estimated_fees", "unrealized_gross", "drawdown_halt", "daily_halt"):
                self.assertEqual(projection[field], current[field])
