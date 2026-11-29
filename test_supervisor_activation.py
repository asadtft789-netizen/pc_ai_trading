"""Exercise the real campaign, certificate and supervisor code with fake evidence."""
from datetime import datetime, timedelta, timezone
import json
import unittest
from unittest.mock import patch

from experiment_store import needed, read
from learning_loop import digest
from market_time import equity_sessions
from paper_store import db, get, put
from executor import StrategyExecutor
import statistical_release
import test_experiment_validation as evidence
import test_hourly as fixtures


class SupervisorActivation(unittest.TestCase):
    def setUp(self):
        execution = fixtures.Hourly()
        execution.setUp()
        self.addCleanup(execution.doCleanups)
        source = evidence.Tournament()
        source.setUp()
        self.addCleanup(source.doCleanups)
        self.e, self.b, self.s = execution.e, execution.b, execution.s
        campaign, self.manifest, self.candidate = source.verified_fixture()
        self.released = frozenset({digest(self.manifest['protocol'])})
        # Existing registered synthetic exercise. The shipped allowlist stays empty.
        with self.release():
            report = source.finish(campaign, self.manifest)
        self.cid = report['certificates'][self.candidate]
        with db(source.path) as c:
            self.bundle = {
                kind: needed(c, kind, self.cid if kind == 'certificate' else campaign)
                for kind in ('certificate', 'campaign', 'decision', 'verification')
            }
        endpoint = self.manifest['calendar'][-1][2]
        self.checked = datetime.fromtimestamp(endpoint + 121, tz=timezone.utc)
        sessions = equity_sessions(self.checked.date(), self.checked.date() + timedelta(days=8))
        self.boundary = datetime.fromtimestamp(next(s.opened for s in sessions if s.opened > endpoint),
                                                tz=timezone.utc)
        self.e.clock = lambda: self.checked
        self.route = {k: v for k, v in self.manifest['routing'].items() if k != 'target'}
        with db(self.e.path, True) as c:
            put(c, 'supervisor_routing', json.dumps(self.route))
        approved = self.e.path.parent / 'approved-evidence'
        approved.mkdir(mode=0o700)
        self.artifact = approved / (self.cid + '.json')

    def release(self):
        return patch.object(statistical_release, 'RELEASED_PROTOCOLS', self.released)

    def approve(self):
        self.artifact.touch(mode=0o600)
        self.artifact.write_text(json.dumps(self.bundle), encoding='utf-8')

    def unchanged(self):
        with db(self.e.path) as c:
            self.assertEqual(json.loads(get(c, 'supervisor_routing')), self.route)
            self.assertIsNone(get(c, 'activation_consumed_' + self.cid))
            self.assertIsNone(read(c, 'supervisor_activation', self.cid))

    def test_reference_does_not_admit_research_evidence(self):
        with self.release():
            self.assertEqual(self.e.admit_activation_evidence(str(self.artifact)), 'blocked')
            self.assertEqual(self.e.admit_activation_evidence(self.cid), 'blocked')
            self.assertEqual(self.e.advance_activation(self.cid), 'blocked')
            self.artifact.symlink_to(self.e.path)
            self.assertEqual(self.e.admit_activation_evidence(self.cid), 'blocked')
            self.artifact.unlink()
            self.approve()
            self.artifact.chmod(0o660)
            self.assertEqual(self.e.admit_activation_evidence(self.cid), 'blocked')
        self.unchanged()

    def test_default_f16_blocks_admission_and_pending_consumption(self):
        self.approve()
        self.assertEqual(self.e.admit_activation_evidence(self.cid), 'blocked')
        with db(self.e.path) as c:
            self.assertIsNone(read(c, 'certificate', self.cid))
        with self.release():
            self.assertEqual(self.e.admit_activation_evidence(self.cid), 'admitted')
            self.assertEqual(self.e.advance_activation(self.cid), 'scheduled')
        self.checked = self.boundary
        self.assertEqual(self.e.advance_activation(self.cid), 'blocked')
        self.unchanged()

    def test_corrupt_and_stale_artifacts_rollback_admission(self):
        old = self.bundle['verification']['safety']
        self.bundle['verification']['safety'] = {'passed': True, 'artifact': '0' * 64}
        self.approve()
        with self.release():
            self.assertEqual(self.e.admit_activation_evidence(self.cid), 'blocked')
            self.bundle['verification']['safety'] = old
            self.approve()
            self.checked += timedelta(days=2)
            self.assertEqual(self.e.admit_activation_evidence(self.cid), 'blocked')
        with db(self.e.path) as c:
            self.assertIsNone(read(c, 'certificate', self.cid))
        self.unchanged()

    def test_activation_commit_rolls_back_on_crash_and_is_consumed_once(self):
        self.approve()
        with self.release():
            self.assertEqual(self.e.admit_activation_evidence(self.cid), 'admitted')
            self.assertEqual(self.e.advance_activation(self.cid), 'scheduled')
            self.checked = self.boundary
            with patch('supervisor_activation.append', side_effect=SystemExit('injected crash')):
                with self.assertRaises(SystemExit):
                    self.e.advance_activation(self.cid)
            self.unchanged()
            self.assertEqual(self.e.advance_activation(self.cid), 'activated')
            self.assertEqual(self.e.advance_activation(self.cid), 'consumed')
        with db(self.e.path) as c:
            event = needed(c, 'supervisor_activation', self.cid)
            self.assertEqual(event['routing']['generation'], self.route['generation'] + 1)
            self.assertEqual(event['routing']['global'], self.candidate)
            self.assertEqual(event['writer_generation'], get(c, 'writer_generation'))
            self.assertEqual(c.execute('select count(*) from intents').fetchone()[0], 0)

    def test_competing_and_former_supervisor_cannot_commit_pending_route(self):
        self.approve()
        successor = StrategyExecutor.for_simulation(self.e.path, self.b, self.s, clock=lambda: self.checked)
        self.addCleanup(successor.close)
        with self.release():
            self.assertEqual(self.e.admit_activation_evidence(self.cid), 'admitted')
            self.assertEqual(self.e.advance_activation(self.cid), 'scheduled')
            self.checked = self.boundary
            self.assertEqual(successor.advance_activation(self.cid), 'blocked')
            self.e.close()
            self.assertEqual(successor.advance_activation(self.cid), 'stale')
            self.assertEqual(self.e.advance_activation(self.cid), 'blocked')
        self.unchanged()

    def test_changed_route_generation_rejects_in_flight_certificate(self):
        self.approve()
        with self.release():
            self.assertEqual(self.e.admit_activation_evidence(self.cid), 'admitted')
            self.assertEqual(self.e.advance_activation(self.cid), 'scheduled')
            self.route['generation'] += 1
            with db(self.e.path, True) as c:
                put(c, 'supervisor_routing', json.dumps(self.route))
            self.checked = self.boundary
            self.assertEqual(self.e.advance_activation(self.cid), 'stale')
            self.assertEqual(self.e.advance_activation(self.cid), 'blocked')
        self.unchanged()
