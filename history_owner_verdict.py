"""Independent adaptive inference on a frozen development assessment."""

import json

import history_forecast as stats
import history_owner_risk as replay
import history_quality as quality
from history_features import DAY, np
from history_inputs import SYMBOLS

VERSION = 'owner-adaptive-vs-five-controls-v1'
CONTROLS = ('cash', 'training_only_unconditional', 'matched_spot_basket', 'positive_bar_momentum', 'fixed_strategy')


def _marked_gate(rows, receipts, midpoint):
    rules = quality.policy()
    books = {half: {str(c): quality.Book(rules, c) for c in quality.SCENARIOS} for half in quality.HALVES}
    for clock, symbol, entry, settled, actual, path, _, _ in rows:
        decision = receipts.get((clock, symbol), {})
        if not decision.get('adaptive_taken') or actual is None or clock < midpoint <= settled:
            continue
        marks = json.loads(path)
        if not marks:
            raise ValueError('adaptive marked gate requires the retained price path')
        phase = 'earlier' if entry < midpoint else 'later'
        target = quality.amount(decision['adaptive_fraction']) * quality.BPS
        for book in books[phase].values():
            book.rules = dict(rules, target_position_bps=target)
            book.enter(symbol, quality.amount(marks[0][1]))
            book.mark()
            if symbol in book.positions:
                position = book.positions[symbol]
                for i, (_, opening, close) in enumerate(marks):
                    if i:
                        position.price = quality.amount(opening)
                        book.mark()
                    position.price = quality.amount(close)
                    book.mark()
                book.exit(symbol)
                book.mark()
    cases = {half: {cost: book.metrics() for cost, book in phase.items()} for half, phase in books.items()}
    failures = {half: quality._meet(phase, rules) for half, phase in cases.items()}
    return dict(passed=not any(failures.values()), by_half=cases, failures=failures, reference='cash')


def assess(rows, decisions, overlay, momentum, priors, estimate, calendar, supported, family, fixed_family):
    start, stop = calendar
    day_count = (stop - start) // DAY
    outcomes = {(row[0], row[1]): row[2:5] for row in rows}
    momentum_run, momentum_receipts = replay.replay((row[:5] for row in rows), set(momentum.values()), stop)
    cash, equal, fixed, trend, mse = (np.zeros(day_count) for _ in range(5))
    mse_count = np.zeros(day_count, dtype=int)
    forecast_loss, zero_loss = [], []
    basket = {str(cost): replay.Account() for cost in quality.SCENARIOS}
    basket_missing = 0
    for (clock, symbol), row in decisions.items():
        day = (clock - start) // DAY
        purchase = row.get('adaptive_pnl_usd')
        fixed[day] += float(row.get('fixed_pnl_usd', {}).get('40', 0))
        if purchase is None:
            continue
        entry, settlement, actual = outcomes[clock, symbol]
        cash[day] += float(purchase['40'])
        conditional = (actual - estimate) ** 2
        unconditional = (actual - priors[symbol]['gross']) ** 2
        forecast_loss.append(conditional)
        zero_loss.append(actual ** 2)
        mse[day] += unconditional - conditional
        mse_count[day] += 1
        matched = [outcomes.get((clock, other)) for other in SYMBOLS]
        if (any(value is None or value[:2] != (entry, settlement) or value[2] is None for value in matched) or
                any(quality.amount(row['adaptive_notional_usd'][cost]) > basket[cost].equity for cost in basket)):
            basket_missing += 1
            continue
        gross = sum(quality.amount(item[2]) for item in matched) / len(matched)
        gains = {cost: basket[cost].settle(gross, int(cost), quality.amount(row['adaptive_notional_usd'][cost]))
                 for cost in basket}
        equal[day] += float(gains['40'])
        row['matched_market_pnl_usd'] = {cost: quality.render(value) for cost, value in gains.items()}
    for (clock, _), row in momentum_receipts.items():
        trend[(clock - start) // DAY] += float(row.get('fixed_pnl_usd', {}).get('40', 0))
    # The adaptive family accounts for both sets of comparisons on this calendar.
    total_family = family * (fixed_family + len(CONTROLS))
    differences = (cash, mse / np.maximum(mse_count, 1), cash - equal, cash - trend, cash - fixed)
    tests = {}
    for name, difference in zip(CONTROLS, differences, strict=True):
        mask = supported & (mse_count > 0) if name == 'training_only_unconditional' else supported
        tests[name] = stats.contrast(start + np.flatnonzero(mask) * DAY, difference[mask],
                                     calendar=calendar, family=total_family)
    gate = _marked_gate(rows, decisions, (start + stop) // 2)
    missing = bool(basket_missing or overlay['adaptive_unresolved'] or overlay['fixed_unresolved']
                   or momentum_run['fixed_unresolved'] or any(event['transition'] == 'hold_missing_settlement'
                                                            for event in overlay['events']))
    beats_zero = bool(forecast_loss and sum(forecast_loss) < sum(zero_loss))
    if missing or any(test['adjusted_p'] is None for test in tests.values()):
        status = 'inconclusive'
    elif (overlay['state'] != 'halted' and gate['passed'] and beats_zero
          and all(test['adjusted_p'] <= .05 for test in tests.values())):
        status = 'development_candidate'
    else:
        status = 'rejected'
    return dict(version=VERSION, status=status, comparison_family=total_family, primary=tests, beats_zero=beats_zero,
                matched_market_accounts=None if basket_missing or overlay['adaptive_unresolved'] else
                {cost: account.report() for cost, account in basket.items()},
                matched_market_missing=basket_missing, marked_cash_gate=gate, missing_evidence=missing,
                stress_comparison_units='paired_realized_usd_except_forecast_squared_bps',
                scope='development_only_unvalidated', authority='none')
