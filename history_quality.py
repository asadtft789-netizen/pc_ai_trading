"""Cash-relative, marked portfolio diagnostics for the historical sandbox."""
from dataclasses import dataclass, field
from decimal import Decimal
from heapq import merge
from itertools import groupby


VERSION = 'history-decision-quality-v1'
BPS = Decimal(10_000)
ZERO = Decimal(0)
EPSILON_BPS = Decimal('0.000000001')
SCENARIOS = (0, 20, 40)
HALVES = ('earlier', 'later')
REPORTED_TURNOVER = {
    'kind': 'operator_reported_simulation',
    'action': 'turnover',
    'capital_usd': '10000',
    'zero_cost_profit_usd': '2077.80',
    'round_trip_cost_bps': 20,
    'ending_balance_usd': '1.51',
    'net_profit_usd': '-9998.49',
    'net_return_percent': '-99.9849',
    'net_return_bps': '-9998.49',
    'stress_round_trip_cost_bps': 40,
    'stress_ending_balance_rounded_usd': '0.00',
    'phoenix_trades': 8973,
    'original_strategy_trades': 17801,
    'historical_paths': 34976,
    'execution_seconds': '2.519',
    'position_sizing': 'full available capital in each of two equal initial asset allocations',
    'maximum_drawdown_bps': None,
    'status': 'economic_edge_not_established',
    'unreported': ['maximum_drawdown', 'source_job_id'],
    'supersedes': '5f08fd28d122aea8b3de2518658fe59482089e8db4608f6f4c81bb10e8157d0d',
    'scope': 'previously_examined_exploratory',
}


def policy():
    """Frozen shadow-account assumptions. Cash is uninvested principal with zero interest."""
    return dict(version=VERSION, initial_cash_usd='10000', round_trip_cost_bps=list(SCENARIOS),
                target_position_bps=400, position_cap_bps=500, gross_exposure_cap_bps=1000,
                minimum_entry_notional_usd='1',
                minimum_entry_cash_bps=9000, maximum_drawdown_bps=500, minimum_equity_bps=9500,
                minimum_net_gain_bps=25, minimum_net_per_entry_notional_bps=5, minimum_trades=20,
                selective_prior_return_bps=45, selective_regime='trend_up',
                mark_clock='observed_bar_opens_closes', cash_benchmark='uninvested_principal',
                allocation='chronological_cash_only_long_no_leverage_symbol_tiebreak')


def amount(value):
    return Decimal(str(value))


def render(value):
    return format(value, 'f')


@dataclass
class Position:
    quantity: Decimal
    price: Decimal
    entry_cost: Decimal
    notional: Decimal

    @property
    def value(self):
        return self.quantity * self.price


@dataclass
class Book:
    rules: dict
    round_trip_bps: int
    capital: Decimal = field(init=False)
    fee_rate: Decimal = field(init=False)
    cash: Decimal = field(init=False)
    peak: Decimal = field(init=False)
    lowest: Decimal = field(init=False)
    positions: dict = field(default_factory=dict)
    fees: Decimal = ZERO
    traded_notional: Decimal = ZERO
    entry_notional: Decimal = ZERO
    drawdown: Decimal = ZERO
    max_exposure: Decimal = ZERO
    max_entry_size: Decimal = ZERO
    best_trade: Decimal = ZERO
    trades: int = 0
    winners: int = 0
    skipped_by_sizing: int = 0
    sizing_breach: bool = False

    def __post_init__(self):
        self.capital = amount(self.rules['initial_cash_usd'])
        self.cash = self.peak = self.lowest = self.capital
        self.fee_rate = amount(self.round_trip_bps) / (2 * BPS)

    @property
    def exposure(self):
        return sum((position.value for position in self.positions.values()), ZERO)

    @property
    def equity(self):
        return self.cash + self.exposure

    def mark(self):
        equity = self.equity
        self.peak = max(self.peak, equity)
        self.lowest = min(self.lowest, equity)
        self.drawdown = max(self.drawdown, (self.peak - equity) / self.peak)
        if equity > 0:
            self.max_exposure = max(self.max_exposure, self.exposure / equity)

    def enter(self, symbol, price):
        if symbol in self.positions:
            raise ValueError('sandbox candidate overlaps an open position in the same instrument')
        rules, equity = self.rules, self.equity
        # Free cash includes estimated entry fees. Sizing uses only the marked equity
        # and exposure already visible at this clock, including simultaneous opens.
        capacity = self.cash - equity * rules['minimum_entry_cash_bps'] / BPS
        gross_room = equity * rules['gross_exposure_cap_bps'] / BPS - self.exposure
        # The fee reduces equity, so both post-fill ratios must include it.
        cash_ratio = amount(rules['minimum_entry_cash_bps']) / BPS
        gross_ratio = amount(rules['gross_exposure_cap_bps']) / BPS
        notional = min(equity * rules['target_position_bps'] / BPS,
                       capacity / (1 + self.fee_rate * (1 - cash_ratio)),
                       gross_room / (1 + self.fee_rate * gross_ratio))
        if notional < amount(rules['minimum_entry_notional_usd']):
            self.skipped_by_sizing += 1
            return
        fee = notional * self.fee_rate
        self.cash -= notional + fee
        self.positions[symbol] = Position(notional / price, price, fee, notional)
        self.fees += fee
        self.traded_notional += notional
        self.entry_notional += notional
        after = self.equity
        position_bps = notional / after * BPS
        self.max_entry_size = max(self.max_entry_size, position_bps)
        if (position_bps > rules['position_cap_bps'] + EPSILON_BPS or self.cash < 0
                or self.exposure / after * BPS > rules['gross_exposure_cap_bps'] + EPSILON_BPS
                or self.cash / after * BPS < rules['minimum_entry_cash_bps'] - EPSILON_BPS):
            self.sizing_breach = True

    def exit(self, symbol):
        position = self.positions.pop(symbol, None)
        if position is None:
            return
        proceeds = position.value
        fee = proceeds * self.fee_rate
        self.cash += proceeds - fee
        self.fees += fee
        self.traded_notional += proceeds
        net = proceeds - position.notional - position.entry_cost - fee
        self.trades += 1
        self.winners += net > 0
        self.best_trade = max(self.best_trade, net)

    def metrics(self):
        if self.positions:
            raise ValueError('sandbox portfolio has an unclosed position')
        gain = self.cash - self.capital
        return {
            'end_equity_usd': render(self.cash), 'net_vs_cash_usd': render(gain),
            'return_vs_cash_bps': render(gain / self.capital * BPS),
            'fees_usd': render(self.fees), 'turnover_usd': render(self.traded_notional),
            'entry_notional_usd': render(self.entry_notional),
            'maximum_drawdown_bps': render(self.drawdown * BPS),
            'minimum_equity_usd': render(self.lowest),
            'max_entry_position_bps': render(self.max_entry_size),
            'max_marked_gross_exposure_bps': render(self.max_exposure * BPS),
            'completed_trades': self.trades, 'profitable_trades': self.winners,
            'sizing_abstentions': self.skipped_by_sizing, 'sizing_breach': self.sizing_breach,
            'net_per_entry_notional_bps': render(gain / self.entry_notional * BPS) if self.entry_notional else None,
            'net_excluding_best_trade_usd': render(gain - self.best_trade),
        }


def _events(symbol, episodes):
    for event in episodes:
        if not event[4]:
            continue
        path, step = event[7:]
        yield path[0][0], 2, symbol, path[0][1], False
        last = len(path) - 1
        for index, (start, opening, close) in enumerate(path):
            if index:
                yield start, 1, symbol, opening, False
            yield start + step, 0, symbol, close, index == last


def _portfolio(episodes, rules):
    books = {cost: Book(rules, cost) for cost in SCENARIOS}
    stream = merge(*(_events(symbol, rows) for symbol, rows in sorted(episodes.items())))
    for (_, phase), group in groupby(stream, key=lambda event: event[:2]):
        batch = [(symbol, amount(price), final) for _, _, symbol, price, final in group]
        for book in books.values():
            if phase == 2:
                for symbol, price, _ in batch:
                    book.enter(symbol, price)
            else:
                for symbol, price, _ in batch:
                    if symbol in book.positions:
                        book.positions[symbol].price = price
                book.mark()
                if phase == 0:
                    for symbol, _, final in batch:
                        if final:
                            book.exit(symbol)
            book.mark()
    return {str(cost): book.metrics() for cost, book in books.items()}


def _meet(cases, rules):
    base, stress = cases['20'], cases['40']
    issues = []
    if base['completed_trades'] < rules['minimum_trades']:
        issues.append('insufficient_quality_sample')
    if amount(base['return_vs_cash_bps']) < rules['minimum_net_gain_bps']:
        issues.append('cash_hurdle_not_met')
    if amount(stress['net_vs_cash_usd']) <= 0:
        issues.append('no_stressed_cash_edge')
    opportunity = base['net_per_entry_notional_bps']
    if opportunity is None or amount(opportunity) < rules['minimum_net_per_entry_notional_bps']:
        issues.append('low_net_value_per_opportunity')
    if amount(base['net_excluding_best_trade_usd']) <= 0:
        issues.append('cash_edge_not_robust_to_best_trade')
    floor = amount(rules['initial_cash_usd']) * rules['minimum_equity_bps'] / BPS
    if any(amount(case['maximum_drawdown_bps']) > rules['maximum_drawdown_bps'] for case in (base, stress)):
        issues.append('drawdown_limit_exceeded')
    if any(amount(case['minimum_equity_usd']) < floor for case in (base, stress)):
        issues.append('capital_floor_breached')
    if any(case['sizing_breach'] for case in (base, stress)):
        issues.append('sizing_limit_breached')
    if any(amount(case['max_marked_gross_exposure_bps']) > rules['gross_exposure_cap_bps'] + EPSILON_BPS
           for case in (base, stress)):
        issues.append('marked_exposure_limit_exceeded')
    return issues


def assess(market, rules, action):
    """Measure each half against cash. Paired alternative performance grants no gate credit."""
    records = {}
    issues = set()
    break_even_bps = amount(SCENARIOS[1]) / (1 - amount(SCENARIOS[1]) / (2 * BPS))
    for half in HALVES:
        phase = {symbol: [row for row in episodes if row[2] == half] for symbol, episodes in market.items()}
        scenarios = _portfolio(phase, rules)
        failures = [] if action == 'abstention' else _meet(scenarios, rules)
        issues.update(failures)
        opportunities = [row for rows in phase.values() for row in rows]
        records[half] = dict(
            by_round_trip_cost_bps=scenarios,
            eligible_paths=len(opportunities),
            signals=sum(row[4] for row in opportunities),
            abstained_paths=sum(not row[4] for row in opportunities),
            hindsight_cost_covering_abstentions=sum(not row[4] and amount(row[6]) > break_even_bps
                                                    for row in opportunities),
            failures=failures,
        )
    if action == 'abstention':
        if any(phase['signals'] for phase in records.values()):
            raise ValueError('cash counterfactual produced an entry')
        status = 'cash_preserved'
    else:
        risk = {'drawdown_limit_exceeded', 'capital_floor_breached', 'sizing_limit_breached',
                'marked_exposure_limit_exceeded'}
        status = ('capital_risk_rejected' if issues & risk else
                  'inconclusive' if issues == {'insufficient_quality_sample'} else
                  'no_economic_edge' if issues else 'exploratory_economic_candidate')
    return dict(status=status, passed=status == 'exploratory_economic_candidate', by_half=records,
                reasons=sorted(issues) if action != 'abstention' else [],
                reference='cash', authorization='research_only',
                opportunity_quality_note='Cost-covering abstentions are ex-post labels for diagnosis only.')
