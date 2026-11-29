"""Inspect a sealed SQLite archive and stage separately attributed reacquisitions."""
import argparse
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile

from learning_loop import digest, encode
from phoenix_tournament import signature
from strategy_worker import FEATURES

AUDIT = "phoenix-legacy-inspection/v1"
ACQUISITION = "phoenix-reacquisition-input/v1"
STAGED = "phoenix-reacquisition-stage/v1"
SHA = re.compile(r"[a-f0-9]{64}")
MAX_BUNDLE = 16 * 1024 * 1024


def _file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _archive(path):
    path = Path(path).resolve(strict=True)
    if not path.is_file() or any(p.exists() and p.stat().st_size for p in
                                (path.with_name(path.name + ext) for ext in ("-wal", "-journal"))):
        raise ValueError("use a sealed self-contained SQLite snapshot")
    return path


@contextmanager
def _read_archive(path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        conn.execute("PRAGMA trusted_schema=OFF")
        yield conn


def _columns(conn, table):
    entry = conn.execute("SELECT sql FROM sqlite_schema WHERE type='table' AND name=?", (table,)).fetchone()
    if entry is None:
        return set()
    if not entry[0] or entry[0].upper().startswith("CREATE VIRTUAL"):
        raise ValueError("virtual archive tables are unsupported")
    # Identifiers come exclusively from the declared table/column alternatives.
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def _instant(raw):
    if not isinstance(raw, str):
        raise ValueError("explicit offset-aware source timestamp required")
    value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if value.utcoffset() is None:
        raise ValueError("explicit offset-aware source timestamp required")
    return value.astimezone(timezone.utc)


def _usable_provenance(row):
    if (not row or not isinstance(row["feed"], str) or row["feed"] in ("", "unspecified")
            or row["interval_kind"] not in ("XNYS_1m", "UTC_1h")
            or not isinstance(row["content_hash"], str) or not SHA.fullmatch(row["content_hash"])):
        return False
    try:
        recorded = tuple(row[k] for k in ("o", "h", "l", "c", "v", "feed", "interval_kind",
                                          "interval_start", "interval_end"))
        if hashlib.sha256(json.dumps(recorded, allow_nan=False).encode()).hexdigest() != row["content_hash"]:
            return False
        start, end, received = map(_instant, (row["interval_start"], row["interval_end"], row["received_at"]))
        return start < end == _instant(row["t"]) <= received
    except ValueError:
        return False


def _observations(conn):
    columns = _columns(conn, "bars")
    short = {"symbol", "t", "o", "h", "l", "c", "v"}
    long = {"symbol", "timestamp", "open", "high", "low", "close", "volume"}
    if short <= columns:
        time, volume, prices = "t", "v", "o,h,l,c"
    elif long <= columns:
        time, volume, prices = "timestamp", "volume", "open,high,low,close"
    else:
        raise ValueError("unsupported legacy bars shape")
    version_columns = {"t", "symbol", "original", "feed", "interval_kind", "received_at",
                       "interval_start", "interval_end", "content_hash", "o", "h", "l", "c", "v"}
    has_versions = version_columns <= _columns(conn, "bar_versions")
    has_quarantine = {"symbol", "t", "reason"} <= _columns(conn, "bar_quarantine")
    issues = []
    total = binary = missing = 0
    for row in conn.execute(f"SELECT symbol,{time},{volume},{prices} FROM bars ORDER BY symbol,{time}"):
        symbol, stamp, raw_volume, *ohlc = row
        if not isinstance(symbol, str) or not isinstance(stamp, str):
            raise ValueError("unsupported original observation key type")
        total += 1
        is_binary = raw_volume in (0, 1) and isinstance(raw_volume, (int, float))
        binary += int(is_binary)
        originals = conn.execute("""SELECT * FROM bar_versions WHERE symbol=? AND t=? AND original=1
            LIMIT 2""", (symbol, stamp)).fetchall() if has_versions else []
        provenance_ok = (len(originals) == 1 and _usable_provenance(originals[0])
                         and tuple(originals[0][k] for k in ("o", "h", "l", "c", "v")) == (*ohlc, raw_volume))
        quarantined = has_quarantine and conn.execute(
            "SELECT 1 FROM bar_quarantine WHERE symbol=? AND t=? LIMIT 1", (symbol, stamp)).fetchone() is not None
        missing += int(not provenance_ok)
        reasons = []
        if not provenance_ok:
            reasons.append("missing_original_provenance")
        if quarantined:
            reasons.append("source_quarantined")
        if is_binary and (not provenance_ok or quarantined):
            reasons.append("unverified_legacy_binary_volume")
        if not isinstance(raw_volume, (int, float)) or not math.isfinite(raw_volume) or raw_volume < 0:
            reasons.append("invalid_stored_volume")
        if reasons:
            issues.append({"symbol": symbol, "original_time": stamp, "reasons": reasons})
    return {"bars": total, "binary_volume": binary, "missing_provenance": missing, "issues": issues}


def _guard(row, column):
    if column == "guard":
        return row[column], row[column] is None or isinstance(row[column], str)
    if column == "rule_ids":
        try:
            guards = json.loads(row[column])
            if type(guards) is list and guards and isinstance(guards[0], str) and guards[0]:
                return guards[0], True
        except (TypeError, ValueError):
            pass
    return None, False


def _duplicates(groups):
    return [{"identity": key, "ids": ids} for key, ids in sorted(groups.items()) if len(ids) > 1]


def _strategies(conn):
    columns = _columns(conn, "strategies")
    source = "source" if "source" in columns else "code" if "code" in columns else None
    if not source or "id" not in columns:
        raise ValueError("unsupported legacy strategies shape")
    guard_column = next((name for name in ("guard", "rule_ids") if name in columns), None)
    fields = ["id", source, *([guard_column] if guard_column else []), *(["regime"] if "regime" in columns else [])]
    exact, behavior, addressable, unbound = {}, {}, {}, []
    regimes = {}
    for row in conn.execute(f"SELECT {','.join(fields)} FROM strategies ORDER BY id"):
        identity, text = row["id"], row[source]
        if not isinstance(identity, (int, str)) or not isinstance(text, str):
            raise ValueError("unsupported original strategy identity or source type")
        regime = row["regime"] if "regime" in columns else None
        key = regime if isinstance(regime, str) and regime else "unknown"
        regimes[key] = regimes.get(key, 0) + 1
        code = hashlib.sha256(text.encode()).hexdigest()
        if identity in addressable:
            raise ValueError("duplicate original strategy ID")
        addressable[identity] = code
        guard, known = _guard(row, guard_column)
        if not known:
            unbound.append(identity)
            continue
        combined = digest([code, guard])
        exact.setdefault(combined, []).append(identity)
        if guard is not None and guard not in FEATURES:
            continue
        try:
            effective = hashlib.sha256(signature(text, guard)).hexdigest()
        except (ValueError, SyntaxError, RecursionError):
            continue
        behavior.setdefault(effective, []).append(identity)
    return {"strategies": len(addressable), "distinct_source_guard": len(exact), "unknown_guards": unbound,
            "duplicate_source_guard": _duplicates(exact), "duplicate_bounded_behavior": _duplicates(behavior),
            "regimes": regimes}


def inspect_archive(source):
    """Read original data without initializing, migrating or opening the archive for writes."""
    source = _archive(source)
    before = _file_hash(source)
    with _read_archive(source) as conn:
        bars = _observations(conn)
        strategies = _strategies(conn)
    if _file_hash(_archive(source)) != before:
        raise ValueError("archive changed during inspection")
    return {"version": AUDIT, "archive_sha256": before, "observations": bars, "strategy_inventory": strategies}


@contextmanager
def _new_file(destination):
    destination = Path(destination).absolute()
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            yield stream
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            os.link(temporary, destination)  # Never replace an existing archive or staged version.
        finally:
            temporary.unlink(missing_ok=True)


def preserve_archive(source, destination):
    source = _archive(source)
    expected = _file_hash(source)
    with _new_file(destination) as output:
        with source.open("rb") as original:
            shutil.copyfileobj(original, output)
        output.flush()
        if _file_hash(Path(output.name)) != expected or _file_hash(_archive(source)) != expected:
            raise ValueError("archive changed during byte preservation")
    return expected


def _validate_row(row, repairable, now):
    fields = {"symbol", "original_time", "interval_start", "interval_end", "feed", "source_id",
              "provider_published_at", "received_at", "receipt_sha256", "open", "high", "low", "close", "volume"}
    if type(row) is not dict or set(row) != fields or not all(isinstance(row[key], str) and row[key].strip()
            for key in ("symbol", "original_time", "feed", "source_id", "receipt_sha256")):
        raise ValueError("reacquisition requires exact source and receipt fields")
    if (row["symbol"], row["original_time"]) not in repairable or not SHA.fullmatch(row["receipt_sha256"]):
        raise ValueError("reacquisition is not linked to an indicated original bar and retained receipt")
    original, start, end, received = map(_instant, (row["original_time"], row["interval_start"],
                                                  row["interval_end"], row["received_at"]))
    published = row["provider_published_at"]
    if not start < end == original <= received <= now or (
            published is not None and not end <= _instant(published) <= received):
        raise ValueError("reacquired event/receipt order is invalid")
    o, h, l, close, volume = (row[key] for key in ("open", "high", "low", "close", "volume"))
    if not all(type(n) in (int, float) and math.isfinite(n) for n in (o, h, l, close, volume)) or (
            not 0 < l <= min(o, close) <= max(o, close) <= h or volume < 0):
        raise ValueError("invalid reacquired OHLCV")



def _strict_object(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("duplicate keys in reacquisition bundle")
    return value


def _verify_receipt(directory, identity):
    source = directory / identity
    if not source.is_file() or source.is_symlink() or source.stat().st_size > MAX_BUNDLE:
        raise ValueError("missing or invalid retained receipt artifact")
    if _file_hash(source) != identity:
        raise ValueError("retained receipt artifact digest mismatch")

def stage_reacquisition(source, bundle, destination, *, receipts, clock=lambda: datetime.now(timezone.utc)):
    """Validate an operator-supplied new vintage. No values are loaded into operational stores."""
    inspection = inspect_archive(source)
    with Path(bundle).open("rb") as stream:
        raw = stream.read(MAX_BUNDLE + 1)
    if len(raw) > MAX_BUNDLE:
        raise ValueError("reacquisition bundle too large")
    supplied = json.loads(raw, object_pairs_hook=_strict_object)
    if (type(supplied) is not dict or set(supplied) != {"version", "archive_sha256", "rows"}
            or supplied["version"] != ACQUISITION or supplied["archive_sha256"] != inspection["archive_sha256"]
            or type(supplied["rows"]) is not list or not supplied["rows"]):
        raise ValueError("reacquisition does not match the original archive")
    repairable = {(row["symbol"], row["original_time"]) for row in inspection["observations"]["issues"]}
    versioned = []
    keys, provenance, verified = set(), set(), set()
    directory = Path(receipts).resolve(strict=True)
    now = clock()
    for row in supplied["rows"]:
        _validate_row(row, repairable, now)
        receipt = row["receipt_sha256"]
        if receipt not in verified:
            _verify_receipt(directory, receipt)
            verified.add(receipt)
        identity = (row["symbol"], row["original_time"])
        source_key = (row["feed"], row["source_id"])
        if identity in keys or source_key in provenance:
            raise ValueError("duplicate original bar or provider record within this vintage")
        keys.add(identity)
        provenance.add(source_key)
        versioned.append({"original": [supplied["archive_sha256"], *identity],
                          "observation": row, "version": digest([STAGED, supplied["archive_sha256"], row])})
    body = {"version": STAGED, "archive_sha256": supplied["archive_sha256"],
            "supplied_sha256": hashlib.sha256(raw).hexdigest(), "observations": versioned}
    with _new_file(destination) as stream:
        result = dict(body, identity=digest(body))
        stream.write(encode(result).encode())
        stream.write(b"\n")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("inspect").add_argument("archive")
    preserve = commands.add_parser("preserve")
    preserve.add_argument("archive")
    preserve.add_argument("new_file")
    stage = commands.add_parser("stage")
    stage.add_argument("archive")
    stage.add_argument("bundle")
    stage.add_argument("new_file")
    stage.add_argument("--receipts", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "inspect":
        result = inspect_archive(args.archive)
    elif args.command == "preserve":
        result = {"archive_sha256": preserve_archive(args.archive, args.new_file)}
    else:
        staged = stage_reacquisition(args.archive, args.bundle, args.new_file, receipts=args.receipts)
        result = {"identity": staged["identity"], "observations": len(staged["observations"])}
    print(encode(result))


if __name__ == "__main__":
    main()
