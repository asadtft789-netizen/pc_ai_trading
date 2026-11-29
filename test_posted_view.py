import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from dashboard.posted_view import publish, publish_research, read
from operational import status, write_status
from paper_store import db, init, now, put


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
                with db(source, True) as connection:
                    put(connection, "research_heartbeat", now())
                    put(connection, "learning_progress", '{"missing_batch":3}')
                    put(connection, "learning_consumed_seq", "12")
                publish_research(source, research, revision, "confirmed")
                source.unlink()  # API reads only the posted projections.
                report = read(packet, "health")
                self.assertEqual(report["marked_allocated_equity"], "10.00000000000000001")
                self.assertEqual(report["research_liveness"], "current")
                self.assertEqual(report["routing"]["state"], "unknown")
                self.assertTrue(report["evidence"].startswith("F16_"))
                self.assertEqual(report["learning_sequence"], 12)
                self.assertEqual(report["research_health"], "inputs_unavailable")
                write_status(research, {"format": 1, "revision": revision, "attempt": "old"})
                unknown = read(packet, "health")
                self.assertIsNone(unknown["learning_sequence"])
                self.assertEqual(unknown["learning_progress"], {})
                self.assertEqual(unknown["research_health"], "unknown")
                write_status(root / "status.json", {"state": "blocked", "attempt": "another"})
                with self.assertRaisesRegex(ValueError, "current display projection"):
                    read(packet, "health")

    def test_separate_role_views_and_learning_alert_recovery(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = init(root / "supervisor.sqlite", role="supervisor")
            learner = init(root / "research.sqlite", role="research")
            revision = "b" * 40
            packet, routing, research, backup = (root / name for name in
                                                ("view.json", "routing.json", "research.json", "backup.json"))
            write_status(root / "status.json", {"state": "ready", "attempt": "confirmed"})
            with db(source, True) as connection:
                put(connection, "supervise_heartbeat", now())
                put(connection, "sync_at", now())
                put(connection, "snapshot", "ok")
                connection.execute("INSERT INTO lessons VALUES('hidden','lot','rule','Wrong source',?)", (now(),))
            with db(learner, True) as connection:
                put(connection, "research_heartbeat", now())
                put(connection, "learning_progress", '{"state":"recovery_required","missing_batch":1,"features_unavailable":2}')
                put(connection, "research_consumer/director", '{"state":"retry_pending","failures":1}')
                connection.execute("INSERT INTO lessons VALUES('shown','lot','rule','Research lesson',?)", (now(),))
                connection.execute("INSERT INTO rules VALUES('rule','research rule','momentum','active',?,NULL)", (now(),))
                connection.execute("INSERT INTO watermarks VALUES('SPY',?)", (now(),))
            write_status(backup, {"state": "verified", "verified_at": now(), "offsite": "unconfigured"})
            with patch("recovery_admission.CONTROL", root), patch.dict(os.environ, {
                "PHOENIX_REVISION": revision, "PHOENIX_ROUTING_STATUS_FILE": str(routing),
                "PHOENIX_DASHBOARD_PROJECTION": str(packet), "PHOENIX_RESEARCH_PROJECTION": str(research),
            }):
                publish(source, packet, routing, revision, "confirmed")
                publish_research(learner, research, revision, "confirmed")
                health = read(packet, "health")
                self.assertEqual(health["research_liveness"], "current")
                self.assertEqual(health["learning_progress"]["state"], "recovery_required")
                self.assertEqual(read(packet, "lessons", 1)[0]["lesson"], "Research lesson")
                self.assertIn("research rule", read(packet, "rules")[0]["rule"])
                self.assertEqual(read(packet, "symbols"), ["SPY"])
                self.assertEqual(read(packet, "hourly")[0]["lessons"], 1)
                current = research.read_bytes()
                stale = json.loads(current)
                stale["as_of"] = "2000-01-01T00:00:00+00:00"
                write_status(research, stale)
                with self.assertRaises(ValueError):
                    read(packet, "lessons", 1)
                self.assertEqual(read(packet, "health")["research_liveness"], "unknown")
                self.assertIsNone(read(packet, "hourly")[0]["lessons"])
                research.write_bytes(current)
                self.assertTrue({"research_unhealthy", "learning_inputs_incomplete", "learning_data_damaged",
                                 "research_consumer_unhealthy"} <= set(status(packet, backup)["alerts"]))
                with db(learner, True) as connection:
                    put(connection, "learning_progress", '{"state":"completed"}')
                    put(connection, "research_consumer/director", '{"state":"completed","failures":0}')
                publish_research(learner, research, revision, "confirmed")
                self.assertTrue({"research_unhealthy", "learning_inputs_incomplete", "learning_data_damaged",
                                 "research_consumer_unhealthy"}.isdisjoint(status(packet, backup)["alerts"]))
                publish_research(learner, research, revision, "confirmed",
                                 live={"director": {"state": "store_unavailable", "status_persisted": False},
                                       "tick": {"state": "store_unavailable"}})
                self.assertIn("research_consumer_unhealthy", status(packet, backup)["alerts"])
                self.assertEqual(read(packet, "health")["research_liveness"], "current")
                # A consumer can finish its call and still have rejected provenance.
                with db(learner, True) as connection:
                    put(connection, "research_scope_status", json.dumps({
                        "experimental_replay": {"state": "blocked", "reason": "fixture_pin"},
                        "cross_market_discovery": {"state": "waiting", "reason": "fixture_inputs"},
                    }))
                    put(connection, "research_consumer/experimental_replay", '{"state":"completed"}')
                publish_research(learner, research, revision, "confirmed")
                health = read(packet, "health")
                self.assertEqual(health["research_liveness"], "current")
                self.assertEqual(health["consumer_status"]["experimental_replay"]["state"], "blocked")
                self.assertEqual(health["research_scopes"]["cross_market_discovery"]["state"], "waiting")
                self.assertIn("research_consumer_unhealthy", status(packet, backup)["alerts"])
                publish_research(learner, research, revision, "confirmed", live={
                    "experimental_replay": {"state": "idle"},
                    "cross_market_discovery": {"state": "retry_pending", "failures": 1},
                })
                self.assertEqual(read(packet, "health")["research_health"], "consumer_retry")
