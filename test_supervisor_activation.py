"""Activation consumes Agent 4 evidence under the account fence."""
import json
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from paper_store import db, get, put
import test_hourly as fixtures


class SupervisorActivation(unittest.TestCase):
    def setUp(self):
        f = fixtures.Hourly()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.e = f.e
        self.cid = 'a' * 64
        self.route = {'global': None, 'generation': 0, 'scopes': {'trend_up': None}}
        self.cert = {'type': 'EvidenceCertificate/v1', 'scope': 'equity',
                     'evidence_class': 'prospective_shadow', 'status': 'eligible', 'reasons': [],
                     'endpoint': 1767362400, 'candidate': 'b' * 64,
                     'protocol': {'verification_seconds': 172800},
                     'routing': dict(self.route, target='trend_up')}
        self.release = Mock(return_value=True)
        self.verify = Mock(return_value=True)
        self.needed = Mock(return_value=self.cert)
        modules = patch.dict(sys.modules, {
            'campaign_evidence': SimpleNamespace(verify_eligibility=self.verify),
            'campaign_registry': SimpleNamespace(REGIMES={'trend_up', 'unknown'}),
            'experiment_store': SimpleNamespace(needed=self.needed),
            'statistical_release': SimpleNamespace(released=self.release),
        })
        modules.start()
        self.addCleanup(modules.stop)
        self.clock = Mock(return_value='2026-01-02T15:00:00+00:00')
        clock = patch('supervisor_activation.now', self.clock)
        clock.start()
        self.addCleanup(clock.stop)
        with db(self.e.path, True) as c:
            put(c, 'supervisor_routing', json.dumps(self.route))

    def advance(self):
        return self.e.advance_activation(self.cid)

    def test_held_missing_stale_and_mismatched_evidence(self):
        self.release.return_value = False
        self.assertEqual(self.advance(), 'blocked')
        self.verify.assert_not_called()
        self.release.return_value = True
        self.needed.side_effect = ValueError('missing')
        self.assertEqual(self.advance(), 'blocked')
        self.needed.side_effect = None
        original = self.cert['endpoint']
        self.cert['endpoint'] -= 200000
        self.assertEqual(self.advance(), 'blocked')
        self.cert['endpoint'] = original
        self.verify.return_value = False
        self.assertEqual(self.advance(), 'blocked')

    def test_boundary_verification_and_one_time_consumption(self):
        self.cert['protocol']['verification_seconds'] = 400000
        self.assertEqual(self.advance(), 'scheduled')
        self.assertEqual(self.advance(), 'scheduled')
        self.clock.return_value = '2026-01-05T14:30:06+00:00'
        self.assertEqual(self.advance(), 'activated')
        self.assertEqual(self.advance(), 'consumed')
        self.verify.assert_called_with(self.e.path, self.cid, candidate='b' * 64,
                                       routing=dict(self.route, target='trend_up'), parent=None)
        with db(self.e.path) as c:
            self.assertEqual(json.loads(get(c, 'supervisor_routing'))['scopes'], {'trend_up': 'b' * 64})
            self.assertEqual(c.execute('select count(*) from intents').fetchone()[0], 0)

    def test_release_hold_rechecked_at_boundary(self):
        self.cert['protocol']['verification_seconds'] = 400000
        self.assertEqual(self.advance(), 'scheduled')
        self.clock.return_value = '2026-01-05T14:30:06+00:00'
        self.release.return_value = False
        self.assertEqual(self.advance(), 'blocked')
        with db(self.e.path) as c:
            self.assertEqual(json.loads(get(c, 'supervisor_routing')), self.route)
