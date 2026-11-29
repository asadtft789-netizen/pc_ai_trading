"""Exercise the real campaign, certificate and supervisor code with fake evidence."""
from dataclasses import asdict, replace
from contextlib import closing
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
import os
import json
import unittest
from unittest.mock import patch

from experiment_store import needed, read
from evidence_provision import EvidenceTrust, Principal, prepare, provision
from execution_transfer import Channel, authenticate, pending, policy_id, stage
from learning_loop import Ledger, digest
from learning_runtime import bind_store
from market_time import equity_sessions
from paper_store import db, get, init, put, stamp
from executor import StrategyExecutor
from hourly_features import FEATURE_VERSION
from paper_order_policy import EntryEvidence
from strategy_worker import FEATURES
import statistical_release
import test_statistical_evidence as evidence
from research_outcomes import mirror_outcome_notes
from transfer_service import ResearchMailbox, SupervisorMailbox
import test_hourly as fixtures


class SupervisorActivation(unittest.TestCase):
    def setUp(self):
        execution = fixtures.Hourly()
        execution.setUp()
        self.addCleanup(execution.doCleanups)
        self.e, self.b, self.s = execution.e, execution.b, execution.s
        source = evidence.EvidencePackage()
        source.runtime_policy = self.e.policy
        source.fixture_release = True
        source.setUp()
        self.addCleanup(source.doCleanups)
        self.research = init(source.path, role='research')
        init(self.e.path, role='supervisor')
        self.source = source
        self.cid, self.candidate = source.certificate, source.candidate
        with db(source.path) as c:
            self.manifest = needed(c, 'campaign', source.campaign)
        common = self.manifest['common']
        self.trust = EvidenceTrust(Principal('fixture producer', common['producer'], b'P' * 32),
                                   Principal('fixture verifier', common['verifier'], b'V' * 32),
                                   Principal('fixture approver', source.approver, b'A' * 32))
        self.e.evidence_trust = self.trust
        self.released = frozenset({digest(self.manifest['protocol'])})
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

    def approval_inputs(self):
        from supervisor_activation import authority
        with self.e._writer_operation(), db(self.e.path) as c:
            binding = authority(c)
        producer = next(att for att in self.source.attested.values() if att.role == 'producer')
        subject = producer.subject
        stmts = {}
        for role in ('producer', 'verifier', 'approval'):
            issuer = getattr(self.trust, role).issuer
            payload = subject if role != 'approval' else digest([
                'phoenix-evidence-admission-v1', subject, binding])
            body = dict(role=role, issuer=issuer, subject=payload,
                        issued_at=self.source.endpoint + 121, expires_at=int(self.boundary.timestamp()) + 30)
            stmts[role] = {'body': body, 'mac': authenticate(
                self.trust.key(role), 'phoenix-evidence-statement/v1', body)}
        return {**{k: self.source.inputs[k] for k in ('resolve', 'load_dataset')},
                'trust': self.trust, 'authority': binding, 'statements': stmts,
                'checked': int(self.checked.timestamp()), 'policy': self.e.policy}

    def approve(self):
        with self.release():
            provision(self.artifact.parent, self.research, self.cid, **self.approval_inputs())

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
        with self.assertRaisesRegex(ValueError, 'F16'):
            prepare(self.research, self.cid, **self.approval_inputs())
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
        self.approve()
        original = json.loads(self.artifact.read_text())
        modified = {**original, 'verification': dict(original['verification'], replay={})}
        self.install_unverified(modified)
        with self.release():
            self.assertEqual(self.e.admit_activation_evidence(self.cid), 'blocked')
            self.install_unverified(original)
            self.checked += timedelta(days=2)
            self.assertEqual(self.e.admit_activation_evidence(self.cid), 'blocked')
        with db(self.e.path) as c:
            self.assertIsNone(read(c, 'certificate', self.cid))
        self.unchanged()

    def test_directory_and_signatures_do_not_replace_closed_dependencies(self):
        inputs = self.approval_inputs()
        with self.release():
            inputs['statements']['verifier']['mac'] = '0' * 64
            with self.assertRaisesRegex(ValueError, 'untrusted'):
                prepare(self.research, self.cid, **inputs)
            inputs = self.approval_inputs()
            original = inputs['resolve']
            inputs['resolve'] = lambda role, key: None if role == 'source_segment' else original(role, key)
            with self.assertRaisesRegex(ValueError, 'artifact'):
                prepare(self.research, self.cid, **inputs)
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
            maildirs = {name: self.e.path.parent / name for name in ('decisions', 'decision_acks', 'facts', 'fact_acks')}
            for directory in maildirs.values():
                directory.mkdir()
            supervisor = SupervisorMailbox(self.e, {
                'research_store': research, 'decision_key': proposal.key.hex(), 'execution_key': outcomes.key.hex(),
                'decision_in': str(maildirs['decisions']), 'decision_ack_out': str(maildirs['decision_acks']),
                'execution_out': str(maildirs['facts']), 'execution_ack_in': str(maildirs['fact_acks']),
            })
            research_mail = ResearchMailbox({
                'decisions': {**asdict(proposal), 'key': proposal.key.hex()},
                'execution': {**asdict(outcomes), 'key': outcomes.key.hex()},
                'decision_out': str(maildirs['decisions']), 'decision_ack_in': str(maildirs['decision_acks']),
                'execution_in': str(maildirs['facts']), 'execution_ack_out': str(maildirs['fact_acks']),
            })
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
            research_mail.poll(self.research, origin='synthetic', checked_at=self.checked)
            supervisor.poll()
            research_mail.poll(self.research, origin='synthetic', checked_at=self.checked)
            with db(self.research) as c:
                self.assertEqual(list(pending(c, proposal)), [])
            self.assertEqual(self.e.sync_positions(), 'entry submitted')
            cid, = self.b.submits
            self.b.fill(cid, '.004', '100', stamp(self.checked))
            self.assertTrue(self.e.reconcile_trades()[1])
            self.checked += timedelta(seconds=1)
            self.b.activity[0]['fee'] = '.0007'
            self.b.orders[cid].status = 'canceled'
            self.assertTrue(self.e.reconcile_trades()[1])
            with db(self.e.path) as c:
                facts = list(pending(c, outcomes))
            self.assertEqual([p['body']['payload']['type'] for p in facts], ['fill', 'fee', 'cancel'])
            self.assertEqual(D(facts[1]['body']['payload']['fee']), D('.0007'))
            self.assertEqual(D(facts[2]['body']['payload']['remaining_quantity']), D('.006'))
            supervisor.poll()
            self.assertEqual(research_mail.poll(self.research, origin='synthetic',
                                                checked_at=self.checked)['acknowledged'], 3)
            # Retry the same files after a lost acknowledgment notification.
            research_mail.poll(self.research, origin='synthetic', checked_at=self.checked)
            supervisor.poll()
            with closing(Ledger(self.research.with_name('learning_loop.sqlite'))) as learner:
                bind_store(self.research, learner)
                self.assertEqual(mirror_outcome_notes(self.research, learner), 3)
                self.assertEqual(mirror_outcome_notes(self.research, learner), 0)
            self.assertTrue(self.e.reconcile_trades()[1])
            with db(self.e.path) as c:
                self.assertEqual(list(pending(c, outcomes)), [])
                self.assertEqual(c.execute('SELECT count(*) FROM fills').fetchone()[0], 1)
            with db(self.research) as c:
                self.assertEqual(c.execute("SELECT count(*) FROM experiment_records WHERE kind='supervisor_learning_note'").fetchone()[0], 3)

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
