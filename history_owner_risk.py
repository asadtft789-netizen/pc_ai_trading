"""Causal, settled-mark adaptive protection for the owner research sandbox."""

from collections import deque
from dataclasses import dataclass
from decimal import Decimal, localcontext

from history_quality import BPS, SCENARIOS, amount, render

VERSION = 'owner-settled-capital-protection-v1'
WINDOW = 16
RESUME_MEAN = Decimal(25)
RESUME_POSITIVE = 9
FRACTION = Decimal('0.04')
HALT_DRAWDOWN = Decimal('0.02')
START_EQUITY = Decimal(10_000)
EQUITY_FLOOR = Decimal(9800)
STRESS_COST = 40


def _net(gross, cost):
    # Half the round-trip fee applies to entry notional and half to exit notional.
    return gross - cost * (1 + gross / (2 * BPS))


@dataclass
class Account:
    equity: Decimal = START_EQUITY
    peak: Decimal = START_EQUITY
    drawdown: Decimal = Decimal(0)
    trades: int = 0

    def settle(self, gross, cost):
        self.equity += self.equity * FRACTION * _net(gross, cost) / BPS
        self.peak = max(self.equity, self.peak)
        self.drawdown = max(self.drawdown, 1 - self.equity / self.peak)
        self.trades += 1

    def report(self):
        return dict(ending_equity_usd=render(self.equity), profit_usd=render(self.equity - START_EQUITY),
                    worst_settled_drawdown_bps=render(self.drawdown * BPS), trades=self.trades)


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

        def settle():
            nonlocal status, fixed_unresolved, adaptive_unresolved
            symbol, decision, at, actual = pending
            receipt = receipts[decision, symbol]
            if actual is None:
                fixed_unresolved = True
                adaptive_unresolved |= receipt['adaptive_taken']
                receipt['settlement'] = 'missing'
                transition = 'hold_missing_settlement' if status != 'halted' else None
                status = 'halted'
            else:
                gross = amount(actual)
                if not gross.is_finite() or gross < -BPS:
                    raise ValueError('invalid settled long return')
                for cost in SCENARIOS:
                    if not fixed_unresolved:
                        fixed[cost].settle(gross, cost)
                    if receipt['adaptive_taken']:
                        adaptive[cost].settle(gross, cost)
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
                        if status == 'active' and mean <= 0:
                            status, transition = 'paused', 'pause'
                        elif status == 'paused' and mean >= RESUME_MEAN and positive >= RESUME_POSITIVE:
                            status, transition = 'active', 'resume'
                        receipt.update(window_mean_bps=render(mean), window_positive=positive)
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
            receipt.update(common_eligible=True, fixed_taken=not fixed_unresolved, adaptive_taken=status == 'active')
            pending = (symbol, decision, at, actual)
        if pending is not None:
            settle()

        return dict(version=VERSION, scope='exploratory_shadow_only', state=status,
                    fixed_accounts=None if fixed_unresolved else {str(c): a.report() for c, a in fixed.items()},
                    adaptive_accounts=None if adaptive_unresolved else {str(c): a.report() for c, a in adaptive.items()},
                    fixed_unresolved=fixed_unresolved, adaptive_unresolved=adaptive_unresolved, events=events,
                    policy=dict(window=WINDOW, pause_mean_bps=0, resume_mean_bps=int(RESUME_MEAN),
                                resume_positive=RESUME_POSITIVE, exposure_bps=int(FRACTION * BPS),
                                settled_drawdown_halt_bps=int(HALT_DRAWDOWN * BPS), equity_floor_usd=render(EQUITY_FLOOR),
                                stress_cost_bps=STRESS_COST, round_trip_cost_bps=list(SCENARIOS))), receipts
