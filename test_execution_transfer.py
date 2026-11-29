"""Transfer delivery, crashes and recovery on two real private SQLite stores."""
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from execution_transfer import Channel, acknowledge, pending, publish, receive, stage
from experiment_store import append, read
from learning_loop import digest
from paper_store import db, get, init, now, put


class Transfer(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name)
        self.source = init(root / 'supervisor.sqlite', role='supervisor')
        self.target = init(root / 'research.sqlite', role='research')
        self.spool = root / 'spool'
        self.spool.mkdir()
        with db(self.source, True) as c:
            put(c, 'writer_generation', 4)
            put(c, 'writer_account_hash', digest('account'))
            source = get(c, 'operational_store_id')
        with db(self.target) as c:
            target = get(c, 'operational_store_id')
        self.ch = Channel('execution_fact', source, target, digest('account'), digest('policy'), 4, 0,
                          bytes(range(32)))
        self.at = now()

    def stage(self, n, channel=None, crash=False):
        with db(self.source, True) as c:
            packet = stage(c, channel or self.ch, fact=digest(n), event_at=self.at,
                           published_at=now(), routing_generation=7, payload={'number': n})
            if crash:
                raise RuntimeError('crash before publication commit')
            return packet

    def receive(self, packet, channel=None, crash=False):
        def apply(c, event):
            append(c, 'test_received', event['fact'], event['payload'])
        with db(self.target, True) as c:
            ack = receive(c, channel or self.ch, packet, apply, checked_at=now())
            if crash:
                raise RuntimeError('crash before inbox commit')
            return ack

    def test_rollback_reorder_lost_ack_and_repeat_publication(self):
        with self.assertRaises(RuntimeError):
            self.stage(1, crash=True)
        first, second = self.stage(1), self.stage(2)
        self.assertEqual(first['body']['sequence'], 1)
        with patch('execution_transfer.os.link', side_effect=OSError('crash before rename')):
            with self.assertRaises(OSError):
                publish(self.spool, first)
        with db(self.source) as c:
            self.assertEqual(list(pending(c, self.ch)), [first, second])
        self.assertEqual(publish(self.spool, first), publish(self.spool, first))
        with self.assertRaisesRegex(ValueError, 'gap'):
            self.receive(second)
        with self.assertRaises(RuntimeError):
            self.receive(first, crash=True)
        with db(self.target) as c:
            self.assertIsNone(read(c, 'test_received', digest(1)))
        ack = self.receive(first)
        self.assertEqual(self.receive(first), ack)
        self.assertEqual(publish(self.spool, ack), publish(self.spool, ack))
        with self.assertRaises(RuntimeError):
            with db(self.source, True) as c:
                acknowledge(c, self.ch, ack)
                raise RuntimeError('crash before ack commit')
        with db(self.source) as c:
            self.assertEqual(list(pending(c, self.ch)), [first, second])
        with db(self.source, True) as c:
            acknowledge(c, self.ch, ack)
            acknowledge(c, self.ch, ack)
        with db(self.source) as c:
            self.assertEqual(list(pending(c, self.ch)), [second])
        self.receive(second)

    def test_tamper_and_old_generation_cannot_apply(self):
        first = self.stage(1)
        bad = {**first, 'body': {**first['body'], 'payload': {'number': 99}}}
        with self.assertRaisesRegex(ValueError, 'unauthenticated'):
            self.receive(bad)
        self.receive(first)
        for path in (self.source, self.target):
            with db(path, True) as c:
                put(c, 'recovery_generation', 1)
        new = replace(self.ch, recovery_generation=1)
        with self.assertRaisesRegex(ValueError, 'generation'):
            self.receive(first)
        with self.assertRaisesRegex(ValueError, 'channel'):
            self.receive(first, new)
        self.receive(self.stage(1, new), new)
        with db(self.target) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM experiment_records WHERE kind='test_received'").fetchone()[0], 1)
