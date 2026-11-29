"""Independent approval boundary for scheduled experimental quote tapes."""
from dataclasses import dataclass
import errno
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
from zoneinfo import ZoneInfo

from discovery_validation import _guard
from experience_execution import ReplayAssumptions
from experience_tape import TapeCursor, canonical, content_id, restore_tape
from experiment_store import ExperimentIntegrityError, needed
from feature_discovery_panel import PANEL, scope as market_scope
from learning_loop import digest, encode
from market_time import equity_sessions
from paper_store import get
from research_consumers import ResearchRetry

VERSION = "phoenix-replay-catalog/v1"
MAX_TICKS = 1_200
MAX_BYTES = 8 * 1024**2
MAX_CUTS = 24
MAX_SOURCES = 8
NYSE = ZoneInfo("America/New_York")
KINDS = {"synthetic_quotes": "synthetic", "retained_quote_receipts": "retained_development"}
SCOPES = frozenset(("trend_up", "trend_down", "range_quiet", "vol_expansion"))


class ReplayRejected(ValueError):
    """Unapproved or unverifiable experimental source."""


def check(condition, message):
    if not condition:
        raise ReplayRejected(message)


def _read(path, expected, maximum):
    check(content_id(expected), "a separately provisioned source pin is required")
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        if exc.errno in (errno.ENOENT, errno.EACCES, errno.EAGAIN, errno.EINTR, errno.ESTALE):
            raise ResearchRetry("approved replay artifact is temporarily unavailable") from exc
        raise ReplayRejected("approved replay artifact is invalid or inaccessible") from exc
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        check(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= maximum, "invalid replay artifact size or type")
        data = stream.read(maximum + 1)
    check(len(data) <= maximum and sha256(data).hexdigest() == expected, "replay artifact differs from approved bytes")
    try:
        return json.loads(data)
    except ValueError as exc:
        raise ReplayRejected("invalid approved replay JSON") from exc


@dataclass(frozen=True)
class Catalog:
    path: Path
    pin: str

    def entries(self):
        body = _read(self.path, self.pin, 64 * 1024)
        check(isinstance(body, dict) and set(body) == {"version", "entries"} and body["version"] == VERSION
              and isinstance(body["entries"], list) and 0 < len(body["entries"]) <= MAX_SOURCES,
              "invalid replay catalog")
        result = {}
        for item in body["entries"]:
            check(isinstance(item, dict)
                  and set(item) - {"paper_question"} == {"archive", "kind", "tape", "scope", "dependencies", "training_panel",
                                    "later_panel", "assumptions"}
                  and content_id(item["archive"]) and item["archive"] not in result
                  and item["kind"] in KINDS and content_id(item["tape"]) and item["scope"] in SCOPES,
                  "invalid or repeated replay archive approval")
            if "paper_question" in item:
                reference = item["paper_question"]
                check(isinstance(reference, dict) and set(reference) == {"question", "evidence"}
                      and isinstance(reference["question"], str) and 0 < len(reference["question"]) <= 180
                      and isinstance(reference["evidence"], str) and 0 < len(reference["evidence"]) <= 180,
                      "invalid paper research question reference")
            panels = (item["training_panel"], item["later_panel"])
            check(panels == (None, None) or all(content_id(panel) for panel in panels) and panels[0] != panels[1],
                  "discovery needs distinct approved training and later panels")
            deps = item["dependencies"]
            check(isinstance(deps, list) and len(deps) <= 720
                  and all(isinstance(value, list) and len(value) == 2 and value[0] in ("equity", "crypto")
                          and isinstance(value[1], str) and len(value[1]) == 10 for value in deps),
                  "invalid replay dependency declaration")
            try:
                valid_dates = all(datetime.fromisoformat(day).date().isoformat() == day for _, day in deps)
                assumptions = replay_rules(item["assumptions"])
            except (ArithmeticError, TypeError, ValueError) as exc:
                raise ReplayRejected("invalid replay declaration") from exc
            check(valid_dates and len(set(map(tuple, deps))) == len(deps)
                  and canonical(assumptions.__dict__) == item["assumptions"], "noncanonical replay declaration")
            result[item["archive"]] = item
        return result

    def tape(self, c, entry):
        guard(c, entry)
        raw = _read(self.path.parent / (entry["tape"] + ".json"), entry["tape"], MAX_BYTES)
        check(isinstance(raw, dict) and isinstance(raw.get("ticks"), list)
              and 0 < len(raw["ticks"]) <= MAX_TICKS, "replay exceeds the poll budget")
        try:
            tape = restore_tape(raw)
            check(digest(raw) == digest(canonical_tape(tape)), "noncanonical replay tape")
            _eligible_tape(tape, entry)
        except (ArithmeticError, AttributeError, KeyError, TypeError, ValueError) as exc:
            if isinstance(exc, ReplayRejected):
                raise
            raise ReplayRejected("invalid point-in-time quote tape") from exc
        return tape


def canonical_tape(tape):
    from dataclasses import asdict

    return canonical(asdict(tape))


def replay_rules(body):
    check(isinstance(body, dict), "expected full replay assumptions")
    return ReplayAssumptions(**{key: Decimal(value) if isinstance(value, str) else value for key, value in body.items()})


def approval_bytes(body):
    """Canonical bytes for an independent fixture or archive provisioner."""
    return encode(body).encode()


def _eligible_tape(tape, entry):
    origin = KINDS[entry["kind"]]
    check(tape.origin == origin and tape.archive == entry["archive"], "archive provenance differs from approval")
    cursor = TapeCursor(tape)
    declarations = {tuple(dep) for dep in entry["dependencies"]}
    sessions = {}
    quotes = cuts = 0
    quality = "verified" if origin == "retained_development" else "synthetic"
    for tick in tape.ticks:
        frame, _, _ = cursor.step(tick)
        cuts += tick.cut is not None
        quotes += len(frame.quotes)
        # Enriched expressions must be rebuilt from the pinned later panel.
        check(not tick.discovered, "source tape contains unapproved injected discovery results")
        check(all(stamp.quality == quality and tick.session_open <= quote.at <= tick.session_close
                  for quote, stamp in tick.quotes)
              and all(sample.stamp.quality == quality for sample in tick.features),
              "quote or feature origin is not eligible for this tape")
        if origin == "retained_development":
            day = tick.session_open.astimezone(NYSE).date()
            if day not in sessions:
                rows = equity_sessions(day, day + timedelta(days=1))
                check(len(rows) == 1 and ("equity", day.isoformat()) in declarations,
                      "replay session is outside approved development partitions")
                sessions[day] = rows[0].opened, rows[0].cuts[-1]
            check((tick.session_open.timestamp(), tick.session_close.timestamp()) == sessions[day],
                  "replay does not match the actual XNYS session")
    check(quotes > 0 and 0 < cuts <= MAX_CUTS, "replay requires actual quote observations and a bounded decision grid")


def guard(c, entry):
    """Recheck protected periods on the caller's ledger transaction."""
    check(get(c, "state_role") == "research", "replay scheduling requires a private research ledger")
    if "paper_question" in entry:
        from research_outcomes import verify_question_reference

        check(c.execute("SELECT 1 FROM sqlite_schema WHERE name='research_questions'").fetchone()
              and verify_question_reference(c, entry["paper_question"], entry["scope"]),
              "paper question has no independently verified evidence in this scope")
    deps = {tuple(value) for value in entry["dependencies"]}
    if deps:
        try:
            _guard(c, deps)
        except ExperimentIntegrityError:
            raise
        except ValueError as exc:
            raise ReplayRejected(str(exc)) from exc
    synthetic = entry["kind"] == "synthetic_quotes"
    if not synthetic:
        check(bool(deps), "retained sources need approved partitions")
    for field in ("training_panel", "later_panel"):
        identity = entry[field]
        if identity is None:
            continue
        panel = needed(c, PANEL, identity)
        check(digest(panel) == identity, "retained discovery panel identity differs")
        days = {scope: dict(grid) for scope, grid in panel["grids"].items()}
        for symbol, end, _, _, feed, *_ in panel["observations"]:
            market = market_scope(symbol)
            day = days[market].get(end)
            check(day is not None, "feature dependency has no retained grid location")
            check((market, day) in deps, "discovery input has an undeclared development dependency")
            if market == "crypto" and end % 86400 == 0:
                prior = (datetime.fromtimestamp(end, timezone.utc).date() - timedelta(days=1)).isoformat()
                check((market, prior) in deps, "crypto midnight requires both development partitions")
            check(isinstance(feed, str) and feed.startswith("synthetic") == synthetic,
                  "discovery panel origin differs from approved tape")
