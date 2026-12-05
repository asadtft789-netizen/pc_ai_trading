"""Persistent research-only worker for approved distributed collector data."""
import argparse
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import time

from distributed_transfer import (MAX_PAGE, SOURCE, approved_digest, checksum, encode, exclusive, name,
                                  policy, read_file, require, verify, write_file)
from experiment_store import EXPLORATORY_SCOPE, ExperimentIntegrityError, append, needed, read, require_unquarantined
from paper_store import db, get, init, put
from research_consumers import ResearchRetry, run_consumer, sqlite_contended
from small_host import LabAdmission

BINDING = "distributed_source/v1"
PAGE = "distributed_transfer_receipt/v1"
OBSERVATION = "distributed_source_observation/v1"
CURSOR = "distributed_cursor/v1"
STATUS = "distributed_status/v1"
ACTIVE = "distributed_active_panel/v1"
DONE = "distributed_terminal_panel/v1"
REPORT = "distributed_daily_report/v1"
ALLOWED = ("AAPL", "MSFT", "NVDA", "TSLA", "SPY")
CACHE_DAYS = 91
MAX_MINUTE_SESSIONS = 10
LIMIT_BYTES = 128 * 1024**2
PENDING = {"queued", "running", "retry"}


@dataclass(frozen=True)
class Inputs:
    spool: Path
    owner: int
    approvals: Path
    pin: str
    approval_owner: int = 0

    def approval(self):
        return policy(self.approvals, self.pin, owner=self.approval_owner)

    def page_pin(self, sequence):
        return approved_digest(self.approvals, sequence, owner=self.approval_owner)


def _binding(p):
    keys = ("source", "generation", "after")
    if "authority" in p:
        keys += ("authority",)
    if "exploration" in p:
        keys += ("exploration",)
    return {key: p[key] for key in keys}


def initialize(path, inputs):
    from recovery_admission import PRIVATE

    path = path.absolute()
    require(not any(parent in path.resolve().parents for parent in PRIVATE), "use a separate research-only state directory")
    require(not path.exists() and not path.is_symlink(), "initialize a vacant distributed ledger")
    prior = inputs.approval()
    init(path, role="research")
    with db(path, True) as c:
        append(c, BINDING, "source", _binding(prior))
        put(c, CURSOR, encode({"sequence": 0, "through": prior["after"]}).decode())


def _assert_bound(c, approval):
    require_unquarantined(c)
    if get(c, "state_role") != "research" or needed(c, BINDING, "source") != _binding(approval):
        raise ExperimentIntegrityError("distributed ledger is not bound to this approved collector source")


def _admit_day(c, approval, day):
    from discovery_validation import _guard

    require(day in approval["development"], "session has no independent development approval")
    key = "equity/" + day
    if read(c, "partition", key) is None:
        # Authority comes solely from the independently pinned development declaration.
        append(c, "partition", key, {"role": "development"})
    _guard(c, (("equity", day),))


def admit_next(path, inputs, admission, now):
    from equity_intake import EquityInbox
    from research_jobs import WorkerBusy, heavy_worker

    if not admission.eligible():
        return {"state": "waiting", "reason": "resource_admission"}
    approval = inputs.approval()
    with db(path) as c:
        _assert_bound(c, approval)
        cursor = json.loads(get(c, CURSOR))
    sequence = cursor["sequence"] + 1
    try:
        if inputs.spool.lstat().st_uid != inputs.owner or inputs.spool.is_symlink() or inputs.spool.stat().st_mode & 0o022:
            raise ValueError("unsafe transfer inbox")
        expected = inputs.page_pin(sequence)
        if not expected:
            return {"state": "waiting", "reason": "independent_page_pin", "sequence": sequence}
        try:
            blob = read_file(inputs.spool / name(sequence), MAX_PAGE, owner=inputs.owner)
        except FileNotFoundError:
            raise ResearchRetry("approved page has not arrived") from None
        packet, page = verify(blob, expected, sequence, cursor["through"], approval, now)
        # The approved bytes remain in the separate immutable spool, outside SQLite.
        writer = EquityInbox(inputs.spool, inputs.owner, SOURCE)
        with heavy_worker(path), db(path, True) as c:
            _assert_bound(c, approval)
            if cursor != json.loads(get(c, CURSOR)):
                raise ResearchRetry("transfer checkpoint changed")
            if inputs.approval() != approval or inputs.page_pin(sequence) != expected:
                raise ResearchRetry("independent approval changed during intake")
            _admit_day(c, approval, page["session"])
            for item in page["observations"]:
                original = item["revision_of"]
                identity = [item["symbol"], item["event"]]
                if original is not None:
                    prior = read(c, OBSERVATION, str(original))
                    require(prior and prior["key"] == identity and prior["revision_of"] is None,
                            "collector correction lacks its retained original")
                append(c, OBSERVATION, str(item["sequence"]), {"key": identity, "revision_of": original,
                                                              "receipt": item["receipt"], "page": sequence})
            result = writer._accept(c, sequence, packet, now, verified_source_clock=True)
            provenance = {"exploration": approval["exploration"]} if "exploration" in approval else {}
            if "exploration_profile" in approval:
                provenance["exploration_profile"] = approval["exploration_profile"]
            append(c, PAGE, str(sequence), {"sha256": expected, "policy": inputs.pin, "session": page["session"],
                                            "through": page["through"], "receipts": sorted(page["receipts"]),
                                            "received_at": now.isoformat(), **provenance})
            put(c, CURSOR, encode({"sequence": sequence, "through": page["through"]}).decode())
            return result
    except WorkerBusy as exc:
        raise ResearchRetry("shared research worker is occupied") from exc
    except ExperimentIntegrityError:
        raise
    except (ValueError, OSError) as exc:
        return {"state": "blocked", "reason": str(exc) if isinstance(exc, ValueError) else type(exc).__name__,
                "sequence": sequence}


def eligible_panel(c, approval, now):
    """Use immutable original minutes from the latest approved run, including sparse days."""
    import pandas as pd
    from discovery_validation import _guard
    from equity_intake import DISPUTED, FIELDS, ORIGINAL
    from market_time import MINUTE_INTERVAL, equity_sessions, minute_cuts

    allowed = approval["development"]
    if not allowed:
        return pd.DataFrame(), None, {"reason": "no_approved_development_dates"}
    newest = min(now.date(), date.fromisoformat(allowed[-1]))
    begin = newest - timedelta(days=CACHE_DAYS - 1)
    rows, days, counts = [], [], {symbol: 0 for symbol in ALLOWED}
    minute_hash = sha256()
    missing = accrued_late = expected = incomplete = 0
    for day in reversed(equity_sessions(begin, newest + timedelta(days=1))):
        if datetime.fromtimestamp(day.cuts[-1], timezone.utc) >= now:
            continue
        key = "equity/" + day.label
        if day.label not in allowed or read(c, "partition", key) != {"role": "development"}:
            if days:
                break
            continue
        try:
            _guard(c, (("equity", day.label),))
        except ExperimentIntegrityError:
            raise
        except ValueError:
            if days:
                break
            continue
        cuts = [datetime.fromtimestamp(s, timezone.utc) for s in minute_cuts(day)]
        by_end = {(cut - timedelta(minutes=1)).isoformat(): cut for cut in cuts}
        block = []
        for symbol in ALLOWED:
            start = symbol + "/" + next(iter(by_end))
            end = symbol + "/" + next(reversed(by_end))
            for (identity,) in c.execute("""SELECT o.id FROM experiment_records o WHERE o.kind=?
                AND o.id BETWEEN ? AND ? AND NOT EXISTS (SELECT 1 FROM experiment_records d
                WHERE d.kind=? AND d.id=o.id) ORDER BY o.id""", (ORIGINAL, start, end, DISPUTED)):
                raw = needed(c, ORIGINAL, identity)
                cut = by_end.get(raw["start"])
                arrival = datetime.fromisoformat(raw["acquired_at"])
                if (cut is None or raw["symbol"] != symbol or identity != symbol + "/" + raw["start"]
                        or datetime.fromisoformat(raw["event_at"]) != cut
                        or not cut <= datetime.fromisoformat(raw["available_at"]) <= arrival):
                    raise ExperimentIntegrityError("invalid retained original minute chronology")
                if arrival <= now:
                    minute_hash.update(encode([identity, raw]))
                    block.append(dict(symbol=symbol, timestamp=cut, interval_start=cut - timedelta(minutes=1),
                                      interval_end=cut, interval_kind=MINUTE_INTERVAL, received_at=raw["acquired_at"],
                                      feed="authorized_equity/" + SOURCE, receipt=raw["receipt"],
                                      **{field: raw[field] for field in FIELDS}))
        if not block and not days:
            continue
        days.append(day.label)
        expected += len(cuts) * len(ALLOWED)
        missing += len(cuts) * len(ALLOWED) - len(block)
        incomplete += len(block) != len(cuts) * len(ALLOWED)
        for row in block:
            counts[row["symbol"]] += 1
            accrued_late += datetime.fromisoformat(row["received_at"]) >= row["timestamp"] + timedelta(minutes=1)
        rows.extend(block)
        if len(days) == MAX_MINUTE_SESSIONS:
            break
    if not rows:
        return pd.DataFrame(), None, {"reason": "no_admitted_original_minutes"}
    frame = pd.DataFrame(rows)
    frame = frame.set_index(["symbol", "timestamp"]).sort_index()
    identity = checksum(encode([MINUTE_INTERVAL, days, minute_hash.hexdigest()]))
    return frame, identity, {"first": days[-1], "last": days[0], "sessions": len(days),
                             "rows": len(frame), "expected_minutes": expected, "missing_minutes": missing,
                             "late_minutes": accrued_late, "incomplete_sessions": incomplete, "observed_by_symbol": counts}


def _director(path, frame, identity, panel, settings, admission, implementation, *, receipt_aware=True):
    from research_director import direct
    from research_receipt import VERSION

    if identity is None:
        return {"state": "waiting", **panel}
    identity = checksum(encode([identity, implementation, VERSION] if receipt_aware else [identity, implementation]))
    with db(path, True) as c:
        old = get(c, ACTIVE)
        if old and old != identity:
            append(c, "distributed_panel_invalidation/v1", old, {"reason": "admitted panel changed before resume"})
            c.execute("DELETE FROM meta WHERE k=?", (ACTIVE,))
        previous = read(c, DONE, identity)
        if previous is not None:
            metrics = {k: previous['result'][k] for k in ('horizons', 'decision_timestamps', 'recovered_late_decisions')
                       if k in previous['result']}
            return {"state": "unchanged", "panel": identity, **panel, **metrics}
        used = int(get(c, "development_reserved/" + datetime.now(timezone.utc).date().isoformat(), 0))
        if used >= 100 and not old:
            return {"state": "waiting", "reason": "shared_daily_budget", **panel}
        put(c, ACTIVE, identity)
    result = direct(path, settings, frame, {}, origin="historical", adaptive=True, admission=admission,
                    gap_aware=not receipt_aware, receipt_aware=receipt_aware)
    can_finish = admission.eligible()
    with db(path, True) as c:
        reserved = result.get("batch") and c.execute("""SELECT 1 FROM director_proposals p
            JOIN research_candidate_slots s ON s.id=p.slot WHERE p.batch=? AND s.state='reserved' LIMIT 1""",
                                                       (result["batch"],)).fetchone()
        unfinished = reserved or PENDING.intersection(result.get("jobs", {}))
        if not unfinished and result.get("reason") != "available_memory" and can_finish:
            append(c, DONE, identity, {"panel": panel, "result": result})
            c.execute("DELETE FROM meta WHERE k=?", (ACTIVE,))
    return dict(result, panel=identity, coverage=panel)


def daily_report(path, folder, day, *, admitted=True):
    """Publish one immutable text report for a completed UTC date."""
    target = folder / (day.isoformat() + ".txt")
    if target.exists():
        return target
    with db(path) as c:
        stored = json.loads(get(c, STATUS, "{}"))
        cursor = json.loads(get(c, CURSOR))
        start = datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc)
        end = start + timedelta(days=1)
        jobs = {}
        if c.execute("SELECT 1 FROM sqlite_schema WHERE name='research_job_events'").fetchone():
            jobs = dict(c.execute("""SELECT state,count(*) FROM research_job_events
                WHERE at>=? AND at<? AND state IN ('completed','failed','expired') GROUP BY state""",
                                  (start.timestamp(), end.timestamp())))
        director = stored.get("director", {})
        lines = [f"Phoenix V2.2.2 research digest — {day} UTC", "",
                 f"Committed transfer pages  {cursor['sequence']}",
                 f"Observed source cursor  {cursor['through']}",
                 "Terminal job transitions during the UTC day  " + json.dumps(jobs, sort_keys=True),
                 "Latest consumer status at report time  " + json.dumps(stored, sort_keys=True),
                 "Research-only. F16 hold. Historical bar comparisons and retained quote simulations remain exploratory.",
                 ""]
        exploratory = read(c, EXPLORATORY_SCOPE, "purpose")
        if exploratory:
            lines.extend([f"V2.2.3 bounded future exploration cohort {exploratory['authorization']}.",
                          "Historical commitments remain unresolved. Permanent development exposure; no holdout or confirmatory eligibility.", ""])
            if exploratory.get("validation") == "owner_supervised_automated_checks":
                lines.extend(["Owner-supervised exploration with automated source checks. Human-independent validation: absent.",
                              "AI audit is advisory. A favorable backtest or completed experiment supplies no promotion evidence.", ""])
        if admitted:
            from adaptive_research import RECEIPT
            from research_report import render, snapshot

            current = c.execute("""SELECT json_extract(body,'$.scope') FROM experiment_records
                WHERE kind=? ORDER BY rowid DESC LIMIT 1""", (RECEIPT,)).fetchone()
            scope = current[0] if current else "unknown"
            lines.append(render(snapshot(c, "historical", scope)))
        else:
            lines.append("Resource admission paused. Detailed analysis was deferred.")
        if admitted and stored.get("replay", {}).get("state") not in (None, "unconfigured"):
            for regime in ("trend_up", "trend_down", "range_quiet", "vol_expansion"):
                snap = snapshot(c, "retained_replay", regime)
                if snap["replay_experiments"] or snap["questions"]:
                    lines.extend(("", render(snap)))
        if not director:
            lines.append("No director status has been committed.")
    write_file(target, ("\n".join(lines) + "\n").encode("utf-8"))
    return target


def tick(path, inputs, admission, now, catalog=None, *, receipt_aware=True):
    approval = inputs.approval()
    with db(path) as c:
        _assert_bound(c, approval)
        active = get(c, ACTIVE)
    if not admission.eligible():
        return {"memory": getattr(admission, "reason", None) or "resource_admission"}
    results = {}
    if active:
        results["intake"] = {"state": "waiting", "reason": "resuming_frozen_panel"}
    else:
        results["intake"] = run_consumer(path, "distributed_intake",
                                         lambda: admit_next(path, inputs, admission, now))
    if catalog:
        from replay_scheduler import advance

        def replay_poll():
            if any(entry["kind"] != "retained_quote_receipts" for entry in catalog.entries().values()):
                return {"state": "blocked", "reason": "distributed_replay_requires_retained_quote_evidence"}
            return advance(path, catalog, admission=admission)

        from replay_catalog import ReplayRejected

        try:
            results["replay"] = run_consumer(path, "distributed_replay", replay_poll)
        except ReplayRejected as exc:
            results["replay"] = {"state": "blocked", "reason": str(exc)}
    else:
        results["replay"] = {"state": "unconfigured", "reason": "no_independently_approved_quote_catalog"}
    if admission.eligible():
        from config import Settings, UniverseConfig
        from dataclasses import replace
        from research_director import implementation

        with db(path) as c:
            frame, identity, detail = eligible_panel(c, approval, now)
        settings = replace(Settings.load(), universe=UniverseConfig(list(ALLOWED)))
        results["director"] = run_consumer(path, "distributed_director",
            lambda: _director(path, frame, identity, detail, settings, admission, implementation(), receipt_aware=receipt_aware))
    else:
        results["director"] = {"state": "waiting", "reason": "resource_admission"}
    return results


def publish_status(path, results, now):
    with db(path, True) as c:
        put(c, STATUS, json.dumps(dict(results, observed_at=now.isoformat()), sort_keys=True))


def publish_next_report(path, folder, today, admission):
    yesterday = today - timedelta(days=1)
    with db(path) as c:
        prior = json.loads(get(c, REPORT, "{}"))
    if prior:
        prior_day = date.fromisoformat(prior["day"])
        previous = read_file(folder / (prior["day"] + ".txt"), MAX_PAGE)
        require(checksum(previous) == prior["sha256"], "committed daily report differs from its checkpoint")
        day = prior_day + timedelta(days=1)
    else:
        day = yesterday
    if day > yesterday:
        return
    target = daily_report(path, folder, day, admitted=admission.eligible())
    with db(path, True) as c:
        put(c, REPORT, json.dumps({"day": day.isoformat(), "sha256": checksum(read_file(target, MAX_PAGE))}))


def storage_ok(path):
    paths = (path, path.with_name(path.name + ".experience.sqlite"))
    return all(sum(part.stat().st_size for suffix in ("", "-wal", "-journal")
                   if (part := Path(str(base) + suffix)).exists()) < LIMIT_BYTES for base in paths)


def run(path, inputs, reports, *, catalog=None, once=False, before_tick=None):
    from config import require_research_environment

    require_research_environment()
    # Acquire a service-level lock before consuming or advancing the outer cursor.
    with exclusive(path.parent / "distributed.lock"):
        admission = LabAdmission(path, path.parent, lambda: storage_ok(path), small=True)
        while True:
            now = datetime.now(timezone.utc)
            if before_tick is not None:
                before_tick()
            results = tick(path, inputs, admission, now, catalog)
            publish_status(path, results, now)
            publish_next_report(path, reports, now.date(), admission)
            print(json.dumps(results, sort_keys=True), flush=True)
            if once:
                return
            time.sleep(30)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("init", "run", "status"))
    parser.add_argument("ledger", type=Path)
    parser.add_argument("--spool", type=Path)
    parser.add_argument("--spool-owner", type=int)
    parser.add_argument("--approvals", type=Path)
    parser.add_argument("--development-sha256")
    parser.add_argument("--reports", type=Path)
    parser.add_argument("--replay-catalog", type=Path)
    parser.add_argument("--replay-sha256")
    parser.add_argument("--once", action="store_true")
    a = parser.parse_args()
    try:
        if a.command == "status":
            with db(a.ledger) as c:
                print(json.dumps({"cursor": json.loads(get(c, CURSOR, "{}")),
                                  "status": json.loads(get(c, STATUS, "{}")),
                                  "report": json.loads(get(c, REPORT, "{}"))}, indent=2))
            return
        require(a.spool and a.spool_owner is not None and a.approvals and a.development_sha256,
                "spool, spool owner, and independent approvals are required")
        inputs = Inputs(a.spool, a.spool_owner, a.approvals, a.development_sha256)
        if a.command == "init":
            initialize(a.ledger, inputs)
            return
        require(a.reports and a.reports.is_dir() and not a.reports.is_symlink(), "existing private report directory required")
        require(bool(a.replay_catalog) == bool(a.replay_sha256), "replay catalog and its independent pin are a pair")
        catalog = None
        if a.replay_catalog:
            from replay_catalog import Catalog

            catalog = Catalog(a.replay_catalog, a.replay_sha256)
        run(a.ledger, inputs, a.reports, catalog=catalog, once=a.once)
    except (BlockingIOError, ResearchRetry) as exc:
        parser.exit(75, f"Distributed research temporarily unavailable: {exc}\n")
    except (ValueError, OSError, sqlite3.Error) as exc:
        if isinstance(exc, sqlite3.OperationalError) and sqlite_contended(exc):
            parser.exit(75, "Distributed research temporarily unavailable: SQLite contention\n")
        parser.exit(2, f"Distributed research stopped: {exc}\n")


if __name__ == "__main__":
    main()
