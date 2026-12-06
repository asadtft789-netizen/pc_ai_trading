"""Chronological paired diagnostics on already examined historical bars."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
from hashlib import sha256
from math import expm1, fsum, log, sqrt

from history_inputs import encode
import history_quality as quality


VERSION = 'history-paired-fixed-v1'
BASE_BPS = 20
STRESS_BPS = 40
MIN_EPISODES = 20
WARMUP = 48
INTERVALS = {60, 300, 900, 1800, 3600, 7200, 14400, 86400}
DESIGNS = {
    'temporal_regimes': dict(horizon_bars=24, comparison='same_fixed_momentum_vs_cash', stratification='causal_regime'),
    'short_cost': dict(horizon_bars=6, comparison='same_fixed_momentum_vs_cash', stratification='cost_attribution'),
    'turnover': dict(horizon_bars=6, comparison='half_frequency_vs_same_fixed_momentum', stratification='causal_regime'),
    'regime_match': dict(horizon_bars=24, comparison='trend_gated_vs_same_fixed_momentum', stratification='causal_regime'),
    'abstention': dict(horizon_bars=6, comparison='cash_vs_half_frequency_fixed_momentum', stratification='causal_regime'),
    'selective': dict(horizon_bars=6, comparison='cost_buffered_trend_signal_vs_cash', stratification='causal_regime'),
}


def month(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).strftime('%Y-%m')


def plan(name, fingerprint, window, *, legacy=False):
    request = dict(version=VERSION if legacy else quality.VERSION, data=fingerprint, window=window,
                   **DESIGNS[name], action=name,
                   entry='one_full_bar_after_completed_signal', cadence='dominant_regular_interval_gap_rejecting',
                   warmup_bars=WARMUP, costs_bps=[0, BASE_BPS, STRESS_BPS], minimum_episodes=MIN_EPISODES,
                   evidence='previously_examined_exploratory')
    if not legacy:
        request['decision_quality'] = quality.policy()
    return request


def _regime(values, index, changes, squares):
    def vol(last, size):
        first = last - size
        average = (changes[last] - changes[first]) / size
        variance = (squares[last] - squares[first]) / size - average * average
        return sqrt(max(0.0, variance))

    reference = vol(index - 6, 24)
    recent = vol(index, 6)
    momentum = values[index] - values[index - 24]
    if reference > 1e-12 and recent > 2 * reference:
        return 'volatility_expansion'
    threshold = max(0.002, reference * sqrt(24))
    if momentum > threshold:
        return 'trend_up'
    if momentum < -threshold:
        return 'trend_down'
    return 'range'


def _episodes(rows, request, boundary):
    timestamps = [row[0] for row in rows]
    steps = Counter(right - left for left, right in zip(timestamps, timestamps[1:]))
    if not steps:
        return
    step, frequency = steps.most_common(1)[0]
    if step not in INTERVALS or frequency * 2 < len(timestamps) - 1:
        return
    values = [log(row[2]) for row in rows]
    changes, squares, breaks = [0.0], [0.0], [0]
    for i in range(1, len(values)):
        diff = values[i] - values[i - 1]
        changes.append(changes[-1] + diff)
        squares.append(squares[-1] + diff * diff)
        breaks.append(breaks[-1] + (timestamps[i] - timestamps[i - 1] != step))
    horizon = request['horizon_bars']
    economic = request.get('decision_quality')
    # The decision sees the close at index i; entry uses the open at i+2.
    # Anchoring to UTC epoch makes the lattice unchanged on restarts or missing bars.
    discontinuity = 0
    months = [month(t) for t in timestamps]
    for index, cut in enumerate(timestamps):
        if index and cut - timestamps[index - 1] != step:
            discontinuity = index
        if index - discontinuity < WARMUP or index + 1 + horizon >= len(rows):
            continue
        entry, end = index + 2, index + 1 + horizon
        untaken = (timestamps[entry] // step) % horizon
        if untaken or breaks[end] != breaks[index]:
            continue
        end_of_target = timestamps[end] + step
        # Endpoints must lie inside the same monthly and chronological partition.
        if (months[index] != months[end] or month(end_of_target) != months[index]
                or cut < boundary <= end_of_target
                or end_of_target > request['window']['last'] + step):
            continue
        active = values[index] > values[index - 12]
        regime = _regime(values, index, changes, squares)
        action = request['action']
        candidate, control = active, False
        if action == 'turnover':
            candidate, control = active and (timestamps[entry] // (step * horizon)) % 2 == 0, active
        elif action == 'regime_match':
            candidate, control = active and regime == 'trend_up', active
        elif action == 'abstention':
            candidate, control = False, active and (timestamps[entry] // (step * horizon)) % 2 == 0
        elif action == 'selective':
            momentum_bps = expm1(values[index] - values[index - 12]) * 10_000
            candidate = regime == economic['selective_regime'] and momentum_bps >= economic['selective_prior_return_bps']
        gross_bps = (rows[end][2] / rows[entry][1] - 1) * 10_000
        episode = timestamps[entry], months[entry], ('earlier' if end_of_target < boundary else 'later'), regime, candidate, control, gross_bps
        yield (*episode, tuple(rows[entry:end + 1]), step) if economic else episode


def _metrics(episodes):
    sample = len(episodes)
    candidate = sum(row[4] for row in episodes)
    control = sum(row[5] for row in episodes)
    differences = sum(row[4] != row[5] for row in episodes)
    effects = {}
    for cost in (0, BASE_BPS, STRESS_BPS):
        effects[str(cost)] = round(fsum((int(row[4]) - int(row[5])) * (row[6] - cost)
                                       for row in episodes) / sample, 8) if sample else None
    return dict(paired_paths=sample, candidate_episodes=candidate, control_episodes=control,
                differing_episodes=differences, effect_bps_per_path=effects)


def evaluate(connection, request):
    """Use all complete exact-clock paths. Report costs and later behavior, even on failure."""
    if request['version'] == quality.VERSION and request != plan(request['action'], request['data'], request['window']):
        raise ValueError('invalid frozen historical decision-quality policy')
    if request['version'] not in (VERSION, quality.VERSION):
        raise ValueError('unsupported historical evaluator version')
    economic = request.get('decision_quality') if request['version'] == quality.VERSION else None
    window = request['window']
    boundary = window['boundary']
    episodes = defaultdict(list)
    market = defaultdict(list)
    alignment = sha256()
    skipped = []
    symbols = [symbol for symbol, in connection.execute('SELECT DISTINCT symbol FROM bars ORDER BY symbol')]
    for symbol in symbols:
        rows = connection.execute('''SELECT t,o,c FROM bars b WHERE symbol=? AND t BETWEEN ? AND ?
            AND NOT EXISTS (SELECT 1 FROM conflicts x WHERE x.symbol=b.symbol AND x.t=b.t) ORDER BY t''',
                                  (symbol, window['first'], window['last'])).fetchall()
        count = 0
        for item in _episodes(rows, request, boundary):
            count += 1
            stamp, period, half, regime, candidate, control, gross = item[:7]
            episodes[half].append(item)
            if economic:
                market[symbol].append(item)
            alignment.update(encode([symbol, stamp, candidate, control]).encode())
        if not count:
            skipped.append(symbol)
    summary = {half: _metrics(episodes[half]) for half in ('earlier', 'later')}
    monthly, regimes = defaultdict(list), defaultdict(list)
    for rows in episodes.values():
        for item in rows:
            monthly[item[1]].append(item)
            regimes[(item[2], item[3])].append(item)
    for half in summary:
        summary[half]['months'] = len({row[1] for row in episodes[half]})
    old, new = (summary[half]['effect_bps_per_path'] for half in ('earlier', 'later'))
    sufficient = all(summary[half]['differing_episodes'] >= MIN_EPISODES for half in summary)
    causes = []
    if not sufficient:
        causes.append('insufficient_differing_episodes')
    if any(side['0'] is not None and side['0'] > 0 >= side[str(BASE_BPS)] for side in (old, new)):
        causes.append('cost_erosion')
    if old[str(BASE_BPS)] is not None and new[str(BASE_BPS)] is not None and old[str(BASE_BPS)] > 0 >= new[str(BASE_BPS)]:
        causes.append('temporal_reversal')
    measured_regimes = [_metrics(rows) for (half, _), rows in regimes.items() if half == 'later']
    effects = [item['effect_bps_per_path'][str(BASE_BPS)] for item in measured_regimes
               if item['differing_episodes'] >= MIN_EPISODES]
    if effects and min(effects) < 0 < max(effects):
        causes.append('regime_disagreement')
    if sufficient and new[str(BASE_BPS)] <= 0:
        causes.append('nonpositive_extension')
    status = ('inconclusive' if not sufficient else 'challenged_on_examined_extension'
              if new[str(BASE_BPS)] <= 0 or old[str(BASE_BPS)] <= 0 else 'exploratory_only')
    result = dict(status=status, causes=causes, by_half=summary,
                by_month={key: _metrics(values) for key, values in sorted(monthly.items())},
                by_regime={f'{key[0]}/{key[1]}': _metrics(values) for key, values in sorted(regimes.items())},
                symbols_without_complete_paths=skipped, decision_signature=alignment.hexdigest(),
                uncertainty='Previously examined. Paths at each instrument are non-overlapping within a test, '
                            'but months, instruments and experiments can be dependent. Costs are fixed proxy scenarios.',
                next_evidence='Fresh independent and explicitly registered data are needed for validation.')
    if economic:
        gate = quality.assess(market, economic, request['action'])
        result.update(status=gate['status'], causes=sorted(set(causes) | set(gate['reasons'])), decision_quality=gate,
                      paired_status=status)
    return result
