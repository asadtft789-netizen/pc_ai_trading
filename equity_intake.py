"""Bounded research-only intake from an independently controlled minute-data inbox."""
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import stat
import time

import pandas as pd

from config import PAPER_EQUITIES
from data_ingestor import require_research_environment
from discovery_validation import _guard
from experiment_store import ExperimentIntegrityError, append, read
from learning_loop import digest
from market_observations import record_observation
from market_time import aggregate_equity_minutes, equity_sessions
from paper_store import db, get, put
from research_jobs import WorkerBusy, heavy_worker

VERSION = "phoenix-equity-minute-batch/v1"
ORIGINAL = "equity_intake_original/v1"
CORRECTION = "equity_intake_correction/v1"
DISPUTED = "equity_intake_dispute/v1"
BATCH = "equity_intake_batch/v1"
STATUS = "equity_intake_status/v1"
CURSOR = "equity_intake_cursor/v1"
BINDING = "equity_intake_binding/v1"
FIELDS = ("open", "high", "low", "close", "volume")
SYMBOLS = PAPER_EQUITIES | {"SPY", "QQQ"}
MAX_BYTES = 1024 * 1024
MAX_ROWS = 2340
MAX_RETRIES = 3
MAX_STORE_BYTES = 128 * 1024**2


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _instant(value):
    _require(isinstance(value, str) and len(value) <= 40, "invalid market timestamp")
    stamp = datetime.fromisoformat(value)
    _require(stamp.utcoffset() is not None, "market timestamp requires an explicit offset")
    return stamp.astimezone(timezone.utc)


def _key(symbol, stamp):
    return symbol + "/" + stamp.isoformat()


def _strict(fields):
    result = dict(fields)
    _require(len(result) == len(fields), "duplicate market input fields")
    return result


def _batch(blob, *, origin, source, sequence, now):
    packet = json.loads(blob, object_pairs_hook=_strict)
    _require(isinstance(packet, dict) and set(packet) == {"version", "origin", "source", "sequence", "session", "rows"}
             and packet["version"] == VERSION and packet["origin"] == origin and packet["source"] == source
             and type(packet["sequence"]) is int and packet["sequence"] == sequence
             and isinstance(packet["rows"], list) and 0 < len(packet["rows"]) <= MAX_ROWS,
             "market batch identity, origin or size differs from configuration")
    day = date.fromisoformat(packet["session"])
    _require(day.isoformat() == packet["session"], "noncanonical market session")
    sessions = equity_sessions(day, day + timedelta(days=1))
    _require(len(sessions) == 1, "market batch needs a regular XNYS session")
    session = sessions[0]
    windows = [(datetime.fromtimestamp(start, timezone.utc), datetime.fromtimestamp(end, timezone.utc))
               for start, end in zip((session.opened, *session.cuts), session.cuts)]
    rows, affected = {}, set()
    for row in packet["rows"]:
        _require(isinstance(row, dict) and set(row) == {*FIELDS, "symbol", "start", "event_at", "available_at",
                                                        "acquired_at", "receipt"}
                 and row["symbol"] in SYMBOLS and isinstance(row["receipt"], str)
                 and bool(re.fullmatch(r"[0-9a-f]{64}", row["receipt"])), "invalid minute source receipt")
        start, event, available, acquire = (_instant(row[name]) for name in ("start", "event_at", "available_at", "acquired_at"))
        _require(start.second == start.microsecond == 0 and event == start + timedelta(minutes=1)
                 and event <= available <= acquire <= now, "invalid minute or market receipt chronology")
        window = next((window for window in windows if window[0] <= start < window[1]), None)
        _require(window is not None, "minute outside the approved XNYS session")
        key = _key(row["symbol"], start)
        _require(key not in rows, "duplicate minute in market batch")
        o, h, l, close, v = (row[name] for name in FIELDS)
        _require(all(type(value) in (int, float) and 0 <= value <= 10**15 and math.isfinite(value)
                     for value in (o, h, l, close, v))
                 and 0 < l <= min(o, close) <= max(o, close) <= h, "invalid market OHLCV")
        rows[key] = row
        affected.add((row["symbol"], *window))
    return day.isoformat(), rows, affected


class EquityInbox:
    def __init__(self, root, owner, source, *, synthetic=False):
        _require(type(owner) is int and owner >= 0 and (synthetic or owner != os.geteuid())
                 and isinstance(source, str) and bool(re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,63}", source)),
                 "equity intake requires an independent collector UID and bounded source identity")
        self.root, self.owner, self.source = Path(root), owner, source
        self.origin = "synthetic" if synthetic else "authorized_equity"

    def _read(self, sequence):
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        descriptor = os.open(self.root, flags | os.O_DIRECTORY)
        try:
            info = os.fstat(descriptor)
            _require(info.st_uid == self.owner and not info.st_mode & 0o022, "unsafe equity inbox ownership or access")
            try:
                child = os.open(f"{sequence:016d}.json", flags, dir_fd=descriptor)
            except FileNotFoundError:
                return None
            with os.fdopen(child, "rb") as stream:
                info = os.fstat(stream.fileno())
                _require(stat.S_ISREG(info.st_mode) and info.st_uid == self.owner and not info.st_mode & 0o022
                         and info.st_nlink == 1 and 0 < info.st_size <= MAX_BYTES, "unsafe equity batch artifact")
                blob = stream.read(MAX_BYTES + 1)
            _require(len(blob) <= MAX_BYTES, "equity batch exceeds byte budget")
            return blob
        finally:
            os.close(descriptor)

    def _accept(self, c, sequence, blob, now, *, verified_source_clock=False):
        day, rows, affected = _batch(blob, origin=self.origin, source=self.source, sequence=sequence, now=now)
        _guard(c, (("equity", day),))
        append(c, BINDING, "equity", {"source": self.source, "origin": self.origin})
        versions = []
        for key, raw in rows.items():
            previous = read(c, ORIGINAL, key)
            if previous is None:
                append(c, ORIGINAL, key, raw)
            elif previous != raw:
                identity = digest([key, raw])
                append(c, CORRECTION, identity, {"key": key, "original": digest(previous), "revision": raw})
                append(c, DISPUTED, key, {"original": digest(previous)})
                versions.append(identity)
        complete = 0
        for symbol, start, end in sorted(affected):
            minutes = [start + timedelta(minutes=minute) for minute in range(int((end - start).total_seconds()) // 60)]
            keys = [_key(symbol, minute) for minute in minutes]
            if any(read(c, DISPUTED, key) is not None for key in keys):
                c.execute("""INSERT INTO bar_quarantine(symbol,t,reason,detected_at)
                    SELECT symbol,t,'equity_minute_revision_requires_review',? FROM bars WHERE symbol=? AND t=?
                    ON CONFLICT DO NOTHING""", (now.isoformat(), symbol, end.isoformat()))
                continue
            original = [read(c, ORIGINAL, key) for key in keys]
            if any(item is None for item in original):
                continue
            index = pd.MultiIndex.from_arrays([[symbol] * len(minutes), minutes], names=["symbol", "timestamp"])
            raw = pd.DataFrame([{name: item[name] for name in FIELDS} for item in original], index=index)
            frame = aggregate_equity_minutes(raw, now)
            for (_, completed), row in frame.iterrows():
                # Distributed intake independently reconstructs the collector's receipt
                # clock. Its later research intake time stays on the BATCH receipt.
                received = max(_instant(item["acquired_at"]) for item in original) if verified_source_clock else now
                record_observation(c, symbol, completed.isoformat(), dict(
                    row, feed=self.origin + "/" + self.source, received_at=received.isoformat()))
                complete += 1
        append(c, BATCH, str(sequence), {"sha256": sha256(blob).hexdigest(), "session": day,
                                         "source": self.source, "acquired_by_research_at": now.isoformat(),
                                         "minutes": list(rows), "corrections": versions})
        put(c, CURSOR, sequence)
        return {"state": "accepted", "sequence": sequence, "minutes": len(rows), "intervals": complete,
                "incomplete_or_disputed": len(affected) - complete, "corrections": len(versions)}

    def poll(self, path, admission, *, clock=time.time):
        require_research_environment()
        if not admission.eligible():
            return {"state": "waiting", "reason": "resource_admission"}
        path = Path(path)
        size = 0
        for part in (path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-journal")):
            try:
                size += part.stat().st_size
            except FileNotFoundError:
                continue
        if size >= MAX_STORE_BYTES:
            return {"state": "waiting", "reason": "intake_store_budget"}
        at = clock()
        try:
            with heavy_worker(path), db(path, True) as c:
                _require(get(c, "state_role") == "research", "equity intake requires private research state")
                previous = json.loads(get(c, STATUS, "{}"))
                if previous.get("attempts", 0) >= MAX_RETRIES:
                    return previous
                if previous.get("next_at", 0) > at:
                    return {"state": "waiting", "reason": "intake_rate_limit"}
                sequence = int(get(c, CURSOR, 0)) + 1
                c.execute("SAVEPOINT equity_batch_intake")
                try:
                    blob = self._read(sequence)
                    status = (self._accept(c, sequence, blob, datetime.fromtimestamp(at, timezone.utc))
                              if blob is not None else {"state": "waiting", "reason": "awaiting_collector"})
                except ExperimentIntegrityError:
                    raise
                except (ValueError, KeyError, TypeError, OSError, OverflowError, RecursionError) as exc:
                    c.execute("ROLLBACK TO equity_batch_intake")
                    attempts = previous.get("attempts", 0) + 1
                    status = {"state": "blocked" if attempts == MAX_RETRIES else "retry_wait", "sequence": sequence,
                              "reason": type(exc).__name__, "attempts": attempts, "next_at": at + 60 * 2**(attempts-1)}
                else:
                    status["next_at"] = at + 60
                c.execute("RELEASE equity_batch_intake")
                put(c, STATUS, json.dumps(status))
                return status
        except WorkerBusy:
            return {"state": "waiting", "reason": "worker_busy"}


def configured():
    values = [os.getenv("PHOENIX_EQUITY_" + suffix) for suffix in ("INBOX", "COLLECTOR_UID", "SOURCE")]
    if not any(values):
        return None
    _require(all(values) and Path(values[0]).is_absolute(), "incomplete approved equity inbox configuration")
    return EquityInbox(values[0], int(values[1]), values[2])
