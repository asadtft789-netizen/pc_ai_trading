"""Budgeted deterministic mathematical feature discovery, for development only."""
import argparse
from datetime import date
from hashlib import sha256
from pathlib import Path
import time

import numpy as np

from experiment_store import ExperimentIntegrityError, append, needed
from feature_discovery_panel import MarketPanel, freeze_panel, read_panel
from feature_expression import (NONFINITE, READY, SELF, STATUS, VERSION,
                                ZERO_DIVISION, Expression, evaluate)
from learning_loop import digest, encode
from paper_store import db
from research_admission import MemoryAdmission
from research_jobs import (BATCH_SECONDS, close_candidate, install_jobs, job_record,
                           register_job, reserve_candidate, run_next)

SEARCH = "phoenix-feature-search-v1"
EXPORT = "phoenix-feature-export-v1"
TRIAL = "feature_discovery_trial"
FAMILIES = ("cross_market", "momentum", "dispersion", "shape", "interaction")
MAX_TRIALS = 100
MAX_ADVANCE = 25
MIN_ROWS = 12
MIN_COVERAGE = .60
MIN_SCREEN = .15
MIN_SIGNAL_CORRELATION = .05


def implementation():
    root = Path(__file__).resolve().parent
    sources = ("feature_expression.py", "feature_discovery_panel.py", "feature_discovery.py",
               "market_time.py", "requirements-verified.txt")
    return digest([sha256((root / name).read_bytes()).hexdigest() for name in sources])


def _shape(op, *args, periods=None):
    node = {"op": op, "args": list(args)}
    if periods is not None:
        node["periods"] = periods
    return node


def _input(asset, field):
    return {"op": "input", "asset": asset, "field": field}


def _lit(n):
    return {"op": "literal", "value": n}


def _return(asset, lag=1):
    close = _input(asset, "close")
    return _shape("difference", _shape("ratio", close, _shape("lag", close, periods=lag)), _lit(1))


def _relative_volume(asset, span):
    volume = _input(asset, "volume")
    return _shape("ratio", volume, _shape("mean", volume, periods=span))


def _enumerate(family, index, peers):
    peer = peers[index % len(peers)] if peers else SELF
    iteration = index // max(1, len(peers))
    span = (4, 6, 8, 12, 16, 24)[iteration % 6]
    lag = 1 + iteration % 4
    own = _return(SELF)
    other = _return(peer, lag)
    close = _input(SELF, "close")
    price_range = _shape("ratio", _shape("difference", _input(SELF, "high"), _input(SELF, "low")), close)
    if family == 0:
        if peer == SELF:
            return _shape("difference", own, _shape("mean", own, periods=span))
        variants = (_shape("difference", own, other),
                    _shape("correlation", own, other, periods=span),
                    _shape("difference", own, _shape("lag", other, periods=lag)))
        return variants[iteration % len(variants)]
    if family == 1:
        return _shape(("mean", "slope", "standardize")[iteration % 3], own, periods=span)
    if family == 2:
        return _shape(("volatility", "standardize", "slope")[iteration % 3], price_range, periods=span)
    if family == 3:
        intrabar = _shape("ratio", _shape("difference", close, _input(SELF, "open")), close)
        return _shape(("mean", "slope", "volatility")[iteration % 3], intrabar, periods=span)
    return _shape("multiply", _relative_volume(SELF, span), other)


def _mutations(node):
    """One local edit per child, in canonical traversal order."""
    operation = node["op"]
    if "periods" in node:
        n = node["periods"]
        for value in (n + 1, n - 1, 2 * n):
            if (1 if operation == "lag" else 2) <= value <= 32:
                yield dict(node, periods=value)
    if operation == "input" and node["field"] in ("open", "high", "low", "close"):
        for field in ("close", "open", "high", "low"):
            if field != node["field"]:
                yield dict(node, field=field)
    for i, child in enumerate(node.get("args", ())):
        for replacement in _mutations(child):
            args = list(node["args"])
            args[i] = replacement
            yield dict(node, args=args)


def _propose(ordinal, panel, history):
    """Reserve every third slot for breadth and use other slots to refine successful families."""
    peers = [s for s in panel["instruments"] if s != panel["target"]]
    winners = [trial for trial in history if trial.get("status") == "promising"]
    winners.sort(key=lambda trial: (-trial["score"], trial["candidate"]))
    if ordinal < len(FAMILIES) or ordinal % 3 == 2 or not winners:
        lane = (ordinal if ordinal < len(FAMILIES) or not winners
                else (ordinal - len(FAMILIES)) // 3) % len(FAMILIES)
        seen = sum(row["lane"] == lane and row["mode"] == "enumeration" for row in history)
        return lane, "enumeration", _enumerate(lane, seen, peers), []
    lane_counts = [sum(row["lane"] == lane for row in history) for lane in range(len(FAMILIES))]
    winners.sort(key=lambda trial: (-(trial["score"] - .025 * lane_counts[trial["lane"]]), trial["candidate"]))
    parent = winners[0]
    root = parent["definition"]["expression"]
    if len(winners) > 1 and ordinal % 3 == 1:
        partners = sorted(winners[1:], key=lambda row: (row["lane"] == parent["lane"], -row["score"]))
        for other in partners:
            parents = [parent["candidate"], other["candidate"]]
            counts = sum(row["mode"] == "combination" and set(row["parents"]) == set(parents)
                         for row in history)
            forms = ("multiply", "correlation")
            if counts < len(forms):
                candidate = _shape(forms[counts], root, other["definition"]["expression"],
                                   periods=6 if counts else None)
                return parent["lane"], "combination", candidate, parents
    mutations = list(_mutations(root))
    variant = sum(row.get("parents") == [parent["candidate"]] and row["mode"] == "mutation" for row in history)
    if variant < len(mutations):
        return parent["lane"], "mutation", mutations[variant], [parent["candidate"]]
    next_index = sum(row["lane"] == parent["lane"] and row["mode"] == "enumeration" for row in history)
    return parent["lane"], "enumeration", _enumerate(parent["lane"], next_index, peers), []


def _rows(panel, result):
    for i, end in enumerate(panel.ends):
        ok = result.status[i] == READY
        yield [int(end), int(result.availability[i]) if ok else None,
               float(result.value[i]).hex() if ok else None, STATUS[result.status[i]]]


def _correl(x, y):
    """Scale first so centered standard deviations remain bounded."""
    bound_x, bound_y = np.max(np.abs(x)), np.max(np.abs(y))
    if bound_x == 0 or bound_y == 0:
        return 0.
    xx, yy = x / bound_x, y / bound_y
    a, b = xx - xx.mean(), yy - yy.mean()
    m = np.linalg.norm(a) * np.linalg.norm(b)
    return float(np.clip(np.dot(a, b) / m, -1, 1)) if m else 0.


def _threshold(values):
    middle = len(values) // 2
    return float(np.partition(values, middle)[middle]).hex()


def _fit_gate(values, labels):
    direction = 1 if _correl(values, labels) >= 0 else -1
    threshold = {"operator": "ge" if direction == 1 else "le", "value": _threshold(values),
                 "fit": "development_upper_median"}
    return direction, threshold


def _assess(panel, expression, origin):
    result = evaluate(expression, panel.segments, panel.inputs(expression))
    ready = result.status == READY
    invalid = int(np.isin(result.status, [ZERO_DIVISION, NONFINITE]).sum())
    finite_target = np.isfinite(panel.labels)
    selected = ready & finite_target
    total = int(finite_target.sum())
    expected = panel.expected_labels
    report = dict(status="rejected", reason="insufficient_ready_observations", score=None,
                  rows=int(selected.sum()), labeled_rows=total, eligible_labels=int(expected.sum()),
                  invalid_arithmetic_rows=invalid,
                  values_digest=digest(list(_rows(panel, result))), folds=[])
    if invalid:
        return dict(report, reason="invalid_arithmetic")
    if not total or selected.sum() < max(3 * MIN_ROWS, int(expected.sum()) * MIN_COVERAGE):
        return report
    x, y = result.value, panel.labels
    usable = x[selected]
    scale = np.max(np.abs(usable))
    if not scale or np.all(usable == usable[0]):
        return dict(report, reason="constant_behavior")
    # Normalize affine duplicates (including reversed sign) on one identical development mask.
    scaled = usable / scale
    z = scaled - scaled.mean()
    norm = np.linalg.norm(z)
    if not norm:
        return dict(report, reason="constant_behavior")
    z /= norm
    first = np.argmax(np.abs(z))
    signature = digest([selected.tolist(), np.round(np.sign(z[first]) * z, 10).tolist()])
    if signature in origin:
        return dict(report, reason="duplicate_behavior", behavior=signature, duplicate_of=origin[signature])
    blocks = panel.body["blocks"]
    folds = []
    gates = np.full(len(x), -1, dtype=np.int8)
    for i in range(1, len(blocks)):
        train_days = [day for block in blocks[:i] for day in block][:-1]  # one completed-session embargo
        train = selected & np.isin(panel.days, train_days)
        test = np.isin(panel.days, blocks[i])
        visible = selected & test
        if train.sum() < MIN_ROWS or visible.sum() < max(MIN_ROWS, (test & expected).sum() * MIN_COVERAGE):
            return dict(report, behavior=signature, reason="insufficient_purged_fold", folds=folds)
        direction, gate = _fit_gate(x[train], y[train])
        corr = direction * _correl(x[visible], y[visible])
        threshold = gate["value"]
        level = float.fromhex(threshold)
        gates[visible] = x[visible] >= level if direction == 1 else x[visible] <= level
        folds.append({"validation": blocks[i], "train_rows": int(train.sum()), "rows": int(visible.sum()),
                      "direction": direction, "score": corr, "threshold": threshold})
    gate_behavior = digest(gates.tolist())
    if gate_behavior in origin:
        return dict(report, reason="duplicate_behavior", behavior=signature,
                    gate_behavior=gate_behavior, duplicate_of=origin[gate_behavior], folds=folds)
    score = float(np.mean([fold["score"] for fold in folds]))
    direction, threshold = _fit_gate(usable, y[selected])
    stable = (score >= MIN_SCREEN and min(fold["score"] for fold in folds) >= MIN_SIGNAL_CORRELATION
              and all(fold["direction"] == direction for fold in folds))
    return dict(report, behavior=signature, gate_behavior=gate_behavior, folds=folds, score=score,
                status="promising" if stable else "rejected", reason=None if stable else "weak_or_unstable",
                threshold=threshold)


def _history(conn, batch):
    records = []
    ids = conn.execute("SELECT id FROM experiment_records WHERE kind=? AND id BETWEEN ? AND ? ORDER BY id",
                       (TRIAL, batch + "/", batch + "/\uffff"))
    for (identity,) in ids:
        plan = needed(conn, TRIAL, identity)
        if "job" in plan:
            job = job_record(conn, plan["job"])
            if job is None or job["batch"] != batch or job["request"] != plan["request"]:
                raise ExperimentIntegrityError("discovery job identity mismatch")
            plan = {**plan, "status": job["state"]}
            if job["state"] == "completed":
                plan.update(job["result"])
        records.append(plan)
    return records


def _reserve(path, batch, panel_id, panel, engine, clock):
    with db(path, True) as conn:
        install_jobs(conn)
        prior = _history(conn, batch)
        if prior and prior[-1]["status"] in ("queued", "running", "retry"):
            return "pending"
        ordinal = len(prior)
        if ordinal >= MAX_TRIALS:
            return "panel_limit"
        identity = f"{batch}/{ordinal:03}"
        issued = clock()
        deadline = issued + BATCH_SECONDS
        if not reserve_candidate(conn, identity, now=issued, deadline=deadline):
            return "budget"
        lane, mode, candidate, parents = _propose(ordinal, panel, prior)
        plan = {"lane": lane, "family": FAMILIES[lane], "mode": mode, "parents": parents, "ordinal": ordinal}
        try:
            expression = Expression.from_dict({"version": VERSION, "expression": candidate})
        except ValueError:
            close_candidate(conn, identity, "invalid")
            append(conn, TRIAL, identity, dict(plan, status="invalid"))
            return "recorded"
        definition = expression.to_dict()
        plan.update(candidate=expression.identity, definition=definition)
        if any(trial.get("candidate") == expression.identity for trial in prior):
            close_candidate(conn, identity, "duplicate")
            append(conn, TRIAL, identity, dict(plan, status="duplicate"))
            return "recorded"
        behavior = {}
        for trial in prior:
            if trial.get("reason") != "duplicate_behavior":
                for field in ("behavior", "gate_behavior"):
                    if trial.get(field):
                        behavior.setdefault(trial[field], trial["candidate"])
        request = dict(plan, version=SEARCH, panel=panel_id, evaluator=engine, behavior=behavior)
        if not register_job(conn, identity, request, batch=batch, lane=lane, priority=0, deadline=deadline,
                            slot_id=identity, now=issued):
            raise ExperimentIntegrityError("discovery reservation did not become a job")
        append(conn, TRIAL, identity, {**plan, "job": identity, "request": request})
        return "pending"


def advance_search(path, panel_id, *, limit=5, admission=None, clock=time.time):
    """Advance at most one bounded batch, using only frozen development data and prior trials."""
    if type(limit) is not int or not 1 <= limit <= MAX_ADVANCE:
        raise ValueError("invalid discovery trial limit")
    panel = read_panel(path, panel_id)
    engine = implementation()
    batch = digest([SEARCH, panel_id, engine])
    transformed = None

    def score(request):
        nonlocal transformed
        if request["version"] != SEARCH or request["panel"] != panel_id or request["evaluator"] != engine:
            raise ExperimentIntegrityError("discovery job does not match its frozen panel and evaluator")
        # Verify protection again at evaluation, outside the worker's write transaction.
        if read_panel(path, panel_id) != panel:
            raise ExperimentIntegrityError("frozen discovery panel changed")
        if transformed is None:
            transformed = MarketPanel(panel)
        expression = Expression.from_dict(request["definition"])
        if expression.identity != request["candidate"]:
            raise ExperimentIntegrityError("discovery expression identity mismatch")
        return _assess(transformed, expression, request["behavior"])

    state = "batch_limit"
    for _ in range(limit):
        if admission is not None and not admission.eligible():
            state = "resource_wait"
            break
        action = _reserve(path, batch, panel_id, panel, engine, clock)
        if action in ("budget", "panel_limit"):
            state = action
            break
        if action == "pending" and run_next(path, score, batch=batch, clock=clock) is None:
            state = "worker_busy"
            break
    with db(path) as conn:
        history = _history(conn, batch)
    return {"version": SEARCH, "panel": panel_id, "batch": batch, "state": state,
            "trials": [{k: v for k, v in row.items() if k != "request"} for row in history]}


def export_feature(path, job_id):
    """Reproduce one already evaluated promising feature and its frozen development threshold."""
    with db(path) as conn:
        job = job_record(conn, job_id)
        if job is None or job["state"] != "completed" or job["result"].get("status") != "promising":
            raise ValueError("a settled promising discovery job is required")
        registered = needed(conn, TRIAL, job_id)
        if registered.get("job") != job_id or registered.get("request") != job["request"]:
            raise ExperimentIntegrityError("discovery export job identity mismatch")
    request = job["request"]
    engine = implementation()
    if request["version"] != SEARCH or request["evaluator"] != engine:
        raise ValueError("the frozen discovery evaluator is unavailable")
    identity = request["panel"]
    panel = MarketPanel(read_panel(path, identity))
    expression = Expression.from_dict(request["definition"])
    if expression.identity != request["candidate"]:
        raise ExperimentIntegrityError("frozen feature definition does not match its identity")
    values = evaluate(expression, panel.segments, panel.inputs(expression))
    rows = list(_rows(panel, values))
    result = job["result"]
    value_digest = digest(rows)
    usable = (values.status == READY) & np.isfinite(panel.labels)
    if (value_digest != result["values_digest"] or not usable.any()
            or _fit_gate(values.value[usable], panel.labels[usable])[1] != result["threshold"]):
        raise ExperimentIntegrityError("export values or threshold disagree with the recorded evaluation")
    return {"version": EXPORT, "origin": "exploratory_development", "identity": expression.identity,
            "definition": expression.to_dict(), "metadata": expression.metadata(), "panel": identity,
            "evaluator": engine, "target": panel.target, "as_of": panel.body["as_of"], "job": job_id,
            "threshold": result["threshold"], "score": result["score"], "values_digest": value_digest,
            "value_columns": ["period_end_utc_seconds", "availability_utc_nanoseconds", "value_float64_hex", "status"],
            "values": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    freeze = commands.add_parser("freeze")
    freeze.add_argument("target")
    freeze.add_argument("first", type=date.fromisoformat)
    freeze.add_argument("last", type=date.fromisoformat)
    freeze.add_argument("as_of")
    freeze.add_argument("--peer", action="append", default=[])
    search = commands.add_parser("search")
    search.add_argument("panel")
    search.add_argument("--limit", type=int, default=5)
    exporter = commands.add_parser("export")
    exporter.add_argument("job")
    args = parser.parse_args()
    if args.command == "freeze":
        result = {"panel": freeze_panel(args.db, args.target, args.peer, args.first, args.last, args.as_of)}
    elif args.command == "search":
        result = advance_search(args.db, args.panel, limit=args.limit, admission=MemoryAdmission(args.db))
    else:
        result = export_feature(args.db, args.job)
    print(encode(result))


if __name__ == "__main__":
    main()
