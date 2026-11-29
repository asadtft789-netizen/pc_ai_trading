"""Offline regressions for protected calendars and independent consumer recovery."""
from dataclasses import replace
from datetime import date
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import numpy as np
import pandas as pd

from config import Settings, UniverseConfig
from experiment_store import ExperimentIntegrityError, append, needed, read
from main import research_tick
from market_time import equity_sessions
from paper_store import db, get, init
from research_consumers import ResearchRetry, run_consumer
from research_director import _window, direct
from research_experience import sync_experience
from research_jobs import install_jobs, recover_jobs, register_job, run_next
from research_lab import endpoint, evaluate_experiment
from research_spec import research_features
from test_research_director import pulse, tape
from research_proposal import MockProposalProvider


class ResearchResilienceTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = init(Path(tmp.name) / 'paper.sqlite')
        self.settings = replace(Settings.load(), universe=UniverseConfig(['AAPL', 'SPY']))

    def panel(self, first=date(2025, 1, 2), stop=date(2025, 7, 1)):
        sessions = equity_sessions(first, stop)
        ends = pd.to_datetime([t for s in sessions for t in s.cuts], unit='s', utc=True)
        starts = pd.to_datetime([t for s in sessions for t in (s.opened, *s.cuts[:-1])], unit='s', utc=True)
        phase = np.arange(len(ends))
        close = 100 + .04 * phase + .05 * np.sin(phase)
        def rows(symbol):
            index = pd.MultiIndex.from_product([[symbol], ends], names=['symbol', 'timestamp'])
            return pd.DataFrame(dict(open=close, high=close + 1, low=close - 1, close=close,
                                     volume=100 + (phase % 4)*100, interval_start=starts,
                                     interval_end=ends, interval_kind='XNYS_1m',
                                     feed='offline-test', received_at=ends), index=index)
        return pd.concat([rows('AAPL'), rows('SPY')]), sessions

    def protect(self, *sessions):
        with db(self.path, True) as c:
            for session in sessions:
                append(c, 'partition', 'equity/' + session.label, {'role': 'reserved'})

    def test_interior_and_boundary_protection_restarts_warmup_and_registers_v2(self):
        raw, sessions = self.panel()
        protected = [sessions[0], sessions[len(sessions)//2], sessions[-1]]
        self.protect(*protected)
        days = raw.index.get_level_values('timestamp').strftime('%Y-%m-%d')
        # Invalid protected prices must never enter feature or regime calculations.
        raw.loc[days.isin([s.label for s in protected]), 'low'] = -1
        permitted, routes, scope, facts = _window(self.path, raw, {}, self.settings, 'historical')
        self.assertNotEqual(scope, 'unknown', facts)
        self.assertEqual(facts['development_window']['protected'], [s.label for s in protected])
        self.assertEqual(len(permitted), len(raw)//2 - sum(len(s.cuts) for s in protected))
        restart = pd.Timestamp(sessions[len(sessions)//2 + 1].cuts[0], unit='s', tz='UTC')
        self.assertFalse(permitted.loc[('AAPL', restart), 'history_ready'])
        self.assertEqual(routes[restart.isoformat()], 'unknown')
        self.assertTrue(permitted.history_ready.iloc[-1])
        spec = pulse('ge', 1.25)
        cycle = direct(self.path, self.settings, raw, {},
                       provider=MockProposalProvider([spec.to_dict()] * 5))
        with db(self.path) as c:
            job = c.execute("SELECT * FROM research_jobs WHERE batch=? ORDER BY rowid", (cycle['batch'],)).fetchone()
            req = needed(c, 'exploratory_registration', job['id'])
            self.assertEqual(req['protocol']['endpoint'], endpoint('screen', partitioned=True))
            self.assertEqual(req['protocol']['development_window'], facts['development_window'])
            result = needed(c, 'exploratory_result', job['id'])['result']
        self.assertEqual(result['coverage']['permitted_runs'], [
            [sessions[1].label, sessions[len(sessions)//2 - 1].label],
            [sessions[len(sessions)//2 + 1].label, sessions[-2].label]])
        self.assertEqual(result['candidate']['execution_model'], 'exploratory_legacy_next_open_proxy')
        self.assertEqual(direct(self.path, self.settings, raw, {}), cycle)

        legacy = json.loads(json.dumps(req))
        del legacy['protocol']['development_window']
        legacy['protocol']['endpoint'] = endpoint('screen')
        old = evaluate_experiment(legacy, permitted, research_features(permitted), routes, self.settings)
        self.assertEqual(old['reason'], 'incomplete_market_calendar')
        late = permitted.assign(received_at=permitted.received_at.to_list())
        late.iloc[0, late.columns.get_loc('received_at')] = '2026-01-01T00:00:00+00:00'
        result = evaluate_experiment(req, late, research_features(late), routes, self.settings)
        self.assertEqual(result['reason'], 'receipt_after_frozen_cutoff')

    def test_unrelated_gap_adjacent_to_protected_session_is_rejected(self):
        raw, sessions = self.panel()
        self.protect(sessions[4])
        for missing in (sessions[5].cuts[:1], sessions[8].cuts[:1], sessions[9].cuts):
            cuts = pd.to_datetime(missing, unit='s', utc=True)
            broken = raw.loc[~raw.index.get_level_values('timestamp').isin(cuts)]
            result = direct(self.path, self.settings, broken, {})
            self.assertEqual(result['reason'], 'incomplete_market_calendar')

    def test_insufficient_contiguous_history_waits_and_future_receipt_fails(self):
        raw, sessions = self.panel(stop=date(2025, 3, 21))
        self.protect(sessions[len(sessions)//2])
        result = direct(self.path, self.settings, raw, {})
        self.assertEqual(result['reason'], 'anchor_regime_unavailable')
        raw['received_at'] = pd.Timestamp('2099-01-01', tz='UTC')
        self.assertEqual(direct(self.path, self.settings, raw, {})['reason'], 'receipt_after_frozen_cutoff')
        with db(self.path) as c:
            self.assertEqual(c.execute('SELECT count(*) FROM research_jobs').fetchone()[0], 0)

    def test_tick_isolates_each_recoverable_consumer_and_retry_survives_next_tick(self):
        ingest = Mock(diagnostics=[])
        ingest.get_train_test_split.return_value = (pd.DataFrame(), pd.DataFrame())
        for failed, failing_index in (('closed_campaigns', 0), ('experience', 1), ('director', 2)):
            with self.subTest(failed=failed):
                path = init(self.path.with_name(failed + '.sqlite'))
                callbacks = [Mock(return_value=[]), Mock(return_value={'episodes': 1}),
                             Mock(return_value={'state': 'development'})]
                broken = callbacks[failing_index]
                broken.side_effect = ResearchRetry('private detail')
                with patch('main.observe_new_bars', return_value='observed'), \
                     patch('campaign_evidence.expire_campaigns', callbacks[0]), \
                     patch('research_experience.sync_experience', callbacks[1]), \
                     patch('research_director.direct', callbacks[2]):
                    def tick():
                        return research_tick(path, self.settings, ingest, None)
                    status = tick()
                    self.assertEqual(status[failed]['state'], 'retry_pending')
                    self.assertNotIn('private detail', repr(status))
                    self.assertEqual([c.call_count for c in callbacks], [1, 1, 1])
                    self.assertEqual(tick()[failed]['state'], 'retry_wait')
                    self.assertEqual(broken.call_count, 1)
                    broken.side_effect = None
                    with patch('research_consumers.run_consumer',
                               side_effect=lambda *args: run_consumer(*args, clock=lambda: status[failed]['retry_at'])):
                        self.assertEqual(tick()[failed], broken.return_value)
                    with db(path) as c:
                        saved = json.loads(get(c, 'research_consumer/' + failed))
                        self.assertEqual(saved['failures'], 0)
                        self.assertIn('last_completed_at', saved)

    def test_experience_rolls_back_output_and_receipt_then_replays_once(self):
        from research_experience import _receipt

        with db(self.path, True) as c:
            c.execute("INSERT INTO decisions(symbol,t,target,regime) VALUES('AAPL','2025-09-08T10:00:00Z',0,'trend_up')")
        def after_receipt(*args):
            _receipt(*args)
            raise ResearchRetry('interrupted')
        with patch('research_experience._receipt', side_effect=after_receipt):
            with self.assertRaises(ResearchRetry):
                sync_experience(self.path, origin='synthetic')
        with db(self.path) as c:
            self.assertFalse(c.execute("SELECT 1 FROM sqlite_master WHERE name='experience_receipts'").fetchone())
        self.assertEqual(sync_experience(self.path, origin='synthetic')['decisions'], 1)
        self.assertEqual(sync_experience(self.path, origin='synthetic')['decisions'], 0)

    def test_director_keeps_terminal_job_but_rolls_back_uncommitted_result_receipt(self):
        from research_director import _receive
        frame, routing = tape()
        def run():
            return direct(self.path, self.settings, frame, routing, origin='synthetic')
        def after_receive(c):
            _receive(c)
            if get(c, 'director_result_sequence'):
                raise ResearchRetry('interrupted')
        with patch('research_director._receive', side_effect=after_receive):
            failure = run_consumer(self.path, 'director', run, clock=lambda: 1000)
        self.assertEqual(failure['state'], 'retry_pending')
        with db(self.path) as c:
            job, = c.execute("SELECT id FROM research_jobs WHERE state='completed'").fetchone()
            self.assertEqual(needed(c, 'exploratory_registration', job)['registration_id'], job)
            self.assertIsNone(read(c, 'exploratory_result', job))
            self.assertIsNone(get(c, 'director_result_sequence'))
            self.assertEqual(c.execute('SELECT count(*) FROM director_receipts').fetchone()[0], 0)
        result = run_consumer(self.path, 'director', run, clock=lambda: failure['retry_at'])
        with db(self.path) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM research_job_events WHERE job=? AND state='running'",
                                       (job,)).fetchone()[0], 1)
            self.assertEqual(c.execute('SELECT count(*) FROM director_receipts').fetchone()[0], result['lessons'])

    def test_retry_delay_is_bounded_and_shared_integrity_errors_propagate(self):
        current = 1000.
        failure = Mock(side_effect=ResearchRetry('transient'))
        for _ in range(9):
            attempt = run_consumer(self.path, 'experience', failure, clock=lambda: current)
            self.assertLessEqual(attempt['retry_at'] - current, 1800)
            current = attempt['retry_at']
        self.assertEqual(failure.call_count, 9)
        self.assertEqual(attempt['failures'], 6)
        for index, error in enumerate((ExperimentIntegrityError('altered record'), PermissionError('authority'),
                                       sqlite3.DatabaseError('corrupt shared ledger'))):
            path = init(self.path.with_name(f'unsafe-{index}.sqlite'))
            with db(path, True) as c:
                install_jobs(c)
                register_job(c, 'broken', {}, batch='a', lane=0, priority=0, deadline=1090, now=1000)
            callback = Mock(side_effect=error)
            with self.assertRaises(type(error)):
                run_consumer(path, 'director', lambda: run_next(path, callback, clock=lambda: 1000))
            with db(path) as c:
                self.assertIsNone(get(c, 'research_consumer/director'))
                self.assertIsNone(c.execute("SELECT terminal_seq FROM research_jobs").fetchone()[0])
            if index < 2:
                with self.assertRaises(ExperimentIntegrityError):
                    recover_jobs(path, clock=lambda: 2000)



if __name__ == '__main__':
    unittest.main()
