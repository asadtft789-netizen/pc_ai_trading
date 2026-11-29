"""Exercise the real campaign, certificate and supervisor code with fake evidence."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
import os
import json
import unittest
from unittest.mock import patch

from experiment_store import append, needed, read
from evidence_provision import EvidenceTrust, provision
from execution_transfer import Channel, acknowledge, authenticate, pending, policy_id, receive, stage
from portfolio_lineage import _artifacts, retain_runtime_artifacts
from campaign_registry import record_session
from learning_loop import digest
from market_time import equity_sessions
from paper_store import db, get, init, put, stamp
from executor import StrategyExecutor
from hourly_features import FEATURE_VERSION
from paper_order_policy import EntryEvidence
from strategy_worker import FEATURES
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
        self.research = init(source.path, role='research')
        init(self.e.path, role='supervisor')
        runtime = retain_runtime_artifacts(
            source.path, self.e.policy, ['AAPL'], delay_quotes=1, gap_atr=2)
        verifier = {'synthetic_fixture': 'independent evaluator'}
        source.kw['common'].update(runtime, verifier=digest(verifier))
        artifacts = {digest(body): body for body in _artifacts(self.e.policy, ['AAPL'], 1, 2).values()}
        artifacts.update({digest(verifier): verifier, digest(source.model): source.model,
                          digest('verified test artifact'): 'verified test artifact'})
        self.trust = EvidenceTrust(runtime['producer'], digest(verifier), b'P' * 32, b'V' * 32)
        self.e.evidence_trust = self.trust
        campaign, self.manifest, self.candidate = source.start()

        def synthetic_seal(path, identity, day, payload, *, clock):
            raw = ['portfolio-lineage-v1', day, {'synthetic': True}, {'synthetic': True}]
            artifacts[digest(raw)] = raw
            with db(path, True) as c:
                append(c, 'portfolio_input_segment', identity + '/' + day,
                       {'segment': digest(raw), 'panel': digest(payload)})
            return record_session(path, identity, day, payload, clock=clock)

        with patch.object(evidence, 'record_session', side_effect=synthetic_seal):
            panels = source.fill(campaign, self.manifest, self.candidate)
        model = source.model
        effect = self.manifest['common']['minimum_effect']
        impl = self.manifest['protocol']['implementation']
        study = dict(design=digest(model), model=model, family_size=len(self.manifest['family']),
                     effect=effect, bootstrap_seed=self.manifest['seed'], implementation=impl,
                     null_upper=.001, power_lower=.9)
        calibration = digest([model, study['family_size'], effect, study['bootstrap_seed'], impl])
        with db(source.path, True) as c:
            append(c, 'calibration', calibration, study)
        source.checks(campaign, self.manifest, panels, calibration)
        self.released = frozenset({digest(self.manifest['protocol'])})
        # The corpus and temporary release override are synthetic. All registry,
        # adjudication, authentication and activation predicates are real.
        with self.release():
            report = source.finish(campaign, self.manifest)
        self.cid = report['certificates'][self.candidate]
        with db(source.path) as c:
            self.bundle = {
                kind: needed(c, kind, self.cid if kind == 'certificate' else campaign)
                for kind in ('certificate', 'campaign', 'decision', 'verification')
            }
            self.bundle['dependencies'] = dict(
                dataset=needed(c, 'dataset', self.manifest['dataset']), artifacts=artifacts,
                calibration_id=calibration, calibration=study,
                sessions={d: needed(c, 'shadow_session', campaign + '/' + d) for d in panels},
                segments={d: needed(c, 'portfolio_input_segment', campaign + '/' + d) for d in panels})
        self.bundle['binding'] = {'format': 1, 'recovery_generation': 0}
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

    def signed(self):
        statement = {k: v for k, v in self.bundle.items() if k != 'attestations'}
        return {**statement, 'attestations': {
            role: authenticate(self.trust.key(role), 'phoenix-evidence/v1/' + role, statement)
            for role in ('producer', 'verifier')
        }}

    def approve(self):
        provision(self.artifact.parent, self.signed(), self.trust, self.e.policy, recovery_generation=0)

    def install_unverified(self, packet):
        self.artifact.touch(mode=0o600)
        self.artifact.write_text(json.dumps(packet), encoding='utf-8')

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
        self.install_unverified(self.signed())
        with self.release():
            self.assertEqual(self.e.admit_activation_evidence(self.cid), 'blocked')
            self.bundle['verification']['safety'] = old
            self.artifact.unlink()
            self.approve()
            self.checked += timedelta(days=2)
            self.assertEqual(self.e.admit_activation_evidence(self.cid), 'blocked')
        with db(self.e.path) as c:
            self.assertIsNone(read(c, 'certificate', self.cid))
        self.unchanged()

    def test_directory_and_signatures_do_not_replace_closed_dependencies(self):
        with self.release():
            unsigned = self.signed()
            unsigned['attestations']['verifier'] = '0' * 64
            self.install_unverified(unsigned)
            self.assertEqual(self.e.admit_activation_evidence(self.cid), 'blocked')
            day = self.manifest['calendar'][-1][0]
            del self.bundle['dependencies']['sessions'][day]
            with self.assertRaisesRegex(ValueError, 'incomplete'):
                self.approve()
            self.install_unverified(self.signed())
            self.assertEqual(self.e.admit_activation_evidence(self.cid), 'blocked')
        self.unchanged()

    def test_policy_and_recovery_generation_rechecked_in_final_transaction(self):
        self.approve()
        with self.release():
            self.assertEqual(self.e.admit_activation_evidence(self.cid), 'admitted')
            self.assertEqual(self.e.advance_activation(self.cid), 'scheduled')
            with db(self.e.path, True) as c:
                put(c, 'recovery_generation', '1')
            self.checked = self.boundary
            self.assertEqual(self.e.advance_activation(self.cid), 'stale')
            self.assertEqual(self.e.admit_activation_evidence(self.cid), 'blocked')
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
            self.assertEqual(event['routing']['global'], digest(self.manifest['candidates'][self.candidate]['spec']))
            self.assertEqual(event['writer_generation'], get(c, 'writer_generation'))
            self.assertEqual(c.execute('select count(*) from intents').fetchone()[0], 0)

    def test_competing_and_former_supervisor_cannot_commit_pending_route(self):
        self.approve()
        successor = StrategyExecutor.for_simulation(self.e.path, self.b, self.s, clock=lambda: self.checked, evidence_trust=self.trust)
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

    def test_registered_to_routed_decision_and_confirmed_transfer_roundtrip(self):
        self.approve()
        with self.release(), patch.dict(os.environ, {'PAPER_ENTRIES_ENABLED': 'YES'}):
            self.assertEqual(self.e.admit_activation_evidence(self.cid), 'admitted')
            self.assertEqual(self.e.advance_activation(self.cid), 'scheduled')
            self.checked = self.boundary
            self.assertEqual(self.e.advance_activation(self.cid), 'activated')
            with db(self.e.path, True) as c:
                put(c, 'integrity_entries_paused', 'NO')
                route = json.loads(get(c, 'supervisor_routing'))
                identity = get(c, 'operational_store_id')
                owner = int(get(c, 'writer_generation'))
                account = get(c, 'writer_account_hash')
            with db(self.research) as c:
                research = get(c, 'operational_store_id')
            policy = policy_id(self.e.policy)
            proposal = Channel('decision', research, identity, account, policy, owner, 0, b'D' * 32)
            outcomes = Channel('execution_fact', identity, research, account, policy, owner, 0, b'E' * 32)
            self.e.execution_channel = outcomes
            end = self.boundary + timedelta(hours=1)
            close = self.boundary + timedelta(hours=6, minutes=30)
            self.checked = end + timedelta(seconds=1)
            flags = dict.fromkeys(FEATURES, True)
            features = dict(symbol='AAPL', regime='trend_up', atr='1', feature_version=FEATURE_VERSION,
                            flags=flags, interval_start=stamp(self.boundary), interval_end=stamp(end),
                            published_at=stamp(end), decided_at=stamp(end))
            observation = dict(feature=features, account=account, policy=policy, owner_generation=owner,
                               recovery_generation=0)
            proof = authenticate(self.trust.key('verifier'), 'phoenix-decision-feature/v1', observation)
            with self.assertRaisesRegex(ValueError, 'untrusted feature'):
                self.e.receive_verified_features(observation, '0' * 64)
            observed = self.e.receive_verified_features(observation, proof)
            portfolio = dict(features, strategy=route['global'], target=1, observation=observed)
            self.b.quote = lambda _symbol: (D('99.9'), D(100), stamp(self.checked))
            capabilities = self.b.order_capabilities
            self.b.order_capabilities = lambda symbol: replace(capabilities(symbol), observed_at=stamp(self.checked))
            self.b.entry_evidence = lambda symbol, decision: EntryEvidence(
                'acct', symbol, stamp(self.boundary), stamp(end), stamp(self.boundary), stamp(close),
                stamp(end), stamp(end), D(0), D(1), True, True, True, True)

            def proposal_event(label, payload):
                with db(self.research, True) as c:
                    return stage(c, proposal, fact=digest(label), event_at=end, published_at=end,
                                 routing_generation=route['generation'], payload=payload)

            denied = self.e.receive_decision(proposal, proposal_event('spoof', {**portfolio, 'target': 0}))
            self.assertEqual(denied['body']['result'], 'rejected')
            self.assertEqual(self.e.sync_positions(), 'no new order')
            packet = proposal_event('ready flags', portfolio)
            ack = self.e.receive_decision(proposal, packet)
            self.assertEqual(ack['body']['result'], 'accepted')
            self.assertEqual(self.e.receive_decision(proposal, packet), ack)
            with db(self.research, True) as c:
                acknowledge(c, proposal, ack)
            self.assertEqual(self.e.sync_positions(), 'entry submitted')
            cid, = self.b.submits
            self.b.fill(cid, '.004', '100', stamp(self.checked))
            self.assertTrue(self.e.reconcile_trades()[1])
            self.checked += timedelta(seconds=1)
            self.b.activity[0]['fee'] = '.0007'
            self.assertTrue(self.e.reconcile_trades()[1])
            with db(self.e.path) as c:
                facts = list(pending(c, outcomes))
            self.assertEqual([p['body']['payload']['type'] for p in facts], ['fill', 'fee'])
            self.assertEqual(D(facts[1]['body']['payload']['fee']), D('.0007'))
            for item in facts:
                with db(self.research, True) as c:
                    ack = receive(c, outcomes, item, lambda conn, event: append(
                        conn, 'synthetic_research_intake', event['fact'], event['payload']), checked_at=self.checked)
                with db(self.e.path, True) as c:
                    acknowledge(c, outcomes, ack)
            self.assertTrue(self.e.reconcile_trades()[1])
            with db(self.e.path) as c:
                self.assertEqual(list(pending(c, outcomes)), [])
                self.assertEqual(c.execute('SELECT count(*) FROM fills').fetchone()[0], 1)
            with db(self.research) as c:
                self.assertEqual(c.execute("SELECT count(*) FROM experiment_records WHERE kind='synthetic_research_intake'").fetchone()[0], 2)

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
