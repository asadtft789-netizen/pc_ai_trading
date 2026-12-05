"""Synthetic timing with the audit's counts. Acquisition times and prices are planted."""
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from hashlib import file_digest
import json
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
import unittest

import pandas as pd

from config import Settings, UniverseConfig
from distributed_research import ALLOWED, Inputs, eligible_panel, initialize, tick
from distributed_transfer import POLICY, SOURCE, checksum, encode, write_file
from equity_intake import ORIGINAL
from experiment_store import append
from market_time import MINUTE_INTERVAL, equity_sessions, minute_cuts
from paper_store import db
from receipt_benchmark import benchmark, latency
from research_director import direct
from research_receipt import HORIZONS, LOOKBACK, MINUTE, VERSION, prepare
from sqlite_snapshot import copy_verified
from test_replay_scheduler import ADMITTED


DAY = date(2026, 12, 4)
NOW = datetime(2026, 12, 5, tzinfo=timezone.utc)
SYMBOLS = sorted(set(ALLOWED) - {'SPY'})


def fixture_minutes(day, crowded):
    cuts = tuple(minute_cuts(day))
    absent = {(262, 'TSLA'), (76, 'NVDA')} if crowded else set()
    cells = [(i, symbol) for i in range(len(cuts)) for symbol in ALLOWED if (i, symbol) not in absent]
    late = {(i, symbol) for i, symbol in cells if crowded and i % 29 == 28}
    if crowded:
        late.update(Random(222).sample([cell for cell in cells if cell[0] >= 29 and cell not in late], 534 - len(late)))
    for i, symbol in cells:
        cut = datetime.fromtimestamp(cuts[i], timezone.utc)
        index = ALLOWED.index(symbol)
        price = 100 + i / 20 + (i % 7) * .01 * index
        seconds = 70 + (i * 11 + index * 13) % 130 if (i, symbol) in late else 15 + i % 30
        start = (cut - timedelta(minutes=1)).isoformat()
        yield f'{symbol}/{start}', dict(symbol=symbol, start=start, event_at=cut.isoformat(), available_at=cut.isoformat(),
                                        acquired_at=(cut + timedelta(seconds=seconds)).isoformat(), receipt='b' * 64,
                                        open=price, high=price + .2, low=price - .2, close=price + .1, volume=100 + i % 17)


class ReceiptEndpointTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        inbox, approvals = self.root / 'inbox', self.root / 'approvals'
        for directory in (inbox, approvals):
            directory.mkdir(mode=0o700)
        declaration = encode(dict(version=POLICY, source=SOURCE, generation='a' * 32, after=0,
                                  development=[DAY.isoformat()]))
        write_file(approvals / 'development.json', declaration)
        owner = self.root.stat().st_uid
        self.inputs = Inputs(inbox, owner, approvals, checksum(declaration), owner)
        self.ledger = self.root / 'research.sqlite'
        initialize(self.ledger, self.inputs)
        day, = equity_sessions(DAY, DAY + timedelta(days=1))
        with db(self.ledger, True) as c:
            append(c, 'partition', f'equity/{DAY}', {'role': 'development'})
            for identity, original in fixture_minutes(day, crowded=True):
                append(c, ORIGINAL, identity, original)

    def raw(self):
        with db(self.ledger) as c:
            return eligible_panel(c, self.inputs.approval(), NOW)[0]

    def test_counts_matched_fixture_runs_both_horizons_under_existing_budget(self):
        distribution = latency(self.raw())
        self.assertEqual((distribution['observed'], distribution['at_or_after_60s'], distribution['timely_before_60s']),
                         (1948, 534, 1414))
        self.assertEqual(distribution['longest_timely_common'], 28)
        old = tick(self.ledger, self.inputs, ADMITTED, NOW, receipt_aware=False)['director']
        self.assertEqual(old['reason'], 'no_ready_minute_windows')
        new = tick(self.ledger, self.inputs, ADMITTED, NOW)['director']
        self.assertEqual(new['state'], 'development', new)
        self.assertTrue(all(new['horizons'][str(h)]['paired_targets'] > 0 for h in HORIZONS))
        with db(self.ledger) as c:
            budget = int(c.execute("SELECT v FROM meta WHERE k LIKE 'development_reserved/%'").fetchone()[0])
            jobs = [json.loads(row[0]) for row in c.execute("SELECT request FROM research_jobs WHERE state='completed'")]
            self.assertEqual(len(jobs), new['lessons'])
            self.assertTrue(c.execute('SELECT 1 FROM research_evidence WHERE id=?', (old['observation'],)).fetchone())
            self.assertLessEqual(budget, 100)
        self.assertEqual({x['protocol']['endpoint']['horizon_minutes'] for x in jobs}, set(HORIZONS))
        self.assertTrue(all(x['protocol']['endpoint']['minimum_episodes'] == 20 for x in jobs))
        self.assertTrue(all(x['protocol']['endpoint']['version'] == VERSION for x in jobs))
        self.assertEqual(tick(self.ledger, self.inputs, ADMITTED, NOW)['director']['state'], 'unchanged')

    def test_original_receipts_must_precede_decision_and_future_prices_cannot_change_features(self):
        raw = self.raw()
        study = prepare(self.ledger, raw, SYMBOLS)
        decision = study.clock.index[8]
        evidence = study.clock.loc[decision]
        self.assertLess(evidence.received_by, decision)
        cuts = raw.index.get_level_values('timestamp')
        used = raw.loc[(cuts <= evidence.feature_cut) & (cuts > evidence.feature_cut - LOOKBACK * MINUTE)]
        receipts = pd.to_datetime(used.received_at, utc=True, format='ISO8601')
        self.assertEqual(len(used), LOOKBACK * len(ALLOWED))
        self.assertTrue((receipts < decision).all())
        self.assertTrue((receipts >= used.index.get_level_values('timestamp') + MINUTE).any())
        perturbed = raw.copy()
        perturbed.loc[cuts > decision, ['open', 'high', 'low', 'close']] *= 10
        changed = prepare(self.ledger, perturbed, SYMBOLS)
        pd.testing.assert_series_equal(study.features.loc[('AAPL', decision)], changed.features.loc[('AAPL', decision)])
        pd.testing.assert_series_equal(evidence, changed.clock.loc[decision])
        perturbed.loc[('AAPL', evidence.feature_cut), 'received_at'] = decision.isoformat()
        changed = prepare(self.ledger, perturbed, SYMBOLS)
        if decision in changed.clock.index:
            self.assertLess(changed.clock.loc[decision, 'feature_cut'], evidence.feature_cut)

    def test_missing_future_bar_censors_target_without_affecting_prior_features(self):
        raw = self.raw()
        study = prepare(self.ledger, raw, SYMBOLS)
        for horizon in HORIZONS:
            with self.subTest(horizon=horizon):
                decisions = study.targets[horizon]
                self.assertTrue(((decisions[1:] - decisions[:-1]) >= horizon * MINUTE).all())
                decision = decisions[6]
                missing = ('TSLA', decision + 2 * MINUTE)
                changed = prepare(self.ledger, raw.drop(index=missing), SYMBOLS)
                self.assertNotIn(decision, changed.targets[horizon])
                pd.testing.assert_series_equal(study.clock.loc[decision], changed.clock.loc[decision])

    def test_new_endpoint_preserves_prior_registrations_and_receipts(self):
        settings = replace(Settings.load(), universe=UniverseConfig(list(ALLOWED)))
        day, = equity_sessions(DAY, DAY + timedelta(days=1))
        rows = []
        for _, bar in fixture_minutes(day, crowded=False):
            cut = pd.Timestamp(bar['event_at'])
            rows.append(dict(symbol=bar['symbol'], timestamp=cut, interval_start=cut - MINUTE, interval_end=cut,
                             interval_kind=MINUTE_INTERVAL, feed='authorized_equity/' + SOURCE,
                             received_at=bar['acquired_at'], **{k: bar[k] for k in ('open', 'high', 'low', 'close', 'volume')}))
        timely = pd.DataFrame(rows).set_index(['symbol', 'timestamp'])
        legacy = direct(self.ledger, settings, timely, {}, origin='historical', adaptive=True, gap_aware=True)
        self.assertGreater(legacy['lessons'], 0)
        with db(self.ledger) as c:
            prior = dict(c.execute("SELECT id,body FROM experiment_records WHERE kind='exploratory_registration'"))
        new = tick(self.ledger, self.inputs, ADMITTED, NOW)['director']
        self.assertGreater(new['lessons'], 0)
        self.assertNotEqual(legacy['batch'], new['batch'])
        with db(self.ledger) as c:
            current = dict(c.execute("SELECT id,body FROM experiment_records WHERE kind='exploratory_registration'"))
            receipts = c.execute('SELECT count(*) FROM director_receipts WHERE batch=?', (legacy['batch'],)).fetchone()[0]
        self.assertTrue(prior.items() <= current.items())
        self.assertEqual(legacy['lessons'], receipts)

    def test_sealed_benchmark_rejects_wrong_pin_and_leaves_input_unchanged(self):
        snapshot = copy_verified(self.ledger, self.root / 'sealed.sqlite')
        with snapshot.open('rb') as stream:
            expected = file_digest(stream, 'sha256').hexdigest()
        with self.assertRaisesRegex(ValueError, 'pin mismatch'):
            benchmark(snapshot, '0' * 64, self.inputs.approvals, self.inputs.pin, DAY, approval_owner=self.inputs.owner)
        result = benchmark(snapshot, expected, self.inputs.approvals, self.inputs.pin, DAY, approval_owner=self.inputs.owner)
        self.assertEqual(set(result['jobs_by_horizon']), {'5', '15'})
        self.assertEqual(result['acquisition_latency']['timely_before_60s'], 1414)
        self.assertTrue(all(x['receipt_committed'] for jobs in result['jobs_by_horizon'].values() for x in jobs))
        with snapshot.open('rb') as stream:
            self.assertEqual(file_digest(stream, 'sha256').hexdigest(), expected)
