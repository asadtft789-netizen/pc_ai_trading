"""Causal, settled-mark adaptive protection for the owner research sandbox."""

from collections import deque
from dataclasses import dataclass
from decimal import Decimal, localcontext
from statistics import median

from history_quality import BPS, SCENARIOS, amount, render

VERSION = 'owner-settled-capital-protection-v2'
WINDOW = 16
RESUME_MEAN = Decimal(25)
RESUME_POSITIVE = 10  # After removing the most favorable return.
RESUME_CONFIRMATIONS = 3
FRACTION = Decimal('0.04')
HALT_DRAWDOWN = Decimal('0.02')
START_EQUITY = Decimal(10_000)
EQUITY_FLOOR = Decimal(9800)
STRESS_COST = 40
SIZING_SHOCK_BPS = Decimal(2500)
MIN_NOTIONAL = Decimal(1)
DRIFT_DROP_BPS = Decimal(60)


def _net(gross, cost):
    # Half the round-trip fee applies to entry notional and half to exit notional.
    return gross - cost * (1 + gross / (2 * BPS))


@dataclass
class Account:
    equity: Decimal = START_EQUITY
    peak: Decimal = START_EQUITY
    drawdown: Decimal = Decimal(0)
    trades: int = 0

    notional: Decimal = Decimal(0)

    def settle(self, gross, cost, notional):
        change = notional * _net(gross, cost) / BPS
        self.equity += change
        self.peak = max(self.equity, self.peak)
        self.drawdown = max(self.drawdown, 1 - self.equity / self.peak)
        self.trades += 1
        self.notional += notional
        return change

    def report(self):
        return dict(ending_equity_usd=render(self.equity), profit_usd=render(self.equity - START_EQUITY),
                    worst_settled_drawdown_bps=render(self.drawdown * BPS), trades=self.trades,
                    cumulative_entry_notional_usd=render(self.notional))


def _fraction(accounts):
    shock_loss = -_net(-SIZING_SHOCK_BPS, STRESS_COST) / BPS
    room = [max(Decimal(0), book.equity - max(EQUITY_FLOOR, book.peak * (1 - HALT_DRAWDOWN)))
            / (book.equity * shock_loss) for book in (accounts[20], accounts[40])]
    return min(FRACTION, *room)


def replay(rows, selected, stop):
    """Use identical non-overlapping, time-eligible opportunities in both arms.

    Rows contain decision, symbol, entry, availability clock and gross return.
    On archival data the availability clock is an interval-end proxy. A missing
    result at that boundary is recorded as a gap and never imputed.
    """
    with localcontext() as context:
        context.prec = 34
        fixed = {cost: Account() for cost in SCENARIOS}
        adaptive = {cost: Account() for cost in SCENARIOS}
        shadow = deque(maxlen=WINDOW)
        receipts = {}
        pending = None
        status = 'active'
        fixed_unresolved = adaptive_unresolved = False
        events = []
        previous = None
        confirmations = 0
        alternatives = []

        def settle():
            nonlocal status, fixed_unresolved, adaptive_unresolved, confirmations
            symbol, decision, at, actual = pending
            receipt = receipts[decision, symbol]
            if actual is None:
                fixed_unresolved |= receipt['fixed_taken']
                adaptive_unresolved |= receipt['adaptive_taken']
                receipt['settlement'] = 'missing'
                transition = 'hold_missing_settlement' if status != 'halted' else None
                status = 'halted'
            else:
                gross = amount(actual)
                if not gross.is_finite() or gross < -BPS:
                    raise ValueError('invalid settled long return')
                for arm, books in (('fixed', fixed), ('adaptive', adaptive)):
                    if receipt[arm + '_taken']:
                        receipt[arm + '_pnl_usd'] = {str(cost): render(books[cost].settle(
                            gross, cost, amount(receipt[arm + '_notional_usd'][str(cost)]))) for cost in SCENARIOS}
                shadow.append(_net(gross, STRESS_COST))
                receipt.update(settlement='observed', gross_bps=render(gross),
                               shadow_stress_net_bps=render(shadow[-1]))
                transition = None
                if status != 'halted':
                    breached = [cost for cost in (20, 40) if adaptive[cost].drawdown >= HALT_DRAWDOWN
                                or adaptive[cost].equity <= EQUITY_FLOOR]
                    if breached:
                        status, transition = 'halted', 'hold_settled_capital'
                        receipt['capital_limit'] = {str(cost): adaptive[cost].report() for cost in breached}
                    elif len(shadow) == WINDOW:
                        mean = sum(shadow) / WINDOW
                        positive = sum(value > 0 for value in shadow)
                        # Ignore the best return entirely for recovery. Large isolated gains add no evidence.
                        ordered = sorted(shadow)[:-1]
                        lower_mean = sum(ordered) / len(ordered)
                        robust_positive = sum(value > 0 for value in ordered)
                        if status == 'paused' and min(median(ordered), lower_mean) >= RESUME_MEAN and robust_positive >= RESUME_POSITIVE:
                            confirmations += 1
                        else:
                            confirmations = 0
                        if status == 'active' and mean <= 0:
                            status, transition = 'paused', 'pause'
                        elif status == 'paused' and confirmations >= RESUME_CONFIRMATIONS:
                            status, transition = 'active', 'resume'
                        receipt.update(window_mean_bps=render(mean), window_positive=positive,
                                       recovery_without_best_bps=render(lower_mean),
                                       recovery_without_best_positive=robust_positive,
                                       recovery_confirmations=confirmations)
                if len(shadow) == WINDOW:
                    values = list(shadow)
                    recent, reference = median(values[-4:]), median(values[:-4])
                    if recent < RESUME_MEAN and reference - recent >= DRIFT_DROP_BPS:
                        alternatives.append(dict(decision=decision, observed_at=at, recent_median_bps=render(recent),
                                                 prior_median_bps=render(reference)))
            receipt.update(after_settlement=status, shadow_count=len(shadow))
            if transition:
                receipt['transition'] = transition
                events.append(dict(decision=decision, symbol=symbol, observed_at=at, transition=transition))

        for index, (decision, symbol, entry, at, actual) in enumerate(rows):
            if index not in selected:
                continue
            if (previous is not None and decision <= previous) or not decision < entry <= at < stop:
                raise ValueError('risk replay requires one chronological opportunity per decision and a closed partition')
            previous = decision
            if pending is not None and pending[2] <= decision:
                settle()
                pending = None
            receipt = dict(policy=VERSION, decision=decision, entry=entry, outcome_available_at=at,
                           pre_decision=status, shadow_count_before_decision=len(shadow))
            receipts[decision, symbol] = receipt
            if pending is not None:
                receipt.update(common_eligible=False, fixed_taken=False, adaptive_taken=False,
                               reason='previous_outcome_not_available')
                continue
            fraction = _fraction(adaptive) if status == 'active' else Decimal(0)
            fixed_size = {str(cost): render(book.equity * FRACTION) for cost, book in fixed.items()}
            adaptive_size = {str(cost): render(book.equity * fraction) for cost, book in adaptive.items()}
            adaptive_taken = status == 'active' and min(map(amount, adaptive_size.values())) >= MIN_NOTIONAL
            receipt.update(common_eligible=True, fixed_taken=not fixed_unresolved and
                           min(map(amount, fixed_size.values())) >= MIN_NOTIONAL, adaptive_taken=adaptive_taken,
                           fixed_notional_usd=fixed_size, adaptive_notional_usd=adaptive_size,
                           adaptive_fraction=render(fraction))
            if not adaptive_taken:
                receipt['reason'] = status if status != 'active' else 'remaining_loss_budget'
            pending = (symbol, decision, at, actual)
        if pending is not None:
            settle()

        return dict(version=VERSION, scope='exploratory_shadow_only', state=status,
                    fixed_accounts=None if fixed_unresolved else {str(c): a.report() for c, a in fixed.items()},
                    adaptive_accounts=None if adaptive_unresolved else {str(c): a.report() for c, a in adaptive.items()},
                    fixed_unresolved=fixed_unresolved, adaptive_unresolved=adaptive_unresolved, events=events,
                    adaptive_abstentions=sum(not x['adaptive_taken'] for x in receipts.values()),
                    alternative_drift=dict(mode='diagnostic_only', recent_count=4, reference_count=12,
                                           drop_bps=int(DRIFT_DROP_BPS), flags=alternatives),
                    policy=dict(window=WINDOW, pause_mean_bps=0, resume_mean_bps=int(RESUME_MEAN),
                                resume_positive=RESUME_POSITIVE, exposure_bps=int(FRACTION * BPS),
                                recovery_confirmations=RESUME_CONFIRMATIONS, recovery_excludes_best=True,
                                sizing_assumed_shock_bps=int(SIZING_SHOCK_BPS),
                                settled_drawdown_halt_bps=int(HALT_DRAWDOWN * BPS), equity_floor_usd=render(EQUITY_FLOOR),
                                stress_cost_bps=STRESS_COST, round_trip_cost_bps=list(SCENARIOS))), receipts
