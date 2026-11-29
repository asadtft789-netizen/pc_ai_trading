"""Deterministic experimental transport around Phoenix's canonical portfolio."""
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from decimal import Decimal as D, InvalidOperation, ROUND_DOWN, ROUND_UP, localcontext

import pandas as pd

from config import PAPER_EQUITIES
from feature_expression import Expression

from learning_loop import digest, encode, require
from portfolio_account import Account
from portfolio_events import Decision, decision_ok, entry_quantity, exit_reason, quote_ok
from portfolio_policy import STOP_ATR
from research_spec import FEATURE_REGISTRY, StrategySpec

from experience_tape import amount, aware, canonical, content_id, label

ZERO = D(0)
FACT_PRECISION = 96
FEATURE_RULE = "replay-feature-rule/v2"
DISCOVERY_RULE = "replay-discovery-rule/v2"


@dataclass(frozen=True)
class ReplayAssumptions:
    order_delay_ticks: int = 1
    acknowledgment_delay_ticks: int = 0
    cancel_after_ticks: int = 12
    cancel_confirmation_ticks: int = 1
    fill_fraction: D = D(1)
    slippage_bps: D = ZERO
    price_step: D = D(".01")
    fee_per_order: D = ZERO
    fee_bps: D = ZERO
    path_horizon_ticks: int = 30
    max_path_gap_seconds: int = 10

    def __post_init__(self):
        for name in ("acknowledgment_delay_ticks", "cancel_confirmation_ticks"):
            require(type(getattr(self, name)) is int and 0 <= getattr(self, name) <= 300,
                    f"invalid replay assumption {name}")
        for name in ("order_delay_ticks", "cancel_after_ticks", "path_horizon_ticks", "max_path_gap_seconds"):
            require(type(getattr(self, name)) is int and 1 <= getattr(self, name) <= 300,
                    f"invalid replay assumption {name}")
        require(amount(self.fill_fraction, positive=True) and self.fill_fraction <= 1
                and amount(self.slippage_bps) and self.slippage_bps <= 100
                and amount(self.fee_bps) and self.fee_bps <= 100
                and amount(self.fee_per_order) and self.fee_per_order <= D(1)
                and amount(self.price_step, positive=True) and self.price_step <= D(".01"),
                "invalid replay cost or fill assumption")


@dataclass(frozen=True)
class Arm:
    name: str
    strategy: dict | None


@dataclass
class Order:
    identity: str
    side: str
    submitted: int
    at: object
    qty: D
    limit: D | None
    known: bool
    cancellation: int | None = None
    last_quote: object = None
    has_fill: bool = False


def feature_key(binding):
    """Identify a retained Agent 1 expression, threshold grid and source."""
    require(type(binding) is dict and set(binding) == {"expression", "units", "source", "thresholds"}
            and type(binding["expression"]) is dict and label(binding["expression"].get("version"))
            and label(binding["units"]) and label(binding["source"])
            and type(binding["thresholds"]) is list and 0 < len(binding["thresholds"]) <= 32
            and len(encode(binding).encode()) <= 8192, "invalid experimental feature binding")
    values = tuple(_threshold(value) for value in binding["thresholds"])
    require(tuple(sorted(set(values))) == values, "feature thresholds must be sorted and distinct")
    return "feature/" + digest(binding)


def _threshold(value):
    try:
        require(type(value) is str and len(value) <= 32, "feature thresholds require canonical Decimal strings")
        parsed = D(value)
    except InvalidOperation as exc:
        raise ValueError("invalid replay feature threshold") from exc
    require(amount(parsed.copy_abs()) and value == canonical(parsed), "invalid replay feature threshold")
    return parsed


class StrategyAdapter:
    """Consume Agent 3's declarative strategy or a bound threshold on retained features."""

    def __init__(self, strategy, schema, at):
        self.spec = self.rule = self.discovery = None
        if isinstance(strategy, dict) and strategy.get("version") == FEATURE_RULE:
            require(set(strategy) == {"version", "schema", "binding", "op", "threshold"}
                    and strategy["schema"] == schema and strategy["op"] in ("gt", "lt"),
                    "invalid experimental strategy or feature schema")
            key = feature_key(strategy["binding"])
            threshold = _threshold(strategy["threshold"])
            require(strategy["threshold"] in strategy["binding"]["thresholds"],
                    "threshold outside retained experiment grid")
            self.rule = key, strategy["op"], threshold
        elif isinstance(strategy, dict) and strategy.get("version") == DISCOVERY_RULE:
            require(set(strategy) == {"version", "schema", "binding", "op", "hex_threshold", "frozen_at", "target"}
                    and strategy["schema"] == schema and strategy["op"] in ("ge", "le")
                    and strategy["target"] in PAPER_EQUITIES
                    and label(strategy["frozen_at"]) and label(strategy["hex_threshold"]),
                    "invalid Agent 1 replay rule")
            frozen = datetime.fromisoformat(strategy["frozen_at"])
            require(aware(frozen) and frozen <= at, "feature discovery was frozen after replay start")
            try:
                threshold = float.fromhex(strategy["hex_threshold"])
            except (ValueError, OverflowError) as exc:
                raise ValueError("invalid discovery threshold") from exc
            require(threshold.hex() == strategy["hex_threshold"] and threshold not in (float("inf"), float("-inf"))
                    and threshold == threshold, "invalid discovery threshold")
            binding = strategy["binding"]
            ids = {"evaluation", "training_panel", "export"}
            require(type(binding) is dict and set(binding) == ids | {"definition", "units", "job"}
                    and all(content_id(binding[name]) for name in ids) and label(binding["job"]),
                    "invalid discovery provenance")
            expression = Expression.from_dict(binding["definition"])
            require(expression.to_dict() == binding["definition"] and expression.metadata()["units"] == binding["units"],
                    "changed discovery definition or units")
            key = self.discovery_key(strategy)
            self.discovery = key, strategy["op"], threshold, strategy["target"]
        elif strategy is not None:
            self.spec = StrategySpec.from_dict(strategy)
            require(self.spec.to_dict() == strategy, "noncanonical replay strategy")
        self.identity = self.spec.identity if self.spec else digest(strategy if self.rule or self.discovery else {"cash": True})

    @staticmethod
    def discovery_key(strategy):
        return "feature/" + digest(strategy["binding"])

    def target(self, symbol, sample, discovered):
        if self.spec is None and self.rule is None and self.discovery is None:
            return 0, "cash_control"
        if sample is None:
            return None, "missing_features"
        if self.discovery:
            key, op, threshold, target = self.discovery
            row = discovered.get(key) if symbol == target else None
            if row is None:
                return None, "unready_features"
            value = float(row.value)
            signal = int(value >= threshold if op == "ge" else value <= threshold)
        elif self.rule:
            key, op, threshold = self.rule
            value = dict(sample.values).get(key)
            signal = (int(value > threshold if op == "gt" else value < threshold)
                      if isinstance(value, D) else None)
        else:
            columns = {}
            for name, raw in sample.values:
                if name not in FEATURE_REGISTRY or raw is None:
                    continue
                is_flag = FEATURE_REGISTRY[name].units == "boolean"
                if (is_flag and type(raw) is bool) or (not is_flag and isinstance(raw, D)):
                    columns[name] = [float(raw)]
            signal = self.spec.signals(pd.DataFrame(columns, index=[0])).iloc[0]
        if pd.isna(signal):
            return None, "unready_features"
        if signal and sample.atr is None:
            return None, "missing_atr"
        return int(signal), "enter_signal" if signal else "flat_signal"


def _excursion(path, reference, start):
    """Return extrema of known bid samples and coverage, with no gap imputation."""
    if reference is None:
        return None
    samples = [item for item in path if item["at"] >= start
               and ("from" not in item or item["at"] > start)]
    moves = [item["bid"] / reference - 1 for item in samples if item["bid"] is not None]
    return {"reference": reference, "reference_at": start, "observed_bid_samples": len(moves),
            "unknown_segments": sum(item["bid"] is None for item in samples),
            "mae_fraction_observed": min(ZERO, min(moves)) if moves else None,
            "mfe_fraction_observed": max(ZERO, max(moves)) if moves else None,
            "coverage": "sampled_with_unknowns" if any(item["bid"] is None for item in samples) else "sampled",
            "between_samples": "unobserved"}


class SimulatedArm:
    def __init__(self, name, adapter, policy, assumptions, experiment, tape_identity):
        self.name = name
        self.adapter = adapter
        self.policy = policy
        self.rules = assumptions
        self.experiment = experiment
        self.tape_identity = tape_identity
        self.account = Account(policy.capital, policy.daily_loss)
        self.episodes = {}
        self.signals = {}
        self.active = self.entry = self.exit = None
        self.exit_trigger = None
        self.fills = 0
        self.completed = 0

    def _decide(self, tick, index, market, samples):
        for symbol, (sample, discovered) in samples.items():
            target, reason = self.adapter.target(symbol, sample, discovered)
            opportunity = digest(canonical([self.tape_identity, tick.session_open, tick.cut, symbol]))
            identity = digest([self.experiment, self.name, opportunity])
            episode = {"kind": "episode/v2", "id": identity, "opportunity_id": opportunity,
                       "arm": self.name, "strategy": self.adapter.identity, "symbol": symbol,
                       "at": tick.at, "cut": tick.cut, "opened": tick.session_open, "close": tick.session_close,
                       "decision": "enter" if target == 1 else "abstain", "decision_reason": reason,
                       "alternatives": ["abstain"] if target == 1 else ["enter_if_eligible"],
                       "evidence": {"quote": market[symbol], "feature": asdict(sample) if sample else None,
                                    "discovered_features": [asdict(row) for row in discovered.values()],
                                    "account_before_decision": self.summary()},
                       "path": [], "execution": [], "entry_disposition": reason, "index": index,
                       "max_observed_account_drawdown": None, "unknown_drawdown_samples": 0}
            self.episodes[identity] = episode
            decision = None
            if target is not None and sample is not None:
                published = sample.stamp.available_at
                if self.adapter.discovery:
                    published = max(published, discovered[self.adapter.discovery[0]].stamp.available_at)
                decision = Decision(symbol, self.adapter.identity, sample.start, sample.end,
                                    published, tick.at, target, sample.atr or ZERO)
            self.signals[symbol] = decision, episode

    def _event(self, at, order, state, **fields):
        record = {"at": at, "order": order.identity, "side": order.side, "state": state, **fields}
        self.active["execution"].append(record)

    def _new_order(self, side, index, at, qty, limit=None, reason=None):
        identity = digest([self.active["id"], side])
        known = side == "sell" or not self.rules.acknowledgment_delay_ticks
        order = Order(identity, side, index, at, qty, limit, known)
        self._event(at, order, "submitted" if known else "submission_unknown", qty=qty, limit=limit, reason=reason)
        return order

    def _price(self, quote, buying):
        touch = quote.ask if buying else quote.bid
        if not self.rules.slippage_bps:
            return touch
        rate = self.rules.slippage_bps / 10000
        adverse = touch * (1 + rate if buying else 1 - rate)
        step = self.rules.price_step
        return (adverse / step).to_integral_value(rounding=ROUND_UP if buying else ROUND_DOWN) * step

    def _start(self, frame, index, quotes):
        for symbol, (decision, episode) in self.signals.items():
            if decision is None or not decision.target or episode["id"] not in self.episodes:
                continue
            quote = quotes.get(symbol)
            if episode.get("committed_cash") is not None:
                continue
            if not quote or not decision_ok(decision, frame, quote, True):
                episode["entry_disposition"] = "quote_or_canonical_timing_unavailable"
                continue
            if self.account.daily_halt or self.account.drawdown_halt:
                episode["entry_disposition"] = "risk_halt"
                continue
            price = self._price(quote, buying=True)
            gap = decision.atr * STOP_ATR
            qty = entry_quantity(self.policy, self.account.equity, self.account.available, quote.bid, price, gap)
            if not qty:
                episode["entry_disposition"] = "canonical_size_or_minimum"
                continue
            with localcontext() as context:
                context.prec = FACT_PRECISION
                notional = qty * price
                fee = self.policy.order_fee(qty, price)
                if (not self.policy.minimum <= notional <= min(self.policy.order_cap, self.policy.position_cap)
                        or notional + fee > self.account.available):
                    episode["entry_disposition"] = "canonical_size_or_minimum"
                    continue
                self.account.reserve(qty, price, fee)
            self.active = episode
            episode.update(committed_cash=self.account.cash, gap=gap,
                           entry_disposition="order_submitted")
            self.entry = self._new_order("buy", index, frame.at, qty, price)
            episode["opening_decision"] = decision
            break

    def _cancel(self, order, index, at, reason):
        if order.cancellation is None:
            order.cancellation = index
            self._event(at, order, "cancel_requested", reason=reason)

    def _fill(self, order, frame, index, quote, price, max_qty):
        if (not order.known or index < order.submitted + self.rules.order_delay_ticks
                or not quote or quote.at <= order.at
                or (order.last_quote is not None and quote.at <= order.last_quote)):
            return False
        order.last_quote = quote.at
        capacity = (order.qty * self.rules.fill_fraction / self.policy.quantity_step).to_integral_value(
            rounding=ROUND_DOWN) * self.policy.quantity_step
        qty = min(max_qty, capacity)
        if not qty:
            return False
        identity = digest(canonical([order.identity, quote.at]))
        with localcontext() as context:
            context.prec = FACT_PRECISION
            fee = self.policy.order_fee(qty, price) - (self.policy.fee_per_order if order.has_fill else ZERO)
            self.account.apply_fill(order.side, qty, price, estimated_fee=fee, fill_id=identity)
        self._event(frame.at, order, "filled" if qty == max_qty else "partial_fill",
                    fill_id=identity, qty=qty, price=price, estimated_fee=fee,
                    bid=quote.bid, ask=quote.ask, quote_at=quote.at,
                    spread_cost_vs_mid=qty * (quote.ask - quote.bid) / 2,
                    slippage_cost=qty * (price - quote.ask if order.side == "buy" else quote.bid - price),
                    cancel_race=order.cancellation is not None)
        if order.side == "buy" and not order.has_fill:
            self.active.update(first_fill_at=frame.at, first_fill_price=price, first_fill_quote_at=quote.at)
        order.has_fill = True
        self.fills += 1
        return True

    def _protect(self, frame, index, quote):
        if not self.account.qty or quote is None:
            return
        if self.exit is None:
            opened = self.active["first_fill_at"]
            decision, _ = self.signals.get(quote.symbol, (None, None))
            flat = decision_ok(decision, frame, quote, False) and decision.end >= opened
            close = frame.at >= frame.session_close - timedelta(minutes=5) or opened < frame.session_open
            reason = exit_reason(quote.bid, self.account.basis / self.account.qty,
                                 self.active["gap"], close, flat, self.account.daily_halt or self.account.drawdown_halt)
            if reason:
                self.exit_trigger = reason
                self.exit = self._new_order("sell", index, frame.at, self.account.qty, reason=reason)
                if self.entry:
                    self._cancel(self.entry, index, frame.at, "protective_exit")
        if self.exit:
            price = self._price(quote, buying=False)
            if price:
                self._fill(self.exit, frame, index, quote, price, self.account.qty)

    def _work_entry(self, frame, index, quote):
        order = self.entry
        if order is None:
            return
        if not order.known and index >= order.submitted + self.rules.acknowledgment_delay_ticks:
            order.known = True
            self._event(frame.at, order, "lookup_acknowledged")
        decision = self.active["opening_decision"]
        signal, _ = self.signals.get(decision.symbol, (None, None))
        if self.exit or self.account.daily_halt or self.account.drawdown_halt:
            self._cancel(order, index, frame.at, "protection_or_risk")
        elif (index >= order.submitted + self.rules.cancel_after_ticks
              or frame.at > decision.end + timedelta(seconds=300)
              or frame.at >= frame.session_close - timedelta(minutes=30)
              or order.at < frame.session_open):
            self._cancel(order, index, frame.at, "entry_expiry")
        elif signal is not None and signal.end > decision.end and signal.target == 0:
            self._cancel(order, index, frame.at, "flat_signal")

        if order.known and order.cancellation is not None and index >= order.cancellation + self.rules.cancel_confirmation_ticks:
            self._event(frame.at, order, "cancel_confirmed", remainder=self.account.reserved_qty)
            self.account.release()
            self.entry = None
            return
        if (self.exit is not None or self.account.daily_halt or self.account.drawdown_halt
                or quote is None or not decision_ok(decision, frame, quote, True)):
            return
        price = self._price(quote, buying=True)
        if price <= order.limit and self.active["gap"] < quote.bid:
            self._fill(order, frame, index, quote, price, self.account.reserved_qty)
            if not self.account.reserved_qty:
                self.entry = None

    def _path(self, episode, frame, market):
        datum = market[episode["symbol"]]
        path = episode["path"]
        previous_at = path[-1]["at"] if path else None
        if previous_at and ((frame.at - previous_at).total_seconds() > self.rules.max_path_gap_seconds
                            or path[-1]["session_open"] != frame.session_open):
            path.append({"at": frame.at, "from": previous_at, "bid": None, "ask": None,
                         "session_open": frame.session_open, "status": "unsampled_interval", "source": None})
        quote = datum["observation"] if datum["status"] == "known" else None
        path.append({"at": frame.at, "session_open": frame.session_open,
                     "bid": quote["bid"] if quote else None, "ask": quote["ask"] if quote else None,
                     "status": datum["status"], "source": datum["source"]})
        drawdown = self.account.drawdown
        if drawdown is None:
            episode["unknown_drawdown_samples"] += 1
        elif episode["max_observed_account_drawdown"] is None or drawdown > episode["max_observed_account_drawdown"]:
            episode["max_observed_account_drawdown"] = drawdown

    def _finish(self, episode, at, reason):
        has_order = "committed_cash" in episode
        traded = "first_fill_at" in episode
        active = self.active is episode
        pending = active and self.entry is not None
        open_position = active and bool(self.account.qty)
        complete = not (pending or open_position)
        outcome = "unresolved_position" if open_position else "unresolved_order" if pending else "closed" if traded else "no_trade"
        costs = [record for record in episode["execution"] if "estimated_fee" in record]
        quote = episode["evidence"]["quote"]
        reference = quote["observation"]["bid"] if quote["status"] == "known" else None
        with localcontext() as context:
            context.prec = FACT_PRECISION
            net = self.account.cash - episode["committed_cash"] if has_order else ZERO
            recorded_costs = {"estimated_fees": sum((x["estimated_fee"] for x in costs), ZERO),
                              "spread_vs_mid": sum((x["spread_cost_vs_mid"] for x in costs), ZERO),
                              "slippage": sum((x["slippage_cost"] for x in costs), ZERO)}
        episode.update(ended_at=at, outcome=outcome, complete=complete,
                       exit_reason=reason, protective_trigger=self.exit_trigger if active else None,
                       net_usd=net if complete else None, costs=recorded_costs,
                       trade_excursions=_excursion(episode["path"], episode.get("first_fill_price"),
                                                  episode.get("first_fill_at")),
                       context_excursions=_excursion(episode["path"], reference, episode["at"]))
        if has_order:
            del episode["opening_decision"], episode["committed_cash"]
        del episode["index"]
        del self.episodes[episode["id"]]
        self.completed += 1
        return episode

    def step(self, tick, index, frame, market, samples, final):
        before = self.active
        quotes = {quote.symbol: quote for quote in frame.quotes}
        held = quotes.get(before["symbol"]) if before else None
        if held is not None and self.account.qty and held.at < before["first_fill_quote_at"]:
            held = None
        self.account.mark(frame.at, held.bid if held else None)
        if tick.cut is not None:
            self._decide(tick, index, market, samples)
        if before:
            self._protect(frame, index, held)
            self._work_entry(frame, index, quotes.get(before["symbol"]))
            self.account.mark(frame.at, held.bid if held else None)
            # Protect a new partial fill at the poll that first books it.
            if self.exit is None:
                self._protect(frame, index, held)
        elif not final:
            self._start(frame, index, quotes)

        finished = []
        for episode in tuple(self.episodes.values()):
            active = self.active is episode
            if active or frame.session_open == episode["opened"]:
                self._path(episode, frame, market)
            reason = None
            if active and self.entry is None and not self.account.qty:
                reason = self.exit_trigger or "entry_cancelled"
            elif final:
                reason = "tape_end"
            elif not active and (frame.session_open != episode["opened"] or frame.at == episode["close"]
                                 or index >= episode["index"] + self.rules.path_horizon_ticks):
                reason = "observation_horizon"
            elif not active and episode["decision"] == "enter" and self.active:
                episode["entry_disposition"] = "existing_position_or_reservation"
            if reason:
                finished.append(self._finish(episode, frame.at, reason))
                if active and self.entry is None and not self.account.qty:
                    self.active = self.exit = self.exit_trigger = None
        return finished

    def summary(self):
        account = self.account
        with localcontext() as context:
            context.prec = FACT_PRECISION
            equity = account.equity
            marked = equity - account.capital if equity is not None else None
        return {"cash": account.cash, "position_qty": account.qty, "reserved": account.reserved,
                "equity": equity, "gross_realized": account.realized, "net_marked_usd": marked,
                "estimated_fees": account.estimated_fees, "drawdown": account.drawdown,
                "max_observed_drawdown": account.max_drawdown, "daily_halt": account.daily_halt,
                "drawdown_halt": account.drawdown_halt, "fills": self.fills, "episodes": self.completed,
                "pending_episode": self.active["id"] if self.active else None,
                "entry_order": self._order_state(self.entry), "exit_order": self._order_state(self.exit)}

    @staticmethod
    def _order_state(order):
        if order is None:
            return None
        return {"id": order.identity, "submitted_at": order.at, "requested_qty": order.qty,
                "limit": order.limit, "acknowledged": order.known, "cancel_requested": order.cancellation is not None}
