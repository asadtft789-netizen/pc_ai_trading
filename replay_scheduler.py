"""Bounded replay work, verification and delivery in the shared research queue."""
from dataclasses import asdict, replace
from datetime import datetime
import os
from pathlib import Path
import shutil
import time

from experience_discovery import discovery_arm, discovery_ticks
from experience_replay import Arm, read_evidence, run_replay
from experience_tape import canonical
from experiment_store import append, needed, read
from feature_discovery import SEARCH, TRIAL, advance_search, implementation as discovery_implementation
from feature_discovery_panel import PANEL
from learning_loop import digest
from paper_store import db
from replay_catalog import Catalog, KINDS, ReplayRejected, check, guard, replay_rules
from replay_verification import VERSION as PROOF_VERSION, verify
from research_jobs import BATCH_SECONDS, WorkerBusy, heavy_worker, install_jobs, job_record, register_job, run_next
from research_spec import StrategySpec

VERSION = "phoenix-replay-scheduler/v1"
BATCH = digest([VERSION, "experimental"])
DELIVERED = "replay_scheduler_delivery"
INVESTIGATE = "replay_scheduler_investigation"
PAGE = 24
DISCOVERY_LIMIT = 8
MIN_FREE_BYTES = 1 << 30
MAX_STORE_BYTES = 128 * 1024**2
BASELINE = StrategySpec({"feature": "flag_trend", "op": "eq", "value": True}).to_dict()


def _state_path(path):
    return Path(path).with_name(Path(path).name + ".experience.sqlite")


def _request_id(request):
    return digest([VERSION, request["archive"], request["scenario"]])


def _base_request(catalog, entry, arm, selection, parent=None):
    rules = replay_rules(entry["assumptions"])
    if parent is not None:
        rules = replace(rules, order_delay_ticks=1 if rules.order_delay_ticks == 300 else rules.order_delay_ticks + 1)
    return {"producer": VERSION, "catalog": catalog.pin, "archive": entry["archive"], "tape": entry["tape"],
            "origin": KINDS[entry["kind"]], "scope": entry["scope"], "selection": selection,
            "arms": [asdict(arm), {"name": "cash", "strategy": None}],
            "assumptions": canonical(asdict(rules)), "parent": parent,
            "scenario": "entry_latency_sensitivity" if parent else "baseline"}


def _select_feature(path, entry):
    training = entry["training_panel"]
    if training is None:
        return Arm("candidate", BASELINE), {"kind": "predeclared_baseline"}
    with db(path) as c:
        for field in ("training_panel", "later_panel"):
            needed(c, PANEL, entry[field])
        training_panel = needed(c, PANEL, training)
        later_panel = needed(c, PANEL, entry["later_panel"])
        cutoff = datetime.fromisoformat(training_panel["as_of"])
        check(later_panel["first"] > cutoff.date().isoformat(), "later panel overlaps the training cutoff")
        job = c.execute("""SELECT id FROM research_jobs WHERE state='completed'
            AND json_extract(request,'$.version')=? AND json_extract(request,'$.panel')=?
            AND json_extract(result,'$.status')='promising' ORDER BY terminal_seq LIMIT 1""",
                        (SEARCH, training)).fetchone()
    if job is None:
        return None, None
    # Strategy and schema are bound during registration, before the later tape is evaluated.
    return job[0], {"kind": "discovered_expression", "job": job[0], "training_cutoff": cutoff.isoformat()}


def _discovery(path, entry, schema, selected, selection):
    arm = discovery_arm(path, selected, "candidate", schema)
    selection = {**selection, "settled_spec": digest(arm.strategy), "settled_at": arm.strategy["frozen_at"]}
    if entry["kind"] == "synthetic_quotes":
        # Reconstruct the fixture information clock from its pinned training cutoff.
        # The persisted research job still settles and charges against the real UTC clock.
        selection["clock"] = "synthetic_training_cutoff"
        arm = replace(arm, strategy={**arm.strategy, "frozen_at": selection["training_cutoff"]})
    else:
        selection["clock"] = "recorded_job_settlement"
    return arm, selection


def _entry(catalog, request, entries):
    entry = entries.get(request["archive"])
    check(entry is not None and request["producer"] == VERSION and catalog.pin == request["catalog"]
          and entry["tape"] == request["tape"] and KINDS[entry["kind"]] == request["origin"]
          and entry["scope"] == request["scope"], "replay registration lost its source approval")
    return entry


def _tape(path, catalog, request, entries):
    entry = _entry(catalog, request, entries)
    with db(path, True) as c:
        tape = catalog.tape(c, entry)
    if entry["later_panel"] is not None:
        selected = request["selection"]
        check(selected["kind"] == "discovered_expression", "replay lacks registered discovery input")
        base_selection = {name: selected[name] for name in ("kind", "job", "training_cutoff")}
        arm, selection = _discovery(path, entry, tape.feature_schema, selected["job"], base_selection)
        check(selection == selected and asdict(arm) == request["arms"][0], "changed registered discovery source")
        quality = "verified" if tape.origin == "retained_development" else "synthetic"
        ticks = discovery_ticks(path, entry["later_panel"], arm, tape.ticks, quality=quality)
        tape = replace(tape, ticks=ticks)
    else:
        arm, selection = Arm("candidate", BASELINE), {"kind": "predeclared_baseline"}
    parent = request["parent"]
    if parent:
        with db(path) as c:
            prior = job_record(c, parent)
            settled = read(c, DELIVERED, parent)
            follow = read(c, INVESTIGATE, parent)
        check(prior is not None and settled and follow and prior["request"] == _base_request(
              catalog, entry, arm, selection), "follow-up differs from its verified root experiment")
    check(request == _base_request(catalog, entry, arm, selection, parent), "changed registered replay plan")
    return tape


def _evaluate(path, catalog, request):
    tape = _tape(path, catalog, request, catalog.entries())
    arms = tuple(Arm(**arm) for arm in request["arms"])
    assumptions = replay_rules(request["assumptions"])
    store = _state_path(path)
    check(not store.exists() or not store.samefile(path), "replay store must be separate")
    result = run_replay(store, tape, arms, assumptions)
    # The verifier receives the registered source, never the producer's copy of the tape.
    approved = _tape(path, catalog, request, catalog.entries())
    return verify(store, result, approved, arms, assumptions, request, scratch=store.parent)


def _next_delivery(c):
    return c.execute("""SELECT id FROM research_jobs j WHERE batch=? AND state='completed' AND NOT EXISTS
        (SELECT 1 FROM experiment_records WHERE kind=? AND id=j.id)
        ORDER BY terminal_seq LIMIT 1""", (BATCH, DELIVERED)).fetchone()


def _deliver(path, catalog, identity, *, limit=PAGE, expect=None):
    with heavy_worker(path):
        return _deliver_verified(path, catalog, identity, limit=limit, expect=expect)


def _deliver_verified(path, catalog, identity, *, limit, expect):
    from adaptive_episodes import _receive_verified, checkpoint

    entries = catalog.entries()
    with db(path) as c:
        job = job_record(c, identity)
    check(job is not None and job["batch"] == BATCH and job["state"] == "completed",
          "a completed replay queue verification is required")
    request, proof = job["request"], job["result"]
    tape = _tape(path, catalog, request, entries)
    rules = replay_rules(request["assumptions"])
    arms = tuple(Arm(**arm) for arm in request["arms"])
    store = _state_path(path)
    try:
        rebuilt = verify(store, None, tape, arms, rules, request, scratch=store.parent)
    except (KeyError, ValueError) as exc:
        raise ReplayRejected("replay failed the independent pre-learning check") from exc
    check(rebuilt == proof, "terminal job proof differs from independently verified source")
    with db(path, True) as c:
        job = job_record(c, identity)
        check(job is not None and job["batch"] == BATCH and job["state"] == "completed",
              "a completed replay queue verification is required")
        check(job["request"] == request and job["result"] == proof, "queued replay proof changed before intake")
        entry = _entry(catalog, request, catalog.entries())
        # Source bytes are checked on every delivery, inside the protected-period transaction.
        catalog.tape(c, entry)
        check(proof["version"] == PROOF_VERSION and proof["request"] == digest(request)
              and proof["tape"] == entry["tape"], "missing or changed independent replay proof")
        experiment = proof["experiment"]
        if expect is not None:
            check(expect == (experiment, request["origin"], request["scope"]), "replay origin or endpoint mismatch")
        after = checkpoint(c, experiment)
        end = min(after + limit, len(proof["rows"]))
        check(after <= end, "receiver checkpoint exceeds verified evidence")
        try:
            rows = read_evidence(_state_path(path), experiment, after=after, limit=limit + 1)
        except (ValueError, KeyError) as exc:
            raise ReplayRejected("replay evidence failed its delivery integrity check") from exc
        expected = proof["rows"][after:end]
        check([[row["id"], row["body_hash"]] for row in rows[:limit]] == expected
              and (end < len(proof["rows"]) or len(rows) == len(expected)),
              "replay evidence differs from independent verification")
        outcome = _receive_verified(c, experiment, request["origin"], request["scope"], rows[:limit],
                                    entry["archive"], digest(proof))
        if end == len(proof["rows"]):
            append(c, DELIVERED, identity, {"state": "delivered", "verification": digest(proof),
                                            "experiment": experiment, "rows": end})
            if request["parent"] is None and proof["investigations"]:
                append(c, INVESTIGATE, identity, {"origin": request["origin"], "archive": entry["archive"],
                                                 "experiment": experiment, "reasons": proof["investigations"],
                                                 "question": "How sensitive is the observed outcome to a different entry latency?"})
        return dict(outcome, state="delivered" if end == len(proof["rows"]) else "delivering", job=identity)


def pull(path, replay_store, experiment, origin, scope, catalog, *, limit=PAGE, expected_archive=None):
    check(Path(replay_store).resolve() == _state_path(path).resolve(), "unexpected scheduled replay store")
    with db(path) as c:
        row = c.execute("""SELECT id,json_extract(request,'$.archive') FROM research_jobs WHERE batch=? AND state='completed'
            AND json_extract(result,'$.experiment')=? ORDER BY terminal_seq LIMIT 1""", (BATCH, experiment)).fetchone()
    check(row is not None, "a completed replay queue verification is required")
    check(expected_archive is None or expected_archive == row[1], "scheduled replay archive mismatch")
    result = _deliver(path, catalog, row[0], limit=limit, expect=(experiment, origin, scope))
    return {key: result[key] for key in ("checkpoint", "applied")}


def _register(path, catalog, entry, request, *, now):
    identity = _request_id(request)
    with db(path, True) as c:
        guard(c, entry)
        if job_record(c, identity) is not None:
            return False
        if c.execute("SELECT 1 FROM research_jobs WHERE batch=? AND state IN ('queued','running','retry')",
                     (BATCH,)).fetchone():
            return False
        return register_job(c, identity, request, batch=BATCH, lane=3, priority=0,
                            deadline=now + BATCH_SECONDS, now=now)


def _plan(path, catalog, entries, admission, clock):
    for entry in entries.values():
        archive = entry["archive"]
        root_id = digest([VERSION, archive, "baseline"])
        follow_id = digest([VERSION, archive, "entry_latency_sensitivity"])
        with db(path, True) as c:
            guard(c, entry)
            root = job_record(c, root_id)
            follow = read(c, INVESTIGATE, root_id)
            if root is None or (follow and job_record(c, follow_id) is None):
                tape = catalog.tape(c, entry)
            else:
                continue
        if root is not None:
            selection = root["request"]["selection"]
            arm = Arm(**root["request"]["arms"][0])
            request = _base_request(catalog, entry, arm, selection, root_id)
        else:
            arm, selection = _select_feature(path, entry)
            if arm is None:
                with db(path) as c:
                    prefix = digest([SEARCH, entry["training_panel"], discovery_implementation()]) + "/"
                    count = c.execute("""SELECT count(*) FROM experiment_records
                        WHERE kind=? AND id>=? AND id<?""", (TRIAL, prefix, prefix + "~")).fetchone()[0]
                if count >= DISCOVERY_LIMIT:
                    continue
                result = advance_search(path, entry["training_panel"], limit=1, admission=admission, clock=clock)
                return {"state": "discovering", "archive": archive, "discovery": result["state"]}
            if isinstance(arm, str):
                arm, selection = _discovery(path, entry, tape.feature_schema, arm, selection)
            request = _base_request(catalog, entry, arm, selection)
        if _register(path, catalog, entry, request, now=clock()):
            return {"state": "registered", "job": _request_id(request)}
        return {"state": "waiting", "reason": "shared_budget_or_pending_job"}
    return {"state": "idle"}


def advance(path, catalog, *, admission, clock=time.time):
    """Run at most one queue action per poll under shared resource admission."""
    path = Path(path)
    if not admission.eligible() or shutil.disk_usage(path.parent).free < MIN_FREE_BYTES:
        return {"state": "waiting", "reason": "resource_admission"}
    store = _state_path(path)
    if store.exists() and store.stat().st_size >= MAX_STORE_BYTES:
        return {"state": "waiting", "reason": "replay_store_budget"}
    try:
        entries = catalog.entries()
        with db(path, True) as c:
            install_jobs(c)
            delivery = _next_delivery(c)
            pending = c.execute("""SELECT json_extract(request,'$.catalog') FROM research_jobs
                WHERE batch=? AND state IN ('queued','running','retry')""", (BATCH,)).fetchone()
        if delivery:
            return _deliver(path, catalog, delivery[0])
        if pending:
            check(pending[0] == catalog.pin, "finish or review the prior pinned replay catalog")
            result = run_next(path, lambda request: _evaluate(path, catalog, request), batch=BATCH, clock=clock)
            return {"state": result["state"], "job": result["id"], "reason": result["reason"]} if result else {
                "state": "waiting", "reason": "worker_busy_or_expired"}
        return _plan(path, catalog, entries, admission, clock)
    except WorkerBusy:
        return {"state": "waiting", "reason": "worker_busy_or_expired"}
    except ReplayRejected as error:
        return {"state": "blocked", "reason": str(error)}
    except (FileNotFoundError, PermissionError) as error:
        return {"state": "blocked", "reason": type(error).__name__}


def configured():
    path, pin = (os.getenv(name) for name in ("PHOENIX_REPLAY_CATALOG", "PHOENIX_REPLAY_CATALOG_SHA256"))
    if not path and not pin:
        return None
    check(bool(path and pin), "incomplete replay catalog configuration")
    return Catalog(Path(path), pin)


def main():
    import argparse
    import json
    from research_admission import MemoryAdmission

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("research", type=Path)
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--pin", required=True)
    args = parser.parse_args()
    check(args.research.is_file(), "initialize a separate private research ledger first")
    print(json.dumps(advance(args.research, Catalog(args.catalog, args.pin),
                             admission=MemoryAdmission(args.research))))


if __name__ == "__main__":
    main()
