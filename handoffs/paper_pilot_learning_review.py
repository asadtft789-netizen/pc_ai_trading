"""Independent paper receipt checks using disposable signed fixture channels."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from execution_transfer import Channel, stage
from learning_loop import digest
from paper_confirmation import PaperConfirmation, PaperEvidencePending, PaperEvidenceRejected, fingerprint
from paper_store import db, get, init, put, stamp
from research_memory import retrieve
from research_outcomes import PAPER_CONFIRMATION, PAPER_REVISION, OutcomeFactError, receive_outcome


class PaperLearningReview(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.supervisor = init(self.root / 'supervisor.sqlite', role='supervisor')
        self.research = init(self.root / 'research.sqlite', role='research')
        account = digest('review-synthetic-account')
        with db(self.supervisor, True) as c:
            put(c, 'writer_account_hash', account)
            put(c, 'writer_generation', 8)
            source = get(c, 'operational_store_id')
        with db(self.research) as c:
            destination = get(c, 'operational_store_id')
        self.channel = Channel('execution_fact', source, destination, account, digest('review-policy'),
                               8, 0, bytes(range(32)))
        self.at = datetime(2025, 11, 28, 15, tzinfo=timezone.utc)
        self.checked = self.at + timedelta(minutes=2)
        self.claims = {}

    def fill(self, label, side, qty, price, seconds, *, scope='trend_up'):
        return dict(type='fill', fill_id=label, client_order_id='order-' + label, lot_id='lot-tiny',
                    symbol='AAPL', strategy='review-strategy', regime=scope, side=side,
                    quantity=qty, price=price, fill_at=stamp(self.at + timedelta(seconds=seconds)))

    def packet(self, payload, close=None, *, approve=True, estimate=None):
        at = payload.get('observed_at', payload['fill_at'])
        with db(self.supervisor, True) as c:
            packet = stage(c, self.channel, fact=digest(payload), event_at=at,
                           published_at=self.at + timedelta(minutes=1), routing_generation=7, payload=payload)
        if approve:
            body = packet['body']
            source = ('synthetic independent source corroboration for ' + payload['fill_id']).encode()
            (self.root / (sha256(source).hexdigest() + '.raw')).write_bytes(source)
            self.claims[body['fact']] = dict(state='confirmed', fingerprint=fingerprint(body),
                source_sha256=sha256(source).hexdigest(), received_at=stamp(self.at + timedelta(seconds=45)),
                strategy_version=digest('frozen-review-strategy'), estimated_fee_usd=estimate,
                closed_fill_ids=close, evidence_type='broker_fee' if payload['type'] == 'fee' else 'broker_fill')
        return packet

    def catalog(self, raw=None):
        if raw is None:
            raw = json.dumps({'version': 'phoenix-paper-confirmation/v1', 'facts': self.claims}).encode()
        pin = sha256(raw).hexdigest()
        path = self.root / (pin + '.json')
        path.write_bytes(raw)
        return PaperConfirmation(path, pin)

    def receive(self, packet, approval=None):
        return receive_outcome(self.research, self.channel, packet, origin='paper',
                               confirmation=approval if approval is not None else self.catalog(), checked_at=self.checked)

    def records(self, kind):
        with db(self.research) as c:
            return [json.loads(body) for body, in c.execute(
                'SELECT body FROM experiment_records WHERE kind=? ORDER BY rowid', (kind,))]

    def test_authenticated_fabricated_economic_pair_cannot_supply_own_confirmation(self):
        for payload in (self.fill('invented-entry', 'buy', '0.01', '100', 1),
                        self.fill('invented-exit', 'sell', '0.01', '145', 2)):
            packet = self.packet(payload, approve=False)
            with self.assertRaises(PaperEvidencePending):
                self.receive(packet, self.catalog())
        self.assertEqual(self.records(PAPER_CONFIRMATION), [])
        self.assertEqual(self.records('transfer_inbox'), [])

    def test_exact_partial_fill_accounting_and_no_independent_credit_on_repeat(self):
        fills = [self.fill('buy', 'buy', '0.010', '100', 1),
                 self.fill('sell-partial', 'sell', '0.004', '110', 2),
                 self.fill('sell-remainder', 'sell', '0.006', '98', 3)]
        for i, payload in enumerate(fills):
            packet = self.packet(payload, [f['fill_id'] for f in fills] if i == 2 else None, estimate='0.009')
            ack = self.receive(packet)
            self.assertEqual(self.receive(packet), ack)
        unresolved, = self.records(PAPER_REVISION)
        self.assertEqual(D(unresolved['gross_usd']), D('0.028'))  # 0.440 + 0.588 - 1.000
        self.assertEqual(D(unresolved['estimated_fees_usd']), D('0.027'))
        self.assertIsNone(unresolved['net_usd'])
        for i, (fill, fee) in enumerate(zip(fills, ('0.002', '0.004', '0.005'), strict=True)):
            self.receive(self.packet(dict(fill, type='fee', fee=fee,
                                          observed_at=stamp(self.at + timedelta(seconds=10 + i)))))
        last = self.records(PAPER_REVISION)[-1]
        self.assertEqual((D(last['net_usd']), D(last['known_fees_usd']), last['unresolved_fees']),
                         (D('0.017'), D('0.011'), 0))
        self.assertEqual(len(self.records(PAPER_CONFIRMATION)), 6)
        with db(self.research) as c:
            item, = retrieve(c, 'paper', 'trend_up', 'gross_episode/review-strategy')
            self.assertEqual((item['supporting'], item['challenging']), (0, 0))
            self.assertEqual(c.execute("SELECT count(DISTINCT evidence_set) FROM research_evidence "
                                       "WHERE origin='paper'").fetchone()[0], 1)

    def test_confirmed_conflicting_scope_cannot_close_or_relabel_lot(self):
        self.receive(self.packet(self.fill('intact-entry', 'buy', '0.01', '100', 1)))
        close = self.packet(self.fill('wrong-context', 'sell', '0.01', '111', 2, scope='trend_down'),
                            ['intact-entry', 'wrong-context'])
        with self.assertRaisesRegex(OutcomeFactError, 'inconsistent verified paper lot context'):
            self.receive(close)
        self.assertEqual(len(self.records('transfer_inbox')), 1)
        self.assertEqual(self.records(PAPER_REVISION), [])

    def test_observably_estimated_fee_cannot_count_even_with_contradictory_claim_type(self):
        buy = self.fill('opening', 'buy', '0.01', '100', 1)
        self.receive(self.packet(buy))
        guessed = dict(buy, type='fee', fee='0.007', fee_basis='estimated',
                       observed_at=stamp(self.at + timedelta(seconds=10)))
        with self.assertRaises((OutcomeFactError, PaperEvidenceRejected)):
            self.receive(self.packet(guessed))
        self.assertEqual(self.records('supervisor_outcome_fee'), [])

    def test_modified_catalog_bytes_cannot_reuse_the_independent_pin(self):
        packet = self.packet(self.fill('catalog-entry', 'buy', '0.01', '100', 1))
        approval = self.catalog()
        approval.path.write_bytes(approval.path.read_bytes() + b' ')
        with self.assertRaisesRegex(PaperEvidenceRejected, 'independently pinned bytes'):
            self.receive(packet, approval)
        self.assertEqual(self.records(PAPER_CONFIRMATION), [])

    def test_pinned_confirmation_with_duplicate_conflicting_fact_keys_is_refused(self):
        packet = self.packet(self.fill('dup-entry', 'buy', '0.01', '100', 1))
        fact, = self.claims
        confirmed = self.claims[fact]
        revoked = dict(confirmed, state='revoked')
        raw = ('{"version":"phoenix-paper-confirmation/v1","facts":{' + json.dumps(fact) + ':'
               + json.dumps(revoked) + ',' + json.dumps(fact) + ':' + json.dumps(confirmed) + '}}').encode()
        with self.assertRaises(PaperEvidenceRejected):
            self.receive(packet, self.catalog(raw))
        self.assertEqual(self.records(PAPER_CONFIRMATION), [])


if __name__ == '__main__':
    unittest.main()
