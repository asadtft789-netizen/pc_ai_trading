"""Run a pinned V2.1 exploratory study over approved point-in-time session receipts."""
import argparse
from datetime import date
from hashlib import sha256
import json
from pathlib import Path

import discovery_validation
from discovery_adequacy import summarize
from discovery_validation import (Design, FeatureTrial, Model, Row, Signal, _guard, _hash, _registerable,
                                  calendar_cuts, run_study)
from experiment_store import append
from learning_loop import digest
from paper_store import db

VERSION = "phoenix-operator-development-benchmark/1"
MAX_PLAN = 512 * 1024
MAX_INPUT = 32 * 1024 * 1024


def _bounded_bytes(path, limit):
    with path.open("rb") as handle:
        raw = handle.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("benchmark input exceeds the byte limit")
    return raw


def _object(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError("duplicate JSON key in benchmark archive")
        result[name] = value
    return result


def _load_json(raw):
    return json.loads(raw, object_pairs_hook=_object)


def _signal(value):
    if value is None:
        return None
    return Signal(**{key: tuple(map(tuple, item)) if key == "dependencies" else item
                     for key, item in value.items()})


def _input_rows(path, expected, cuts):
    raw = _bounded_bytes(path, MAX_INPUT)
    if sha256(raw).hexdigest() != expected:
        raise ValueError("normalized archive file differs from the frozen plan")
    rows = {}
    for cut, line in zip(cuts, raw.splitlines(), strict=True):
        item = _load_json(line)
        if item.pop("day") != cut.day:
            raise ValueError("archive must preserve the exact ordered study calendar")
        item.update(features={name: _signal(value) for name, value in item["features"].items() if value is not None},
                    rule=_signal(item["rule"]), regime=_signal(item["regime"]))
        rows[cut.day] = Row(**item)
    return rows


def run_benchmark(ledger, plan_path, rows_path):
    """Use an admitted research ledger. Input bytes are opened only after partition admission."""
    plan = _load_json(_bounded_bytes(plan_path, MAX_PLAN))
    fields = {"version", "first", "last", "provenance", "dependencies", "models", "design",
              "feature_search", "generated_columns", "rows_sha256"}
    if set(plan) != fields or plan["version"] != VERSION or not _hash(plan["rows_sha256"]):
        raise ValueError("unknown or incomplete development benchmark plan")
    cuts = calendar_cuts(date.fromisoformat(plan["first"]), date.fromisoformat(plan["last"]))
    models = tuple(Model(**{**item, "features": tuple(item["features"])}) for item in plan["models"])
    design = Design(**{**plan["design"], "costs_bps": tuple(plan["design"].get("costs_bps", Design.costs_bps))})
    _registerable(cuts, models, design)
    if design.minimum_testable < 20:
        raise ValueError("operator benchmark requires at least 20 matched test sessions")
    search = tuple(FeatureTrial(**{**item, "parents": tuple(item.get("parents", ()))})
                   for item in plan["feature_search"])
    search_ids = {a.identity for a in search if a.disposition == "evaluated"}
    columns = plan["generated_columns"]
    for name, source in columns.items():
        if (set(source) != {"artifact", "expression", "trial"} or not all(map(_hash, source.values()))
                or source["trial"] not in search_ids or all(name not in model.features for model in models)):
            raise ValueError("generated column lacks an evaluated feature and pinned expression artifact")
    for model in models:
        if any(name in columns for name in model.features):
            if model.proposed_by not in {columns[name]["trial"] for name in model.features if name in columns}:
                raise ValueError("generated feature model lacks its declared adaptive lineage")

    deps = tuple(map(tuple, plan["dependencies"]))
    if (not 0 < len(deps) <= 6000 or len(set(deps)) != len(deps)
            or any(scope not in {"equity", "crypto"} or date.fromisoformat(day).isoformat() != day
                   for scope, day in deps)):
        raise ValueError("invalid or oversized dependency declarations")
    implementation = {
        "operator_files": {name: sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
                           for name in ("development_benchmark.py", "discovery_adequacy.py")},
        "predictive_engine": discovery_validation._implementation(),
    }
    identity = digest([VERSION, plan, implementation])
    with db(ledger, True) as c:
        _guard(c, deps)
        append(c, "v21_benchmark_plan", identity, {"plan": plan, "implementation": implementation})

    normalized = None

    def load_session(day):
        nonlocal normalized
        if normalized is None:
            normalized = _input_rows(rows_path, plan["rows_sha256"], cuts)
        return normalized[day]

    provenance = plan["provenance"]
    if not _hash(provenance.get("feature_contract")):
        raise ValueError("invalid original feature contract digest")
    study_provenance = {**provenance, "feature_contract": digest([VERSION, provenance["feature_contract"], identity])}
    study = run_study(ledger, cuts=cuts, models=models, design=design, provenance=study_provenance,
                      dependencies=deps, load_session=load_session, feature_search=search)
    if study["manifest"]["implementation"] != implementation["predictive_engine"]:
        raise ValueError("predictive engine changed during the operator benchmark")
    report = dict(identity=identity, version=VERSION, adequacy=summarize(study), study=study)
    with db(ledger, True) as c:
        _guard(c, deps)
        append(c, "v21_benchmark_result", identity, report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--rows", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True, help="new JSON output file")
    args = parser.parse_args()
    if args.out.exists():
        parser.error("--out must be a new file")
    report = run_benchmark(args.ledger, args.plan, args.rows)
    with args.out.open("x", encoding="utf-8") as handle:
        json.dump(report, handle, sort_keys=True, allow_nan=False, indent=2)
        handle.write("\n")
    print(report["identity"])


if __name__ == "__main__":
    main()
