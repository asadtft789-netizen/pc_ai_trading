"""Cross-ledger statistical boundary checks using the published transport."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest import TestCase

from execution_transfer import acknowledge, pending, receive, stage
from learning_loop import digest
from paper_store import db, init, now, put
import test_execution_transfer as transport_fixtures


class StatisticalTransfer(TestCase):
    def setUp(self):
        self.f = transport_fixtures.Transfer()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def test_cross_account_policy_ledger_and_future_publication_are_rejected(self):
        f = self.f
        packet = f.stage(1)
        for name,key in (("account",digest("other account")),("policy",digest("other policy"))):
            with self.subTest(field=name), self.assertRaisesRegex(ValueError,"unexpected transfer channel"):
                f.receive(packet,replace(f.ch,**{name:key}))
        other = init(f.target.with_name("other.sqlite"),role="research")
        with db(other,True) as c, self.assertRaisesRegex(ValueError,"incorrect transfer ledger"):
            receive(c,f.ch,packet,lambda *_:self.fail("cross-ledger effect"),checked_at=now())

        published = (datetime.now(timezone.utc)+timedelta(minutes=5)).isoformat()
        with db(f.source,True) as c:
            future = stage(c,f.ch,fact=digest("future"),event_at=now(),
                           published_at=published,routing_generation=7,payload={})
        f.receive(packet)
        with self.assertRaisesRegex(ValueError,"chronology"):
            f.receive(future)
        with db(f.target) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM experiment_records WHERE kind='transfer_inbox'").fetchone()[0],1)

    def test_reissue_unsettled_fact_after_restart_and_recovery_is_idempotent(self):
        f = self.f
        packet = f.stage(7)
        first = f.receive(packet)
        # Leave the first acknowledgment unpublished, reopen both ledgers, and
        # install successor recovery generations for the fixture.
        for path in (f.source,f.target):
            with db(path,True) as c:
                put(c,"recovery_generation",1)
        successor = replace(f.ch,recovery_generation=1)
        with self.assertRaisesRegex(ValueError,"recovery generation"):
            f.receive(packet)
        with db(f.source,True) as c, self.assertRaisesRegex(ValueError,"recovery generation"):
            acknowledge(c,f.ch,first)
        reissued = f.stage(7,successor)
        ack = f.receive(reissued,successor)
        self.assertEqual(f.receive(reissued,successor),ack)
        with db(f.source,True) as c:
            acknowledge(c,successor,ack)
        with db(f.source) as c:
            self.assertEqual(list(pending(c,successor)),[])
        with db(f.target) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM experiment_records WHERE kind='test_received'").fetchone()[0],1)
            self.assertEqual(c.execute("SELECT count(*) FROM experiment_records WHERE kind='transfer_inbox'").fetchone()[0],2)
