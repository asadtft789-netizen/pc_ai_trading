"""Run against the published Agent 2 runtime overlay and actual Agent 4 modules.

The fake broker, clock, and temporary release override are test inputs.
This file is deliberately outside default discovery until activation is integrated.
"""
from dataclasses import replace
from datetime import datetime, timezone
import json
from unittest import TestCase
from unittest.mock import patch

from campaign_evidence import verify_eligibility
from config import Settings
from executor import StrategyExecutor
from learning_loop import digest
from paper_store import db, get, put
from sqlite_snapshot import copy_verified
import statistical_release
import test_experiment_validation as registry_fixtures
from test_hourly import Fake


class Agent2StatisticalContract(TestCase):
    def setUp(self):
        fixture = registry_fixtures.Tournament()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.path = fixture.path
        self.cid,self.manifest,self.candidate = fixture.verified_fixture()
        self.release = frozenset({digest(self.manifest["protocol"])})
        with patch.object(statistical_release,"RELEASED_PROTOCOLS",self.release):
            report = fixture.finish(self.cid,self.manifest)
        self.certificate = report["certificates"][self.candidate]
        self.routing = {key:value for key,value in self.manifest["routing"].items() if key!="target"}
        self.checked = self.manifest["calendar"][-1][2]+60
        clock = patch("supervisor_activation.now",side_effect=lambda:datetime.fromtimestamp(
            self.checked,timezone.utc).isoformat())
        clock.start()
        self.addCleanup(clock.stop)
        fence = patch("supervisor_fence.fence_root",return_value=self.path.parent/"host-fences")
        fence.start()
        self.addCleanup(fence.stop)
        self.settings = Settings.load()
        self.settings = replace(self.settings,alpaca=replace(self.settings.alpaca,expected_account_id="acct"))
        self.executor = self.new_executor()
        with db(self.path,True) as c:
            put(c,"supervisor_routing",json.dumps(self.routing))

    def new_executor(self):
        executor = StrategyExecutor.for_simulation(self.path,Fake(),self.settings)
        self.addCleanup(executor.close)
        return executor

    def advance(self, certificate=None):
        return self.executor.advance_activation(self.certificate if certificate is None else certificate)

    def state(self):
        with db(self.path) as c:
            return (json.loads(get(c,"supervisor_routing")),json.loads(get(c,"pending_activation","null")),
                    get(c,"activation_consumed_"+self.certificate))

    def schedule_with_fixture_release(self):
        with patch.object(statistical_release,"RELEASED_PROTOCOLS",self.release):
            self.assertTrue(verify_eligibility(
                self.path,self.certificate,candidate=self.candidate,routing=self.manifest["routing"],
                parent=self.manifest["candidates"][self.candidate]["parent"]))
            self.assertEqual(self.advance(),"scheduled")
        self.checked = self.state()[1]["boundary"]

    def test_hold_blocks_at_final_write_after_real_eligibility_and_scheduling(self):
        self.assertEqual(self.advance(),"blocked")
        self.assertEqual(self.state(),(self.routing,None,None))
        self.schedule_with_fixture_release()
        self.assertEqual(self.advance(),"blocked")
        self.assertEqual(self.state(),(self.routing,None,None))

    def test_observation_executor_cannot_schedule_even_with_fixture_eligibility(self):
        observer = StrategyExecutor(self.path,Fake(),self.settings)
        self.addCleanup(observer.close)
        with patch.object(statistical_release,"RELEASED_PROTOCOLS",self.release):
            self.assertEqual(observer.advance_activation(self.certificate),"blocked")
        self.assertEqual(self.state(),(self.routing,None,None))
        with db(self.path) as c:
            self.assertIsNone(get(c,"writer_generation"))

    def test_missing_altered_expired_and_wrong_generation_are_rejected(self):
        with patch.object(statistical_release,"RELEASED_PROTOCOLS",self.release):
            self.assertEqual(self.advance("f"*64),"blocked")
            self.checked -= 61
            self.assertEqual(self.advance(),"blocked")
            self.checked += 61
            self.checked += self.manifest["protocol"]["verification_seconds"]
            self.assertEqual(self.advance(),"blocked")
            self.checked -= self.manifest["protocol"]["verification_seconds"]
            self.assertEqual(self.advance(),"scheduled")
            self.checked = self.state()[1]["boundary"]
            stale = {**self.routing,"generation":self.routing["generation"]+1}
            with db(self.path,True) as c:
                put(c,"supervisor_routing",json.dumps(stale))
            self.assertEqual(self.advance(),"blocked")
            self.assertEqual(self.state(),(stale,None,None))
            with db(self.path,True) as c:
                put(c,"supervisor_routing",json.dumps(self.routing))
                c.execute("DROP TRIGGER experiment_no_update")
                c.execute("UPDATE experiment_records SET body='{}' WHERE kind='decision' AND id=?",
                          (self.cid,))
            self.assertEqual(self.advance(),"blocked")
            self.assertEqual(self.state(),(self.routing,None,None))

    def test_consumption_atomically_fences_reuse_and_host_rejects_old_owner_generation(self):
        self.schedule_with_fixture_release()
        older = copy_verified(self.path,self.path.with_name("older.sqlite"))
        with patch.object(statistical_release,"RELEASED_PROTOCOLS",self.release):
            self.assertEqual(self.advance(),"activated")
            self.assertEqual(self.advance(),"consumed")
        routing,pending,consumed = self.state()
        self.assertEqual(routing["generation"],self.routing["generation"]+1)
        self.assertEqual(routing["global"],self.candidate)
        self.assertIsNone(pending)
        self.assertIsNotNone(consumed)
        self.executor.close()
        fresh = self.new_executor()
        self.assertEqual(fresh.advance_activation(self.certificate),"consumed")
        fresh.close()
        # Restore a previous owner generation at the same path with the host registry intact.
        older.replace(self.path)
        with patch.object(statistical_release,"RELEASED_PROTOCOLS",self.release):
            self.assertEqual(self.new_executor().advance_activation(self.certificate),"blocked")
        self.assertEqual(self.state()[0],self.routing)
        self.assertIsNone(self.state()[2])

    def test_current_predicate_accepts_certificate_with_absent_verification_record_under_test_release(self):
        """Characterize missing bundle validation before the supervisor intake is built."""
        with db(self.path,True) as c:
            c.execute("DROP TRIGGER experiment_no_delete")
            c.execute("DELETE FROM experiment_records WHERE kind='verification' AND id=?",(self.cid,))
        self.assertEqual(self.advance(),"blocked")
        with patch.object(statistical_release,"RELEASED_PROTOCOLS",self.release):
            self.assertEqual(self.advance(),"scheduled")
        self.assertEqual(self.state()[0],self.routing)

    def test_same_owner_generation_snapshot_can_forget_a_consumption_without_coverage_gate(self):
        """A writer epoch alone cannot distinguish commits within that epoch."""
        self.schedule_with_fixture_release()
        earlier = copy_verified(self.path,self.path.with_name("same-generation.sqlite"))
        with patch.object(statistical_release,"RELEASED_PROTOCOLS",self.release):
            self.assertEqual(self.advance(),"activated")
            self.assertEqual(self.advance(),"consumed")
        self.executor.close()
        earlier.replace(self.path)
        with patch.object(statistical_release,"RELEASED_PROTOCOLS",self.release):
            self.assertEqual(self.new_executor().advance_activation(self.certificate),"activated")
