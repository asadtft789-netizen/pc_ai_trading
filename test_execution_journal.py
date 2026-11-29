"""Order audit history, immutable reservation terms and upgrade coverage."""
import json
import os
import sqlite3
import unittest
from unittest.mock import patch

import test_hourly as fixtures
from paper_store import db, init, now


class ExecutionJournal(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.Hourly()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.path, self.executor, self.broker = fixture.p, fixture.e, fixture.b
        self.bar = fixture.seed_decision()
        enabled = patch.dict(os.environ, {"PAPER_ENTRIES_ENABLED": "YES"})
        enabled.start()
        self.addCleanup(enabled.stop)

    def enter(self):
        return self.executor._open_position("AAPL", ".01", "s", "2", self.bar)

    def test_reservation_binds_strategy_source_through_dispatch(self):
        original = self.broker.entry_evidence

        def revise(*args):
            with db(self.path, True) as c:
                if c.execute("select 1 from intents where state='reserved_local'").fetchone():
                    c.execute("update strategies set source=source || ' ' where id='s'")
            return original(*args)

        self.broker.entry_evidence = revise
        self.assertIsNone(self.enter())
        self.assertEqual(self.broker.submits, [])
        with db(self.path) as c:
            states = [r[0] for r in c.execute("select state from order_transitions order by seq")]
        self.assertEqual(states, ["proposed", "authorized", "reserved_local", "rejected_locally"])

    def test_filled_position_retains_manifest_across_strategy_change(self):
        order = self.enter()
        self.assertIsNotNone(order)
        self.broker.fill(order.client_order_id, ".01", 100, now())
        lots, ok = self.executor.reconcile_trades()
        self.assertTrue(ok)
        with db(self.path, True) as c:
            c.execute("update strategies set source='changed' where id='s'")
            with self.assertRaises(sqlite3.IntegrityError):
                c.execute("update intents set qty='10'")
            with self.assertRaises(sqlite3.IntegrityError):
                c.execute("update execution_limits set limit_price='150'")
        self.assertTrue(self.executor._close_position(lots[0], "stop"))
        with db(self.path) as c:
            records = c.execute("select manifest,limit_price from execution_limits order by rowid").fetchall()
        self.assertEqual(records[0][0], records[1][0])
        manifest = json.loads(records[1][0])
        self.assertEqual(manifest["decision"], self.bar)
        self.assertNotEqual(manifest["source"], "changed")
        self.assertIsNone(records[1][1])

    def test_account_v3_upgrade_records_only_observed_legacy_state(self):
        with db(self.path, True) as c:
            for trigger in ("record_intent_insert", "record_intent_update", "immutable_reserved_terms"):
                c.execute(f"drop trigger {trigger}")
            c.execute("drop table execution_limits")
            c.execute("drop table order_transitions")
            c.execute("pragma user_version=3")
            c.execute("insert into intents(id,state) values('unknown','dispatching')")
        init(self.path)
        init(self.path)
        with db(self.path) as c:
            self.assertEqual([tuple(r) for r in c.execute("select intent,state from order_transitions")],
                             [("unknown", "dispatching")])
            self.assertIsNone(c.execute("select 1 from execution_limits").fetchone())
        self.assertEqual(len(list((self.path.parent / "backups").glob("*.sqlite"))), 1)
