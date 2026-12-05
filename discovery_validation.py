"""Purged, bounded development evaluation. This module issues no release evidence."""
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path
import math

import numpy as np

from discovery_models import evaluate
from experiment_store import append, read, require_unquarantined
from learning_loop import digest
from market_time import equity_sessions
from paper_store import db, get

PROTOCOL = "phoenix-v2-exploratory-predictive/1"
KINDS = {"ridge", "logistic", "stump"}
SOURCES = {"equity", "crypto"}


@dataclass(frozen=True)
class SessionCut:
    day: str
    decision: int
    opened: int
    closed: int


@dataclass(frozen=True)
class Signal:
    value: float
    event: int
    available: int
    dependencies: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Row:
    # Decide before this next scheduled session opens. Open and close form the
    # target, never inputs to either learner or rule on this row.
    features: dict[str, Signal]
    rule: Signal | None
    regime: Signal | None
    opening: float | None
    closing: float | None
    label_available: int | None


@dataclass(frozen=True)
class Model:
    name: str
    kind: str
    features: tuple[str, ...]
    penalty: float = 0.1
    proposed_by: str = "predeclared"
    parent: str | None = None


@dataclass(frozen=True)
class FeatureTrial:
    identity: str
    disposition: str
    evidence_through: int
    parents: tuple[str, ...] = ()


@dataclass(frozen=True)
class Design:
    fit: int = 80
    calibration: int = 32
    test: int = 40
    embargo: int = 2
    folds: int = 3
    confidence: float = 0.75
    costs_bps: tuple[int, ...] = (0, 10, 30, 100)
    minimum_testable: int = 20


def calendar_cuts(first, last):
    """Decision immediately before next XNYS session. Supply explicit XNYS dates."""
    return tuple(SessionCut(s.label, s.opened - 1, s.opened, s.cuts[-1])
                 for s in equity_sessions(first, last + timedelta(days=1)))


def _need(condition, message):
    if not condition:
        raise ValueError(message)


def _hash(value):
    return (isinstance(value, str) and len(value) == 64
            and all(c in "0123456789abcdef" for c in value))


def _number(value):
    # Bound inputs before products, logs and optimizers. A malformed receipt
    # invalidates the study instead of quietly removing an adverse cohort.
    return type(value) in (int, float) and math.isfinite(value) and abs(value) <= 1e12


def _registerable(cuts, models, design):
    _need(0 < len(cuts) <= 2000 and all(type(t) is SessionCut for t in cuts)
          and cuts == tuple(sorted(cuts, key=lambda t: t.day))
          and len({t.day for t in cuts}) == len(cuts), "ordered unique study calendar required")
    for i, cut in enumerate(cuts):
        _need(all(type(t) is int for t in (cut.decision, cut.opened, cut.closed))
              and cut.decision < cut.opened < cut.closed and (not i or cuts[i-1].closed < cut.decision)
              and date.fromisoformat(cut.day).isoformat() == cut.day, "invalid target calendar or clocks")

    _need(0 < len(models) <= 24 and len({m.name for m in models}) == len(models), "bounded named search family required")
    seen = set()
    for model in models:
        _need(isinstance(model.name, str) and 0 < len(model.name) <= 80
              and model.kind in KINDS and isinstance(model.features, tuple)
              and 0 < len(model.features) <= 16 and len(set(model.features)) == len(model.features)
              and all(isinstance(f, str) and 0 < len(f) <= 100 for f in model.features)
              and _number(model.penalty) and 1e-4 <= model.penalty <= 1000
              and (model.kind != "stump" or model.penalty == 0.1)
              and (model.proposed_by == "predeclared" or _hash(model.proposed_by))
              and (model.parent is None or model.parent in seen), "invalid frozen trial or missing trial lineage")
        seen.add(model.name)
    _need(all(type(n) is int for n in (design.fit, design.calibration, design.test, design.embargo,
                                       design.folds, design.minimum_testable))
          and design.fit >= 24 and design.calibration >= 12 and design.test >= 12
          and 1 <= design.embargo <= 20 and 1 <= design.folds <= 6
          and 12 <= design.minimum_testable <= design.folds * design.test
          and _number(design.confidence) and 0.5 < design.confidence <= 0.95
          and design.costs_bps == tuple(sorted(set(design.costs_bps)))
          and 2 <= len(design.costs_bps) <= 8 and design.costs_bps[0] == 0
          and all(type(n) is int and 0 <= n <= 1000 for n in design.costs_bps),
          "invalid frozen validation design")
    _need(len(cuts) == design.fit + design.calibration + 2 * design.embargo + design.test * design.folds,
          "calendar does not cover the exact predeclared evaluation")


def _check_signal(signal, dependencies, cut, use, retained):
    _need(type(signal) is Signal and _number(signal.value) and type(signal.event) is int
          and type(signal.available) is int and signal.event <= signal.available <= cut.decision
          and isinstance(signal.dependencies, tuple) and signal.dependencies
          and len(set(signal.dependencies)) == len(signal.dependencies)
          and set(signal.dependencies) <= dependencies, f"unavailable or unregistered {use}")
    if retained:
        event = datetime.fromtimestamp(signal.event, timezone.utc)
        for scope, day in signal.dependencies:
            if scope == "equity":
                # A regular-session source on this date cannot be seen before
                # its own opening. The producer audit checks exact slots.
                session = date.fromisoformat(day)
                schedule = equity_sessions(session, session + timedelta(days=1))
                _need(schedule and schedule[0].opened < signal.event, "feature references an unopened equity session")
            else:
                _need(day <= event.date().isoformat(), "feature references a future crypto session")


def _check_rows(rows, cuts, models, dependencies, retained):
    allowed = {f for m in models for f in m.features}
    for cut, row in zip(cuts, rows, strict=True):
        # No imputation or forward-fill. Missing features and outcomes stay on the session grid.
        _need(type(row) is Row and row.features.keys() <= allowed, "unexpected feature or missing session receipt")
        has_target = row.opening is not None or row.closing is not None or row.label_available is not None
        if has_target:
            _need(_number(row.opening) and _number(row.closing) and 1e-8 <= row.opening
                  and 1e-8 <= row.closing and type(row.label_available) is int
                  and cut.closed <= row.label_available
                  and abs(row.closing / row.opening - 1) <= 100, "invalid next-session target receipt")
        for feature in row.features.values():
            _check_signal(feature, dependencies, cut, "feature", retained)
        if row.rule is not None:
            _check_signal(row.rule, dependencies, cut, "rule baseline", retained)
            _need(row.rule.value in (0, 1), "rule baseline must supply a frozen decision in {0,1}")
        if row.regime is not None:
            _check_signal(row.regime, dependencies, cut, "regime", retained)
            _need(row.regime.value in (-1, 0, 1), "regime must be a frozen {-1,0,1} label")


def _implementation():
    root = Path(__file__).resolve().parent
    paths = ("discovery_validation.py", "discovery_models.py", "discovery_leakage.py",
             "market_time.py", "experiment_store.py", "requirements-verified.txt")
    return {**{name: sha256((root / name).read_bytes()).hexdigest() for name in paths},
            "numpy": version("numpy"), "exchange-calendars": version("exchange-calendars")}


def _guard(c, dependencies):
    _need(get(c, "state_role") == "research", "retained study requires a research ledger")
    require_unquarantined(c)
    for scope, day in dependencies:
        key = f"{scope}/{day}"
        _need(read(c, "partition", key) == {"role": "development"}
              and read(c, "consumption", key) is None, "study touches an unapproved or consumed session")
    days = set(dependencies)
    for (identity,) in c.execute("SELECT id FROM experiment_records WHERE kind='campaign'"):
        campaign = read(c, "campaign", identity)
        _need(not any((campaign["scope"], item[0]) in days for item in campaign["calendar"]),
              "study overlaps a registered prospective campaign")


def run_study(path, *, cuts, models, design, provenance, dependencies, load_session, feature_search=()):
    """Evaluate a pinned retained panel. The loader must read the immutable archive only.

    Declare every input and label session, including cross-market history.
    Feature search must finish before the first fit boundary. The complete
    search lineage records the latest known source outcome or decision time.
    The loader runs under ledger write admission and cannot start another
    write. It returns a Row for every registered date, including missing rows.
    """
    _need(set(provenance) == {"archive", "inputs", "feature_contract", "rule_contract", "instrument"}
          and all(_hash(provenance[key]) for key in ("archive", "inputs", "feature_contract", "rule_contract"))
          and isinstance(provenance["instrument"], str) and 0 < len(provenance["instrument"]) <= 40
          and "/" not in provenance["instrument"], "pinned archive, input and evaluator provenance required")
    _need(0 < len(cuts) <= 2000 and all(type(cut) is SessionCut for cut in cuts)
          and cuts == calendar_cuts(date.fromisoformat(cuts[0].day),
                                             date.fromisoformat(cuts[-1].day)),
          "retained study requires the complete XNYS grid")
    return _run(path, cuts, models, design, "retained-development", provenance, dependencies,
                load_session, feature_search)


def _run(path, cuts, models, design, origin, provenance, dependencies, load_session, feature_search=()):
    _registerable(cuts, models, design)
    _need(isinstance(feature_search, tuple) and len(feature_search) <= 1024,
          "bounded feature search manifest required")
    feature_ids, usable = set(), set()
    fit_boundary = cuts[design.fit].decision
    for attempt in feature_search:
        _need(type(attempt) is FeatureTrial and _hash(attempt.identity) and attempt.identity not in feature_ids
              and attempt.disposition in {"evaluated", "failed", "rejected", "duplicate", "inconclusive"}
              and type(attempt.evidence_through) is int and attempt.evidence_through < fit_boundary
              and type(attempt.parents) is tuple and len(set(attempt.parents)) == len(attempt.parents)
              and set(attempt.parents) <= feature_ids, "invalid feature search lineage or training cutoff")
        feature_ids.add(attempt.identity)
        if attempt.disposition == "evaluated":
            usable.add(attempt.identity)
    _need(all(model.proposed_by == "predeclared" or model.proposed_by in usable for model in models),
          "adaptive model requires its evaluated feature search receipt")
    retained = origin == "retained-development"
    dependencies = tuple(dependencies)
    _need(0 < len(dependencies) <= 6000 and len(dependencies) == len(set(dependencies))
          and all(scope in SOURCES and date.fromisoformat(day).isoformat() == day
                  for scope, day in dependencies)
          and {("equity", cut.day) for cut in cuts} <= set(dependencies), "incomplete source session declaration")
    manifest = dict(protocol=PROTOCOL, origin=origin, provenance=provenance,
                    calendar=[asdict(cut) for cut in cuts], dependencies=sorted(dependencies),
                    trials=[asdict(model) for model in models], feature_search=[asdict(a) for a in feature_search],
                    design=asdict(design), implementation=_implementation())
    identity = digest(manifest)
    with db(path, True) as c:
        if retained:
            _guard(c, dependencies)
        overlap = []
        prior_trials = 0
        prior_feature_ids = set()
        current_days = set(dependencies)
        for (other,) in c.execute("SELECT id FROM experiment_records WHERE kind='v2_discovery_study' ORDER BY id"):
            if other == identity:
                continue
            study = read(c, "v2_discovery_study", other)
            if study["origin"] == origin and current_days.intersection(map(tuple, study["dependencies"])):
                overlap.append(other)
                prior_trials += len(study["trials"])
                prior_feature_ids.update(item["identity"] for item in study.get("feature_search", []))
        append(c, "v2_discovery_study", identity, manifest)
        append(c, "v2_discovery_search_context", identity, read(c, "v2_discovery_search_context", identity)
               or {"overlapping_prior_studies": overlap, "overlapping_prior_trials": prior_trials,
                   "overlapping_prior_feature_attempts": len(prior_feature_ids)})
    with db(path, True) as c:
        if retained:
            _guard(c, dependencies)
        previous = read(c, "v2_discovery_result", identity)
        if previous is not None:
            return previous
        rows = tuple(load_session(cut.day) for cut in cuts)
        _check_rows(rows, cuts, models, set(dependencies), retained)
        actual = digest([asdict(row) for row in rows])
        _need(provenance.get("inputs", actual) == actual, "retained inputs differ from preregistered digest")
        append(c, "v2_discovery_inputs", identity, {"sha256": actual})
        search = read(c, "v2_discovery_search_context", identity)

    trials, fold_indices = _analyze(cuts, rows, models, design)
    report = dict(identity=identity, protocol=PROTOCOL, origin=origin, inputs=actual, manifest=manifest,
                  search={**search, "registered_trials": len(models), "reported_trials": len(trials),
                          "feature_attempts": len(feature_search),
                          "claim": "descriptive exploration only; adaptive search and overlapping panels invalidate independent confirmation",
                          "selection": "none", "p_values": None},
                  schedule=fold_indices, trials=trials)
    with db(path, True) as c:
        if retained:
            _guard(c, dependencies)
        append(c, "v2_discovery_result", identity, report)
        return read(c, "v2_discovery_result", identity)


def _schedule(cuts, rows, design):
    def eligible(stop, cut, start=0):
        return [i for i in range(start, stop)
                if rows[i].label_available is not None and rows[i].label_available < cut]

    for fold in range(design.folds):
        fit_stop = design.fit + fold * design.test
        calibration_start = fit_stop + design.embargo
        calibration_stop = calibration_start + design.calibration
        test_start = calibration_stop + design.embargo
        test = list(range(test_start, test_start + design.test))
        fit = eligible(fit_stop, cuts[calibration_start].decision)
        calibration = eligible(calibration_stop, cuts[test_start].decision, calibration_start)
        yield fit, calibration, test, {
            "fit_window": [cuts[0].day, cuts[fit_stop - 1].day],
            "calibration_window": [cuts[calibration_start].day, cuts[calibration_stop - 1].day],
            "test_window": [cuts[test_start].day, cuts[test[-1]].day],
            "fit_label_ineligible": fit_stop - len(fit),
            "calibration_label_ineligible": design.calibration - len(calibration),
        }


def _mean(values):
    return float(np.mean(values)) if len(values) else None


def _forecast_loss(prediction, returns, classification):
    prediction, returns = np.asarray(prediction), np.asarray(returns)
    if not len(returns):
        return None
    if not classification:
        return {"mae": _mean(np.abs(prediction - returns)), "rmse": float(np.sqrt(np.mean((prediction - returns) ** 2)))}
    labels = returns > 0
    p = np.clip(prediction, 1e-8, 1 - 1e-8)
    return {"brier": _mean((prediction - labels) ** 2),
            "log_loss": _mean(-np.where(labels, np.log(p), np.log1p(-p))),
            "accuracy": _mean((prediction > 0.5) == labels)}


def _summarize(records, classification, design):
    scored = [r for r in records if r["actual"] is not None and r["prediction"] is not None]
    comparisons = {}
    for name in ("zero_or_neutral", "history", "previous", "rule"):
        matched = [r for r in scored if r[name] is not None]
        actual = [r["actual"] for r in matched]
        comparisons[name] = {"sessions": len(matched),
                             "baseline": _forecast_loss([r[name] for r in matched], actual, classification),
                             "model": _forecast_loss([r["prediction"] for r in matched], actual, classification)}
    decided = [r for r in records if r["action"] in {"long", "down"}]
    decided_scored = [r for r in decided if r["actual"] is not None]
    hits = [(r["actual"] > 0) == (r["action"] == "long") for r in decided_scored]
    calibration = []
    if classification:
        for low, high in zip((0, .2, .4, .6, .8), (.2, .4, .6, .8, 1)):
            cohort = [r for r in scored if low <= r["prediction"] < high
                      or high == 1 and r["prediction"] == 1]
            calibration.append({"range": [low, high], "sessions": len(cohort),
                                "mean_probability": _mean([r["prediction"] for r in cohort]),
                                "positive_frequency": _mean([r["actual"] > 0 for r in cohort])})
    else:
        calibration = {"nominal_calibration_quantile": design.confidence,
                       "observed_coverage": _mean([abs(r["actual"] - r["prediction"]) <= r["radius"]
                                                   for r in scored])}
    return {"scheduled": len(records), "predicted": sum(r["prediction"] is not None for r in records),
            "scored": len(scored), "decided": len(decided), "decided_scored": len(decided_scored),
            "decision_coverage": len(decided) / len(records) if records else None,
            "decided_accuracy": _mean(hits),
            "missing_outcomes": sum(r["actual"] is None for r in records),
            "loss": _forecast_loss([r["prediction"] for r in scored], [r["actual"] for r in scored], classification),
            "matched": comparisons, "calibration": calibration}


def _costs(records, design):
    # Arithmetic daily long/cash proxy with a round-trip cost. No gearing,
    # capital compounding, fill model, shorting or unobserved-price imputation.
    cohorts = {}
    for name in ("cash", "model", "rule"):
        returns = []
        unknown = 0
        trades = 0
        for row in records:
            if name == "rule" and row["rule_long"] is None:
                unknown += 1
                continue
            long = row["action"] == "long" if name == "model" else name == "rule" and row["rule_long"]
            if long:
                trades += 1
            if long and row["actual"] is None:
                unknown += 1
                continue
            returns.append((row["actual"] if long else 0, long))
        cohorts[name] = {"trades": trades, "covered_sessions": len(returns), "unknown_sessions": unknown,
                         "mean_by_round_trip_bps": {str(cost): _mean([r - cost / 10_000 * long
                                                                      for r, long in returns])
                                                    for cost in design.costs_bps}}
    matched = [row for row in records if row["actual"] is not None and row["rule_long"] is not None
               and row["prediction"] is not None]
    cohorts["matched_to_rule"] = {
        "sessions": len(matched),
        "mean_model_minus_rule_by_round_trip_bps": {
            str(cost): _mean([(row["actual"] - cost / 10_000)
                              * (int(row["action"] == "long") - int(row["rule_long"])) for row in matched])
            for cost in design.costs_bps
        },
    }
    return cohorts


def _redundancy(x, feature_names):
    centered = x - x.mean(axis=0)
    norms = np.linalg.norm(centered, axis=0)
    return [{"features": [name, feature_names[j]],
             "pearson": float(np.clip(centered[:, i] @ centered[:, j] / (norms[i] * norms[j]), -1, 1))}
            for i, name in enumerate(feature_names) for j in range(i + 1, len(feature_names))
            if min(norms[i], norms[j]) > 1e-10]


def _stability(folds, names):
    metrics = [fold["parameters"] for fold in folds if "parameters" in fold]
    if not metrics:
        return None
    if "coefficients" in metrics[0]:
        return {name: {"min": min(values), "max": max(values),
                       "signs": sorted({int(np.sign(value)) for value in values})}
                for name, values in zip(names, zip(*(m["coefficients"] for m in metrics)))}
    return {"splits": [m["split"] for m in metrics]}


def _analyze(cuts, rows, models, design):
    returns = [row.closing / row.opening - 1 if row.opening is not None else None for row in rows]
    schedules = list(_schedule(cuts, rows, design))
    trials = {}
    for model in models:
        forecasts = []
        folds = []
        complete = [all(name in row.features for name in model.features) for row in rows]

        def matrix(indices):
            return np.array([[rows[i].features[name].value for name in model.features] for i in indices])

        classification = model.kind == "logistic"
        for fit, calibration, test, _ in schedules:
            baseline_history = np.array([returns[i] for i in fit])
            fit = [i for i in fit if complete[i]]
            calibration = [i for i in calibration if complete[i]]
            predict = [i for i in test if complete[i]]
            history = np.array([returns[i] for i in fit])
            fold = {"fit_sessions": [cuts[i].day for i in fit],
                    "calibration_sessions": [cuts[i].day for i in calibration],
                    "complete_test_features": len(predict), "status": "inconclusive"}
            folds.append(fold)
            result = None
            if len(fit) < 24 or len(calibration) < 12 or not predict:
                fold["reason"] = "insufficient available feature or label receipts"
            else:
                try:
                    x = matrix(fit)
                    fold["training_redundancy"] = _redundancy(x, model.features)
                    result = evaluate(model.kind, model.penalty, x, history, matrix(calibration),
                                      np.array([returns[i] for i in calibration]), matrix(predict),
                                      confidence=design.confidence)
                    if result is None:
                        fold["reason"] = "directional calibration unavailable"
                except (ArithmeticError, np.linalg.LinAlgError) as error:
                    fold.update(status="failed", reason=str(error))
            by_index = {}
            radius = None
            if result is not None:
                values, long, down, parameters = result
                fold.update(status="evaluated", parameters=parameters)
                radius = parameters.get("residual_radius")
                by_index = {i: (float(p), "long" if yes else "down" if no else "abstain")
                            for i, p, yes, no in zip(predict, values, long, down, strict=True)}
            average = _mean(baseline_history > 0 if classification else baseline_history)
            magnitude = _mean(np.abs(baseline_history))
            for i in test:
                row = rows[i]
                vote = None if row.rule is None else bool(row.rule.value)
                rule = None
                if vote is not None:
                    rule = (.75 if vote else .25) if classification else (magnitude if vote else 0)
                previous = returns[i - 1] if rows[i - 1].label_available is not None and (
                    rows[i - 1].label_available < cuts[i].decision) else None
                if classification and previous is not None:
                    previous = .75 if previous > 0 else .25
                prediction, action = by_index.get(i, (None, "unavailable"))
                forecasts.append(dict(day=cuts[i].day, prediction=prediction, action=action, actual=returns[i],
                                      radius=radius, rule=rule, rule_long=vote, history=average, previous=previous,
                                      regime="unknown" if row.regime is None else str(int(row.regime.value)),
                                      zero_or_neutral=.5 if classification else 0))
        summary = _summarize(forecasts, classification, design)
        matched = summary["matched"]
        status = "inconclusive"
        if any(fold["status"] == "failed" for fold in folds):
            status = "failed"
        elif summary["scored"] >= design.minimum_testable:
            status = "descriptive"
        metric = "brier" if classification else "rmse"
        verdict = "inconclusive"
        if status == "descriptive":
            if any(v["sessions"] < design.minimum_testable for v in matched.values()):
                verdict = "inconclusive"
            elif all(v["model"][metric] < v["baseline"][metric] for v in matched.values()):
                verdict = "exploratory_baseline_improvement"
            else:
                verdict = "failed_to_beat_all_baselines"
        trials[model.name] = {"status": status, "descriptive_comparison": verdict, "folds": folds,
                              "target": "positive return" if classification else "simple return",
                              "forecast": summary, "records": forecasts, "cost_proxy": _costs(forecasts, design),
                              "regimes": {name: _summarize([r for r in forecasts if r["regime"] == name],
                                                           classification, design)
                                          for name in ("-1", "0", "1", "unknown")},
                              "parameter_stability": _stability(folds, model.features)}
    return trials, [item[-1] for item in schedules]
