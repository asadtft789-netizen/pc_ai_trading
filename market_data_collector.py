"""Collect attributed equity data into a collector-owned journal and immutable inbox."""
import argparse
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import fcntl
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import time
from zoneinfo import ZoneInfo
from uuid import uuid4

from collector_alpaca import (MAX_RESPONSE, AlpacaData, AlpacaHTTPS, FeedError, Receipt, Response,
                              credentials, decode, encode, instant, strict, utc_now)
from config import PAPER_EQUITIES
from equity_intake import MAX_BYTES, VERSION
from market_time import equity_sessions

SYMBOLS = tuple(sorted(PAPER_EQUITIES | {"SPY", "QQQ"}))
QUOTE_VERSION = "phoenix-collector-quote-poll/v1"
STATUS_VERSION = "phoenix-market-collector-status/v1"
CALENDAR_VERSION = "phoenix-collector-development-dates/v1"
JOURNAL_VERSION = "phoenix-market-collector-journal/v1"
NEW_YORK = ZoneInfo("America/New_York")
QUOTE_SECONDS, QUOTE_MAX_AGE = 5, 10
BAR_SECONDS, BAR_DELAY, FINAL_DELAY = 60, 15, 600
BAR_CHUNK, BAR_OVERLAP, CATCHUP_DAYS = 15 * 60, 3 * 60, 7
DATABASE_BYTES, INBOX_BYTES, INBOX_COUNT = 96 * 1024**2, 64 * 1024**2, 12000
WORK_SPACE = 2 * 1024**2
MIN_FREE_BYTES = 256 * 1024**2
MAX_VINTAGES = 8
HOT_DAYS = 3

SCHEMA = """
CREATE TABLE IF NOT EXISTS journal_state(key TEXT PRIMARY KEY, body BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS payloads(hash TEXT PRIMARY KEY, bytes BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS receipts(
    id TEXT PRIMARY KEY, lane TEXT NOT NULL, payload TEXT NOT NULL REFERENCES payloads(hash),
    acquired TEXT NOT NULL, envelope BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS observations(
    sequence INTEGER PRIMARY KEY AUTOINCREMENT, lane TEXT NOT NULL, symbol TEXT NOT NULL, event INTEGER NOT NULL,
    hash TEXT NOT NULL, fields BLOB NOT NULL, receipt TEXT NOT NULL REFERENCES receipts(id),
    selector BLOB NOT NULL, revision_of INTEGER REFERENCES observations(sequence),
    UNIQUE(lane,symbol,event,hash));
CREATE INDEX IF NOT EXISTS observation_receipt ON observations(receipt);
CREATE INDEX IF NOT EXISTS observation_revision ON observations(revision_of);
CREATE TABLE IF NOT EXISTS quote_polls(
    receipt TEXT PRIMARY KEY REFERENCES receipts(id));
CREATE TABLE IF NOT EXISTS quote_members(
    poll TEXT NOT NULL REFERENCES quote_polls(receipt) ON DELETE CASCADE,
    symbol TEXT NOT NULL, observation INTEGER NOT NULL REFERENCES observations(sequence),
    quality TEXT NOT NULL, PRIMARY KEY(poll,symbol));
CREATE INDEX IF NOT EXISTS quote_members_observation ON quote_members(observation);
CREATE TABLE IF NOT EXISTS outbox(
    sequence INTEGER PRIMARY KEY, hash TEXT NOT NULL, packet BLOB NOT NULL,
    published INTEGER NOT NULL DEFAULT 0 CHECK(published IN (0,1)));
CREATE INDEX IF NOT EXISTS pending_outbox ON outbox(sequence) WHERE published=0;
CREATE TABLE IF NOT EXISTS published_bars(sequence INTEGER PRIMARY KEY REFERENCES observations(sequence));
"""


def _hash(blob):
    return sha256(blob).hexdigest()


def _utc(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc)


def _instant(value):
    moment = datetime.fromisoformat(value)
    if moment.utcoffset() is None:
        raise ValueError("explicit collector clock required")
    return moment.astimezone(timezone.utc)


def _regular(day):
    sessions = equity_sessions(day, day + timedelta(days=1))
    return sessions[0] if sessions else None


def _in_session(session, event):
    return session.opened * 10**9 <= event.value <= session.cuts[-1] * 10**9


def _quote_quality(fields, event_ns, poll_ns, latest, versions):
    if versions > 1:
        return "disputed"
    if event_ns < latest:
        return "reordered"
    if event_ns < poll_ns - QUOTE_MAX_AGE * 10**9:
        return "stale"
    if not (0 < Decimal(fields["bid"]) <= Decimal(fields["ask"]) and fields["bid_size"] and fields["ask_size"]):
        return "invalid_sides"
    return "observed"


def _directory(path, private):
    fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    info = os.fstat(fd)
    if info.st_uid != os.geteuid() or info.st_mode & (0o077 if private else 0o022):
        os.close(fd)
        raise ValueError("collector directory ownership or permissions are unsafe")
    return fd


@contextmanager
def _exclusive(fd):
    flags = os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(".writer.lock", flags, 0o600, dir_fd=fd), "wb") as lock:
        info = os.fstat(lock.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or info.st_mode & 0o077):
            raise ValueError("unsafe collector writer lock")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def _read_at(fd, name, limit, owner):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(name, flags, dir_fd=fd), "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != owner
                or info.st_mode & 0o022 or not 0 < info.st_size <= limit):
            raise ValueError("collector publication ownership or size is unsafe")
        blob = stream.read(limit + 1)
        if len(blob) > limit:
            raise ValueError("collector publication exceeds its byte limit")
        return blob


def read_publication(inbox, owner, kind):
    """Read the proposed quote poll or health interface under a pinned UID."""
    name, version = {"quotes": ("quote-poll.json", QUOTE_VERSION),
                     "status": ("collector-status.json", STATUS_VERSION)}[kind]
    fd = os.open(inbox, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    try:
        info = os.fstat(fd)
        if info.st_uid != owner or info.st_mode & 0o022:
            raise ValueError("unsafe collector inbox owner")
        packet = json.loads(_read_at(fd, name, MAX_BYTES, owner), object_pairs_hook=strict)
        if not isinstance(packet, dict) or packet.get("version") != version:
            raise ValueError("unexpected collector publication version")
        return packet
    finally:
        os.close(fd)


def development_days(path, expected):
    """Accept a bounded independently pinned operator calendar. Absent approval publishes no bars."""
    if path is None and expected is None:
        return frozenset()
    if not path or not expected or not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise ValueError("both development calendar and independent digest are required")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o022 or not 0 < info.st_size <= 8192:
            raise ValueError("unsafe development calendar")
        data = stream.read(8193)
    if _hash(data) != expected:
        raise ValueError("development calendar pin mismatch")
    obj = json.loads(data, object_pairs_hook=strict)
    if (not isinstance(obj, dict) or set(obj) != {"version", "dates"} or obj["version"] != CALENDAR_VERSION
            or not isinstance(obj["dates"], list) or len(obj["dates"]) > 366):
        raise ValueError("invalid development calendar")
    days = [date.fromisoformat(day) for day in obj["dates"]]
    if [day.isoformat() for day in days] != sorted(set(obj["dates"])):
        raise ValueError("development dates must be unique, canonical and ordered")
    return frozenset(days)


def _get(c, key, default=None):
    row = c.execute("SELECT body FROM journal_state WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else default


def _put(c, key, body):
    c.execute("""INSERT INTO journal_state VALUES(?,?)
        ON CONFLICT(key) DO UPDATE SET body=excluded.body""", (key, encode(body)))


def _publish(fd, directory, name, blob, *, immutable):
    try:
        previous = _read_at(fd, name, MAX_BYTES, os.geteuid())
    except FileNotFoundError:
        previous = None
    if previous == blob:
        if immutable:
            os.fsync(fd)
        return
    if previous is not None and immutable:
        raise ValueError("existing immutable inbox file disagrees with its journal")
    path = None
    try:
        with tempfile.NamedTemporaryFile(prefix=".collector-", dir=directory, delete=False) as stream:
            path = Path(stream.name)
            stream.write(blob)
            stream.flush()
            os.fchmod(stream.fileno(), 0o440)
            os.fsync(stream.fileno())
        # Exclusive collector fence and directory ownership prevent competing writers.
        os.rename(path.name, name, src_dir_fd=fd, dst_dir_fd=fd)
        os.fsync(fd)
    finally:
        if path is not None:
            path.unlink(missing_ok=True)


class Collector:
    def __init__(self, journal, inbox, provider, approved=(), *, synthetic=False,
                 database_bytes=DATABASE_BYTES, inbox_bytes=INBOX_BYTES):
        self.journal, self.inbox = Path(journal), Path(inbox)
        self.provider, self.approved = provider, frozenset(approved)
        self.origin = "synthetic" if synthetic else "authorized_equity"
        self.source = "alpaca-" + provider.feed + "-raw-v1"
        self.database_bytes, self.inbox_bytes = database_bytes, inbox_bytes
        self.last_status = None

    @contextmanager
    def open(self):
        if (self.inbox.resolve() == self.journal.parent.resolve()
                or self.inbox.resolve() in self.journal.resolve().parents):
            raise ValueError("collector journal must stay outside the reader inbox")
        state = _directory(self.journal.parent, True)
        try:
            fd = _directory(self.inbox, False)
            try:
                with _exclusive(state), _exclusive(fd):
                    yield from self._open_database(fd)
            finally:
                os.close(fd)
        finally:
            os.close(state)

    def _open_database(self, fd):
        db_file = self.journal
        descriptor = os.open(db_file, os.O_CREAT | os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise ValueError("collector database must be a private regular file")
        finally:
            os.close(descriptor)
        with closing(sqlite3.connect(db_file.absolute().as_uri() + "?mode=rw", uri=True, timeout=0)) as c:
            c.row_factory = sqlite3.Row
            tables = {row[0] for row in c.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
            if tables and "journal_state" not in tables:
                raise ValueError("existing file is not a collector journal")
            for pragma in ("foreign_keys=ON", "trusted_schema=OFF", "journal_mode=DELETE", "synchronous=FULL",
                           "cache_size=-2048", "temp_store=FILE"):
                c.execute("PRAGMA " + pragma)
            page_size = c.execute("PRAGMA page_size").fetchone()[0]
            if c.execute(f"PRAGMA max_page_count={self.database_bytes // page_size}").fetchone()[0] * page_size > self.database_bytes:
                raise FeedError("journal_size_limit")
            c.executescript(SCHEMA)
            with c:
                prior = _get(c, "binding")
                self.generation = prior["generation"] if prior else uuid4().hex
                info = dict(version=JOURNAL_VERSION, origin=self.origin, source=self.source, symbols=list(SYMBOLS),
                            generation=self.generation)
                if prior is not None and prior != info:
                    raise ValueError("collector journal feed or origin cannot change")
                if any(seq > _get(c, "inbox_sequence", 0) for seq, _ in self._inbox_packets()):
                    raise ValueError("inbox is ahead of its collector journal")
                _put(c, "binding", info)
            _publish(fd, self.inbox, "collector-identity.json", encode(info), immutable=True)
            self._clean_archived_packets(c, fd)
            # Remove only interrupted, unpublished temporary files owned by this writer.
            for name in self.inbox.glob(".collector-*"):
                if name.is_file() and not name.is_symlink() and name.stat().st_uid == os.geteuid():
                    name.unlink()
            yield c, fd

    def _inbox_packets(self):
        for path in self.inbox.iterdir():
            if re.fullmatch(r"[0-9]{16}\.json", path.name):
                yield int(path.stem), path.name

    def _clean_archived_packets(self, c, fd):
        through = _get(c, "inbox_pruned_through", 0)
        if through:
            for seq, name in self._inbox_packets():
                if seq <= through:
                    os.unlink(name, dir_fd=fd)
            os.fsync(fd)

    def _retain(self, c, receipt):
        body = receipt.response.body
        with c:
            c.execute("INSERT INTO payloads VALUES(?,?) ON CONFLICT DO NOTHING", (_hash(body), body))
            c.execute("INSERT INTO receipts VALUES(?,?,?,?,?) ON CONFLICT DO NOTHING",
                      (receipt.identity, receipt.lane, _hash(body), receipt.acquired_at.isoformat(timespec="microseconds"),
                       encode(receipt.envelope)))

    def _space(self, c, fd):
        page_size = c.execute("PRAGMA page_size").fetchone()[0]
        pages = c.execute("PRAGMA page_count").fetchone()[0] - c.execute("PRAGMA freelist_count").fetchone()[0]
        if pages * page_size + WORK_SPACE > self.database_bytes:
            raise FeedError("journal_size_limit")
        if any(stats.f_bavail * stats.f_frsize < MIN_FREE_BYTES
               for stats in (os.statvfs(self.journal.parent), os.fstatvfs(fd))):
            raise FeedError("filesystem_headroom")

    def _fact(self, c, receipt, symbol, event, fields, selector):
        value = encode(fields)
        payload = _hash(value)
        existing = c.execute("SELECT sequence,hash FROM observations WHERE lane=? AND symbol=? AND event=? ORDER BY sequence",
                             (receipt.lane, symbol, event.value)).fetchall()
        if payload not in {row["hash"] for row in existing}:
            if len(existing) == MAX_VINTAGES:
                raise FeedError("observation_revision_limit")
            c.execute("""INSERT INTO observations(lane,symbol,event,hash,fields,receipt,selector,revision_of)
                VALUES(?,?,?,?,?,?,?,?)""", (receipt.lane, symbol, event.value, payload, value,
                                           receipt.identity, encode(selector),
                                           existing[0]["sequence"] if existing else None))
        row = c.execute("""SELECT o.*,r.envelope,r.payload FROM observations o JOIN receipts r ON r.id=o.receipt
            WHERE o.lane=? AND o.symbol=? AND o.event=? AND o.hash=?""",
                        (receipt.lane, symbol, event.value, payload)).fetchone()
        return row

    def _stage_bars(self, c, day, rows):
        # The inbox v1 contract permits one version of a minute per packet.
        while rows:
            size = _get(c, "inbox_bytes", 0)
            seq = _get(c, "inbox_sequence", 0) + 1
            packet = encode(dict(version=VERSION, origin=self.origin, source=self.source,
                                 sequence=seq, session=day.isoformat(), rows=rows.pop(0)))
            if (seq - _get(c, "inbox_pruned_through", 0) > INBOX_COUNT
                    or len(packet) > MAX_BYTES or size + len(packet) > self.inbox_bytes):
                raise FeedError("inbox_size_limit")
            c.execute("INSERT INTO outbox(sequence,hash,packet) VALUES(?,?,?)", (seq, _hash(packet), packet))
            _put(c, "inbox_sequence", seq)
            _put(c, "inbox_bytes", size + len(packet))

    def _bars(self, c, day, rows, first, stop, advance):
        coverage = {s: set() for s in SYMBOLS}
        packets = []
        with c:
            for receipt, symbol, event, fields, selector in sorted(rows, key=lambda item: (item[2], item[1])):
                coverage[symbol].add(event.value)
                self._fact(c, receipt, symbol, event, fields, selector)
            if day in self.approved:
                for symbol, events in coverage.items():
                    for event in sorted(events):
                        versions = c.execute("""SELECT o.sequence,o.fields,r.envelope,r.payload
                            FROM observations o JOIN receipts r ON r.id=o.receipt
                            WHERE o.lane='bars' AND o.symbol=? AND o.event=?
                            AND NOT EXISTS(SELECT 1 FROM published_bars p WHERE p.sequence=o.sequence)
                            ORDER BY o.sequence""", (symbol, event)).fetchall()
                        for index, retained in enumerate(versions):
                            if index == len(packets):
                                packets.append([])
                            arrival = json.loads(retained["envelope"])["acquired_at"]
                            fields = json.loads(retained["fields"])
                            start = _utc(event // 10**9)
                            packets[index].append(dict(fields, symbol=symbol, start=start.isoformat(),
                                                       event_at=(start + timedelta(minutes=1)).isoformat(),
                                                       available_at=arrival, acquired_at=arrival, receipt=retained["payload"]))
                            c.execute("INSERT INTO published_bars VALUES(?)", (retained["sequence"],))
            self._stage_bars(c, day, packets)
            if advance is not None:
                gap = advance.pop("gap", None)
                if gap:
                    _put(c, "catchup_gap", gap)
                _put(c, "bar_cursor", advance)
        missing = {s: (stop - first) // 60 - len(times) for s, times in coverage.items()}
        return {"state": "incomplete" if any(missing.values()) else "observed",
                "session": day.isoformat(), "window_start": _utc(first).isoformat(),
                "window_stop": _utc(stop).isoformat(), "missing_minutes": missing,
                "publication_approved": day in self.approved}

    def _quotes(self, c, rows, receipt, day):
        records = {}
        session = _regular(day)
        with c:
            for origin, symbol, event, fields, selector in rows:
                if not _in_session(session, event):
                    records[symbol] = {"quality": "outside_session", "event_at": event.isoformat()}
                    continue
                retained = self._fact(c, origin, symbol, event, fields, selector)
                latest = c.execute("""SELECT max(event) FROM observations WHERE lane='quotes' AND symbol=?""",
                                   (symbol,)).fetchone()[0]
                versions = c.execute("""SELECT count(*) FROM observations WHERE lane='quotes' AND symbol=? AND event=?""",
                                     (symbol, event.value)).fetchone()[0]
                quality = _quote_quality(fields, event.value, instant(receipt.acquired_at.isoformat()).value,
                                         latest, versions)
                records[symbol] = dict(fields, quality=quality, event_at=event.isoformat(),
                                       source=f"{self.source}/{self.generation}/{symbol}", sequence=retained["sequence"],
                                       acquired_at=json.loads(retained["envelope"])["acquired_at"],
                                       receipt=retained["receipt"], payload_sha256=retained["payload"],
                                       observation_sha256=retained["hash"], revision_of=retained["revision_of"])
            packet = dict(version=QUOTE_VERSION, origin=self.origin, source=self.source, session=day.isoformat(),
                          generation=self.generation,
                          poll_at=receipt.acquired_at.isoformat(), poll_receipt=receipt.identity,
                          quotes={s: records.get(s, {"quality":"missing"}) for s in SYMBOLS})
            if c.execute("INSERT INTO quote_polls VALUES(?) ON CONFLICT DO NOTHING", (receipt.identity,)).rowcount:
                c.executemany("INSERT INTO quote_members VALUES(?,?,?,?)",
                              ((receipt.identity, s, item["sequence"], item["quality"])
                               for s, item in records.items() if "sequence" in item))
            _put(c, "quote_projection", packet)
        quality = {symbol: item["quality"] for symbol, item in packet["quotes"].items()}
        return {"state": "observed" if all(q == "observed" for q in quality.values()) else "incomplete",
                "quality": quality, "poll_at": packet["poll_at"]}

    def _empty_quotes(self, c, day, at, reason):
        packet = dict(version=QUOTE_VERSION, origin=self.origin, source=self.source, session=day.isoformat(),
                      generation=self.generation,
                      poll_at=at.isoformat(), poll_receipt=None, quotes={s: {"quality": reason} for s in SYMBOLS})
        with c:
            _put(c, "quote_projection", packet)

    def flush(self, c, fd):
        row = c.execute("SELECT * FROM outbox WHERE published=0 ORDER BY sequence LIMIT 1").fetchone()
        if row:
            blob, seq = bytes(row["packet"]), row["sequence"]
            if _hash(blob) != row["hash"]:
                raise ValueError("collector outbox digest mismatch")
            _publish(fd, self.inbox, f"{seq:016d}.json", blob, immutable=True)
            with c:
                c.execute("UPDATE outbox SET published=1 WHERE sequence=?", (seq,))
        packet = _get(c, "quote_projection")
        if packet:
            _publish(fd, self.inbox, "quote-poll.json", encode(packet), immutable=False)
        return row is not None

    def _fetch(self, c, lane, at, callback, *, probe=False, **window):
        previous = _get(c, lane, {})
        if not probe and (previous.get("state") == "entitlement_denied"
                          or previous.get("next_at", 0) > at.timestamp()):
            return previous
        try:
            rows, receipt = self.provider.fetch(lane, SYMBOLS, lambda value: self._retain(c, value), **window)
            status = callback(rows, receipt)
        except FeedError as error:
            attempts = min(previous.get("attempts", 0) + 1, 4)
            wait = max(error.wait, 300 if attempts == 4 else 10 * 2**(attempts - 1))
            status = {"state": error.reason, "attempts": attempts,
                      "next_at": self.provider.clock().timestamp() + wait}
            if lane == "quotes":
                self._empty_quotes(c, at.astimezone(NEW_YORK).date(), self.provider.clock(), "unavailable")
        else:
            status["next_at"] = self._next_poll(lane, receipt.acquired_at.timestamp())
        with c:
            _put(c, lane, status)
        return status

    def _next_poll(self, lane, acquired):
        return acquired + (QUOTE_SECONDS if lane == "quotes" else BAR_SECONDS)

    def _window(self, c, at, today):
        cursor = _get(c, "bar_cursor")
        day = date.fromisoformat(cursor["session"]) if cursor else today
        gap = None
        if (today - day).days > CATCHUP_DAYS:
            old = _regular(day)
            if cursor["stage"] != "final" or cursor["next"] != old.cuts[-1]:
                gap = {"state": "catchup_window_exceeded", "prior_cursor": cursor, "resumed_session": today.isoformat(),
                       "recorded_at": at.isoformat()}
            cursor, day = None, today
        if day > today:
            return None, {"state": "market_closed"}
        session = _regular(day)
        if session is None:
            return None, {"state": "market_closed"}
        start, close = session.opened, session.cuts[-1]
        stage, next_minute = (cursor["stage"], cursor["next"]) if cursor else ("initial", start)
        final_after = close + FINAL_DELAY
        upper = min(close, int((at.timestamp() - BAR_DELAY) // 60) * 60)
        if stage == "initial" and next_minute == close and at.timestamp() >= final_after:
            stage, next_minute = "final", start
        if stage == "final" and next_minute == close:
            sessions = equity_sessions(day + timedelta(days=1), today + timedelta(days=1))
            if not sessions:
                return None, {"state": "market_closed", "session": day.isoformat()}
            next_session = sessions[0]
            day = date.fromisoformat(next_session.label)
            start, close = next_session.opened, next_session.cuts[-1]
            # The old session capped upper at its close. Recompute for the new day.
            upper = min(close, int((at.timestamp() - BAR_DELAY) // 60) * 60)
            stage, next_minute = "initial", start
        if upper <= next_minute:
            return None, {"state": "awaiting_completed_minute", "session": day.isoformat()}
        first = max(start, next_minute - BAR_OVERLAP) if stage == "initial" else next_minute
        stop = min(upper, next_minute + BAR_CHUNK)
        return (day, first, stop, dict(session=day.isoformat(), stage=stage, next=stop, gap=gap)), None

    def tick(self, c, fd):
        if self.flush(c, fd):
            return self._status(c, fd, "publishing")
        self._space(c, fd)
        at = self.provider.clock()
        today = at.astimezone(NEW_YORK).date()
        session = _regular(today)
        if session and session.opened <= at.timestamp() < session.cuts[-1]:
            quotes = self._fetch(c, "quotes", at,
                                 lambda rows, receipt: self._quotes(c, rows, receipt, today))
            if quotes["state"] not in ("observed", "incomplete"):
                prior = _get(c, "quote_projection")
                if not prior or any(item["quality"] != "unavailable" for item in prior["quotes"].values()):
                    self._empty_quotes(c, today, at, "unavailable")
        else:
            quotes = {"state": "market_closed"}
            prior = _get(c, "quote_projection")
            if not prior or prior["poll_receipt"] or prior["session"] != today.isoformat():
                self._empty_quotes(c, today, at, "market_closed")
        self.flush(c, fd)
        window, bars = self._window(c, at, today)
        if window:
            day, first, stop, advance = window
            bars = self._fetch(c, "bars", at, lambda rows, _: self._bars(c, day, rows, first, stop, advance),
                               first=_utc(first), stop=_utc(stop))
        self.flush(c, fd)
        return self._status(c, fd, "collecting", quotes=quotes, bars=bars,
                            catchup_gap=_get(c, "catchup_gap"))

    def _status(self, c, fd, state, **fields):
        body = dict(version=STATUS_VERSION, origin=self.origin, source=self.source, state=state,
                    generation=self.generation, **fields)
        now = self.provider.clock()
        status = dict(body, at=now.isoformat())
        if not self.last_status or self.last_status[0] != body or (now - self.last_status[1]).total_seconds() >= 30:
            _publish(fd, self.inbox, "collector-status.json", encode(status), immutable=False)
            self.last_status = body, now
        return status

    def probe(self, c, fd, day, minute):
        session = _regular(day)
        if (session is None or minute % 60 or not session.opened <= minute < session.cuts[-1]
                or minute + 60 > self.provider.clock().timestamp()):
            raise ValueError("probe requires one completed regular-session UTC minute")
        self._space(c, fd)
        at = self.provider.clock()

        def result(rows, receipt):
            cohort = {row[1] for row in rows
                      if receipt.lane == "bars" or (receipt.acquired_at - row[2]).total_seconds() <= QUOTE_MAX_AGE
                      and 0 < Decimal(row[3]["bid"]) <= Decimal(row[3]["ask"])
                      and row[3]["bid_size"] and row[3]["ask_size"]}
            return {"state": "observed" if cohort == set(SYMBOLS) else "stale_or_incomplete",
                    "symbols": sorted(cohort), "receipt": receipt.identity,
                    "acquired_at": receipt.acquired_at.isoformat()}

        bars = self._fetch(c, "bars", at, result, probe=True, first=_utc(minute), stop=_utc(minute + 60))
        quotes = self._fetch(c, "quotes", self.provider.clock(), result, probe=True)
        return self._status(c, fd, "probe_complete", bars=bars, quotes=quotes)

    def reconcile(self, c, fd, day, minute):
        """Review one bounded, closed request window using today's actual acquisitions."""
        session = _regular(day)
        if session is None or minute % 60 or not session.opened <= minute < session.cuts[-1]:
            raise ValueError("reconciliation requires a regular-session UTC minute")
        stop = min(minute + BAR_CHUNK, session.cuts[-1])
        at = self.provider.clock()
        if stop > at.timestamp():
            raise ValueError("reconciliation window is still forming")
        if self.flush(c, fd):
            return self._status(c, fd, "publishing")
        self._space(c, fd)
        result = self._fetch(c, "bars", at, lambda rows, _: self._bars(c, day, rows, minute, stop, None),
                             first=_utc(minute), stop=_utc(stop))
        self.flush(c, fd)
        return self._status(c, fd, "reconcile", bars=result)

    def reclaim(self, c, fd, snapshot, pin, cutoff, acknowledged):
        """Only reclaim old, independently archived bytes and acknowledged inbox paths."""
        cutoff = cutoff.astimezone(timezone.utc)
        if cutoff > self.provider.clock() - timedelta(days=HOT_DAYS):
            raise ValueError("reclaim cutoff must retain the minimum hot history")
        floor = _get(c, "inbox_pruned_through", 0)
        if not floor <= acknowledged <= _get(c, "inbox_sequence", 0):
            raise ValueError("invalid independently confirmed inbox cursor")
        archive = Path(snapshot).resolve(strict=True)
        if archive == self.journal.resolve():
            raise ValueError("reclaim requires a separate sealed snapshot")
        verify_journal(archive, pin)
        c.execute("ATTACH DATABASE ? AS archived", (archive.as_uri() + "?mode=ro&immutable=1",))
        before = cutoff.isoformat(timespec="microseconds")
        try:
            if c.execute("SELECT body FROM archived.journal_state WHERE key='binding'").fetchone()[0] != encode(_get(c, "binding")):
                raise ValueError("reclaim snapshot belongs to a different collector generation")
            with c:
                if c.execute("""SELECT 1 FROM main.outbox o
                    WHERE sequence<=? AND (published=0 OR NOT EXISTS(SELECT 1 FROM archived.outbox a
                      WHERE a.sequence=o.sequence AND a.hash=o.hash AND a.packet=o.packet AND a.published=1))""",
                             (acknowledged,)).fetchone():
                    raise ValueError("snapshot does not cover the acknowledged inbox prefix")
                removed = c.execute("DELETE FROM main.outbox WHERE sequence<=?", (acknowledged,)).rowcount
                _put(c, "inbox_pruned_through", acknowledged)
                remaining = c.execute("SELECT coalesce(sum(length(packet)),0) FROM main.outbox").fetchone()[0]
                _put(c, "inbox_bytes", remaining)
                polls = c.execute("""DELETE FROM main.quote_polls WHERE receipt IN (
                    SELECT m.id FROM main.receipts m JOIN archived.receipts a ON a.id=m.id AND a.envelope=m.envelope
                    JOIN archived.quote_polls q ON q.receipt=m.id WHERE m.lane='quotes' AND m.acquired<?
                    AND NOT EXISTS(SELECT 1 FROM main.quote_members p WHERE p.poll=m.id AND
                      NOT EXISTS(SELECT 1 FROM archived.quote_members b WHERE b.poll=p.poll AND b.symbol=p.symbol
                                 AND b.observation=p.observation AND b.quality=p.quality)))""", (before,)).rowcount
                observations = c.execute("""DELETE FROM main.observations AS m WHERE lane='quotes'
                    AND EXISTS(SELECT 1 FROM main.receipts r WHERE r.id=m.receipt AND r.acquired<?)
                    AND NOT EXISTS(SELECT 1 FROM main.quote_members b WHERE b.observation=m.sequence)
                    AND NOT EXISTS(SELECT 1 FROM main.observations WHERE revision_of=m.sequence)
                    AND EXISTS(SELECT 1 FROM archived.observations a WHERE a.sequence=m.sequence
                      AND a.fields=m.fields AND a.hash=m.hash AND a.receipt=m.receipt AND a.selector=m.selector
                      AND a.revision_of IS m.revision_of)""",
                                         (before,)).rowcount
                if observations:
                    _put(c, "quote_history_reclaimed", True)
                receipts = c.execute("""DELETE FROM main.receipts AS m WHERE acquired<?
                    AND NOT EXISTS(SELECT 1 FROM main.observations o WHERE o.receipt=m.id)
                    AND NOT EXISTS(SELECT 1 FROM main.quote_polls q WHERE q.receipt=m.id)
                    AND EXISTS(SELECT 1 FROM archived.receipts a WHERE a.id=m.id AND a.envelope=m.envelope)""",
                                     (before,)).rowcount
                c.execute("""DELETE FROM main.payloads AS p WHERE NOT EXISTS(
                    SELECT 1 FROM main.receipts r WHERE r.payload=p.hash)""")
        finally:
            c.execute("DETACH DATABASE archived")
        self._clean_archived_packets(c, fd)
        return {"state": "reclaimed", "inbox_packets": removed, "quote_polls": polls,
                "observations": observations, "receipts": receipts, "acknowledged_through": acknowledged}


def verify_journal(path, expected):
    """Re-decode all retained original payloads in bounded pages from an independent sealed copy."""
    path = Path(path).resolve(strict=True)
    if not path.is_file() or path.stat().st_size > DATABASE_BYTES or any(
            p.exists() and p.stat().st_size for p in (Path(str(path) + "-wal"), Path(str(path) + "-journal"))):
        raise ValueError("verification requires a sealed collector snapshot")
    with path.open("rb") as source:
        if not re.fullmatch(r"[a-f0-9]{64}", expected) or file_digest(source, "sha256").hexdigest() != expected:
            raise ValueError("collector snapshot pin mismatch")
    counts = {"receipts": 0, "observations": 0, "inbox_packets": 0}
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as c:
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA trusted_schema=OFF")
        c.execute("PRAGMA query_only=ON")
        if tuple(c.execute("PRAGMA quick_check").fetchone()) != ("ok",) or c.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("collector snapshot integrity failure")
        binding = _get(c, "binding")
        if not binding or binding["version"] != JOURNAL_VERSION:
            raise ValueError("unrecognized collector journal")
        if (c.execute("SELECT 1 FROM payloads WHERE length(bytes)>? LIMIT 1", (MAX_RESPONSE,)).fetchone()
                or c.execute("SELECT 1 FROM outbox WHERE length(packet)>? LIMIT 1", (MAX_BYTES,)).fetchone()
                or c.execute("SELECT 1 FROM observations WHERE length(fields)>4096 OR length(selector)>256").fetchone()
                or c.execute("SELECT 1 FROM receipts WHERE length(envelope)>4096").fetchone()):
            raise ValueError("collector snapshot exceeds record bounds")
        quote_latest, quote_versions = {}, {}
        reclaimed = _get(c, "quote_history_reclaimed", False) is True
        for row in c.execute("""SELECT r.*,p.bytes FROM receipts r JOIN payloads p ON p.hash=r.payload
            ORDER BY r.rowid"""):
            envelope = json.loads(row["envelope"])
            response = Response(envelope["status"], row["bytes"], envelope["request_id"])
            receipt = Receipt(row["lane"], envelope["query"], _instant(envelope["requested_at"]),
                              _instant(envelope["acquired_at"]), response)
            if (receipt.identity != row["id"] or receipt.envelope != envelope or _hash(row["bytes"]) != row["payload"]
                    or row["acquired"] != receipt.acquired_at.isoformat(timespec="microseconds")
                    or receipt.started_at > receipt.acquired_at
                    or envelope["query"].get("feed") != binding["source"].split("-")[1]):
                raise ValueError("retained provider receipt mismatch")
            counts["receipts"] += 1
            observed = c.execute("SELECT * FROM observations WHERE receipt=?", (row["id"],)).fetchall()
            poll = c.execute("SELECT 1 FROM quote_polls WHERE receipt=?", (row["id"],)).fetchone()
            if not (observed or poll):
                continue
            window = {}
            if receipt.lane == "bars":
                window = {"first": _instant(receipt.parameters["start"]),
                          "stop": _instant(receipt.parameters["end"]) + timedelta(microseconds=1)}
            decoded, _ = decode(receipt, binding["symbols"], **window)
            by_selector = {tuple(selector): (symbol, event, fields) for symbol, event, fields, selector in decoded}
            for fact in observed:
                symbol, event, fields = by_selector[tuple(json.loads(fact["selector"]))]
                if (row["lane"], symbol, event.value, _hash(encode(fields)), encode(fields)) != (
                        fact["lane"], fact["symbol"], fact["event"], fact["hash"], fact["fields"]):
                    raise ValueError("retained observation differs from original provider payload")
                if fact["revision_of"] is not None:
                    original = c.execute("SELECT lane,symbol,event,revision_of FROM observations WHERE sequence=?",
                                         (fact["revision_of"],)).fetchone()
                    if (tuple(original) != (fact["lane"], fact["symbol"], fact["event"], None)
                            or fact["revision_of"] >= fact["sequence"]):
                        raise ValueError("observation revision source mismatch")
                if row["lane"] == "quotes":
                    quote_latest[symbol] = max(event.value, quote_latest.get(symbol, event.value))
                    index = (symbol, event.value)
                    quote_versions[index] = quote_versions.get(index, 0) + 1
                counts["observations"] += 1
            if poll:
                session = _regular(receipt.acquired_at.astimezone(NEW_YORK).date())
                if not session:
                    raise ValueError("quote poll outside a regular session")
                members = c.execute("""SELECT m.symbol,m.quality,o.event,o.fields,r.acquired,o.lane,
                    o.symbol AS observation_symbol FROM quote_members m
                    JOIN observations o ON o.sequence=m.observation JOIN receipts r ON r.id=o.receipt
                    WHERE m.poll=?""", (row["id"],)).fetchall()
                actual = {item["symbol"]: (item["event"], item["fields"]) for item in members
                          if item["acquired"] <= row["acquired"] and item["lane"] == "quotes"
                          and item["observation_symbol"] == item["symbol"]}
                expected_members = {sym: (event.value, encode(fields)) for sym, event, fields, _ in decoded
                                    if _in_session(session, event)}
                if len(actual) != len(members) or actual != expected_members:
                    raise ValueError("quote poll differs from retained provider payload")
                poll_ns = instant(envelope["acquired_at"]).value
                for member in members:
                    symbol, event_ns, quality = member["symbol"], member["event"], member["quality"]
                    count = quote_versions.get((symbol, event_ns), 0)
                    if not count:
                        raise ValueError("quote member has no prior verified observation")
                    derived = _quote_quality(json.loads(member["fields"]), event_ns, poll_ns,
                                             quote_latest[symbol], count)
                    # A pruned prefix may explain a conservative historical flag.
                    # It can never validate a fresher status than the retained facts.
                    unresolved = reclaimed and (quality == "disputed"
                                                or (quality == "reordered" and derived != "disputed"))
                    if quality != derived and not unresolved:
                        raise ValueError("quote poll quality differs from retained clock or source history")
                counts["quote_polls"] = counts.get("quote_polls", 0) + 1
        counts["inbox_packets"] = _verify_packets(c, binding)
    with path.open("rb") as source:
        if file_digest(source, "sha256").hexdigest() != expected:
            raise ValueError("collector snapshot changed during verification")
    return {"sha256": expected, **counts, "origin": binding["origin"], "source": binding["source"]}


def _verify_packets(c, binding):
    from equity_intake import _batch

    count = 0
    pruned = _get(c, "inbox_pruned_through", 0)
    for row in c.execute("SELECT * FROM outbox ORDER BY sequence"):
        seq, packet = row["sequence"], row["packet"]
        if seq != pruned + count + 1 or row["hash"] != _hash(packet):
            raise ValueError("invalid retained inbox sequence or digest")
        _, rows, _ = _batch(packet, origin=binding["origin"], source=binding["source"], sequence=seq, now=utc_now())
        for minute in rows.values():
            fields = {name: minute[name] for name in ("open","high","low","close","volume")}
            source = c.execute("""SELECT r.payload,r.envelope FROM observations o JOIN receipts r ON r.id=o.receipt
                WHERE o.lane='bars' AND o.symbol=? AND o.event=? AND o.hash=?""",
                               (minute["symbol"], instant(minute["start"]).value, _hash(encode(fields)))).fetchone()
            if (source is None or minute["receipt"] != source["payload"] or not
                    minute["available_at"] == minute["acquired_at"] == json.loads(source["envelope"])["acquired_at"]):
                raise ValueError("inbox minute differs from retained source receipt")
        count += 1
    return count


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for action in ("run", "probe", "reconcile"):
        command = commands.add_parser(action)
        command.add_argument("--journal", required=True, type=Path)
        command.add_argument("--inbox", required=True, type=Path)
        command.add_argument("--credentials", required=True, type=Path)
        command.add_argument("--feed", required=True, choices=("iex", "sip"))
        command.add_argument("--development-calendar", type=Path)
        command.add_argument("--calendar-sha256")
        if action != "run":
            command.add_argument("--minute", required=True, help="explicit offset-aware regular-session minute start")
    verify = commands.add_parser("verify")
    verify.add_argument("--snapshot", required=True, type=Path)
    verify.add_argument("--sha256", required=True)
    reclaim = commands.add_parser("reclaim")
    reclaim.add_argument("--snapshot", required=True, type=Path)
    reclaim.add_argument("--sha256", required=True)
    reclaim.add_argument("--journal", required=True, type=Path)
    reclaim.add_argument("--inbox", required=True, type=Path)
    reclaim.add_argument("--feed", required=True, choices=("iex", "sip"))
    reclaim.add_argument("--before", required=True)
    reclaim.add_argument("--acknowledged-through", required=True, type=int)
    args = parser.parse_args(argv)
    try:
        if args.command == "verify":
            print(encode(verify_journal(args.snapshot, args.sha256)).decode())
            return 0
        if args.command == "reclaim":
            collector = Collector(args.journal, args.inbox, AlpacaData(None, args.feed))
            with collector.open() as (c, fd):
                result = collector.reclaim(c, fd, args.snapshot, args.sha256,
                                           _instant(args.before), args.acknowledged_through)
            print(encode(result).decode())
            return 0
        if not all(path.is_absolute() for path in (args.journal, args.inbox, args.credentials)):
            raise ValueError("collector paths must be absolute")
        approved = development_days(args.development_calendar, args.calendar_sha256)
        provider = AlpacaData(AlpacaHTTPS(credentials(args.credentials)), args.feed)
        collector = Collector(args.journal, args.inbox, provider, approved)
        with collector.open() as (c, fd):
            if args.command != "run":
                minute = _instant(args.minute)
                if minute.microsecond:
                    raise ValueError("request requires a minute boundary")
                day = minute.astimezone(NEW_YORK).date()
                body = getattr(collector, args.command)(c, fd, day, int(minute.timestamp()))
                print(encode(body).decode())
                lanes = ("bars", "quotes") if args.command == "probe" else ("bars",)
                return 0 if all(body.get(key, {}).get("state") == "observed" for key in lanes) else 2
            while True:
                try:
                    collector.tick(c, fd)
                except FeedError as exc:
                    collector._status(c, fd, "blocked", reason=exc.reason)
                    return 2
                time.sleep(1)
    except (ValueError, OSError, sqlite3.Error, FeedError, KeyError, TypeError) as exc:
        # Paths, upstream text, and credentials are excluded from CLI diagnostics.
        print(encode({"state": "blocked", "reason": exc.reason if isinstance(exc, FeedError)
                      else type(exc).__name__}).decode())
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
