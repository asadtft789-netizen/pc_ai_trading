import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from dashboard.posted_view import publish, publish_research, read
from operational import write_status
from paper_store import init


class PostedViewTests(unittest.TestCase):
    def test_display_uses_public_projections_and_checks_cutover_attempt(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = init(root / "private.sqlite")
            revision = "b" * 40
            packet, routing, research = (root / name for name in ("view.json", "routing.json", "research.json"))
            write_status(root / "status.json", {"state": "ready", "attempt": "confirmed"})
            with patch("recovery_admission.CONTROL", root), patch.dict(os.environ, {
                "PHOENIX_REVISION": revision, "PHOENIX_ROUTING_STATUS_FILE": str(routing),
                "PHOENIX_RESEARCH_PROJECTION": str(research),
            }):
                with patch("dashboard.paper_view.account_metrics", return_value={
                    "marked_allocated_equity": "10.00000000000000001",
                }):
                    publish(source, packet, routing, revision, "confirmed")
                publish_research(source, research, revision, "confirmed")
                source.unlink()  # API reads only the posted projections.
                report = read(packet, "health")
                self.assertEqual(report["marked_allocated_equity"], "10.00000000000000001")
                self.assertEqual(report["research_liveness"], "current")
                self.assertEqual(report["routing"]["state"], "unknown")
                self.assertTrue(report["evidence"].startswith("F16_"))
                write_status(root / "status.json", {"state": "blocked", "attempt": "another"})
                with self.assertRaisesRegex(ValueError, "current display projection"):
                    read(packet, "health")
