"""Migration coverage for both historical version 3 shapes and earlier state."""
import tempfile
import unittest
from unittest.mock import patch

from experiment_store import append, needed
from paper_store import SCHEMA_VERSION, db, get, init, now, put
import test_hourly as fixtures


class ExecutionSchema(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.Hourly()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.path = fixture.p

    def downgrade(self, version, *, accounting, execution):
        with db(self.path, True) as c:
            if not accounting:
                for table in ('portfolio_order_terms', 'portfolio_fees', 'portfolio_fill_receipts', 'portfolio_bids'):
                    c.execute(f'DROP TABLE {table}')
                c.execute('DROP INDEX fills_by_intent')
                c.execute('ALTER TABLE decision_snapshots DROP COLUMN decided_at')
                c.execute('DROP TABLE outcomes')
                c.execute("""CREATE TABLE outcomes(id TEXT PRIMARY KEY,lot TEXT,strategy TEXT,symbol TEXT,
                             qty TEXT,entry REAL,exit REAL,gross REAL,at TEXT)""")
            if not execution:
                for trigger in ('record_intent_insert', 'record_intent_update', 'immutable_reserved_terms'):
                    c.execute(f'DROP TRIGGER {trigger}')
                c.execute('DROP TABLE execution_limits')
                c.execute('DROP TABLE order_transitions')
            c.execute(f'PRAGMA user_version={version}')

    def facts(self, *, accounting, execution):
        with db(self.path, True) as c:
            c.execute("""INSERT INTO intents(id,lot,symbol,strategy,side,qty,stop_gap,state,broker,created)
                         VALUES('entry','lot','AAPL','owner','buy','.01','2','submission_unknown','orig',?)""", (now(),))
            c.execute("INSERT INTO fills VALUES('fill','entry','.002','99.01234567890123456789',?)", (now(),))
            put(c, 'allocated_drawdown_halt', 'YES')
            put(c, 'writer_generation', '19')
            put(c, 'writer_ledger_identity', 'source-ledger')
            append(c, 'verification', 'original', {'receipt': 19})
            if accounting:
                c.execute("INSERT INTO portfolio_fees(fill,fee) VALUES('fill','.0000000000001')")
            if execution:
                c.execute("INSERT INTO execution_limits VALUES('entry','acct','asset-AAPL','manifest','100')")

    def check(self):
        init(self.path)
        init(self.path)
        with db(self.path) as c:
            self.assertEqual(c.execute('PRAGMA user_version').fetchone()[0], SCHEMA_VERSION)
            self.assertEqual(tuple(c.execute('SELECT id,state,broker FROM intents').fetchone()),
                             ('entry', 'submission_unknown', 'orig'))
            self.assertEqual(c.execute("SELECT price FROM fills WHERE id='fill'").fetchone()[0],
                             '99.01234567890123456789')
            self.assertEqual(get(c, 'writer_generation'), '19')
            self.assertEqual(get(c, 'writer_ledger_identity'), 'source-ledger')
            self.assertEqual(get(c, 'allocated_drawdown_halt'), 'YES')
            self.assertEqual(needed(c, 'verification', 'original'), {'receipt': 19})
            self.assertEqual(c.execute('SELECT count(*) FROM order_transitions').fetchone()[0], 1)
        return list((self.path.parent / 'backups').glob('*.sqlite'))

    def test_v2_installs_both_contracts_after_verified_backup(self):
        self.downgrade(2, accounting=False, execution=False)
        self.facts(accounting=False, execution=False)
        backup, = self.check()
        with db(backup) as c:
            self.assertEqual(c.execute('PRAGMA user_version').fetchone()[0], 2)

    def test_accounting_v3_keeps_decimal_fee(self):
        self.downgrade(3, accounting=True, execution=False)
        self.facts(accounting=True, execution=False)
        self.assertEqual(len(self.check()), 1)
        with db(self.path) as c:
            self.assertEqual(c.execute('SELECT fee FROM portfolio_fees').fetchone()[0], '.0000000000001')

    def test_execution_v3_keeps_original_terms_and_rolls_back_on_failure(self):
        self.downgrade(3, accounting=False, execution=True)
        self.facts(accounting=False, execution=True)
        with patch('experiment_store.install', side_effect=OSError('interrupted migration')):
            with self.assertRaises(OSError):
                init(self.path)
        with db(self.path) as c:
            self.assertEqual(c.execute('PRAGMA user_version').fetchone()[0], 3)
            self.assertIsNone(c.execute("SELECT 1 FROM sqlite_schema WHERE name='portfolio_fees'").fetchone())
        self.assertEqual(len(self.check()), 2)  # pre-image kept for each attempt
        with db(self.path) as c:
            self.assertEqual(c.execute('SELECT manifest FROM execution_limits').fetchone()[0], 'manifest')
            self.assertIsNone(c.execute('SELECT * FROM portfolio_order_terms').fetchone())

    def test_partial_shape_is_rejected_before_backup_or_mutation(self):
        self.downgrade(3, accounting=False, execution=True)
        with db(self.path, True) as c:
            c.execute('DROP TABLE execution_limits')
        with self.assertRaisesRegex(ValueError, 'ambiguous'):
            init(self.path)
        with db(self.path) as c:
            self.assertEqual(c.execute('PRAGMA user_version').fetchone()[0], 3)
        self.assertFalse((self.path.parent / 'backups').exists())

    def test_role_binding_survives_restart(self):
        init(self.path, role='supervisor')
        with self.assertRaisesRegex(ValueError, 'different service'):
            init(self.path, role='research')
        with db(self.path) as c:
            self.assertEqual(get(c, 'state_role'), 'supervisor')
            self.assertTrue(get(c, 'operational_store_id'))
