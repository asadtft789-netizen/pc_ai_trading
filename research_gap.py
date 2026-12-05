"""The frozen minute comparison uses only observed, clock-aligned targets."""
from decimal import Decimal
from math import fsum, isfinite

import pandas as pd

from portfolio_policy import portfolio_entry_budget


VERSION = 'paired-xnys-minute-gap-1'
MINUTE = pd.Timedelta(minutes=1)


def target_cuts(panel, symbols):
    """Require each target symbol at the decision, intervening and outcome bars."""
    candidates = panel.index.get_level_values('symbol').isin(symbols)
    counts = panel.loc[candidates, 'close'].groupby(level='timestamp').size()
    common = counts.index[counts.eq(len(symbols))]
    return common[(common + MINUTE).isin(common) & (common + 2 * MINUTE).isin(common)]


def previous_minute(s):
    symbols = s.index.get_level_values('symbol')
    times = s.index.get_level_values('timestamp')
    prior = s.reindex(pd.MultiIndex.from_arrays([symbols, times - MINUTE], names=s.index.names), fill_value=False)
    return prior.set_axis(s.index)


def arm(panel, signal, eligible_days, settings):
    """One matched, one-minute open-to-close episode at most per clock cut.

    The target bar opens a full minute after the signal cut. No position is
    moved to the next observed row, carried into a gap or closed at its edge.
    """
    risk = settings.risk
    capital = risk.max_capital_usd
    unit = float(portfolio_entry_budget(*(Decimal(str(x)) for x in
                 (capital, capital, risk.max_order_size_usd, risk.max_position_usd))))
    fee = unit * (risk.spread_bps + risk.slippage_bps) / 20000 + risk.commission_per_order_usd
    if not all(isfinite(x) for x in (unit, capital, fee)) or unit <= 0 or fee < 0:
        raise ValueError('invalid_cost_or_capital')
    chosen = signal.loc[signal].sort_index(level=['timestamp', 'symbol'])
    chosen = chosen.loc[~chosen.index.get_level_values('timestamp').duplicated()]
    per_day = {str(day): [] for day in sorted(set(eligible_days))}
    episodes = {}
    for symbol, cut in chosen.index:
        end = cut + 2 * MINUTE
        target = panel.loc[(symbol, end)]
        day = str(end.tz_convert('America/New_York').date())
        per_day[day].append(unit * (target.close / target.open - 1) - 2 * fee)
        episodes[(cut + MINUTE).isoformat()] = (symbol, end.isoformat(), float(target.close))
    results = {day: fsum(items) for day, items in per_day.items()}
    drawdown = 0.0
    for items in per_day.values():
        equity = peak = capital
        for net in items:
            equity += net
            peak = max(peak, equity)
            drawdown = min(drawdown, equity / peak - 1)
    return dict(net_usd=fsum(results.values()), episodes=len(episodes), worst_session_drawdown=drawdown,
                execution_model='exploratory_fixed_minute_ohlc_proxy'), results, episodes
