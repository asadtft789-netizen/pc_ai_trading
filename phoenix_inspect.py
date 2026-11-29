"""Read-only local inventory. Reports no command lines, environment or account identifiers."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import sqlite3
import stat
import subprocess
import time

SHA = re.compile(r"[a-f0-9]{40}")
DIGEST = re.compile(r"[a-f0-9]{64}")


def file_id(info):
    return [info.st_dev, info.st_ino]


def resources(path):
    fields = {"MemTotal", "MemAvailable", "SwapTotal"}
    with Path("/proc/meminfo").open() as stream:
        memory = {line.split(":")[0]: int(line.split()[1]) // 1024
                  for line in stream if line.split(":")[0] in fields}
    return {"memory_mib": memory, "cpus": len(os.sched_getaffinity(0)),
            "load_1m": os.getloadavg()[0], "disk_free_bytes": shutil.disk_usage(path).free}


def checkout_head(repository):
    try:
        git = subprocess.run(["git", "--no-optional-locks", "-C", str(repository), "rev-parse", "HEAD"],
                             env={"PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1"},
                             capture_output=True, text=True, timeout=5, check=True)
        value = git.stdout.strip()
        return value if SHA.fullmatch(value) else None
    except (OSError, subprocess.SubprocessError):
        return None


def started(pid):
    fields = (pid / "stat").read_text().rsplit(")", 1)[1].split()
    since_boot = int(fields[19]) / os.sysconf("SC_CLK_TCK")
    seconds = float(Path("/proc/uptime").read_text().split()[0])
    return datetime.fromtimestamp(datetime.now(timezone.utc).timestamp() - seconds + since_boot,
                                  timezone.utc).isoformat()


def processes(repository, databases, *, proc=Path("/proc")):
    records = []
    for pid in proc.iterdir():
        if not pid.name.isdecimal():
            continue
        try:
            cwd = (pid / "cwd").readlink()
            if cwd != repository and repository not in cwd.parents:
                continue
            args = (pid / "cmdline").read_bytes().split(b"\0")
            role = next((r for r in ("research", "supervise", "preflight") if r.encode() in args), None)
            module = b"-m" in args and b"main" in args
            if not module and not any(Path(os.fsdecode(arg)).name == "main.py" for arg in args):
                continue
            uid = pid.stat().st_uid
            try:
                user = pwd.getpwuid(uid).pw_name
            except KeyError:
                user = None
            entry = {"pid": int(pid.name), "uid": uid, "user": user, "role": role,
                     "started_at": started(pid), "loaded_revision": None, "open_database_indexes": [],
                     "descriptor_inventory": "readable"}
            try:
                identifiers = set()
                for fd in (pid / "fd").iterdir():
                    try:
                        identifiers.add(tuple(file_id(fd.stat())))
                    except (FileNotFoundError, PermissionError):
                        continue
                entry["open_database_indexes"] = [i for i, identity in databases.items()
                                                    if tuple(identity) in identifiers]
            except OSError:
                entry["descriptor_inventory"] = "unavailable"
            records.append(entry)
        except (OSError, ValueError, IndexError):
            continue
    return sorted(records, key=lambda row: row["pid"])


def stable_attributes(path):
    value = path.stat(follow_symlinks=False)
    if not stat.S_ISREG(value.st_mode):
        raise ValueError("regular SQLite file required")
    for suffix in ("-wal", "-journal"):
        adjacent = path.with_name(path.name + suffix)
        try:
            info = adjacent.stat(follow_symlinks=False)
        except FileNotFoundError:
            continue
        if info.st_size or not stat.S_ISREG(info.st_mode):
            raise BlockingIOError("unsealed store")
    return value


def stored_status(meta):
    stamp = meta.get("sync_at")
    try:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(stamp)).total_seconds()
        freshness = "current" if -2 <= age <= 45 else "stale"
    except (TypeError, ValueError, OverflowError):
        freshness = "unknown"
    snapshot = meta.get("snapshot")
    return {"status": snapshot if snapshot in ("ok", "unknown", "unavailable", "error") else "unknown",
            "freshness": freshness}


def inspect_db(path, *, verify=False, pin=None):
    output = {"state": "unavailable", "identity": None, "catalog_identity_sha256": None}
    try:
        output["identity"] = file_id(path.stat(follow_symlinks=False))
        if path != path.resolve():
            raise ValueError("noncanonical SQLite file")
        first = stable_attributes(path)
        if verify and first.st_size > 512 * 1024**2:
            return {**output, "state": "inspection_limit"}
        if pin is not None:
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != pin:
                    return {**output, "state": "pin_mismatch"}
        deadline = time.monotonic() + 8
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True, timeout=0)) as c:
            c.execute("PRAGMA trusted_schema=OFF")
            c.set_progress_handler(lambda: time.monotonic() > deadline, 10_000)
            if verify and (c.execute("PRAGMA quick_check").fetchall() != [("ok",)]
                           or c.execute("PRAGMA foreign_key_check").fetchone()):
                return {**output, "state": "integrity_failed"}
            schema = c.execute("PRAGMA user_version").fetchone()[0]
            tables = {row[0] for row in c.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
            meta = dict(c.execute("""SELECT k,v FROM meta WHERE k IN (
                'state_role','operational_store_id','learning_store','snapshot','sync_at',
                'research_revision','supervise_revision')""")) if "meta" in tables else {}
            if "ll_meta" in tables and not meta:
                row = c.execute("SELECT v FROM ll_meta WHERE k='store_id'").fetchone()
                if row:
                    meta['learning_store'] = json.loads(row[0])
                    meta['state_role'] = 'learning'
            info = stable_attributes(path)
            if (file_id(first), first.st_mtime_ns, first.st_size) != (file_id(info), info.st_mtime_ns, info.st_size):
                return {**output, "state": "changed_during_inspection"}
        identity = meta.get("operational_store_id") or meta.get("learning_store")
        output.update(state="verified_copy" if pin else "readable", schema_version=schema,
                      integrity="checked" if verify else "unchecked",
                      catalog_identity_sha256=hashlib.sha256(identity.encode()).hexdigest()
                      if isinstance(identity, str) else None,
                      role=meta.get("state_role") if meta.get("state_role") in
                      ("research", "supervisor", "shared", "learning") else None,
                      reconciliation=stored_status(meta))
        output["self_reported_revisions"] = {key: meta[key] for key in ("research_revision", "supervise_revision")
                                             if isinstance(meta.get(key), str) and SHA.fullmatch(meta[key])}
        return output
    except BlockingIOError:
        return {**output, "state": "active_journal_metadata_only"}
    except (OSError, ValueError, sqlite3.Error):
        return {**output, "state": "unavailable_or_damaged"}


def backup_paths(root, items):
    info = root.stat(follow_symlinks=False)
    if root != root.resolve() or not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o077:
        raise ValueError("backup directory must be canonical and private")
    for item in items:
        name, sep, pin = item.partition("=")
        relative = Path(name)
        if (relative.is_absolute() or ".." in relative.parts or relative.suffix not in (".sqlite", ".db", ".sqlite3")
                or (sep and not DIGEST.fullmatch(pin))):
            raise ValueError("use a relative SQLite filename with an optional independent SHA-256")
        yield root / relative, pin if sep else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--database", type=Path, action="append", default=[])
    parser.add_argument("--backup", type=Path)
    parser.add_argument("--backup-db", action="append", default=[], metavar="RELATIVE_SQLITE[=SHA256]")
    args = parser.parse_args()
    if bool(args.backup) != bool(args.backup_db) or len(args.backup_db) > 8 or len(args.database) > 8:
        parser.error("select up to eight live files and eight explicit backup files")
    try:
        repository = args.repository.resolve(strict=True)
        live = [inspect_db(p.absolute()) for p in args.database]
        ids = {i: row["identity"] for i, row in enumerate(live) if row["identity"] is not None}
        backups = ([inspect_db(path, verify=True, pin=pin) for path, pin in
                    backup_paths(args.backup.absolute(), args.backup_db)] if args.backup else [])
        result = {"at": datetime.now(timezone.utc).isoformat(), "disk_checkout_revision": checkout_head(repository),
                  "processes": processes(repository, ids), "resources": resources(repository),
                  "live_databases": live, "backup_databases": backups, "broker_contacted": False}
        print(json.dumps(result, sort_keys=True))
        return int(any(record["state"] not in ("verified_copy", "readable") for record in backups))
    except (OSError, ValueError):
        parser.error("cannot inspect the selected checkout or private backup inventory")


if __name__ == "__main__":
    raise SystemExit(main())
