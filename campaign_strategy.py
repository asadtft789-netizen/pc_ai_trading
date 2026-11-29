"""Finite campaign evaluator for the existing declarative research StrategySpec."""
from dataclasses import dataclass
from decimal import Decimal
from itertools import product

import pandas as pd

from learning_loop import digest, require
from research_spec import (FAST_EMAS, FEATURE_REGISTRY, MOMENTUM_WINDOWS,
                           NUMERIC_VERSION, SLOW_EMAS, VOL_WINDOWS, StrategySpec)
from strategy_worker import FEATURES, compile_strategy

NUMERIC_EVALUATOR = "campaign-strategy-spec-v1"


def numerical(spec):
    return isinstance(spec, dict) and "evaluator" in spec


def campaign_spec(specification):
    """Translate a nomination without changing the frozen research predicate."""
    return {"evaluator": NUMERIC_EVALUATOR,
            "strategy": StrategySpec.from_dict(specification).to_dict()}


def numeric_spec(spec):
    require(set(spec) == {"evaluator", "strategy"} and spec["evaluator"] == NUMERIC_EVALUATOR,
            "unsupported campaign evaluator")
    result = StrategySpec.from_dict(spec["strategy"])
    require(result.to_dict() == spec["strategy"], "noncanonical campaign strategy")
    return result


def _adjacent(values, current):
    index = values.index(current)
    return [n for n in values[max(0, index - 1):index + 2] if n != current]


def _feature_neighbors(name):
    # Moving averages embed two periods. Vary exactly one while keeping its companion fixed.
    pairs = {(f"ema{fast}_{slow}_atr"): (fast, slow) for fast, slow in product(FAST_EMAS, SLOW_EMAS)}
    if name in pairs:
        fast, slow = pairs[name]
        return [*(f"ema{n}_{slow}_atr" for n in _adjacent(FAST_EMAS, fast)),
                *(f"ema{fast}_{n}_atr" for n in _adjacent(SLOW_EMAS, slow))]
    for grid, template in ((MOMENTUM_WINDOWS, "return_{}"), (VOL_WINDOWS, "volatility_{}"),
                           (FAST_EMAS, "ema{}_slope")):
        names = tuple(template.format(n) for n in grid)
        if name in names:
            return _adjacent(names, name)
    return []


def _changes(node):
    if "feature" in node:
        name, threshold = node["feature"], node["value"]
        grid = FEATURE_REGISTRY[name].levels
        if FEATURE_REGISTRY[name].units != "boolean":
            for value in _adjacent(grid, threshold):
                yield {**node, "value": value}
        for name in _feature_neighbors(name):
            yield {**node, "feature": name}
        return
    kind, children = next(iter(node.items()))
    if kind == "not":
        for child in _changes(children):
            yield {"not": child}
        return
    for index, child in enumerate(children):
        for variant in _changes(child):
            yield {kind: [*children[:index], variant, *children[index + 1:]]}


def numeric_neighbors(spec):
    original = numeric_spec(spec)
    variants = {}
    for condition in _changes(original.to_dict()["when"]):
        variant = StrategySpec(condition)
        if variant.identity != original.identity:
            wrapped = campaign_spec(variant.to_dict())
            variants["neighbor/spec/" + digest(wrapped)] = {"spec": wrapped}
    return variants


@dataclass(frozen=True)
class Evaluator:
    boolean: object = None
    guard: int | None = None
    spec: StrategySpec | None = None

    def targets(self, observations):
        if self.spec is None:
            return [int(bool(self.boolean(*obs.flags)) and (self.guard is None or obs.flags[self.guard]))
                    for obs in observations]
        rows = []
        for obs in observations:
            row = {f"flag_{name}": float(value) for name, value in zip(FEATURES, obs.flags)}
            for name, value in obs.numeric:
                require(name in FEATURE_REGISTRY and FEATURE_REGISTRY[name].units != "boolean"
                        and name not in row, "unknown or duplicate numeric feature")
                require(isinstance(value, Decimal) and value.is_finite(), "invalid numeric feature")
                row[name] = float(value)
            rows.append(row)
        # The exact research interpreter and IEEE float64 feature semantics are shared.
        result = self.spec.signals(pd.DataFrame(rows))
        require(result.notna().all(), "unavailable numeric decision evidence")
        return result.astype(int).tolist()


def evaluator(spec):
    if numerical(spec):
        return Evaluator(spec=numeric_spec(spec))
    require(set(spec) == {"source", "guard", "parameters", "weights"}
            and spec["parameters"] == {} and spec["weights"] == {}
            and (spec["guard"] is None or spec["guard"] in FEATURES),
            "unsupported campaign strategy evaluator")
    guard = None if spec["guard"] is None else FEATURES.index(spec["guard"])
    return Evaluator(boolean=compile_strategy(spec["source"]), guard=guard)


def behavior(spec):
    """Compare exact evaluator outputs on a shared, deterministic development probe grid."""
    from research_spec import _probe_frame

    model = evaluator(spec)
    flags = ["flag_" + name for name in FEATURES]
    probe = _probe_frame().dropna(subset=flags)
    if model.spec is not None:
        values = model.spec.signals(probe).astype("Int8").fillna(-1).astype(int).tolist()
    else:
        values = [int(bool(model.boolean(*bits)) and (model.guard is None or bits[model.guard]))
                  for bits in probe[flags].astype(bool).itertuples(index=False, name=None)]
    return digest(values)
