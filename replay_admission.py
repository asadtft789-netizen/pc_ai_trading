"""Admit retained development replay only against an independently pinned approval."""
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from decimal import Decimal
from itertools import zip_longest
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from discovery_validation import _guard
from experiment_store import ExperimentIntegrityError
from experience_replay import (ENDPOINT, MAX_ARCHIVE_BYTES, Arm, ReplayAssumptions, _connection,
                               read_evidence, run_replay)
from experience_tape import MAX_TICKS, content_id, restore_tape
from learning_loop import digest
from market_time import equity_sessions
from paper_store import db
from research import REGIMES
from research_jobs import heavy_worker

APPROVAL_VERSION = "phoenix-retained-replay-approval/1"


@dataclass(frozen=True)
class ReplayApproval:
    experiment: str
    archive: str
    tape: str
    scope: str
    dependencies: tuple[tuple[str, str], ...]

    @classmethod
    def from_dict(cls, body):
        if body.get("version") != APPROVAL_VERSION:
            raise ValueError("unknown replay approval version")
        return cls(**{key: tuple(map(tuple, value)) if key == "dependencies" else value
                      for key, value in body.items() if key != "version"})

    @property
    def identity(self):
        return digest([APPROVAL_VERSION, asdict(self)])


def _require(ok, reason):
    if not ok:
        raise ExperimentIntegrityError(reason)


def _load_tape(source, approval):
    row = source.execute("""SELECT manifest, length(CAST(tape AS BLOB)) FROM replay_experiments WHERE id=?""",
                         (approval.experiment,)).fetchone()
    _require(row and row[1] <= MAX_ARCHIVE_BYTES, "missing or oversized approved replay experiment")
    manifest = json.loads(row[0])
    _require(digest(manifest) == approval.experiment
             and manifest.get("archive") == approval.archive and manifest.get("tape") == approval.tape
             and manifest.get("origin") == "retained_development" and manifest.get("endpoint") == ENDPOINT
             and manifest.get("claim") == "experimental_simulation_only", "changed approved source manifest")
    payload, = source.execute("SELECT tape FROM replay_experiments WHERE id=?", (approval.experiment,)).fetchone()
    body = json.loads(payload)
    _require(digest(body) == approval.tape and body.get("archive") == approval.archive
             and body.get("origin") == "retained_development", "changed approved source tape")
    _require(0 < len(body["ticks"]) <= MAX_TICKS, "retained replay exceeds admission poll bound")
    tape = restore_tape(body)
    market = ZoneInfo("America/New_York")
    bounds = {(tick.session_open, tick.session_close) for tick in tape.ticks}
    for opened, closed in bounds:
        day = opened.astimezone(market).date()
        sessions = equity_sessions(day, day + timedelta(days=1))
        _require(sessions and int(opened.timestamp()) == sessions[0].opened
                 and int(closed.timestamp()) == sessions[0].cuts[-1]
                 and not opened.microsecond and not closed.microsecond
                 and ("equity", day.isoformat()) in approval.dependencies,
                 "retained replay includes an undeclared or off-calendar session")
    arms = tuple(Arm(item["name"], item["strategy"]) for item in manifest["arms"])
    assumptions = ReplayAssumptions(**{key: Decimal(value) if isinstance(value, str) else value
                                      for key, value in manifest["assumptions"].items()})
    return tape, arms, assumptions


def compare_journals(source, fresh, experiment):
    """Compare the same exact source snapshot and rebuilt journal in sequence."""
    declaration = "SELECT manifest,tape FROM replay_experiments WHERE id=?"
    _require(source.execute(declaration, (experiment,)).fetchone()
             == fresh.execute(declaration, (experiment,)).fetchone(), "retained replay source differs from regeneration")
    for table, order, columns in (
        ("replay_steps", "tick", "tick, previous, seal, result"),
        ("replay_evidence", "sequence", "tick, sequence, identity, body, body_hash"),
    ):
        query = f"SELECT {columns} FROM {table} WHERE experiment=? ORDER BY {order}"
        for actual, expected in zip_longest(source.execute(query, (experiment,)),
                                             fresh.execute(query, (experiment,))):
            _require(actual == expected, "retained replay differs from regenerated checkpoints or evidence")


def audit_retained_replay(path, replay_store, experiment, scope, *, approval, after=0, limit=100):
    """Audit a separately pinned retained source without committing research effects."""
    with heavy_worker(path):
        return _audit(path, replay_store, experiment, scope, approval=approval, after=after, limit=limit)


def _audit(path, replay_store, experiment, scope, *, approval, after, limit):
    """Read-only operator audit of an independently pinned retained replay.

    The approval must come from an independently retained operator-controlled
    catalog. Callers must not build it from the replay database being checked.
    """
    if (type(approval) is not ReplayApproval or not all(map(content_id, (approval.experiment, approval.archive,
                                                                       approval.tape)))
            or experiment != approval.experiment or scope != approval.scope or scope not in REGIMES
            or type(limit) is not int or not 1 <= limit <= 100 or not 0 < len(approval.dependencies) <= 6000
            or len(set(approval.dependencies)) != len(approval.dependencies)
            or any(market not in {"equity", "crypto"} or date.fromisoformat(day).isoformat() != day
                   for market, day in approval.dependencies)):
        raise ExperimentIntegrityError("retained replay requires an exact approved experiment and scope")
    if Path(path).samefile(replay_store):
        raise ValueError("experience replay and research must use separate stores")

    with db(path) as c:
        _guard(c, approval.dependencies)
    try:
        with TemporaryDirectory() as tmp, _connection(replay_store) as source:
            tape, arms, assumptions = _load_tape(source, approval)
            regenerated = Path(tmp) / "verification.sqlite"
            run = run_replay(regenerated, tape, arms, assumptions)
            _require(run["id"] == experiment, "executing replay source or inputs differ from approval")
            with _connection(regenerated) as fresh:
                compare_journals(source, fresh, experiment)
            rows = read_evidence(regenerated, experiment, after=after, limit=limit)
    except (KeyError, TypeError, ValueError, ArithmeticError) as error:
        raise ExperimentIntegrityError(f"invalid retained replay: {error}") from None
    with db(path) as c:
        _guard(c, approval.dependencies)
    return rows


def main():
    import argparse
    from replay_catalog import _read

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("research", type=Path)
    parser.add_argument("replay", type=Path)
    parser.add_argument("--approval", type=Path, required=True)
    parser.add_argument("--pin", required=True)
    parser.add_argument("--after", type=int, default=0)
    args = parser.parse_args()
    approval = ReplayApproval.from_dict(_read(args.approval, args.pin, 64 * 1024))
    rows = audit_retained_replay(args.research, args.replay, approval.experiment, approval.scope,
                                 approval=approval, after=args.after)
    print(json.dumps(rows))


if __name__ == "__main__":
    main()
