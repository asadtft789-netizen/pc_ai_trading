"""Deterministic fixtures for retained IEX minutes without price imputation."""
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pandas as pd

from config import Settings, UniverseConfig
from distributed_research import ALLOWED, CURSOR, Inputs, eligible_panel, initialize, tick
from distributed_transfer import POLICY, SOURCE, checksum, encode, write_file
from equity_intake import DISPUTED, ORIGINAL, VERSION, EquityInbox
from experiment_store import append
from market_time import equity_sessions, minute_cuts
from paper_store import db, get
from research_director import _window
from research_gap import MINUTE, VERSION as COMPARISON, arm, target_cuts
from research_spec import research_features
from test_replay_scheduler import ADMITTED


DAY = date(2026, 12, 4)
NOW = datetime(2026, 12, 5, tzinfo=timezone.utc)
# Alpaca bars identify the open of the minute. The ledger uses its close.
MISSING_TSLA = pd.Timestamp('2026-12-04T19:53:00Z')
MISSING_QQQ = pd.Timestamp('2026-12-04T15:47:00Z')


class GapResearchTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        approvals = self.root / 'approvals'
        inbox = self.root / 'inbox'
        for path in (approvals, inbox):
            path.mkdir(mode=0o700)
        declaration = encode(dict(version=POLICY, source=SOURCE, generation='a' * 32,
                                  after=0, development=[DAY.isoformat()]))
        write_file(approvals / 'development.json', declaration)
        owner = self.root.stat().st_uid
        self.inputs = Inputs(inbox, owner, approvals, checksum(declaration), owner)
        self.settings = replace(Settings.load(), universe=UniverseConfig(list(ALLOWED)))
        self.path = self.root / 'research.sqlite'
        initialize(self.path, self.inputs)
        session, = equity_sessions(DAY, DAY + timedelta(days=1))
        rows = []
        for i, closed in enumerate(minute_cuts(session)):
            cut = datetime.fromtimestamp(closed, timezone.utc)
            for j, symbol in enumerate((*ALLOWED, 'QQQ')):
                if (symbol, cut) in {('TSLA', MISSING_TSLA), ('QQQ', MISSING_QQQ)}:
                    continue
                price = 100 + .05 * i + (i % 7) * .01 * j
                rows.append(dict(symbol=symbol, start=(cut - timedelta(minutes=1)).isoformat(),
                                 event_at=cut.isoformat(), available_at=cut.isoformat(),
                                 acquired_at=(cut + timedelta(seconds=15)).isoformat(), receipt='b' * 64,
                                 open=price, high=price + .2, low=price - .2, close=price + .1, volume=100 + i % 17))
        writer = EquityInbox(inbox, owner + 1, SOURCE)
        with db(self.path, True) as c:
            append(c, 'partition', f'equity/{DAY}', {'role': 'development'})
            for seq, offset in enumerate(range(0, len(rows), 256), start=1):
                packet = encode(dict(version=VERSION, source=SOURCE, origin='authorized_equity', sequence=seq,
                                     session=DAY.isoformat(), rows=rows[offset:offset + 256]))
                writer._accept(c, seq, packet, NOW, verified_source_clock=True)

    def test_incomplete_session_reaches_registered_director(self):
        with db(self.path) as c:
            panel, _, coverage = eligible_panel(c, self.inputs.approval(), NOW)
            # A single missing raw minute suppressed the whole V2.2 hourly aggregate.
            self.assertFalse(c.execute("SELECT 1 FROM usable_bars WHERE symbol='TSLA' AND t LIKE '%20:30:00%'").fetchone())
        self.assertEqual((coverage['rows'], coverage['missing_minutes']), (1949, 1))
        self.assertNotIn(('TSLA', MISSING_TSLA), panel.index)
        self.assertIn(('AAPL', MISSING_TSLA), panel.index)
        self.assertNotIn('QQQ', panel.index.get_level_values('symbol'))
        results = tick(self.path, self.inputs, ADMITTED, NOW, receipt_aware=False)
        self.assertEqual(results['director']['state'], 'development', results)
        self.assertEqual(results['director']['jobs'], {'completed': 7})
        self.assertEqual(results['director']['lessons'], 7)
        self.assertEqual(tick(self.path, self.inputs, ADMITTED, NOW, receipt_aware=False)['director']['state'], 'unchanged')
        with db(self.path) as c:
            self.assertEqual(json.loads(get(c, CURSOR))['sequence'], 0)
            jobs = [(json.loads(request), json.loads(result)) for request, result in
                    c.execute('SELECT request,result FROM research_jobs')]
        self.assertTrue(all(request['protocol']['endpoint']['version'] == COMPARISON for request, _ in jobs))
        measured = [result for _, result in jobs if result['candidate'] and result['candidate']['episodes']]
        self.assertTrue(measured)
        self.assertTrue(all(item['reason'] == 'insufficient_differing_decisions_or_episodes' for item in measured))

    def test_gap_drops_targets_and_resets_only_the_affected_feature_history(self):
        with db(self.path) as c:
            raw, _, _ = eligible_panel(c, self.inputs.approval(), NOW)
        panel, routing, _, _ = _window(self.path, raw, {}, self.settings, 'historical', gap_aware=True)
        cuts = target_cuts(panel, set(ALLOWED) - {'SPY'})
        self.assertTrue(all(MISSING_TSLA - i * MINUTE not in cuts for i in (0, 1, 2)))
        self.assertIn(MISSING_TSLA - 3 * MINUTE, cuts)
        self.assertIn(MISSING_TSLA + MINUTE, cuts)
        self.assertEqual(cuts[-1], pd.Timestamp('2026-12-04T20:58:00Z'))
        features = research_features(panel)
        after = MISSING_TSLA + MINUTE
        self.assertTrue(pd.isna(features.loc[('TSLA', after), 'return_1']))
        self.assertTrue(pd.notna(features.loc[('AAPL', after), 'return_1']))
        self.assertNotEqual(routing[after.isoformat()], 'unknown')
        changed = raw.copy()
        later = changed.index.get_level_values('timestamp') > after
        changed.loc[later, ['open', 'high', 'low', 'close']] *= 20
        revised, revised_routing, _, _ = _window(self.path, changed, {}, self.settings, 'historical', gap_aware=True)
        pd.testing.assert_series_equal(features.loc[('AAPL', after)], research_features(revised).loc[('AAPL', after)])
        self.assertEqual(routing[after.isoformat()], revised_routing[after.isoformat()])

    def test_late_and_disputed_originals_leave_holes(self):
        cut = MISSING_TSLA - 5 * MINUTE
        start = (cut - MINUTE).isoformat()
        with db(self.path, True) as c:
            append(c, DISPUTED, f'NVDA/{start}', {'original': ORIGINAL})
        with db(self.path) as c:
            raw, _, _ = eligible_panel(c, self.inputs.approval(), NOW)
        self.assertNotIn(('NVDA', cut), raw.index)
        self.assertIn(('AAPL', cut), raw.index)
        raw.loc[('SPY', cut), 'received_at'] = (cut + MINUTE).isoformat()
        _, routing, _, _ = _window(self.path, raw, {}, self.settings, 'historical', gap_aware=True)
        self.assertEqual(routing[cut.isoformat()], 'unknown')
        self.assertEqual(routing[(cut + 2 * MINUTE).isoformat()], 'unknown')

    def test_episode_prices_are_taken_at_registered_cuts(self):
        with db(self.path) as c:
            raw, _, _ = eligible_panel(c, self.inputs.approval(), NOW)
        signal = pd.Series(False, index=raw.index)
        cut = MISSING_TSLA - 3 * MINUTE
        signal.loc[('AAPL', cut)] = True
        signal.loc[('MSFT', cut)] = True
        metrics, _, episodes = arm(raw, signal, [DAY], self.settings)
        actual_target = raw.loc[('AAPL', cut + 2 * MINUTE)]
        self.assertEqual(episodes, {(cut + MINUTE).isoformat():
                                    ('AAPL', (cut + 2 * MINUTE).isoformat(), actual_target.close)})
        self.assertAlmostEqual(metrics['net_usd'], actual_target.close / actual_target.open - 1 - .001)
