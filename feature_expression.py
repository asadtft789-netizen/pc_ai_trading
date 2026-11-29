"""V2 mathematical expression language for exploratory features."""
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from config import PAPER_EQUITIES
from learning_loop import digest, encode

VERSION = "phoenix-math-feature-v1"
SELF = "self"
EQUITIES = PAPER_EQUITIES | {"SPY"}
CRYPTO = frozenset({"BTC/USD", "ETH/USD"})
INSTRUMENTS = EQUITIES | CRYPTO
# Exponents in USD per share, traded instrument units, and scheduled observations.
PRICE = (1, 0, 0)
VOLUME = (0, 1, 0)
SCALAR = (0, 0, 0)
UNITS = dict.fromkeys(("open", "high", "low", "close"), PRICE) | {"volume": VOLUME}
BINARY = frozenset({"add", "difference", "multiply", "ratio", "correlation"})
WINDOW = frozenset({"mean", "volatility", "slope", "standardize", "correlation"})
COMMUTATIVE = frozenset({"add", "multiply", "correlation"})
MAX_DEPTH, MAX_NODES, MAX_HISTORY = 6, 24, 64
MISSING, READY, ZERO_DIVISION, NONFINITE = 1, 0, 2, 3
STATUS = {READY: "ready", MISSING: "unavailable", ZERO_DIVISION: "zero_denominator", NONFINITE: "nonfinite"}
NAT = np.iinfo(np.int64).min


@dataclass(frozen=True)
class Node:
    op: str
    args: tuple = ()
    value: float | None = None
    asset: str | None = None
    field: str | None = None
    periods: int = 0
    units: tuple = SCALAR
    history: int = 1

    def definition(self):
        if self.op == "input":
            return {"op": self.op, "asset": self.asset, "field": self.field}
        if self.op == "literal":
            return {"op": self.op, "value": self.value}
        node = {"op": self.op, "args": [arg.definition() for arg in self.args]}
        if self.periods:
            node["periods"] = self.periods
        return node

    def references(self):
        if self.op == "input":
            return frozenset(((self.asset, self.field),))
        return frozenset(ref for arg in self.args for ref in arg.references())


def _parse(raw, depth, counter):
    counter[0] += 1
    if type(raw) is not dict or depth > MAX_DEPTH or counter[0] > MAX_NODES:
        raise ValueError("expression exceeds structural limits")
    op = raw.get("op")
    if type(op) is not str:
        raise ValueError("invalid expression operation")
    if op == "input":
        if (set(raw) != {"op", "asset", "field"} or type(raw["asset"]) is not str
                or type(raw["field"]) is not str or raw["asset"] not in INSTRUMENTS | {SELF}
                or raw["field"] not in UNITS):
            raise ValueError("unknown market input")
        return Node(op, asset=raw["asset"], field=raw["field"], units=UNITS[raw["field"]])
    if op == "literal":
        value = raw.get("value")
        if set(raw) != {"op", "value"} or type(value) not in (int, float) or value not in {-2, -1, 0, .5, 1, 2}:
            raise ValueError("literal outside bounded set")
        return Node(op, value=float(value))
    if op not in BINARY | WINDOW | {"lag"}:
        raise ValueError("unknown expression operation")
    timed = op in WINDOW or op == "lag"
    if set(raw) != ({"op", "args", "periods"} if timed else {"op", "args"}):
        raise ValueError("invalid operation fields")
    periods = raw.get("periods", 0)
    if timed and (type(periods) is not int or not (1 if op == "lag" else 2) <= periods <= 32):
        raise ValueError("invalid observation window")
    args = raw["args"]
    if type(args) is not list or len(args) != (2 if op in BINARY else 1):
        raise ValueError("invalid operation arity")
    children = tuple(_parse(arg, depth + 1, counter) for arg in args)
    if op in COMMUTATIVE:
        children = tuple(sorted(children, key=lambda child: encode(child.definition())))
    units = children[0].units
    if op in {"add", "difference"} and units != children[1].units:
        raise ValueError("incompatible additive units")
    if op == "ratio" and children[1].op == "literal" and not children[1].value:
        raise ValueError("zero literal denominator")
    if op in {"multiply", "ratio"}:
        units = tuple(x + (y if op == "multiply" else -y) for x, y in zip(units, children[1].units))
    if op in {"standardize", "correlation"}:
        units = SCALAR
    if op == "slope":
        units = (units[0], units[1], units[2] - 1)
    history = max(child.history for child in children) + (periods if op == "lag" else max(0, periods - 1))
    if any(abs(power) > 4 for power in units) or history > MAX_HISTORY:
        raise ValueError("expression exceeds unit or history bounds")
    return Node(op, children, periods=periods, units=units, history=history)


@dataclass(frozen=True)
class Expression:
    root: Node
    nodes: int

    @classmethod
    def from_dict(cls, body):
        if type(body) is not dict or set(body) != {"version", "expression"} or body["version"] != VERSION:
            raise ValueError("unknown feature expression version")
        count = [0]
        root = _parse(body["expression"], 1, count)
        if not root.references():
            raise ValueError("feature must depend on market observations")
        return cls(root, count[0])

    def to_dict(self):
        return {"version": VERSION, "expression": self.root.definition()}

    @property
    def identity(self):
        return digest(self.to_dict())

    def metadata(self):
        return {"units": dict(zip(("usd_per_instrument_unit", "instrument_volume_units", "scheduled_observation"),
                                  self.root.units)), "history": self.root.history, "nodes": self.nodes,
                "inputs": [list(ref) for ref in sorted(self.root.references())]}


@dataclass
class Values:
    value: np.ndarray
    availability: np.ndarray
    status: np.ndarray

    @classmethod
    def empty(cls, size):
        return cls(np.full(size, np.nan), np.full(size, NAT, dtype=np.int64),
                   np.full(size, MISSING, dtype=np.uint8))


def _computed(value, availability, status, zero=None):
    status = status.copy()
    if zero is not None:
        status[(status == READY) & zero] = ZERO_DIVISION
    status[(status == READY) & ~np.isfinite(value)] = NONFINITE
    return Values(np.where(status == READY, value, np.nan), np.where(status == READY, availability, NAT), status)


def _window(op, args, size, segments):
    result = Values.empty(len(segments))
    if size > len(segments):
        return result
    windows = [sliding_window_view(arg.value, size) for arg in args]
    status = np.maximum.reduce([sliding_window_view(arg.status, size).max(axis=1) for arg in args])
    availability = np.maximum.reduce([sliding_window_view(arg.availability, size).max(axis=1) for arg in args])
    status[segments[size - 1:] != segments[:1 - size]] = MISSING
    first = windows[0]
    zero = None
    if op == "mean":
        value = first.mean(axis=1)
    elif op == "volatility":
        value = first.std(axis=1, ddof=0)
    elif op == "slope":
        t = np.arange(size) - (size - 1) / 2
        value = ((first - first[:, :1]) * t).sum(axis=1) / np.square(t).sum()
    elif op == "standardize":
        denominator = first.std(axis=1, ddof=0)
        value = (first[:, -1] - first.mean(axis=1)) / denominator
        zero = denominator == 0
        status[(status == READY) & ~np.isfinite(denominator)] = NONFINITE
    else:
        second = windows[1]
        a, b = first.std(axis=1, ddof=0), second.std(axis=1, ddof=0)
        value = (((first - first.mean(axis=1, keepdims=True)) / a[:, None])
                 * ((second - second.mean(axis=1, keepdims=True)) / b[:, None])).mean(axis=1)
        zero = (a == 0) | (b == 0)
        status[(status == READY) & (~np.isfinite(a) | ~np.isfinite(b))] = NONFINITE
    calculated = _computed(value, availability, status, zero)
    result.value[size - 1:] = calculated.value
    result.availability[size - 1:] = calculated.availability
    result.status[size - 1:] = calculated.status
    return result


def evaluate(expression, segments, inputs):
    """Evaluate approved nodes only. Invalid math or missing dependencies have no usable value."""
    @lru_cache(maxsize=MAX_NODES)
    def visit(node):
        op = node.op
        if op == "input":
            source = inputs[node.asset, node.field]
            return _computed(source.value, source.availability, source.status)
        if op == "literal":
            return Values(np.full(len(segments), node.value), np.full(len(segments), NAT, dtype=np.int64),
                          np.full(len(segments), READY, dtype=np.uint8))
        args = [visit(arg) for arg in node.args]
        if op in WINDOW:
            return _window(op, args, node.periods, segments)
        a = args[0]
        if op == "lag":
            result = Values.empty(len(segments))
            n = node.periods
            if n < len(segments):
                index = np.flatnonzero(segments[n:] == segments[:-n])
                result.value[index + n] = a.value[index]
                result.availability[index + n] = a.availability[index]
                result.status[index + n] = a.status[index]
            return result
        b = args[1]
        operator = {"add": np.add, "difference": np.subtract, "multiply": np.multiply, "ratio": np.divide}[op]
        return _computed(operator(a.value, b.value), np.maximum(a.availability, b.availability),
                         np.maximum(a.status, b.status), b.value == 0 if op == "ratio" else None)

    with np.errstate(divide="ignore", invalid="ignore", over="ignore", under="ignore"):
        return visit(expression.root)
