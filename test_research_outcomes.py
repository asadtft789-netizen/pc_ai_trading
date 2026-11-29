"""Confirmed fake-supervisor facts through the real authenticated transfer boundary."""
from contextlib import closing
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from execution_transfer import Channel, acknowledge, pending, stage
from experiment_store import read
from learning_loop import Ledger, digest
from sqlite_snapshot import copy_verified
from paper_store import db, get, init, now, put
from research_outcomes import mirror_outcome_notes, receive_outcome
from research_memory import retrieve
from research_status import report
import test_execution_contract as execution


class OutcomeIntakeTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.path = init(Path(work.name) / 'research' / 'research.sqlite', role='research')
        self.source = init(Path(work.name) / 'authorization' / 'operational.sqlite', role='supervisor')
        self.channel = self.bind(self.source)

    def bind(self, source):
        with db(source, True) as c:
            if get(c, 'writer_generation') is None:
                put(c, 'writer_generation', '4')
                put(c, 'writer_account_hash', digest('fixture-account'))
            account = get(c, 'writer_account_hash')
            owner = int(get(c, 'writer_generation'))
            origin = get(c, 'operational_store_id')
        with db(self.path) as c:
            target = get(c, 'operational_store_id')
        return Channel('execution_fact', origin, target, account, digest('fixture-policy'),
                       owner, 0, bytes(range(32)))

    def packet(self, payload, *, channel=None, source=None, source_fact=None, event_at=None):
        with db(source or self.source, True) as c:
            return stage(c, channel or self.channel, fact=source_fact or digest(payload),
                         event_at=event_at or payload.get('observed_at', payload.get('fill_at', now())),
                         published_at=now(), routing_generation=2, payload=payload)

    def receive(self, packet, channel=None):
        return receive_outcome(self.path, channel or self.channel, packet, origin='synthetic')

    def test_real_reconciliation_partial_cancellation_and_flat_win(self):
        fixture = execution.ExecutionContract()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        init(fixture.p, role='supervisor')
        order = fixture.enter()
        self.assertIsNotNone(order)
        order = order.client_order_id
        fixture.b.fill(order, '0.004', '100', now())
        held, ok = fixture.e.reconcile_trades()
        self.assertTrue(ok)
        fixture.b.orders[order].status = 'canceled'
        fixture.b.trigger_native(held[0]['id'], Decimal('105'), now())
        self.assertTrue(fixture.e.reconcile_trades()[1])
        channel = self.bind(fixture.p)

        # Fixture publisher serializes committed evidence from the source service.
        with db(fixture.p) as c:
            fills = [dict(row) for row in c.execute("""SELECT f.id AS fill_id,i.id AS client_order_id,
                i.lot AS lot_id,i.symbol,i.side,i.strategy,f.at AS fill_at,
                f.qty AS quantity,f.price FROM fills f JOIN intents i ON i.id=f.intent
                ORDER BY f.rowid""")]
            self.assertEqual(c.execute('SELECT state FROM intents WHERE id=?', (order,)).fetchone()[0], 'canceled')
        self.assertEqual([f['quantity'] for f in fills], ['0.004', '0.004'])
        fill_packets = [self.packet(dict(fill, type='fill', regime='trend_up'), channel=channel,
                                    source=fixture.p) for fill in fills]
        ack = self.receive(fill_packets[0], channel)
        self.assertEqual(self.receive(fill_packets[0], channel), ack)
        self.receive(fill_packets[1], channel)
        with db(fixture.p, True) as c:
            acknowledge(c, channel, ack)
            self.assertEqual(list(pending(c, channel)), fill_packets[1:])

        # Additional signed decision/cancellation facts do not duplicate the economic episode.
        for payload in (dict(type='cancel', client_order_id=order, remaining_quantity='0.006'),
                        dict(type='abstention', decision_id='other-cut', reason='no supported quote')):
            packet = self.packet(dict(payload, symbol='AAPL', strategy='s', regime='trend_up'),
                                 channel=channel, source=fixture.p)
            self.receive(packet, channel)
        received_fee = self.packet(dict(fills[0], type='fee', observed_at=now(), fee='0.003', regime='trend_up'),
                                   channel=channel, source=fixture.p)
        self.receive(received_fee, channel)
        correction = self.packet(dict(fills[0], type='fee', observed_at=now(), fee='0.0031', regime='trend_up',
                                      corrects=received_fee['body']['fact']),
                                 channel=channel, source=fixture.p)
        self.receive(correction, channel)
        with db(self.path) as c:
            finding, = retrieve(c, 'synthetic', 'trend_up', 'gross_episode/s')
            self.assertEqual(finding['supporting'], 1)
            self.assertEqual(finding['evidence'][0]['facts']['gross_usd'], '0.020')
            self.assertEqual(finding['evidence'][0]['facts']['fill_ids'], [f['fill_id'] for f in fills])
            self.assertFalse(retrieve(c, 'paper', 'trend_up'))
            self.assertEqual(c.execute("SELECT count(*) FROM fills").fetchone()[0], 0)
            self.assertEqual(c.execute("""SELECT count(*) FROM experiment_records
                WHERE kind='supervisor_outcome_fee'""").fetchone()[0], 2)

    def test_loss_is_recorded_only_after_the_confirmed_position_is_flat(self):
        for number, side, qty, price in ((1, 'buy', '0.010', '100'),
                                         (2, 'sell', '0.004', '98'),
                                         (3, 'sell', '0.006', '97')):
            payload = dict(type='fill', fill_id=f'fill-{number}', client_order_id=f'order-{number}',
                           lot_id='closed-loss', strategy='s', symbol='AAPL', regime='trend_up',
                           side=side, quantity=qty, price=price, fill_at=now())
            packet = self.packet(payload)
            self.assertEqual(self.receive(packet), self.receive(packet))
            with db(self.path) as c:
                lesson = retrieve(c, 'synthetic', 'trend_up', 'gross_episode/s')
            if number < 3:
                self.assertFalse(lesson)
            else:
                self.assertEqual(lesson[0]['challenging'], 1)
                self.assertEqual(lesson[0]['evidence'][0]['facts']['gross_usd'], '-0.026')

    def test_inbox_rollback_and_reissue_across_restored_generation(self):
        packet = self.packet(dict(type='abstention', symbol='AAPL', strategy='s',
                                  decision_id='decision-1', reason='test absence'))
        from research_outcomes import _apply_packet

        def interrupted(*args):
            _apply_packet(*args)
            raise RuntimeError('interrupted before inbox commit')
        with patch('research_outcomes._apply_packet', side_effect=interrupted):
            with self.assertRaises(RuntimeError):
                self.receive(packet)
        with db(self.path) as c:
            self.assertIsNone(read(c, 'supervisor_outcome_abstention', digest('never')))
            self.assertEqual(c.execute("SELECT count(*) FROM experiment_records WHERE kind='transfer_inbox'").fetchone()[0], 0)
            self.assertIsNone(c.execute("SELECT 1 FROM sqlite_master WHERE name='research_evidence'").fetchone())
        ack = self.receive(packet)
        self.assertEqual(self.receive(packet), ack)
        restored = self.path.with_name('verified-restore.sqlite')
        copy_verified(self.path, restored)
        self.path = restored
        for path in (self.path, self.source):
            with db(path, True) as c:
                put(c, 'recovery_generation', '1')
        successor = replace(self.channel, recovery_generation=1)
        with self.assertRaisesRegex(ValueError, 'generation'):
            self.receive(packet)
        reissued = self.packet(packet['body']['payload'], channel=successor,
                               source_fact=packet['body']['fact'], event_at=packet['body']['at'])
        self.receive(reissued, successor)
        with db(self.path) as c:
            self.assertEqual(c.execute('SELECT count(*) FROM research_evidence').fetchone()[0], 1)
            self.assertEqual(c.execute("SELECT count(*) FROM experiment_records WHERE kind='transfer_inbox'").fetchone()[0], 2)

        # A committed sidecar note can be retried when its cross-store receipt was interrupted.
        from research_outcomes import append
        def stop_mirror(c, kind, ident, details):
            append(c, kind, ident, details)
            raise RuntimeError('interrupted after sidecar commit')
        with closing(Ledger(self.path.with_name('learning_loop.sqlite'))) as ledger:
            with patch('research_outcomes.append', side_effect=stop_mirror):
                with self.assertRaises(RuntimeError):
                    mirror_outcome_notes(self.path, ledger)
            self.assertEqual(mirror_outcome_notes(self.path, ledger), 1)
            self.assertEqual(mirror_outcome_notes(self.path, ledger), 0)
            self.assertEqual(ledger.db.execute("SELECT count(*) FROM ll_events WHERE kind='lesson'").fetchone()[0], 1)

    def test_research_tick_consumes_authenticated_fact_and_mirrors_before_director(self):
        import pandas as pd
        from config import Settings
        from main import research_tick
        from research_outcomes import drain_outcomes

        packet = self.packet(dict(type='abstention', symbol='AAPL', strategy='s',
                                  decision_id='decision-1', reason='test absence'))
        ack = []
        ingest = Mock(diagnostics=[])
        ingest.get_train_test_split.return_value = (pd.DataFrame(), pd.DataFrame())
        result = research_tick(self.path, Settings.load(), ingest, None,
                               outcome_intake=lambda path: drain_outcomes(
                                   path, self.channel, [packet], ack.append, origin='synthetic'))
        self.assertEqual(result['supervisor_outcomes'], {'acknowledged': 1})
        self.assertEqual(result['learning']['outcome_notes'], 1)
        self.assertEqual(result['director']['state'], 'waiting')
        self.assertEqual(len(ack), 1)
        with db(self.source, True) as c:
            acknowledge(c, self.channel, ack[0])
            self.assertEqual(list(pending(c, self.channel)), [])

    def test_lost_ack_publication_reuses_the_committed_receipt(self):
        from research_consumers import run_consumer
        from research_outcomes import drain_outcomes

        packet = self.packet(dict(type='abstention', symbol='AAPL', strategy='s',
                                  decision_id='decision-1', reason='test absence'))
        publish = Mock(side_effect=TimeoutError('lost transport'))
        def consume():
            return drain_outcomes(self.path, self.channel, [packet], publish, origin='synthetic')
        failed = run_consumer(self.path, 'supervisor_outcomes', consume, clock=lambda: 1000)
        self.assertEqual(failed['state'], 'retry_pending')
        original = publish.call_args.args[0]
        publish.side_effect = None
        self.assertEqual(run_consumer(self.path, 'supervisor_outcomes', consume,
                                      clock=lambda: failed['retry_at']), {'acknowledged': 1})
        self.assertEqual(publish.call_args.args[0], original)
        with db(self.path) as c:
            self.assertEqual(c.execute('SELECT count(*) FROM research_evidence').fetchone()[0], 1)

    def test_read_projection_does_not_mask_liveness_or_transient_contention(self):
        from research_consumers import unavailable
        with db(self.path, True) as c:
            put(c, 'learning_progress', '{"missing_batch":3,"features_unavailable":1}')
        with db(self.path) as c:
            self.assertEqual(report(c)['research_health'], 'inputs_unavailable')
            packet = report(c, {'experience': unavailable('record_failure')})
            self.assertEqual(packet['research_health'], 'store_unavailable')
            self.assertFalse(packet['consumer_status']['experience']['status_persisted'])
            packet = report(c, {'learning': {'state': 'recovery_required'}})
            self.assertEqual(packet['research_health'], 'recovery_required')
