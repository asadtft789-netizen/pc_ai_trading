"""Versioned point-in-time features and paired targets on the retained XNYS minute clock."""
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from math import fsum, isfinite

import numpy as np
import pandas as pd

import adaptive_features
import feature_expression as engine
from experiment_store import ExperimentIntegrityError
from historical_validation import development_equity_panel
from hourly_features import validate_raw
from learning_loop import digest
from market_time import MINUTE_INTERVAL, equity_sessions, minute_cuts
from portfolio_policy import portfolio_entry_budget
from research import _input_digest
from research_gap import MINUTE
from research_spec import MOMENTUM_WINDOWS, RATE_LEVELS, VOLUME_RATIOS, StrategySpec


VERSION = 'paired-xnys-receipt-v1'
FEATURE_VERSION = 'xnys-completed-window-40/v1'
GATE_VERSION = 'phoenix-adaptive-gate/xnys-receipt-v1'
LOOKBACK = 40
MAX_AGE = 10
HORIZONS = (5, 15)
LANE_HORIZONS = (5, 15, 5, 15, 5)
LATE = np.iinfo(np.int64).max
FIELDS = ('open', 'high', 'low', 'close', 'volume')
BASE_FEATURES = {'relative_volume20', 'volatility_20', 'session_minutes',
                 *(f'return_{n}' for n in (1, *MOMENTUM_WINDOWS))}


def policy():
    return dict(version=VERSION, feature_window_minutes=LOOKBACK, maximum_feature_age_minutes=MAX_AGE,
                minimum_feature_age_minutes=1, horizons_minutes=list(HORIZONS), lane_horizons=list(LANE_HORIZONS),
                feature_version=FEATURE_VERSION, regime='spy-sma-5-vs-20-and-nonoverlapping-volatility/v1',
                calendar='XNYS_same_session_open_aligned_disjoint_targets',
                feature_clock='latest_complete_window_with_all_original_receipts_strictly_before_decision',
                target_clock='open_at_decision_through_exact_horizon_close')


def endpoint(action, lane):
    from research_lab import endpoint as previous_endpoint

    if action in ('guard_ablation', 'policy_delay'):
        raise ValueError('legacy policy flags are outside the receipt-aware feature contract')
    frozen = previous_endpoint(action, partitioned=True)
    frozen.update(version=VERSION, execution='exploratory_fixed_horizon_ohlc_proxy',
                  horizon_minutes=LANE_HORIZONS[lane], sample='paired_complete_nonoverlapping_target_paths')
    if action == 'delay':
        frozen['candidate'] = 'one_extra_scheduled_horizon_slot'
    return frozen


def proposal(lane, variant):
    """Enumerate bounded features that are defined on the registered observation window."""
    def leaf(name, op, value):
        return dict(feature=name, op=op, value=value)

    lookback = MOMENTUM_WINDOWS[variant % len(MOMENTUM_WINDOWS)]
    volume = VOLUME_RATIOS[variant % len(VOLUME_RATIOS)]
    volatility = RATE_LEVELS[variant % len(RATE_LEVELS)]
    momentum = leaf(f'return_{lookback}', 'gt', 0)
    contrarian = leaf(f'return_{lookback}', 'lt', 0)
    secondary = (
        [momentum, leaf('return_1', 'gt', 0)],
        [momentum, leaf('relative_volume20', 'ge', volume)],
        [contrarian, leaf('return_1', 'gt', 0)],
        [momentum, leaf('volatility_20', 'lt', volatility)],
        [contrarian, leaf('relative_volume20', 'ge', volume)],
    )
    return StrategySpec({'all': secondary[lane]}), dict(provider='deterministic', model=FEATURE_VERSION,
                                                      remote_requests=0, cost_usd=0)


def discover(variant):
    feature = adaptive_features.discover(variant, minute=True)
    feature.update(version=GATE_VERSION, availability='all_registered_window_receipts_before_decision')
    feature['identity'] = digest({k: v for k, v in feature.items() if k not in ('identity', 'description')})
    return feature


def spec_features(spec):
    def read(rule):
        if 'feature' in rule:
            yield rule['feature']
        else:
            for child in next(iter(rule.values())):
                yield from read(child)
    return set(read(spec['when']))


def _regime(close):
    changes = close.pct_change(fill_method=None)
    fast, slow = close.rolling(5).mean(), close.rolling(20).mean()
    direction = close.pct_change(5, fill_method=None)
    recent = changes.rolling(5).std()
    baseline = changes.shift(5).rolling(20).std()
    return np.select([recent > 2 * baseline, (fast > slow) & (direction > 0),
                      (fast < slow) & (direction < 0)], ['vol_expansion', 'trend_up', 'trend_down'],
                     default='range_quiet')


def _numeric(block, cuts, opening, symbols):
    close = block['close'][symbols]
    volume = block['volume'][symbols]
    values = {f'return_{n}': close.pct_change(n, fill_method=None) for n in (1, *MOMENTUM_WINDOWS)}
    values['relative_volume20'] = volume / volume.shift(1).rolling(20).mean().replace(0, np.nan)
    values['volatility_20'] = values['return_1'].rolling(20).std()
    values['session_minutes'] = pd.DataFrame({symbol: (cuts - opening) / MINUTE for symbol in symbols}, index=cuts)
    return pd.concat({name: values[name].stack(future_stack=True) for name in sorted(values)}, axis=1)


def _windows(cuts, receipts):
    """Choose the latest fully acquired window for each decision, using nanosecond clocks."""
    stamps = receipts.to_numpy(dtype='datetime64[ns]').view(np.int64)
    stamped = np.where(stamps == pd.NaT.value, LATE, stamps).max(axis=1)
    closed = np.full(len(cuts), LATE, dtype=np.int64)
    if len(cuts) >= LOOKBACK:
        closed[LOOKBACK - 1:] = np.lib.stride_tricks.sliding_window_view(stamped, LOOKBACK).max(axis=1)
    decisions = np.arange(len(cuts))
    picked = np.full(len(cuts), -1)
    for age in range(1, MAX_AGE + 1):
        source = decisions - age
        ready = (source >= 0) & (picked < 0) & (closed[source.clip(min=0)] < cuts.asi8)
        picked[ready] = source[ready]
    return picked, closed


@dataclass
class Study:
    panel: pd.DataFrame
    features: pd.DataFrame
    clock: pd.DataFrame
    grids: tuple
    targets: dict
    facts: dict
    scope: str

    def gate(self, feature):
        definition = {k: v for k, v in feature.items() if k not in ('identity', 'description')}
        expression = engine.Expression.from_dict(feature['expression'])
        references = expression.root.references()
        if (feature['identity'] != digest(definition) or feature['version'] != GATE_VERSION
                or feature['evaluator'] != adaptive_features.implementation() or feature['threshold'] != 0
                or feature['metadata'] != expression.metadata() or expression.metadata()['history'] > LOOKBACK
                or any(asset != 'self' or field not in FIELDS for asset, field in references)):
            raise ValueError('receipt-aware expression differs from the registered window')
        output = []
        for cuts in self.grids:
            clock = self.clock.loc[self.clock.index.intersection(cuts)]
            if clock.empty:
                continue
            for symbol in self.facts['symbols']:
                rows = self.panel.xs(symbol, level='symbol').reindex(cuts)
                receipts = pd.DatetimeIndex(rows.received_at).as_unit('ns')
                inputs = {(asset, field): engine.Values(rows[field].to_numpy(), receipts.asi8,
                          np.where(receipts.isna(), engine.MISSING, engine.READY).astype('uint8'))
                          for asset, field in references}
                result = engine.evaluate(expression, np.zeros(len(cuts), dtype=np.int64), inputs)
                selected = cuts.get_indexer(clock.feature_cut)
                if (selected < 0).any() or ((result.status[selected] == engine.READY)
                        & (result.availability[selected] >= clock.index.asi8)).any():
                    raise ExperimentIntegrityError('expression availability disagrees with frozen feature clock')
                values = result.value[selected]
                index = pd.MultiIndex.from_arrays([[symbol] * len(clock), clock.index], names=self.features.index.names)
                output.append(pd.Series(values, index=index))
        return pd.concat(output).reindex(self.features.index)


def prepare(path, raw, symbols):
    """Seal feature cuts before looking up any target, and record the exact evidence windows."""
    facts = dict(rows=len(raw), symbols=symbols)
    empty = Study(raw, pd.DataFrame(), pd.DataFrame(), (), {}, facts, 'unknown')
    if raw.empty:
        facts['reason'] = 'missing_development_data'
        return empty
    if raw.index.names != ['symbol', 'timestamp'] or raw.index.has_duplicates:
        raise ValueError('invalid original minute panel')
    if not symbols or 'SPY' in symbols or len(set(symbols)) != len(symbols):
        raise ValueError('receipt-aware research requires a fixed cohort and separate anchor')
    required = sorted([*symbols, 'SPY'])
    raw = raw.loc[raw.index.get_level_values('symbol').isin(required)].sort_index()
    if raw.empty:
        facts['reason'] = 'missing_development_data'
        return empty
    raw, window = development_equity_panel(path, raw)
    if raw.empty:
        facts['reason'] = 'no_unreserved_development_data'
        return empty
    times = raw.index.get_level_values('timestamp').tz_convert('UTC').as_unit('ns')
    if not isinstance(raw.received_at.dtype, pd.DatetimeTZDtype):
        if not raw.received_at.astype(str).str.contains(r'(?:[+-]\d{2}:?\d{2}|Z)$').all():
            raise ValueError('original receipt requires an explicit offset')
    receipts = pd.to_datetime(raw.received_at, utc=True, format='ISO8601', errors='raise').dt.as_unit('ns')
    starts = pd.DatetimeIndex(raw.interval_start).tz_convert('UTC').as_unit('ns')
    ends = pd.DatetimeIndex(raw.interval_end).tz_convert('UTC').as_unit('ns')
    if (not raw.interval_kind.eq(MINUTE_INTERVAL).all() or receipts.isna().any()
            or not (receipts >= times).all() or not starts.equals(times - MINUTE) or not ends.equals(times)
            or not raw.feed.str.startswith('authorized_equity/').all()):
        raise ValueError('invalid original minute provenance')
    validate_raw(raw)
    raw = raw.assign(received_at=receipts)
    window['available_by'] = receipts.max().isoformat()
    local = times.tz_convert('America/New_York')
    sessions = equity_sessions(local.min().date(), local.max().date() + pd.Timedelta(days=1))
    grids, clocks, features = [], [], []
    targets = {horizon: [] for horizon in HORIZONS}
    expected = {horizon: 0 for horizon in HORIZONS}
    armed = {horizon: 0 for horizon in HORIZONS}
    off_schedule = np.ones(len(raw), dtype=bool)
    for day in sessions:
        cuts = pd.to_datetime(minute_cuts(day), unit='s', utc=True).as_unit('ns')
        off_schedule &= ~times.isin(cuts)
        block = raw.loc[times.isin(cuts), [*FIELDS, 'received_at']].unstack('symbol')
        if block.empty:
            continue
        block = block.reindex(index=cuts, columns=pd.MultiIndex.from_product([[*FIELDS, 'received_at'], required]))
        opens = pd.Timestamp(day.opened, unit='s', tz='UTC')
        arrival = block['received_at'].apply(pd.to_datetime, utc=True)
        selected, known = _windows(cuts, arrival)
        raw_targets = block['close'][symbols].notna().all(axis=1)
        viable = set()
        for horizon in HORIZONS:
            scheduled = np.arange(horizon - 1, len(cuts) - horizon, horizon)
            complete_path = raw_targets.rolling(horizon).sum().to_numpy()
            expected[horizon] += len(scheduled)
            armed[horizon] += int((selected[scheduled] >= 0).sum())
            ready = scheduled[(selected[scheduled] >= 0) & (complete_path[scheduled + horizon] == horizon)]
            targets[horizon].extend(cuts[ready])
            viable.update(scheduled)
        ix = np.array(sorted(i for i in viable if selected[i] >= 0), dtype='int64')
        if not len(ix):
            continue
        source = selected[ix]
        old_late = arrival.ge(pd.Series(cuts + MINUTE, index=cuts), axis=0).any(axis=1).rolling(LOOKBACK).max()
        clock = pd.DataFrame(dict(feature_cut=cuts[source], received_by=pd.to_datetime(known[source], unit='ns', utc=True),
                                  regime=_regime(block['close']['SPY'])[source],
                                  used_late_minute=old_late.to_numpy()[source].astype(bool)), index=cuts[ix])
        clocks.append(clock)
        grids.append(cuts)
        numeric = _numeric(block, cuts, opens, symbols)
        values = numeric.reindex(pd.MultiIndex.from_product([clock.feature_cut, symbols]))
        values.index = pd.MultiIndex.from_product([clock.index, symbols], names=['timestamp', 'symbol'])
        features.append(values.reorder_levels(['symbol', 'timestamp']))
    if off_schedule.any():
        raise ValueError('original minute outside its scheduled XNYS window')
    facts.update(rows=len(raw), development_window=window, train_hash=_input_digest(raw),
                 receipt_hash=digest([stamp.isoformat() for stamp in receipts]),
                 first=times.min().isoformat(), last=times.max().isoformat(),
                 decision_timestamps=0, horizons={str(h): dict(scheduled=expected[h], feature_ready=armed[h],
                                        paired_targets=len(targets[h]), in_selected_regime=0) for h in HORIZONS})
    if not clocks:
        facts['reason'] = 'no_receipt_ready_windows'
        return empty
    clock = pd.concat(clocks)
    scope = clock.regime.iloc[-1]
    ready_targets = {h: pd.DatetimeIndex(targets[h], tz='UTC') for h in HORIZONS}
    for h, target in ready_targets.items():
        facts['horizons'][str(h)]['in_selected_regime'] = int(clock.loc[target, 'regime'].eq(scope).sum())
    facts.update(decision_timestamps=len(clock), recovered_late_decisions=int(clock.used_late_minute.sum()),
                 observed_regime_at=clock.index[-1].isoformat(),
                 decision_clock_hash=sha256(pd.util.hash_pandas_object(clock).to_numpy().tobytes()).hexdigest())
    if not any(len(values) for values in targets.values()):
        facts['reason'] = 'no_complete_receipt_targets'
        scope = 'unknown'
    return Study(raw, pd.concat(features).sort_index(), clock, tuple(grids), ready_targets, facts, scope)


def _arm(study, signal, days, horizon, risk):
    capital = risk.max_capital_usd
    unit = float(portfolio_entry_budget(*(Decimal(str(x)) for x in
                 (capital, capital, risk.max_order_size_usd, risk.max_position_usd))))
    cost = unit * (risk.spread_bps + risk.slippage_bps) / 20000 + risk.commission_per_order_usd
    if unit <= 0 or cost < 0 or not all(map(isfinite, (unit, capital, cost))):
        raise ValueError('invalid_cost_or_capital')
    chosen = signal[signal].sort_index(level=['timestamp', 'symbol'])
    chosen = chosen[~chosen.index.get_level_values('timestamp').duplicated()]
    pnl = {str(day): [] for day in sorted(set(days))}
    episodes = {}
    for symbol, decision in chosen.index:
        end = decision + horizon * MINUTE
        first_open = study.panel.at[(symbol, decision + MINUTE), 'open']
        last_close = study.panel.at[(symbol, end), 'close']
        pnl[str(decision.tz_convert('America/New_York').date())].append(unit * (last_close / first_open - 1) - 2 * cost)
        episodes[decision.isoformat()] = (symbol, end.isoformat(), float(last_close))
    totals = {day: fsum(items) for day, items in pnl.items()}
    worst = 0.
    for items in pnl.values():
        equity = peak = capital
        for value in items:
            equity += value
            peak = max(peak, equity)
            worst = min(worst, equity / peak - 1)
    return dict(net_usd=fsum(totals.values()), episodes=len(episodes), worst_session_drawdown=worst,
                execution_model='exploratory_fixed_horizon_ohlc_proxy'), totals, episodes


def evaluate(request, study, settings, seen_signal):
    action = request['experiment']
    frozen = endpoint(action, request['lane'])
    if request['protocol']['endpoint'] != frozen or request['protocol']['receipt_policy'] != policy():
        raise ValueError('receipt-aware endpoint differs from its registration')
    h = frozen['horizon_minutes']
    features = study.features
    times = features.index.get_level_values('timestamp')
    routing = pd.Series(study.clock.regime.reindex(times).to_numpy(), index=features.index)
    wins = times.isin(study.targets[h])
    eligible = routing.eq(request['scope']) & wins
    coverage = dict(study.facts['horizons'][str(h)], horizon_minutes=h)
    result = dict(outcome='inconclusive', direction='unknown', origin=request['origin'], reason=None, coverage=coverage,
                  candidate=None, control=None, counterfactual=None,
                  uncertainty='Paired results conditional on complete observed paths. Sessions and hypotheses can be '
                              'dependent. Missingness may be informative. OHLC execution and costs are proxies.',
                  retest='Repeat the frozen horizon and timing rule on disjoint independently acquired sessions.')
    try:
        specification = StrategySpec.from_dict(request['spec'])
        candidate = specification.signals(features)
        control = pd.Series(False, index=features.index)
        if action == 'ablation':
            control = specification.ablation().signals(features)
        elif action in ('refinement', 'competing'):
            control = StrategySpec.from_dict(request['control_spec']).signals(features)
        elif action in ('feature_discovery', 'feature_competing'):
            gate = study.gate(request['discovered_feature'])
            available = gate.notna() & candidate.notna()
            positive = gate.gt(0)
            control = (candidate & positive if action == 'feature_competing' else candidate).where(available)
            candidate = (candidate & (~positive if action == 'feature_competing' else positive)).where(available)
        ready = (candidate.notna() & control.notna()).groupby(level='timestamp').transform('all')
        scope_ready = ready & routing.eq(request['scope'])
        if action == 'delay':
            # Delay the entire causal decision by one scheduled horizon slot, never by the next observed row.
            src = pd.MultiIndex.from_arrays([features.index.get_level_values('symbol'), times - h * MINUTE],
                                            names=features.index.names)
            eligible &= scope_ready.reindex(src, fill_value=False).to_numpy()
            delayed = (candidate.fillna(False) & scope_ready).reindex(src, fill_value=False)
            candidate = delayed.set_axis(features.index)
        eligible &= ready
        coverage['eligible_decisions'] = int(times[eligible].nunique())
        if not eligible.any():
            raise ValueError('no_paired_receipt_decisions')
        candidate, control = eligible & candidate.fillna(False), eligible & control.fillna(False)
        signature = sha256(pd.concat([candidate, control, eligible], axis=1).to_numpy(dtype='uint8').tobytes()).hexdigest()
        result['decision_signature'] = signature
        if seen_signal(signature):
            raise ValueError('duplicate_decisions')
        coverage['differing_timestamps'] = int(candidate.ne(control).groupby(level='timestamp').any().sum())
        days = times[eligible].tz_convert('America/New_York').date
        a, a_days, a_episodes = _arm(study, candidate, days, h, settings.risk)
        b, b_days, b_episodes = _arm(study, control, days, h, settings.risk)
        coverage['differing_episodes'] = sum(a_episodes.get(t) != b_episodes.get(t)
                                            for t in a_episodes.keys() | b_episodes.keys())
        differences = {day: total - b_days[day] for day, total in a_days.items()}
        delta = fsum(differences.values())
        result.update(candidate=a, control=b, net_difference_usd=delta,
                      positive_sessions=sum(x > 0 for x in differences.values()),
                      negative_sessions=sum(x < 0 for x in differences.values()),
                      worst_session=min(differences.items(), key=lambda item: item[1]),
                      best_session=max(differences.items(), key=lambda item: item[1]))
        if action != 'screen':
            result['counterfactual'] = dict(variation=frozen['control'], metrics=b)
        episodes = (max(a['episodes'], b['episodes']) if action in
                    ('refinement', 'competing', 'feature_discovery', 'feature_competing') else a['episodes'])
        if (episodes < frozen['minimum_episodes']
                or coverage['differing_episodes'] < frozen['minimum_differing_episodes']
                or coverage['differing_timestamps'] < frozen['minimum_differing_timestamps']):
            raise ValueError('insufficient_differing_decisions_or_episodes')
        if abs(delta) <= frozen['zero_tolerance_usd']:
            raise ValueError('indistinguishable_net_result')
        result.update(outcome='supported' if delta > 0 else 'rejected',
                      direction='supports' if delta > 0 else 'challenges', reason='development_endpoint')
    except ExperimentIntegrityError:
        raise
    except ValueError as error:
        result['reason'] = str(error)
    return result
