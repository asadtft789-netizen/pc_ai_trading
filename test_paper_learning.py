"""Offline paper-contract fixtures. No real broker or account is used in these tests."""
from dataclasses import asdict, replace
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pandas as pd

from adaptive_episodes import RECEIPT
from adaptive_research import LINK, motivation, records
from config import Settings
from execution_transfer import Channel, authenticate, canonical, pending, policy_id, publish, reissue_pending, stage
from experiment_store import ExperimentIntegrityError, needed
from learning_loop import digest
from main import research_tick
from paper_confirmation import (EVIDENCE, PaperConfirmation, PaperEvidencePending, PaperEvidenceRejected,
                                VERSION, fingerprint)
from paper_store import db, get, init, now, put, stamp
from replay_scheduler import advance
from research_director import _context
from research_memory import open_questions, retrieve
from research_outcomes import (PAPER_CLOSURE, PAPER_CONFIRMATION, PAPER_REVISION, PAPER_REVOKED,
                               receive_outcome, verify_question_reference)
from research_report import render, snapshot
from sqlite_snapshot import copy_verified
from transfer_service import ResearchMailbox
from test_replay_scheduler import ADMITTED, approved, scenario
import test_execution_contract as execution_fixture

SCOPE = 'trend_up'


class PaperLearningTests(unittest.TestCase):
    def setUp(self):
        home = TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.root = Path(home.name)
        self.research = init(self.root / 'research.sqlite', role='research')
        self.source = init(self.root / 'auth.sqlite', role='supervisor')
        self.account = digest('isolated-fake-account')
        self.version = digest('frozen-test-strategy')
        with db(self.source, True) as c:
            put(c, 'writer_account_hash', self.account)
            put(c, 'writer_generation', '1')
            source = get(c, 'operational_store_id')
        with db(self.research) as c:
            target = get(c, 'operational_store_id')
        self.channel = Channel('execution_fact', source, target, self.account, digest('test-policy'), 1, 0, bytes(32))
        self.claims = {}
        self.at = datetime(2025, 3, 11, 15, tzinfo=timezone.utc)

    def packet(self, payload, offset=0, *, close=None, estimate=None):
        event_at = stamp(self.at + timedelta(seconds=offset))
        payload = dict(symbol='AAPL', regime=SCOPE, strategy='fixture-policy', **payload) if 'strategy' not in payload else {
            'symbol': 'AAPL', 'regime': SCOPE, **payload}
        if payload['type'] == 'fill':
            payload['fill_at'] = event_at
        elif payload['type'] == 'fee':
            payload['observed_at'] = event_at
        with db(self.source, True) as c:
            packet = stage(c, self.channel, fact=digest(payload), event_at=event_at, published_at=now(),
                           routing_generation=2, payload=payload)
        self.approve(packet, stamp(self.at + timedelta(seconds=offset + 1)), close, estimate)
        return packet

    def approve(self, packet, received_at, close=None, estimate=None):
        event = packet['body']
        payload = event['payload']
        self.claims[event['fact']] = dict(state='confirmed', fingerprint=fingerprint(event),
                                          source_sha256=digest(['independent-source-fixture', payload]),
                                          received_at=received_at,
                                          strategy_version=self.version if payload['strategy'] else None,
                                          estimated_fee_usd=estimate, closed_fill_ids=close,
                                          evidence_type=EVIDENCE[payload['type']])

    def fill(self, ident, side, price, offset, *, close=None, lot='lot-fixture'):
        return self.packet(dict(type='fill', fill_id=ident, side=side, price=price, quantity='0.010',
                                client_order_id='order-' + ident, lot_id=lot), offset,
                           close=close, estimate='0.002')

    def fee(self, fill, amount, offset, *, corrects=None):
        payload = dict(fill['body']['payload'], type='fee', fee=amount, corrects=corrects)
        return self.packet(payload, offset)

    def catalog(self):
        data = canonical(dict(version=VERSION, facts=self.claims))
        pin = sha256(data).hexdigest()
        path = self.root / (pin + '.json')
        path.write_bytes(data)
        return PaperConfirmation(path, pin)

    def consume(self, packet, confirmation=None):
        return receive_outcome(self.research, self.channel, packet, origin='paper',
                               confirmation=confirmation or self.catalog())

    def count(self, kind):
        with db(self.research) as c:
            return c.execute('SELECT count(*) FROM experiment_records WHERE kind=?', (kind,)).fetchone()[0]

    def revisions(self):
        with db(self.research) as c:
            return [dict(needed(c, PAPER_REVISION, ident), id=ident) for ident, in c.execute(
                'SELECT id FROM experiment_records WHERE kind=? ORDER BY rowid', (PAPER_REVISION,))]

    def test_signed_or_rehashed_packet_cannot_replace_independent_confirmation(self):
        first = self.fill('buy-one', 'buy', '100', 0)
        second = self.fill('sell-one', 'sell', '102', 5, close=['buy-one', 'sell-one'])
        with self.assertRaisesRegex(PaperEvidencePending, 'not provisioned'):
            receive_outcome(self.research, self.channel, first, origin='paper')
        with self.assertRaisesRegex(PaperEvidencePending, 'preceding'):
            self.consume(second)
        false = deepcopy(first)
        false['body']['payload']['price'] = '1'
        false['mac'] = digest(false['body'])
        with self.assertRaisesRegex(ExperimentIntegrityError, 'unauthenticated'):
            self.consume(false)
        false['mac'] = authenticate(self.channel.key, 'phoenix-transfer/v1', false['body'])
        with self.assertRaisesRegex(PaperEvidenceRejected, 'differs from independent confirmation'):
            self.consume(false)
        self.claims[first['body']['fact']]['state'] = 'revoked'
        with self.assertRaisesRegex(PaperEvidenceRejected, 'revoked'):
            self.consume(first)
        self.assertEqual(self.count('transfer_inbox'), 0)
        self.assertEqual(self.count('supervisor_learning_note'), 0)
        self.claims[first['body']['fact']]['state'] = 'confirmed'
        approved = self.catalog()
        from research_outcomes import _apply_packet

        def interrupted(*args):
            _apply_packet(*args)
            raise RuntimeError('interrupted after application')

        with patch('research_outcomes._apply_packet', side_effect=interrupted), self.assertRaises(RuntimeError):
            self.consume(first, approved)
        self.assertEqual(self.count(PAPER_CONFIRMATION), 0)
        ack = self.consume(first, approved)
        self.assertEqual(self.consume(first, approved), ack)
        self.assertEqual(self.count('transfer_inbox'), 1)
        self.assertEqual(self.count(PAPER_CONFIRMATION), 1)
        self.assertEqual(self.count(PAPER_REVISION), 0)

    def test_explicit_fee_estimate_cannot_be_reclassified_as_confirmed(self):
        fill = self.fill('buy-one', 'buy', '100', 0)
        self.consume(fill)
        payload = dict(fill['body']['payload'], type='fee', fee='0.001', fee_basis='estimated')
        estimate = self.packet(payload, 10)
        with self.assertRaisesRegex(PaperEvidenceRejected, 'fee estimate'):
            self.consume(estimate)
        self.assertEqual(self.count('supervisor_outcome_fee'), 0)
        self.assertEqual(self.count('transfer_inbox'), 1)

    def test_late_arrival_closure_and_fee_corrections_have_one_dependence_group(self):
        # Transport sequence follows arrival, while independent closure orders actual fills.
        sell = self.fill('sell-one', 'sell', '102', 5, close=['buy-one', 'sell-one'])
        buy = self.fill('buy-one', 'buy', '100', 0)
        self.consume(sell)
        self.assertEqual(self.count(PAPER_CLOSURE), 1)
        self.assertEqual(self.count(PAPER_REVISION), 0)
        self.consume(buy)
        self.assertEqual(self.revisions()[0]['outcome'], 'unresolved_costs')
        self.assertEqual(self.revisions()[0]['estimated_fees_usd'], '0.004')
        self.assertIsNone(self.revisions()[0]['net_usd'])
        buy_fee = self.fee(buy, '0.003', 10)
        sell_fee = self.fee(sell, '0.004', 11)
        self.consume(buy_fee)
        fee_claim = self.claims[sell_fee['body']['fact']]
        fee_claim['evidence_type'] = 'fee_estimate'
        with self.assertRaisesRegex(PaperEvidenceRejected, 'evidence type'):
            self.consume(sell_fee)
        fee_claim['evidence_type'] = 'broker_fee'
        self.consume(sell_fee)
        gain = self.revisions()[-1]
        self.assertEqual(Decimal(gain['net_usd']), Decimal('.013'))
        correction = self.fee(sell, '0.030', 20, corrects=sell_fee['body']['fact'])
        self.consume(correction)
        revised = self.revisions()[-1]
        self.assertEqual((revised['prior'], revised['contested'], revised['outcome']), (gain['id'], True, 'loss'))
        self.assertEqual(Decimal(revised['net_usd']), Decimal('-.013'))
        self.assertEqual(self.revisions()[-2], gain)
        self.assertEqual(self.count('supervisor_outcome_closed_episode'), 1)
        with db(self.research) as c:
            rows = c.execute("SELECT DISTINCT evidence_set FROM research_evidence WHERE origin='paper'").fetchall()
            self.assertEqual(len(rows), 1)
            learned, = retrieve(c, 'paper', SCOPE, 'gross_episode/fixture-policy')
            self.assertEqual((learned['supporting'], learned['challenging']), (0, 0))
            facts = learned['evidence'][0]['facts']
            self.assertEqual((facts['account'], facts['strategy_version'], facts['policy_id']),
                             (self.account, self.version, self.channel.policy))
            self.assertTrue(facts['source_received_at'] and facts['receipt_at'])
            self.assertTrue(any(q['reason'] == 'fee_sensitivity' for q in open_questions(c, 'paper', SCOPE)))
            report = render(snapshot(c, 'paper', SCOPE))
        self.assertIn('Contested for fixture-policy', report)
        self.assertIn('0 unresolved', report)
        self.assertIn('Total fee estimate 0.004 USD', report)

    def test_restored_successor_preserves_original_confirmation_and_acknowledges_reissue(self):
        frame = self.packet(dict(type='abstention', strategy=None, decision_id='cut-1', reason='stale_quote'))
        approval = self.catalog()
        self.consume(frame, approval)
        restored = self.root / 'restored.sqlite'
        copy_verified(self.research, restored)
        self.research = restored
        for path in (self.research, self.source):
            with db(path, True) as c:
                put(c, 'recovery_generation', '1')
        self.channel = replace(self.channel, recovery_generation=1)
        with db(self.source, True) as c:
            reissue_pending(c, self.channel, published_at=now())
            successor, = pending(c, self.channel)
        self.consume(successor, approval)
        self.assertEqual(self.count(PAPER_CONFIRMATION), 1)
        self.assertEqual(self.count('supervisor_learning_note'), 1)
        self.assertEqual(self.count('transfer_inbox'), 2)
        with db(self.research) as c:
            text = render(snapshot(c, 'paper', SCOPE))
        self.assertIn('Verified abstention (stale_quote)', text)

    def test_actual_supervisor_publisher_routes_a_partial_and_failed_execution(self):
        fixture = execution_fixture.ExecutionContract()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        init(fixture.p, role='supervisor')
        attempt = fixture.enter()
        self.assertIsNotNone(attempt)
        with db(fixture.p) as c:
            self.channel = replace(self.channel, source=get(c, 'operational_store_id'),
                                   account=get(c, 'writer_account_hash'), owner_generation=int(get(c, 'writer_generation')),
                                   policy=policy_id(fixture.e.policy))
        fixture.e.execution_channel = self.channel
        fixture.b.fill(attempt.client_order_id, '0.004', '100', now())
        self.assertTrue(fixture.e.reconcile_trades()[1])
        fixture.b.orders[attempt.client_order_id].status = 'canceled'
        self.assertTrue(fixture.e.reconcile_trades()[1])
        with db(fixture.p) as c:
            frames = list(pending(c, self.channel))
        self.assertEqual([frame['body']['payload']['type'] for frame in frames], ['fill', 'cancel'])
        for frame in frames:
            self.approve(frame, now())
        approval = self.catalog()
        for frame in frames:
            self.consume(frame, approval)
        self.assertEqual(self.count(PAPER_REVISION), 0)
        with db(self.research) as c:
            text = render(snapshot(c, 'paper', 'unknown'))
            self.assertTrue(any(q['reason'] == 'failure_investigation' for q in open_questions(c, 'paper', 'unknown')))
        self.assertIn('Verified cancel (0.006 unfilled)', text)

    def test_verified_abstention_can_motivate_registered_replay_without_paper_profit(self):
        observation = self.packet(dict(type='abstention', strategy=None, decision_id='cut',
                                       reason='no statistically released policy'))
        self.consume(observation)
        with db(self.research) as c:
            question, = open_questions(c, 'paper', SCOPE)
            learned, = retrieve(c, 'paper', SCOPE, 'supervisor_outcome/unassigned')
            evidence = learned['evidence'][0]['id']
            self.assertIn(question['id'], {item['id'] for item in _context(c, 'historical', SCOPE)[1]})
        source, rules = scenario()
        catalog, _ = approved(self.root, source, rules)
        document = json.loads(catalog.path.read_text())
        document['entries'][0]['paper_question'] = dict(question=question['id'], evidence='unverified')
        data = canonical(document)
        catalog.path.write_bytes(data)
        catalog = replace(catalog, pin=sha256(data).hexdigest())
        self.assertEqual(advance(self.research, catalog, admission=ADMITTED)['state'], 'blocked')
        document['entries'][0]['paper_question']['evidence'] = evidence
        data = canonical(document)
        catalog.path.write_bytes(data)
        catalog = replace(catalog, pin=sha256(data).hexdigest())
        states = [advance(self.research, catalog, admission=ADMITTED)['state'] for _ in range(7)]
        self.assertEqual(states, ['registered', 'completed', 'delivered', 'registered', 'completed', 'delivered', 'idle'])
        self.assertEqual(self.count(RECEIPT), 6)
        self.assertEqual(self.count(PAPER_REVISION), 0)
        with db(self.research) as c:
            self.assertTrue(any(link['right'] == ['evidence', evidence] and link['relation'] == 'motivated_by'
                                for _, link in records(c, LINK)))
            self.assertFalse(c.execute("SELECT 1 FROM research_evidence WHERE origin='paper' AND kind IN ('win','loss')").fetchone())
            self.assertTrue(c.execute("SELECT 1 FROM research_evidence WHERE origin='synthetic' AND kind='loss'").fetchone())
            self.assertEqual(c.execute('SELECT count(*) FROM fills').fetchone()[0], 0)
        reference = document['entries'][0]['paper_question']
        self.claims[observation['body']['fact']]['state'] = 'revoked'
        with self.assertRaisesRegex(PaperEvidenceRejected, 'revoked'):
            self.consume(observation)
        with db(self.research) as c:
            self.assertFalse(verify_question_reference(c, reference, SCOPE))
            self.assertNotIn(question['id'], {item['id'] for item in _context(c, 'historical', SCOPE)[1]})
            self.assertNotIn(evidence, {item['id'] for item in motivation(c, 'historical', SCOPE, question)})
            self.assertIn('Revoked abstention', render(snapshot(c, 'paper', SCOPE)))
        self.assertEqual(self.count(PAPER_REVOKED), 1)
        self.assertEqual(self.count(RECEIPT), 6)

    def test_zero_trade_research_tick_survives_missing_confirmation(self):
        frame = self.packet(dict(type='abstention', strategy=None, decision_id='cut', reason='market_closed'))
        ingest = type('Ingest', (), {'diagnostics': {}, 'get_train_test_split': lambda self: (pd.DataFrame(), pd.DataFrame())})()
        state = research_tick(self.research, Settings.load(), ingest, None,
                              outcome_intake=lambda path: receive_outcome(path, self.channel, frame, origin='paper'))
        self.assertEqual(state['supervisor_outcomes']['state'], 'retry_pending')
        self.assertEqual(state['director']['state'], 'waiting')
        self.assertEqual(self.count(PAPER_CONFIRMATION), 0)
        with db(self.research) as c:
            self.assertIn('supervisor_outcomes is retry_pending', render(snapshot(c, 'paper', SCOPE)))

    def test_mailbox_bounds_new_delivery_and_applies_revocations_of_acknowledged_facts(self):
        scopes = ('decision_out', 'decision_ack_in', 'execution_in', 'execution_ack_out')
        locations = {scope: str(self.root / scope) for scope in scopes}
        for directory in locations.values():
            Path(directory).mkdir()
        decisions = replace(self.channel, kind='decision', source=self.channel.destination,
                            destination=self.channel.source, key=bytes([1]) * 32)
        mailbox = ResearchMailbox(dict(locations, decisions={**asdict(decisions), 'key': decisions.key.hex()},
                                       execution={**asdict(self.channel), 'key': self.channel.key.hex()}))
        frames = [self.packet(dict(type='abstention', strategy=None, decision_id=f'cut-{n}',
                                   reason='market_closed'), offset=n) for n in range(33)]
        for frame in frames:
            publish(locations['execution_in'], frame)
        approved = self.catalog()
        with patch.dict(os.environ, PHOENIX_PAPER_CONFIRMATION=str(approved.path),
                        PHOENIX_PAPER_CONFIRMATION_SHA256=approved.pin):
            self.assertEqual(mailbox.poll(self.research), {'acknowledged': 32})
            self.assertEqual(mailbox.poll(self.research), {'acknowledged': 1})
        self.claims[frames[-1]['body']['fact']]['state'] = 'revoked'
        revoked = self.catalog()
        with patch.dict(os.environ, PHOENIX_PAPER_CONFIRMATION=str(revoked.path),
                        PHOENIX_PAPER_CONFIRMATION_SHA256=revoked.pin):
            self.assertEqual(mailbox.poll(self.research), {'acknowledged': 0})
        self.assertEqual(self.count(PAPER_REVOKED), 1)
        self.assertEqual(self.count('transfer_inbox'), 33)
