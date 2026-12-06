"""Frozen, cost-aware comparisons for owner-supervised bar research."""
from collections import Counter, defaultdict
import json

import history_discovery_search as search
import history_forecast as stats
import history_owner_risk as protection
import history_owner_verdict as adaptive
import history_quality as quality
from history_features import DAY, SPAN, np
from history_inputs import SYMBOLS, digest

VERSION = 'owner-conditional-vs-four-controls-v1'
CONTROLS = ('cash', 'training_only_unconditional', 'matched_spot_basket', 'positive_bar_momentum')


def priors(fit):
    observed = np.isfinite(fit.actual)
    common = fit.actual[observed]
    result = {}
    for symbol in SYMBOLS:
        selected = fit.actual[observed & (np.asarray(fit.symbols) == symbol)]
        realized = selected if len(selected) >= 24 else common
        result[symbol] = dict(n=len(realized), gross=float(realized.mean()),
                              p20=float((stats.net(realized, 20) > 0).mean()),
                              p40=float((stats.net(realized, 40) > 0).mean()))
    return result


def choices(active, data, estimate, p40):
    chosen = {}
    if stats.net(estimate, 40) > 0 and p40 >= .60:
        for index in np.flatnonzero(active):
            chosen.setdefault(data.clocks[index], index)
    return chosen


def momentum(data):
    values = data.features[:, search.INDEX['momentum']]
    chosen = {}
    for index in np.flatnonzero(np.isfinite(values) & (values > 0)):
        timestamp = data.clocks[index]
        if timestamp not in chosen or values[index] > values[chosen[timestamp]]:
            chosen[timestamp] = index
    return chosen


def _risk(rows, chosen, midpoint):
    episodes = {symbol: [] for symbol in SYMBOLS}
    for index, (clock, symbol, entry, settled, actual, serialized, _, _) in enumerate(rows):
        if actual is None or clock < midpoint <= settled:
            continue
        half = 'earlier' if entry < midpoint else 'later'
        selected = index in chosen
        episodes[symbol].append((entry, '', half, '', selected, False, actual,
                                 tuple(json.loads(serialized)) if selected else (), SPAN))
    return quality.assess(episodes, quality.policy(), 'discovery')


def assess(connection, dataset, terms, fit, future, cutoff, calendar, family):
    """Predeclared controls share assessment clocks and the forty-bps cost."""
    fit_signal = search.select(terms, fit, cutoff)
    active = search.select(terms, future, cutoff)
    estimate, p20, p40 = search._fit_signal(fit, fit_signal)
    baseline = priors(fit)
    chosen = choices(active, future, estimate, p40)
    simple = momentum(future)
    rows = connection.execute('''SELECT decision,symbol,entry,settled,actual,path,bar_receipt,book_receipt
        FROM observations WHERE dataset=? AND phase='assessment' ORDER BY decision,symbol''', (dataset,)).fetchall()
    paired = defaultdict(list)
    for index, row in enumerate(rows):
        paired[row[0]].append((index, row))
    start, stop = calendar
    midpoint = (start + stop) // 2
    days = (stop - start) // DAY
    support = np.zeros(days, dtype=int)
    candidate, passive, trend, mse = (np.zeros(days) for _ in range(4))
    mse_support = np.zeros(days, dtype=int)
    missing = Counter()
    records, comparisons, losses = [], [], []
    target_fraction = quality.policy()['target_position_bps'] / 10_000
    for clock, slot in paired.items():
        day = (clock - start) // DAY
        eligible = [row[4] for _, row in slot if row[4] is not None]
        support[day] += len(eligible)
        baseline_basket = float(np.mean(eligible)) if len(eligible) == len(SYMBOLS) and len(slot) == len(SYMBOLS) else None
        for index, (stamp, symbol, entry, settled, actual, _, bar, book) in slot:
            selected = bool(chosen.get(clock) == index)
            simple_active = bool(simple.get(clock) == index)
            signal = bool(active[index])
            controls = baseline[symbol]
            records.append((stamp, symbol, entry, settled, int(signal), int(selected),
                            estimate if signal else controls['gross'], p20 if signal else controls['p20'],
                            p40 if signal else controls['p40'], actual, bar, book))
            comparisons.append((stamp, symbol, dict(
                unconditional=controls, matched_basket_gross_bps=baseline_basket if selected else None,
                momentum_selected=simple_active, selected=selected, approval='development_only',
                stress_round_trip_bps=40, costs_round_trip_bps=list(quality.SCENARIOS),
                fixed_target_fraction=target_fraction)))
            if actual is None:
                missing['candidate'] += int(selected)
                missing['simple_strategy'] += int(simple_active)
                continue
            stressed = stats.net(actual, 40) * target_fraction
            if simple_active:
                trend[day] += stressed
            if selected:
                candidate[day] += stressed
                mse[day] += (actual - controls['gross'])**2 - (actual - estimate)**2
                mse_support[day] += 1
                losses.append(actual)
                if baseline_basket is None:
                    missing['matched_exposure'] += 1
                else:
                    passive[day] += stats.net(baseline_basket, 40) * target_fraction
    covered = support >= 10
    selected_covered = covered & (mse_support > 0)
    comparisons_per_slot = len(CONTROLS)
    tests = {}
    for name, (mask, difference) in {
        'cash': (covered, candidate),
        'training_only_unconditional': (selected_covered, mse / np.maximum(mse_support, 1)),
        'matched_spot_basket': (covered, candidate - passive),
        'positive_bar_momentum': (covered, candidate - trend),
    }.items():
        tests[name] = stats.contrast(start + np.flatnonzero(mask) * DAY, difference[mask],
                                     calendar=calendar, family=family * comparisons_per_slot)
    realized = np.asarray(losses)
    beats_zero = bool(len(realized) and ((realized - estimate)**2).mean() < (realized**2).mean())
    risk = _risk(rows, set(chosen.values()), midpoint)
    simple_risk = _risk(rows, set(simple.values()), midpoint)
    if any(missing.values()) or any(test['adjusted_p'] is None for test in tests.values()):
        status = 'inconclusive'
    elif beats_zero and risk['passed'] and all(test['adjusted_p'] <= .05 for test in tests.values()):
        status = 'development_candidate'
    else:
        status = 'rejected'
    loss = dict(n=len(realized),
                forecast_rmse_bps=float(np.sqrt(((realized - estimate)**2).mean())) if len(realized) else None,
                zero_rmse_bps=float(np.sqrt((realized**2).mean())) if len(realized) else None)
    body = dict(status=status, profile=VERSION, primary=tests, family_slots=family,
                comparison_family=family*comparisons_per_slot, missing=dict(missing), forecast_loss=loss,
                eligible_days=int(covered.sum()), cash_gate=risk, simple_strategy_risk=simple_risk,
                beats_zero=beats_zero, model=dict(gross_bps=estimate, probability_20=p20,
                                                 probability_40=p40, prior_weight=32),
                risk_policy=quality.policy(), matched_forecasts=len(records),
                decision_signature=digest([[row[0], row[1]] for row in records if row[5]]),
                fixed_exposure_proxy=True, authority='none', scope='owner_supervised_development_exploratory')
    overlay, receipts = protection.replay((row[:5] for row in rows), set(chosen.values()), stop)
    verdict = adaptive.assess(rows, receipts, overlay, simple, baseline, estimate, calendar, covered,
                              family, comparisons_per_slot)
    for clock, symbol, receipt in comparisons:
        if (clock, symbol) in receipts:
            receipt['risk_replay'] = receipts[clock, symbol]
    body.update(verdict_arm='fixed', fixed_gate_status=status, risk_replay=overlay, adaptive_verdict=verdict)
    return body, records, comparisons
