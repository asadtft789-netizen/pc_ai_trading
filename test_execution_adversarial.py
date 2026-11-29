"""Faults injected at the broker acknowledgement and research credential boundaries."""
import os
import tempfile
import unittest
from copy import copy
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import test_hourly as fixtures
from config import Settings
from dashboard.paper_view import read_view
from data_ingestor import DataIngestor, EquityFeedUnavailable, require_research_environment
from executor import StrategyExecutor
from paper_store import db, get, now, put


class DispatchFaults(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.Hourly()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.bar = self.fixture.seed_decision()
        entries = patch.dict(os.environ, {'PAPER_ENTRIES_ENABLED': 'YES'})
        entries.start()
        self.addCleanup(entries.stop)

    def enter(self):
        return self.fixture.e._open_position('AAPL', '.01', 's', '2', self.bar)

    def intent(self):
        with db(self.fixture.p) as c:
            row, = c.execute('select id,broker,state from intents')
            return tuple(row)

    def test_interruption_after_acceptance_preserves_original_id_through_restart(self):
        f = self.fixture
        send = f.b.submit_protected

        def interrupt(*args):
            send(*args)
            raise SystemExit('simulated process termination')

        with patch.object(f.b, 'submit_protected', side_effect=interrupt), self.assertRaises(SystemExit):
            self.enter()
        cid, = f.b.submits
        self.assertEqual(self.intent(), (cid, None, 'dispatching'))

        f.e.close()
        f.e = StrategyExecutor.for_simulation(f.p, f.b, f.s)
        self.addCleanup(f.e.close)
        with patch.object(f.b, 'lookup', side_effect=TimeoutError):
            self.assertFalse(f.e.reconcile_trades()[1])
            self.assertIsNone(self.enter())
        self.assertTrue(f.e.reconcile_trades()[1])
        self.assertEqual(self.intent(), (cid, f.b.orders[cid].id, 'new'))
        self.assertIsNone(self.enter())
        self.assertEqual(f.b.submits, [cid])

    def test_changed_quantity_in_ack_resolves_only_by_independent_lookup(self):
        f = self.fixture
        send = f.b.submit_protected

        def malformed_ack(*args):
            response = copy(send(*args))
            response.qty += Decimal('.001')
            return response

        with patch.object(f.b, 'submit_protected', side_effect=malformed_ack):
            self.assertIsNone(self.enter())
        cid, = f.b.submits
        self.assertEqual(self.intent(), (cid, None, 'submission_unknown'))
        self.assertTrue(f.e.reconcile_trades()[1])
        self.assertEqual(self.intent(), (cid, f.b.orders[cid].id, 'new'))
        self.assertEqual(f.b.submits, [cid])

    def test_foreign_instrument_in_ack_never_binds_the_broker_id(self):
        f = self.fixture
        send = f.b.submit_protected

        def malformed_ack(*args):
            response = copy(send(*args))
            response.asset_id = 'foreign-instrument'
            return response

        with patch.object(f.b, 'submit_protected', side_effect=malformed_ack):
            self.assertIsNone(self.enter())
        cid, = f.b.submits
        self.assertEqual(self.intent(), (cid, None, 'submission_unknown'))
        self.assertTrue(f.e.reconcile_trades()[1])
        self.assertEqual(self.intent(), (cid, f.b.orders[cid].id, 'new'))
        self.assertEqual(f.b.submits, [cid])

    def test_reconciliation_refuses_fill_after_writer_generation_changes(self):
        f = self.fixture
        order = self.enter()
        cid = order.client_order_id
        f.b.fill(cid, '.004', '100', now())

        def revoke_in_lookup(_):
            with db(f.p, True) as c:
                put(c, 'writer_generation', f.e._fence.generation + 1)
            return order

        with patch.object(f.b, 'lookup', side_effect=revoke_in_lookup):
            self.assertFalse(f.e.reconcile_trades()[1])
        with db(f.p) as c:
            self.assertEqual(c.execute('select count(*) from fills').fetchone()[0], 0)
            self.assertEqual(get(c, 'snapshot_reason'), 'supervisor_fence_changed')
        self.assertEqual(self.intent(), (cid, order.id, 'acknowledged'))
        self.assertEqual(f.b.submits, [cid])

    def test_journal_separates_dispatch_acknowledgement_lookup_fill_and_fee(self):
        f = self.fixture
        send = f.b.submit_protected

        def accepted_without_ack(*args):
            send(*args)
            raise TimeoutError

        def project():
            health = read_view('health', path=f.p)
            self.assertEqual(health['risk']['position_protection'], 'unverified')
            row, = health['recent_order_journal']
            return tuple(row[name] for name in ('state', 'dispatch_recorded', 'acknowledgement_recorded',
                                               'broker_order_identified', 'confirmed_fill_count', 'unknown_fee_count'))

        with patch.object(f.b, 'submit_protected', side_effect=accepted_without_ack):
            self.assertIsNone(self.enter())
        self.assertEqual(project(), ('submission_unknown', 1, 0, 0, 0, 0))
        self.assertTrue(f.e.reconcile_trades()[1])
        self.assertEqual(project(), ('new', 1, 0, 1, 0, 0))
        f.b.fill(f.b.submits[0], '.004', '100', now())
        self.assertTrue(f.e.reconcile_trades()[1])
        self.assertEqual(project(), ('partially_filled', 1, 0, 1, 1, 1))
        f.b.activity[0]['fee'] = '0.00'
        self.assertTrue(f.e.reconcile_trades()[1])
        self.assertEqual(project(), ('partially_filled', 1, 0, 1, 1, 0))


class ResearchCredentials(unittest.TestCase):
    def test_research_entry_point_uses_role_environment_and_skips_supervisor_file(self):
        import main
        loaded = []
        load = Settings.load

        def capture(path):
            loaded.append(load(path))
            return loaded[-1]

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '.env').touch(mode=0o600)
            (root / 'research.env').touch(mode=0o600)
            (root / '.env').write_text('ALPACA_API_SECRET=fixture-only\n')
            (root / 'research.env').write_text('MAX_DAILY_LOSS_USD=0.3\n')
            with patch('os.umask'), patch.object(main, 'ROOT', root), patch('sys.argv', ['main.py', 'research', '--once']), \
                    patch.dict(os.environ, {'PYTHON_DOTENV_DISABLED': '0', 'PHOENIX_RESEARCH_DB': str(root / 'research.sqlite')}), \
                    patch.object(Settings, 'load', side_effect=capture), \
                    patch.object(main, 'init', side_effect=InterruptedError), self.assertRaises(InterruptedError):
                main.main()
        self.assertEqual(loaded[0].risk.max_daily_loss_usd, 0.3)
        self.assertEqual(loaded[0].alpaca.api_secret, '')

    def test_research_rejects_ambient_or_injected_broker_credentials(self):
        for variable in ('ALPACA_API_SECRET', 'APCA_API_KEY_ID', 'APCA_API_OAUTH_TOKEN'):
            with self.subTest(variable=variable), patch.dict(os.environ, {variable: 'fixture-only'}):
                with self.assertRaisesRegex(ValueError, 'without broker credentials'):
                    require_research_environment()
        settings = Settings.load()
        unsafe = replace(settings, alpaca=replace(settings.alpaca, api_key='fixture-only'))
        with self.assertRaisesRegex(ValueError, 'forbidden'):
            DataIngestor(unsafe, None)

    def test_research_has_no_authenticated_client_and_reports_equity_feed_gap(self):
        from alpaca.data.timeframe import TimeFrame
        with patch('alpaca.data.historical.CryptoHistoricalDataClient') as crypto:
            ingest = DataIngestor(Settings.load(), None)
            crypto.assert_called_once_with()
        with self.assertRaises(EquityFeedUnavailable):
            ingest.fetch_bars(['AAPL'], TimeFrame.Minute, None, None)
