"""Research-only scheduling of the existing mathematical engine on separate regimes."""
from copy import copy
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
import time

import numpy as np
import pandas as pd

from config import PAPER_EQUITIES
from experiment_store import ExperimentIntegrityError, append, needed, read
import feature_discovery as discovery
from feature_discovery_panel import MarketPanel, freeze_panel, read_panel
from feature_expression import READY, VERSION as EXPRESSION_VERSION, Expression
from learning_loop import digest
from paper_store import db
from regime_detector import _anchor_history
from research import REGIMES
from research_jobs import BATCH_SECONDS, close_candidate, install_jobs, job_record, register_job, reserve_candidate, run_next

VERSION = "phoenix-regime-discovery/v1"
TICK = "cross_market_discovery_tick"
SNAPSHOT = "cross_market_discovery_snapshot"
MAX_PER_REGIME = 16


def _engine():
    here = Path(__file__).resolve().parent
    return digest([discovery.implementation(), *(sha256((here / file).read_bytes()).hexdigest()
                    for file in ("discovery_scheduler.py", "regime_detector.py"))])


def _regimes(panel):
    """Reuse the anchor model on the complete full-hour schedule of the sealed panel."""
    anchor = {field: panel.input("SPY", field).value for field in ("close", "high", "low")}
    return _anchor_history(pd.DataFrame(anchor, index=panel.ends))["regime"].to_numpy(dtype=str)


def _scoped(panel, labels, scope):
    active = labels == scope
    known = np.flatnonzero(np.isin(labels, REGIMES))
    days = sorted(set(panel.days[known[0]:][panel.expected_labels[known[0]:]])) if len(known) else []
    blocks = [piece.tolist() for piece in np.array_split(np.asarray(days), 4)]
    expected = panel.expected_labels & active
    # Freeze folds after anchor warmup. Scope membership is always attached to the decision cut.
    labeled = np.isfinite(panel.labels) & expected
    peer = panel.input("BTC/USD", "close").status == READY
    for index in range(1, len(blocks)):
        fit_days = [day for block in blocks[:index] for day in block][:-1]
        fit_window = np.isin(panel.days, fit_days)
        test_window = np.isin(panel.days, blocks[index])
        fit = (labeled & peer & fit_window).sum()
        test = (labeled & peer & test_window).sum()
        if (fit < max(discovery.MIN_ROWS, (expected & fit_window).sum() * discovery.MIN_COVERAGE)
                or test < max(discovery.MIN_ROWS, (expected & test_window).sum() * discovery.MIN_COVERAGE)):
            return None
    # Only labels and eligibility change. Features keep the causal scheduled history.
    scoped = copy(panel)
    scoped.body = {**panel.body, "blocks": blocks}
    scoped.labels = np.where(active, panel.labels, np.nan)
    scoped.expected_labels = expected
    return scoped


def _batch(panel_id, origin, regime, labels, engine):
    return digest([VERSION, origin, panel_id, regime, digest(labels.tolist()), engine])


def _choose_expression(ordinal, panel, history):
    # The scoped consumer devotes its first attempt to an actual intermarket feature.
    peer = {"instruments": [panel.target, "BTC/USD"], "target": panel.target}
    if ordinal == 0:
        return 4, "enumeration", discovery._enumerate(4, 0, ["BTC/USD"]), []
    lane, mode, raw, parents = discovery._propose(ordinal, peer, history)
    expression = Expression.from_dict({"version": EXPRESSION_VERSION, "expression": raw})
    if not any(asset == "BTC/USD" for asset, _ in expression.root.references()):
        lane, mode, parents = 0, "enumeration", []
        raw = discovery._enumerate(lane, ordinal, ["BTC/USD"])
    return lane, mode, raw, parents


def _status(path, plan):
    if "job" not in plan:
        return plan
    with db(path) as conn:
        job = job_record(conn, plan["job"])
    if job is None or job["batch"] != plan["batch"]:
        raise ExperimentIntegrityError("scoped discovery job mismatch")
    result = job["result"] or {}
    return {**plan, "state": job["state"], "outcome": result.get("status"), "reason": result.get("reason"),
            "score": result.get("score"), "behavior": result.get("gate_behavior")}


def _run(path, plan, clock):
    status = _status(path, plan)
    if status["state"] not in ("queued", "running", "retry"):
        return status
    panel_id, scope, origin = (plan[k] for k in ("panel", "scope", "origin"))
    engine = _engine()

    def assess(request):
        panel = MarketPanel(read_panel(path, panel_id))
        labels = _regimes(panel)
        if (request["scope"] != scope or request["panel"] != panel_id
                or request["origin"] != origin or request["evaluator"] != engine
                or request["registration_id"] != plan["job"]
                or plan["batch"] != _batch(panel_id, origin, scope, labels, engine)):
            raise ExperimentIntegrityError("scoped discovery input or evaluator changed")
        scoped = _scoped(panel, labels, scope)
        if scoped is None:
            raise ExperimentIntegrityError("frozen regime no longer has common evidence")
        expression = Expression.from_dict(request["definition"])
        if expression.identity != request["candidate"]:
            raise ExperimentIntegrityError("frozen expression changed")
        return discovery._assess(scoped, expression, request["prior_behavior"])

    run_next(path, assess, batch=plan["batch"], clock=clock)
    return _status(path, plan)


def _existing_tick(path, tick):
    with db(path) as conn:
        return read(conn, TICK, tick)


def advance_regime_discovery(path, panel_id, *, origin, admission=None, clock=time.time):
    """Process one persistent hourly slot across all ready regimes, or abstain."""
    if origin not in ("historical", "synthetic"):
        raise ValueError("unsupported discovery origin")
    if admission is not None and not admission.eligible():
        return {"state": "waiting", "reason": "resource_admission"}
    issued = clock()
    tick = digest([VERSION, origin, int(issued // 3600)])
    existing = _existing_tick(path, tick)
    if existing is not None:
        return _run(path, existing, clock)
    panel = MarketPanel(read_panel(path, panel_id))
    if panel.market != "equity" or not {"SPY", "BTC/USD"} <= set(panel.body["instruments"]):
        return {"state": "abstained", "reason": "missing_cross_market_cohort"}
    engine = _engine()
    labels = _regimes(panel)
    scopes = {scope: _batch(panel_id, origin, scope, labels, engine)
              for scope in REGIMES if _scoped(panel, labels, scope) is not None}
    if not scopes:
        return {"state": "abstained", "reason": "insufficient_paired_regime_data", "panel": panel_id}

    with db(path, True) as conn:
        plan = read(conn, TICK, tick)
        if plan is None:
            install_jobs(conn)
            histories = {scope: discovery._history(conn, batch) for scope, batch in scopes.items()}
            scope = min(histories, key=lambda key: (len(histories[key]), REGIMES.index(key)))
            history, batch = histories[scope], scopes[scope]
            if len(history) >= MAX_PER_REGIME:
                return {"state": "waiting", "reason": "regime_study_limit", "panel": panel_id}
            # A restart on the next hour finishes an unsettled frozen trial before spending again.
            pending = next((h[-1] for h in histories.values() if h and h[-1]["status"] in
                            ("queued", "running", "retry")), None)
            if pending:
                req = pending["request"]
                plan = {"job": pending["job"], "batch": pending["job"].rsplit("/", 1)[0], "panel": panel_id,
                        "scope": req["scope"], "origin": origin, "slot": pending["job"]}
                append(conn, TICK, tick, plan)
            else:
                plan = _reserve(conn, tick, panel, panel_id, scope, origin, batch, history, issued, engine)
    return _run(path, plan, clock)


def _reserve(conn, tick, panel, panel_id, scope, origin, batch, history, issued, engine):
    slot = f"{batch}/{len(history):03}"
    deadline = issued + BATCH_SECONDS
    if not reserve_candidate(conn, slot, now=issued, deadline=deadline):
        return {"state": "waiting", "reason": "shared_research_budget", "panel": panel_id}
    plan = {"batch": batch, "scope": scope, "origin": origin, "panel": panel_id, "slot": slot}
    try:
        lane, mode, raw, parents = _choose_expression(len(history), panel, history)
        expression = Expression.from_dict({"version": EXPRESSION_VERSION, "expression": raw})
    except ValueError:
        close_candidate(conn, slot, "invalid")
        plan.update(state="rejected", reason="invalid_expression")
        append(conn, discovery.TRIAL, slot, {"status": "invalid", "lane": 0, "mode": "invalid", "parents": []})
    else:
        proposal = {"candidate": expression.identity, "definition": expression.to_dict(), "lane": lane,
                    "mode": mode, "parents": parents, "ordinal": len(history)}
        if any(row.get("candidate") == expression.identity for row in history):
            close_candidate(conn, slot, "duplicate")
            plan.update(state="rejected", reason="duplicate_expression")
            append(conn, discovery.TRIAL, slot, dict(proposal, status="duplicate"))
        else:
            prior = {}
            for row in history:
                if row.get("reason") != "duplicate_behavior":
                    for field in ("behavior", "gate_behavior"):
                        if row.get(field):
                            prior.setdefault(row[field], row["candidate"])
            req = {**proposal, "registration_id": slot, "version": VERSION, "panel": panel_id, "scope": scope,
                   "origin": origin, "evaluator": engine, "prior_behavior": prior}
            if not register_job(conn, slot, req, batch=batch, lane=lane, priority=0, deadline=deadline,
                                now=issued, slot_id=slot):
                raise ExperimentIntegrityError("scoped variation did not become a budgeted job")
            append(conn, discovery.TRIAL, slot, {**proposal, "job": slot, "request": req})
            plan["job"] = slot
    append(conn, TICK, tick, plan)
    return plan


def discovery_tick(path, settings, train, *, admission=None, clock=time.time):
    """Historical daemon hook, using a prior completed training week and no external feed calls."""
    if train.empty or "interval_kind" not in train:
        return {"state": "abstained", "reason": "missing_development_data"}
    if admission is not None and not admission.eligible():
        return {"state": "waiting", "reason": "resource_admission"}
    equities = train.loc[train.interval_kind.eq("XNYS_1m")]
    if equities.empty or "BTC/USD" not in settings.universe.cryptos:
        return {"state": "abstained", "reason": "missing_cross_market_cohort"}
    targets = sorted(PAPER_EQUITIES.intersection(settings.universe.equities)
                     .intersection(equities.index.get_level_values("symbol")))
    if not targets:
        return {"state": "abstained", "reason": "missing_equity_target"}
    training_day = equities.index.get_level_values("timestamp").max().tz_convert("America/New_York").date()
    last = training_day - timedelta(days=training_day.weekday() + 1)
    target = targets[(last.toordinal() // 7) % len(targets)]
    cutoff = pd.Timestamp(last, tz="UTC") + pd.Timedelta(days=1, seconds=-1)
    if cutoff.timestamp() > clock():
        return {"state": "abstained", "reason": "future_training_window"}
    key = digest([VERSION, target, last.isoformat()])
    with db(path) as conn:
        snapshot = read(conn, SNAPSHOT, key)
    if snapshot is None:
        try:
            panel = freeze_panel(path, target, ("SPY", "BTC/USD"), last - timedelta(days=179), last, cutoff, clock=clock)
        except ValueError as exc:
            if str(exc) != "at least sixteen eligible development sessions required":
                raise
            return {"state": "abstained", "reason": "insufficient_unprotected_sessions"}
        with db(path, True) as conn:
            snapshot = read(conn, SNAPSHOT, key)
            if snapshot is None:
                snapshot = {"panel": panel, "training_week_end": last.isoformat(), "target": target}
                append(conn, SNAPSHOT, key, snapshot)
    try:
        return advance_regime_discovery(path, snapshot["panel"], origin="historical", admission=admission, clock=clock)
    except ExperimentIntegrityError as exc:
        if str(exc) != "protected discovery partitions changed":
            raise
        return {"state": "abstained", "reason": "frozen_panel_now_protected"}
