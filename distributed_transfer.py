"""Bounded, immutable pages from a capture-only collector. No provider clients."""
import argparse
import base64
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta, timezone
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile

PAGE = "phoenix-distributed-bars/v1"
POLICY = "phoenix-distributed-admission/v1"
JOURNAL = "phoenix-market-collector-journal/v1"
MINUTES = "phoenix-equity-minute-batch/v1"
SOURCE = "alpaca-iex-raw-v1"
MAX_PAGE = 2 * 1024**2
MAX_STORE = 512 * 1024**2
JOURNAL_LIMIT = 96 * 1024**2
MAX_ROWS = 256
HEX = re.compile(r"[0-9a-f]{64}")
GENERATION = re.compile(r"[0-9a-f]{32}")
NAME = re.compile(r"[0-9]{16}\.json")


class TransferWaiting(ValueError):
    """Expected, recoverable source availability condition."""


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def encode(body):
    return json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def strict(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "duplicate transfer field")
    return result


def checksum(blob):
    return sha256(blob).hexdigest()


def name(sequence):
    require(type(sequence) is int and 0 < sequence < 10**16, "invalid transfer sequence")
    return f"{sequence:016d}.json"


def read_file(path, maximum, *, owner=None):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        info = os.fstat(f.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and not info.st_mode & 0o022
                and (owner is None or info.st_uid == owner) and 0 < info.st_size <= maximum,
                "unsafe transfer artifact")
        blob = f.read(maximum + 1)
        require(len(blob) <= maximum, "transfer artifact exceeds limit")
        return blob


def _directory(path, owner=None):
    info = path.lstat()
    require(stat.S_ISDIR(info.st_mode) and not info.st_mode & 0o022
            and (owner is None or info.st_uid == owner), "unsafe transfer directory")
    return path


def write_file(path, blob, *, replace=False):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(blob)
            os.fchmod(f.fileno(), 0o640)
            f.flush()
            os.fsync(f.fileno())
            if replace:
                os.replace(temp, path)
            else:
                try:
                    os.link(temp, path)
                except FileExistsError:
                    require(read_file(path, MAX_PAGE) == blob, "immutable transfer bytes differ")
            fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            temp.unlink(missing_ok=True)


@contextmanager
def exclusive(path):
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, "r+b") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def _signature(path):
    info = path.stat()
    require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= JOURNAL_LIMIT,
            "expected bounded collector journal")
    if any(os.path.lexists(str(path) + suffix) for suffix in ("-journal", "-wal", "-shm")):
        raise TransferWaiting("collector commit in progress or journal layout not supported")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@contextmanager
def detached(path, scratch, *, expected=None):
    """Take a stable copy of the collector's DELETE-mode journal without SQLite locks."""
    path = path.resolve(strict=True)
    before = _signature(path)
    with tempfile.TemporaryDirectory(dir=scratch) as temp:
        copy = Path(temp) / "evidence.sqlite"
        digest = sha256() if expected else None
        with path.open("rb") as source, copy.open("xb") as out:
            header = source.read(100)
            require(header.startswith(b"SQLite format 3\0") and header[18:20] == b"\x01\x01",
                    "collector needs the supported DELETE journal layout")
            out.write(header)
            if digest is not None:
                digest.update(header)
            # Never follow a file that grows beyond the collector's fixed bound.
            remaining = before[2] - len(header)
            while remaining:
                line = source.read(min(65536, remaining))
                if not line:
                    raise TransferWaiting("collector changed during copy")
                out.write(line)
                if digest is not None:
                    digest.update(line)
                remaining -= len(line)
        if _signature(path) != before:
            raise TransferWaiting("collector changed during copy")
        if digest is not None:
            require(digest.hexdigest() == expected, "independent retained journal pin mismatch")
        with closing(sqlite3.connect(copy.as_uri() + "?immutable=1&mode=ro", uri=True)) as c:
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA trusted_schema=OFF")
            c.execute("PRAGMA query_only=ON")
            c.execute("PRAGMA cache_size=-2048")
            c.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_PAGE)
            if c.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise TransferWaiting("collector snapshot was not consistent")
            yield c


def _batch(c, generation, sequence, after, *, through=2**63 - 1):
    binding = c.execute("SELECT body FROM journal_state WHERE key='binding'").fetchone()
    require(binding is not None, "collector binding unavailable")
    binding = json.loads(binding[0], object_pairs_hook=strict)
    require((binding.get("version"), binding.get("source"), binding.get("generation"), binding.get("origin"))
            == (JOURNAL, SOURCE, generation, "authorized_equity"), "unexpected collector generation, feed or origin")
    rows, receipts, minutes = [], {}, set()
    estimate = 512  # Fixed metadata, separators, and cursor fields.
    session = None
    for fact in c.execute("""SELECT sequence,symbol,event,hash,fields,receipt,selector,revision_of
        FROM observations WHERE lane='bars' AND sequence>? AND sequence<=? ORDER BY sequence LIMIT ?""",
                          (after, through, MAX_ROWS)):
        day = datetime.fromtimestamp(fact["event"] // 10**9, timezone.utc).date().isoformat()
        key = (fact["symbol"], fact["event"])
        if session and (session != day or key in minutes):
            break
        session = day
        rid = fact["receipt"]
        new_receipt = None
        if rid not in receipts:
            source = c.execute("""SELECT r.lane,r.envelope,p.bytes FROM receipts r
                JOIN payloads p ON p.hash=r.payload WHERE r.id=?""", (rid,)).fetchone()
            require(source is not None and source["lane"] == "bars" and len(source["bytes"]) <= MAX_PAGE,
                    "missing or oversized original collector receipt")
            new_receipt = {"envelope": json.loads(source["envelope"], object_pairs_hook=strict),
                           "bytes": base64.b64encode(source["bytes"]).decode("ascii")}
            estimate += len(encode({rid: new_receipt})) + 1
        row = dict(fact)
        row["fields"] = json.loads(row["fields"], object_pairs_hook=strict)
        row["selector"] = json.loads(row["selector"], object_pairs_hook=strict)
        estimate += len(encode(row)) + 1
        if estimate > MAX_PAGE:
            require(rows, "first collector receipt cannot fit into a transfer page")
            break
        if new_receipt is not None:
            receipts[rid] = new_receipt
        rows.append(row)
        minutes.add(key)
    if not rows:
        return None
    return encode(dict(version=PAGE, source=SOURCE, generation=generation, sequence=sequence, after=after,
                       through=rows[-1]["sequence"], session=session, observations=rows, receipts=receipts))


def _cursor(root, generation, start):
    path = root / "cursor.json"
    try:
        current = json.loads(read_file(path, 8192))
    except FileNotFoundError:
        current = dict(generation=generation, start=start, sequence=0, through=start)
    require(current["generation"] == generation and current["start"] == start,
            "export cursor belongs to different source or starting offset")
    return current


def export(journal, spool, generation, start, *, allowed_sessions=None):
    """Stage one incremental page. Publication precedes durable cursor advancement."""
    _directory(spool, os.geteuid())
    require(GENERATION.fullmatch(generation) and 0 <= start < 2**63, "invalid export source")
    with exclusive(spool / "export.lock"):
        current = _cursor(spool, generation, start)
        sequence = current["sequence"] + 1
        output = spool / name(sequence)
        try:
            blob = read_file(output, MAX_PAGE, owner=os.geteuid())
        except FileNotFoundError:
            if not room(spool):
                return {"state": "waiting", "reason": "spool_limit"}
            with detached(journal, spool) as c:
                blob = _batch(c, generation, sequence, current["through"])
            if blob is None:
                return {"state": "idle", "sequence": current["sequence"]}
            if allowed_sessions is not None:
                require(json.loads(blob, object_pairs_hook=strict)["session"] in allowed_sessions,
                        "export head is outside approved development sessions")
            write_file(output, blob)
        page = json.loads(blob, object_pairs_hook=strict)
        require((page["source"], page["generation"], page["sequence"], page["after"])
                == (SOURCE, generation, sequence, current["through"]), "staged export disagrees with cursor")
        if allowed_sessions is not None:
            require(page["session"] in allowed_sessions, "export head is outside approved development sessions")
        write_file(spool / "cursor.json", encode(dict(current, sequence=sequence, through=page["through"])), replace=True)
        return {"state": "exported", "sequence": sequence, "sha256": checksum(blob), "session": page["session"]}


def review(page, sealed_journal, journal_sha, generation, sequence, after):
    """Reconstruct a candidate digest from an independently retained journal copy."""
    name(sequence)
    require(HEX.fullmatch(journal_sha) and GENERATION.fullmatch(generation) and 0 <= after < 2**63,
            "independent journal pin, source generation and previous cursor required")
    candidate = read_file(page, MAX_PAGE)
    through = json.loads(candidate, object_pairs_hook=strict).get("through")
    require(type(through) is int and after < through < 2**63, "invalid candidate cursor")
    with detached(sealed_journal, None, expected=journal_sha) as c:
        original = _batch(c, generation, sequence, after, through=through)
    require(original == candidate, "page differs from independently retained collector evidence")
    return {"state": "matched", "sequence": sequence, "sha256": checksum(original), "through": through}


def room(root, maximum=MAX_STORE):
    used = sum(entry.stat().st_size for entry in root.iterdir() if NAME.fullmatch(entry.name))
    return used + MAX_PAGE <= maximum and shutil.disk_usage(root).free >= 256 * 1024**2


def policy(root, pin, *, owner=0):
    _directory(root, owner)
    data = read_file(root / "development.json", 32768, owner=owner)
    require(HEX.fullmatch(pin) and checksum(data) == pin, "independent development approval pin mismatch")
    p = json.loads(data, object_pairs_hook=strict)
    require(p.keys() == {"version", "source", "generation", "after", "development"}
            and p["version"] == POLICY and p["source"] == SOURCE and GENERATION.fullmatch(p["generation"])
            and type(p["after"]) is int and 0 <= p["after"] < 2**63 and type(p["development"]) is list
            and 0 <= len(p["development"]) <= 366 and p["development"] == sorted(set(p["development"]))
            and all(date.fromisoformat(day).isoformat() == day for day in p["development"]),
            "invalid independent source or development declaration")
    return p


def approved_digest(root, sequence, *, owner=0):
    _directory(root, owner)
    try:
        digest = read_file(root / name(sequence).replace(".json", ".sha256"), 65, owner=owner).decode("ascii").strip()
    except FileNotFoundError:
        return None
    require(HEX.fullmatch(digest), "invalid independently approved page digest")
    return digest


def download(config, sequence):
    # The forced command on the source can only read one named immutable page.
    command = ["/usr/bin/ssh", "-F", str(config), "phoenix-collector-export", name(sequence)]
    with tempfile.TemporaryFile() as output:
        child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        try:
            import selectors
            import time

            end = time.monotonic() + 25
            total = 0
            with selectors.DefaultSelector() as sel:
                sel.register(child.stdout, selectors.EVENT_READ)
                while True:
                    if not sel.select(max(0, end - time.monotonic())):
                        raise TransferWaiting("SSH page deadline")
                    block = os.read(child.stdout.fileno(), 65536)
                    if not block:
                        break
                    total += len(block)
                    require(total <= MAX_PAGE, "remote page exceeds maximum")
                    output.write(block)
            if child.wait(timeout=max(0.01, end - time.monotonic())) or not total:
                raise TransferWaiting("SSH source or page unavailable")
            output.seek(0)
            return output.read()
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
            child.stdout.close()


def fetch(spool, approvals, config, *, approval_owner=0, pin_for=None):
    _directory(spool, os.geteuid())
    with exclusive(spool / "fetch.lock"):
        cursor = spool / "fetch-cursor.json"
        try:
            sequence = int(read_file(cursor, 64)) + 1
        except FileNotFoundError:
            sequence = 1
        pin = (approved_digest(approvals, sequence, owner=approval_owner) if pin_for is None else pin_for(sequence))
        if pin is None:
            return {"state": "waiting", "reason": "independent_page_pin", "sequence": sequence}
        path = spool / name(sequence)
        try:
            blob = read_file(path, MAX_PAGE, owner=os.geteuid())
        except FileNotFoundError:
            if not room(spool):
                return {"state": "waiting", "reason": "spool_limit", "sequence": sequence}
            blob = download(config, sequence)
        require(checksum(blob) == pin, "transport bytes differ from independent page pin")
        if pin_for is not None:
            require(pin_for(sequence) == pin, "independent page authority changed during transport")
        write_file(path, blob)
        write_file(cursor, str(sequence).encode("ascii"), replace=True)
        return {"state": "received", "sequence": sequence, "sha256": pin}


def verify(blob, expected, sequence, after, admission, now):
    """Re-decode originals before admitting any normalized bars."""
    from collector_alpaca import FeedError, MAX_RESPONSE, Receipt, Response, decode
    from equity_intake import SYMBOLS, _batch as check_minutes, _instant

    require(len(blob) <= MAX_PAGE and checksum(blob) == expected, "page differs from independent pin")
    try:
        page = json.loads(blob, object_pairs_hook=strict)
        require(page.keys() == {"version", "source", "generation", "sequence", "after", "through",
                                "session", "observations", "receipts"}
                and (page["version"], page["source"], page["generation"], page["sequence"], page["after"])
                == (PAGE, admission["source"], admission["generation"], sequence, after)
                and type(page["sequence"]) is int and type(page["after"]) is int
                and isinstance(page["observations"], list) and 0 < len(page["observations"]) <= MAX_ROWS
                and isinstance(page["receipts"], dict) and 0 < len(page["receipts"]) <= MAX_ROWS,
                "transfer source, generation or cursor mismatch")
        require(page["session"] in admission["development"], "session has no independent development approval")
        originals = {}
        for rid, retained in page["receipts"].items():
            require(HEX.fullmatch(rid) and retained.keys() == {"envelope", "bytes"},
                    "invalid retained receipt")
            envelope = retained["envelope"]
            body = base64.b64decode(retained["bytes"], validate=True)
            receipt = Receipt("bars", envelope["query"], _instant(envelope["requested_at"]),
                              _instant(envelope["acquired_at"]),
                              Response(envelope["status"], body, envelope["request_id"]))
            require(0 < len(body) <= MAX_RESPONSE and receipt.identity == rid and envelope == receipt.envelope
                    and receipt.response.status == 200 and receipt.started_at <= receipt.acquired_at <= now
                    and receipt.parameters.get("feed") == "iex" and receipt.parameters.get("timeframe") == "1Min"
                    and receipt.parameters.get("adjustment") == "raw", "provider receipt differs from original bytes")
            first, last = (_instant(receipt.parameters[k]) for k in ("start", "end"))
            decoded, _ = decode(receipt, SYMBOLS, first=first, stop=last + timedelta(microseconds=1))
            originals[rid] = (receipt, {tuple(selector): (symbol, event, fields)
                                        for symbol, event, fields, selector in decoded})
        output = []
        previous = after
        used = set()
        for row in page["observations"]:
            ident = row["sequence"]
            require(row.keys() == {"sequence", "symbol", "event", "hash", "fields", "receipt", "selector", "revision_of"}
                    and type(ident) is int and previous < ident < 2**63
                    and (row["revision_of"] is None or type(row["revision_of"]) is int
                         and 0 < row["revision_of"] < ident), "invalid collector observation order")
            rid = row["receipt"]
            receipt, observations = originals[rid]
            symbol, event, fields = observations[tuple(row["selector"])]
            require((row["symbol"], row["event"], row["hash"], row["fields"])
                    == (symbol, event.value, checksum(encode(fields)), fields),
                    "normalized observation differs from original provider bytes")
            start = event.to_pydatetime()
            clock = receipt.acquired_at.isoformat()
            output.append(dict(fields, symbol=symbol, start=start.isoformat(),
                               event_at=(start + timedelta(minutes=1)).isoformat(), available_at=clock,
                               acquired_at=clock, receipt=receipt.envelope["body_sha256"]))
            previous = ident
            used.add(rid)
        require(page["through"] == previous and used == originals.keys(), "transfer range or receipt inventory mismatch")
        packet = encode(dict(version=MINUTES, origin="authorized_equity", source=SOURCE, sequence=sequence,
                             session=page["session"], rows=output))
        check_minutes(packet, origin="authorized_equity", source=SOURCE, sequence=sequence, now=now)
    except (FeedError, KeyError, TypeError, ArithmeticError, RecursionError, OverflowError) as exc:
        raise ValueError("invalid original transfer receipt or observation") from exc
    return packet, page


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    source = commands.add_parser("export")
    source.add_argument("journal", type=Path)
    source.add_argument("spool", type=Path)
    source.add_argument("--generation", required=True)
    source.add_argument("--after", required=True, type=int)
    server = commands.add_parser("serve")
    server.add_argument("spool", type=Path)
    reviewer = commands.add_parser("review")
    reviewer.add_argument("page", type=Path)
    reviewer.add_argument("sealed_journal", type=Path)
    reviewer.add_argument("--journal-sha256", required=True)
    reviewer.add_argument("--generation", required=True)
    reviewer.add_argument("--sequence", required=True, type=int)
    reviewer.add_argument("--after", required=True, type=int)
    sink = commands.add_parser("fetch")
    sink.add_argument("spool", type=Path)
    sink.add_argument("approvals", type=Path)
    sink.add_argument("ssh_config", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "serve":
            requested = os.getenv("SSH_ORIGINAL_COMMAND", "")
            require(NAME.fullmatch(requested), "only a numbered research page can be requested")
            _directory(args.spool)
            sys.stdout.buffer.write(read_file(args.spool / requested, MAX_PAGE))
            return
        if args.command == "review":
            print(json.dumps(review(args.page, args.sealed_journal, args.journal_sha256,
                                    args.generation, args.sequence, args.after), sort_keys=True))
            return
        result = (export(args.journal, args.spool, args.generation, args.after)
                  if args.command == "export" else fetch(args.spool, args.approvals, args.ssh_config))
    except (BlockingIOError, TransferWaiting, FileNotFoundError, subprocess.TimeoutExpired) as exc:
        result = {"state": "waiting", "reason": type(exc).__name__}
    except (ValueError, OSError, sqlite3.Error) as exc:
        parser.exit(2, f"Transfer blocked: {exc}\n")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
