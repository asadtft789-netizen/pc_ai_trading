"""Mechanism-led search proposals, inexpensive screens and frozen development assessment."""
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
import json

import history_forecast as stats
import history_quality as quality
from history_features import DAY, SPAN, np
from history_inputs import SYMBOLS, digest
from history_discovery_inputs import FEATURES, MECHANISMS

VERSION = 'mechanism-search-v1'
Q = (10, 20, 30, 40, 50, 60, 70, 80, 90, 95)
INDEX = {name: i for i, name in enumerate(FEATURES)}
MIN_SCREEN = 24


def identity(campaign, terms):
    return digest([VERSION, campaign, sorted(terms)])


def proposals(seen, broad, leaders, capacity):
    """Deterministic frontier shaped by observed mechanism failure and success."""
    chosen = []

    def add(terms, reason, parent=None):
        terms = tuple(sorted(terms))
        if len(chosen) < capacity and terms not in seen:
            seen.add(terms)
            chosen.append((terms, reason, parent))

    for name in FEATURES:
        for direction, boundary in (('high', 60), ('low', 40)):
            add(((name, direction, boundary),), 'mechanism_seed')
    # All broad roots are screened before any evidence-driven extension.
    if chosen:
        return chosen
    lead_groups = Counter(MECHANISMS[item['terms'][0][0]] for item in leaders if len(item['terms']) == 1)
    root_groups = Counter()
    for item in broad:
        name, direction, boundary = item['terms'][0]
        mechanism = MECHANISMS[name]
        reason = item['status']
        if reason in ('sparse', 'cost_erosion', 'unstable') and root_groups[mechanism] < 4:
            root_groups[mechanism] += 1
            if reason == 'cost_erosion' and mechanism != 'liquidity':
                add(((name, direction, boundary), ('spread', 'low', 40)), 'cost_erosion_liquidity_control', item['id'])
            elif reason in ('sparse', 'unstable'):
                relaxed = 40 if direction == 'high' else 60
                add(((name, direction, relaxed),), 'repair_' + reason, item['id'])
    # Expand signals with stable absolute cost-adjusted results. Underperforming
    # mechanisms only re-enter as explicit controls, with a lower priority.
    for item in leaders:
        terms = item['terms']
        for index, (name, direction, boundary) in enumerate(terms):
            distance = sorted((value for value in Q if value != boundary), key=lambda value: abs(value - boundary))
            for value in distance:
                mutant = (*terms[:index], (name, direction, value), *terms[index + 1:])
                add(mutant, 'threshold_refinement', item['id'])
        if len(terms) < 3:
            used = {MECHANISMS[term[0]] for term in terms}
            reason = 'cross_mechanism_confirmation' if len(terms) == 1 else 'interaction_refinement'
            alternatives = sorted(FEATURES, key=lambda name: -lead_groups[MECHANISMS[name]])
            for name in alternatives:
                if MECHANISMS[name] in used:
                    continue
                for direction in ('high', 'low'):
                    for boundary in (50, 70, 30, 90, 10, 60, 40, 80, 20, 95):
                        add((*terms, (name, direction, boundary)), reason, item['id'])
                        if len(chosen) >= capacity:
                            return chosen
        if len(chosen) >= capacity:
            break
    return chosen


@dataclass(frozen=True)
class Panel:
    clocks: np.ndarray
    symbols: tuple
    actual: np.ndarray
    features: np.ndarray


def panel(connection, dataset, phase):
    rows = connection.execute('''SELECT decision,symbol,actual,features FROM observations
        WHERE dataset=? AND phase=? ORDER BY decision,symbol''', (dataset, phase)).fetchall()
    return Panel(np.asarray([row[0] for row in rows], dtype=int), tuple(row[1] for row in rows),
                 np.asarray([row[2] for row in rows], dtype=float),
                 np.asarray([json.loads(row[3]) for row in rows], dtype=float).reshape(-1, len(FEATURES)))


def thresholds(fit):
    result = {}
    for index, name in enumerate(FEATURES):
        samples = fit.features[:, index]
        values = samples[np.isfinite(samples)]
        result[name] = dict(zip(Q, np.percentile(values, Q).tolist(), strict=True)) if len(values) >= MIN_SCREEN else {}
    return result


def select(terms, data, cutoff):
    selected = np.ones(len(data.clocks), dtype=bool)
    for name, side, rank in terms:
        boundary = cutoff[name].get(rank)
        if boundary is None:
            return np.zeros_like(selected)
        values = data.features[:, INDEX[name]]
        # Strict comparisons avoid treating all equal values as separate signals.
        selected &= values > boundary if side == 'high' else values < boundary
    return selected


def screen(terms, fit, sample, cutoff, midpoint):
    mask = select(terms, sample, cutoff)
    calibration = select(terms, fit, cutoff)
    activity = sha256(np.packbits(np.concatenate((calibration, mask))).tobytes()).hexdigest()
    eligible = np.isfinite(sample.actual)
    active = mask & eligible
    gross = sample.actual[active]
    first = sample.clocks[active] < midpoint
    fit_count = int((calibration & np.isfinite(fit.actual)).sum())
    early, late = int(first.sum()), int((~first).sum())
    coverage = dict(fit=fit_count, earlier=early, later=late, selected=int(mask.sum()),
                    unavailable=int((mask & ~eligible).sum()))
    if min(early, late) < MIN_SCREEN // 2 or fit_count < MIN_SCREEN:
        return activity, dict(status='sparse', score=None, counts=coverage)
    b20, b40 = stats.net(gross, 20), stats.net(gross, 40)
    average = float(gross.mean())
    margins = [float(b40[first].mean()), float(b40[~first].mean())]
    # A high score only earns development assessment. Screening does not run inference.
    support = min(early, late)
    score = min(margins) * support / (support + 32)
    cost = float(b20.mean())
    if average <= 0:
        status = 'weak'
    elif cost <= 0 or b40.mean() <= 0:
        status = 'cost_erosion'
    elif score <= 0:
        status = 'unstable'
    else:
        status = 'screen_pass'
    return activity, dict(status=status, score=score, counts=coverage, mean_gross_bps=average,
                          mean_net_20_bps=cost, stressed_halves_bps=margins)


def _fit_signal(fit, conditional):
    all_labels = fit.actual[np.isfinite(fit.actual)]
    realized = fit.actual[conditional & np.isfinite(fit.actual)]
    prior = np.asarray([all_labels.mean(), (stats.net(all_labels, 20) > 0).mean(),
                        (stats.net(all_labels, 40) > 0).mean()])
    totals = np.array([realized.sum(), (stats.net(realized, 20) > 0).sum(), (stats.net(realized, 40) > 0).sum()])
    return ((totals + 32 * prior) / (len(realized) + 32)).tolist()


def assess(connection, dataset, terms, fit, future, cutoff, calendar, family):
    fit_mask = select(terms, fit, cutoff)
    active = select(terms, future, cutoff)
    model = _fit_signal(fit, fit_mask)
    estimate, p20, p40 = model
    chosen, dates = set(), set()
    if stats.net(estimate, 40) > 0 and p40 >= .60:
        # Both assets get the same conditional model for this rule. At most one
        # position per clock, with a fixed symbol tie-break and no outcome access.
        for offset in np.flatnonzero(active):
            clock = future.clocks[offset]
            if clock not in dates:
                dates.add(clock)
                chosen.add(int(offset))
    rows = connection.execute('''SELECT decision,symbol,entry,settled,actual,path,bar_receipt,book_receipt
        FROM observations WHERE dataset=? AND phase='assessment' ORDER BY decision,symbol''', (dataset,))
    start, stop = calendar
    midpoint = (start + stop) // 2
    daily = np.zeros((stop - start) // DAY)
    day_count = np.zeros(len(daily), dtype=int)
    episodes = {symbol: [] for symbol in SYMBOLS}
    records, unavailable, selected_actual = [], 0, []
    for index, (clock, symbol, entry, settled, actual, serialized, bar, book) in enumerate(rows):
        signal = bool(active[index])
        selected = index in chosen
        records.append((clock, symbol, entry, settled, int(signal), int(selected),
                        estimate if signal else 0.0, p20 if signal else 0.0, p40 if signal else 0.0,
                        actual, bar, book))
        if actual is None:
            unavailable += int(selected)
            continue
        day = (clock - start) // DAY
        day_count[day] += 1
        if selected:
            daily[day] += float(stats.net(actual, 40)) * .04
            selected_actual.append(actual)
        if clock < midpoint <= settled:
            continue
        half = 'earlier' if entry < midpoint else 'later'
        episodes[symbol].append((entry, '', half, '', selected, False, actual,
                                 tuple(json.loads(serialized)) if selected else (), SPAN))
    # A partly observed day isn't a cash zero. On adequate days, the statistic
    # compares the fixed 4% stressed allocations with cash on the UTC grid.
    adequate = day_count >= 10
    differences = daily[adequate]
    primary = stats.contrast(start + np.flatnonzero(adequate) * DAY, differences, calendar=calendar, family=family)
    actual = np.asarray(selected_actual)
    beats_zero = bool(len(actual) and ((actual - estimate)**2).mean() < (actual**2).mean())
    gate = quality.assess(episodes, quality.policy(), 'discovery')
    if unavailable or primary['adjusted_p'] is None:
        state = 'inconclusive'
    elif beats_zero and gate['passed'] and primary['adjusted_p'] <= .05:
        state = 'development_candidate'
    else:
        state = 'rejected'
    loss = dict(n=len(actual), gross_mean_bps=float(actual.mean()) if len(actual) else None,
                forecast_rmse_bps=float(np.sqrt(((actual - estimate)**2).mean())) if len(actual) else None,
                zero_rmse_bps=float(np.sqrt((actual**2).mean())) if len(actual) else None)
    signature = digest([[row[0], row[1]] for row in records if row[5]])
    return dict(status=state, primary=primary, eligible_days=int(adequate.sum()), cash_gate=gate,
                beats_zero=beats_zero, forecast_loss=loss, unavailable_selected=unavailable,
                model=dict(gross_bps=estimate, probability_20=p20, probability_40=p40, prior_weight=32),
                decision_signature=signature, matched_forecasts=len(records), authority='none',
                scope='development_only_unvalidated'), records
