"""Offline cutover for a complete, independently pinned Phoenix store set."""
import argparse
from contextlib import ExitStack, closing, contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import time
import sqlite3
from uuid import uuid4

from backup_sets import NAME, digest, keep_names
from paper_store import now
from operational import write_status
from replay_layout import BATCH as REPLAY_BATCH, replay_store_path
from sqlite_snapshot import copy_connection, copy_verified, verify
from statistical_recovery import experiment_state_digest
import transfer_archive
from learning_loop import digest as record_digest

FILES = ("supervisor.sqlite", "research.sqlite", "learning_loop.sqlite", "accounts.sqlite")
from recovery_admission import CONTROL, advancing_fence
HEX = re.compile(r"[0-9a-f]{64}")


class ReplayArchiveUnavailable(ValueError):
    """The existing authority format cannot preserve a scheduled replay ledger."""


def check_replay_coverage(path, connection=None):
    replay = replay_store_path(path)
    if any(os.path.lexists(str(replay) + suffix) for suffix in ("", "-wal", "-shm", "-journal")):
        raise ReplayArchiveUnavailable("managed backup lacks replay sidecar coverage")
    if connection is not None and connection.execute(
            "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='research_jobs'").fetchone():
        if connection.execute("SELECT 1 FROM research_jobs WHERE batch=? LIMIT 1", (REPLAY_BATCH,)).fetchone():
            raise ReplayArchiveUnavailable("managed backup lacks registered replay coverage")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def uri(path, *, sealed=False):
    return path.resolve(strict=True).as_uri() + ("?mode=ro&immutable=1" if sealed else "?mode=ro")


def schema(connection):
    definitions = connection.execute("""SELECT type,name,tbl_name,sql FROM sqlite_schema
        WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%' ORDER BY type,name""").fetchall()
    return {"version": connection.execute("PRAGMA user_version").fetchone()[0],
            "shape": hashlib.sha256(json.dumps(definitions).encode()).hexdigest()}


def inspect(stores, supervisor_path, *, sealed=False):
    with closing(sqlite3.connect(uri(stores[FILES[0]], sealed=sealed), uri=True)) as c:
        if c.execute("""SELECT 1 FROM experiment_records
                       WHERE kind IN ('experimental_paper_permit/v1','experimental_paper_entry/v1',
                                      'experimental_paper_revoked/v1')
                       LIMIT 1""").fetchone():
            raise ValueError("experimental permits and sources require managed v3 recovery")
    return _inspect_bound_stores(stores, supervisor_path, sealed=sealed, research_guard=check_replay_coverage)


def _inspect_bound_stores(stores, supervisor_path, *, sealed=False, research_guard=None):
    schemas, metadata, experiments, order_coverage = {}, {}, {}, {}
    for name, path in stores.items():
        with closing(sqlite3.connect(uri(path, sealed=sealed), uri=True)) as connection:
            if name == FILES[1] and research_guard is not None:
                research_guard(path, connection)
            verify(connection)
            schemas[name] = schema(connection)
            if name in FILES[:2]:
                meta = dict(connection.execute("SELECT k,v FROM meta"))
                role = "supervisor" if name == FILES[0] else "research"
                require(meta.get("schema") == "hourly-paper-1" and meta.get("state_role") == role
                        and meta.get("operational_store_id"), "operational family, role or identity mismatch")
                experiments[name] = experiment_state_digest(connection)
                if name == FILES[0]:
                    order_coverage = {
                        "order_transitions": connection.execute("SELECT coalesce(max(seq),0) FROM order_transitions").fetchone()[0],
                        "fills": connection.execute("SELECT count(*) FROM fills").fetchone()[0],
                        "confirmed_fees": connection.execute("SELECT count(*) FROM portfolio_fees").fetchone()[0],
                        "activation_fences": record_digest(connection.execute(
                            "SELECT k,v FROM meta WHERE k GLOB 'activation_consumed_*' ORDER BY k").fetchall()),
                    }
                metadata[name] = meta
            elif name == FILES[2]:
                metadata[name] = dict(connection.execute(
                    "SELECT k,v FROM ll_meta WHERE k IN ('owner','store_id')"))
                metadata[name]["seq"] = connection.execute(
                    "SELECT coalesce(max(seq),0) FROM ll_receipts").fetchone()[0]
            else:
                metadata[name] = connection.execute(
                    "SELECT account,ledger,path,generation,pending FROM ownership").fetchall()
    research, learning = (metadata[name] for name in FILES[1:3])
    owner, identity = research.get("learning_owner"), research.get("learning_store")
    sequence = int(research.get("learning_consumed_seq", "0"))
    require(owner and identity and owner == json.loads(learning.get("owner", "null"))
            and identity == json.loads(learning.get("store_id", "null"))
            and 0 <= sequence <= learning["seq"], "research and learning binding or receipt mismatch")
    supervisor = metadata[FILES[0]]
    account, ledger = supervisor.get("writer_account_hash"), supervisor.get("writer_ledger_identity")
    generation = int(supervisor.get("writer_generation", "-1"))
    require(account and ledger and generation >= 1
            and metadata[FILES[3]] == [(account, ledger, str(supervisor_path), generation, None)],
            "supervisor and host fence registry disagree or contain pending authority")
    return {"schemas": schemas, "experiments": experiments,
            "identities": {name: metadata[name]["operational_store_id"] for name in FILES[:2]},
            "order_coverage": order_coverage, "account": account, "ledger": ledger, "owner": owner,
            "learning": identity, "learning_sequence": learning["seq"], "checkpoint": sequence,
            "generation": generation, "supervisor_path": str(supervisor_path)}


def stores_in(directory):
    return {name: directory / name for name in FILES}


def live_stores(supervisor, research, registry):
    return dict(zip(FILES, (supervisor, research, research.with_name(FILES[2]), registry)))


def artifact_digests(parent):
    directory = parent / "approved-evidence"
    if not directory.exists() and not directory.is_symlink():
        return {}
    info = directory.lstat()
    require(stat.S_ISDIR(info.st_mode) and not info.st_mode & 0o077, "unsafe approval directory")
    artifacts = {}
    for file in sorted(directory.iterdir()):
        info = file.lstat()
        require(re.fullmatch(r"[a-f0-9]{64}\.json", file.name)
                and stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and not info.st_mode & 0o077
                and info.st_size <= 1_048_576, "unsafe approval artifact")
        raw = file.read_bytes()
        require(record_digest(json.loads(raw)["certificate"]) == file.stem, "wrong approval artifact identity")
        artifacts[file.name] = hashlib.sha256(raw).hexdigest()
    return artifacts


def capture_artifacts(source, target, *, owner=None):
    expected = artifact_digests(source)
    before = artifact_digests(target)
    require(all(expected.get(name) == contents for name, contents in before.items()),
            "existing approval artifacts differ from coverage")
    if not expected:
        return expected
    output = target / "approved-evidence"
    output.mkdir(mode=0o700, exist_ok=True)
    if owner and os.geteuid() == 0:
        os.chown(output, *owner)
    for name in expected.keys() - before.keys():
        incoming = source / "approved-evidence" / name
        with tempfile.NamedTemporaryFile(dir=target, prefix=".approval-") as stream:
            stream.write(incoming.read_bytes())
            stream.flush()
            if owner and os.geteuid() == 0:
                os.fchown(stream.fileno(), *owner)
            os.fsync(stream.fileno())
            os.link(stream.name, output / name)
    fsync_dir(output)
    require(artifact_digests(target) == expected, "approval artifact copy changed")
    return expected


def copy_quiescent(source, target):
    """Use read-only source mounts even when a stopped WAL has lost its SHM."""
    sidecars = [Path(str(source) + suffix) for suffix in ("-wal", "-journal")]
    if not any(path.exists() and path.stat().st_size for path in sidecars):
        copy_verified(source, target, source_immutable=True)
        return
    # This path requires the exclusive maintenance boundary. Rebuild transient
    # SHM or recover a hot journal only on a private disposable byte copy.
    with tempfile.TemporaryDirectory(prefix=".quiescent-", dir=target.parent) as folder:
        local = Path(folder) / source.name
        shutil.copyfile(source, local)
        for path in sidecars:
            if path.exists():
                shutil.copyfile(path, Path(folder) / path.name)
        with closing(sqlite3.connect(local)) as connection:
            connection.execute("SELECT name FROM sqlite_schema LIMIT 1").fetchone()
        copy_verified(local, target)


def live_transfer(stores):
    return stores[FILES[0]].parent.parent / "transfer"


def snapshot(stores, destination, revision):
    """Seal a store set with all writers stopped. Never replace existing files."""
    require(re.fullmatch(r"[a-f0-9]{40}", revision) is not None, "exact source revision required")
    check_replay_coverage(stores[FILES[1]])
    needed = sum(path.stat().st_size + (wal.stat().st_size if (wal := Path(str(path) + "-wal")).exists() else 0)
                 for path in stores.values())
    require(shutil.disk_usage(destination.parent).free >= 2 * needed + (1 << 30), "insufficient backup space")
    destination.mkdir(mode=0o700)
    outputs = stores_in(destination)
    for name, path in stores.items():
        copy_quiescent(path, outputs[name])
    artifacts = capture_artifacts(stores[FILES[0]].parent, destination)
    packets = transfer_archive.capture(live_transfer(stores), destination / "transfer")
    return seal_bundle(stores, destination, revision, artifacts, packets)


def seal_bundle(stores, destination, revision, artifacts, packets, *, online=False):
    outputs = stores_in(destination)
    transfer_archive.validate_receipts(packets, outputs)
    manifest = {"format": 2, "revision": revision, "artifacts": artifacts,
                "transfers": transfer_archive.hashes(packets),
                "state": inspect(outputs, stores[FILES[0]].resolve(), sealed=True),
                "files": {name: digest(path) for name, path in outputs.items()}}
    if online:
        manifest["boundary"] = "online"
    write_status(destination / "manifest.json", manifest)
    with (destination / "manifest.json").open("rb") as stream:
        os.fsync(stream.fileno())
    fsync_dir(destination)
    fsync_dir(destination.parent)
    return digest(destination / "manifest.json")


def fsync_dir(path):
    descriptor = os.open(path, os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def load_bundle(directory, pin=None):
    manifest_file = directory / "manifest.json"
    raw = manifest_file.read_bytes()
    if pin is not None:
        require(HEX.fullmatch(pin) and hashlib.sha256(raw).hexdigest() == pin,
                "independent authoritative coverage pin does not match")
    manifest = json.loads(raw)
    require(manifest["format"] == 2 and set(manifest["files"]) == set(FILES), "incomplete all-store manifest")
    stores = stores_in(directory)
    for name, path in stores.items():
        require(path.is_file() and not path.is_symlink() and digest(path) == manifest["files"][name],
                "store checksum mismatch")
        require(not any(Path(str(path) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")),
                "sealed bundle has live SQLite sidecars")
    require(artifact_digests(directory) == manifest["artifacts"], "approved evidence checksum mismatch")
    packets = transfer_archive.inventory(directory / "transfer")
    require(transfer_archive.hashes(packets) == manifest.get("transfers", {}),
            "transfer publication checksum mismatch")
    transfer_archive.validate_receipts(packets, stores)
    state = inspect(stores, manifest["state"]["supervisor_path"], sealed=True)
    require(state == manifest["state"], "manifest identity or schema mismatch")
    return manifest


def statement(connection, table, query, where=""):
    columns = connection.execute(f"PRAGMA table_info({table})").fetchall()
    require(columns, "protected table missing")
    return f"SELECT {query} FROM {table} {where}"


def same_rows(before, after, *, protected=False, generation_advance=False, name=None, include_sequences=False):
    with closing(sqlite3.connect(uri(before, sealed=True), uri=True)) as connection:
        connection.execute("ATTACH DATABASE ? AS current_store", (uri(after, sealed=protected),))
        if protected:
            if name in FILES[:2]:
                comparisons = [("experiment_records", "*", "")]
                if name == FILES[0]:
                    comparisons.extend((("meta", "*", "WHERE k GLOB 'activation_consumed_*'"),
                                        ("order_transitions", "*", ""), ("execution_limits", "*", ""),
                                        ("fills", "*", ""), ("portfolio_fees", "*", "")))
            elif name == FILES[2]:
                comparisons = [(table, "*", "") for table in (
                    "ll_receipts", "ll_events", "ll_rules", "ll_bars", "ll_obs",
                    "ll_solutions", "ll_reserved_days")]
                if connection.execute("SELECT 1 FROM sqlite_schema WHERE name='ll_quote_polls'").fetchone():
                    comparisons.append(("ll_quote_polls", "*", ""))
                comparisons.extend((("ll_trials", "id,first,at,frozen", ""),
                                    ("ll_meta", "*", "WHERE k GLOB 'note:*'")))
            else:
                return
        else:
            tables = connection.execute("""SELECT name FROM sqlite_schema WHERE type='table'
                AND (name NOT LIKE 'sqlite_%' OR (? AND name='sqlite_sequence'))""", (include_sequences,))
            comparisons = [('"' + table.replace('"', '""') + '"', "*", "") for table, in tables]
            if generation_advance and name == FILES[0]:
                comparisons.remove(('"meta"', "*", ""))
                comparisons.append(("meta", "*", "WHERE k != 'writer_generation'"))
            if generation_advance and name == FILES[3]:
                comparisons = [("ownership", "account,ledger,path", "")]
        for table, fields, where in comparisons:
            old = statement(connection, table, fields, where)
            new = f"SELECT {fields} FROM current_store.{table} {where}"
            require(connection.execute(f"{old} EXCEPT {new}").fetchone() is None,
                    "authoritative coverage changed or omitted earlier evidence")
            if not protected:
                require(connection.execute(f"{new} EXCEPT {old}").fetchone() is None
                        and connection.execute(f"SELECT count(*) FROM ({old})").fetchone()
                        == connection.execute(f"SELECT count(*) FROM ({new})").fetchone(),
                        "live data differs from verified coverage")


def compatible(state, expected):
    require(state["schemas"] == expected, "release does not accept the exact all-store schema shapes")


@contextmanager
def open_lease(control, *, exclusive):
    with (control / "lock").open("rb") as stream:
        fcntl.flock(stream, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        yield stream


def record(control, payload):
    status = control / "status.json"
    write_status(status, payload)
    status.chmod(0o644)
    fsync_dir(control)


def status(control):
    return json.loads((control / "status.json").read_text(encoding="utf-8"))


def file_identities(stores):
    result = {}
    for path in stores.values():
        attributes = path.lstat()
        require(stat.S_ISREG(attributes.st_mode) and attributes.st_nlink == 1,
                "canonical store is not a private regular file")
        result[str(path.resolve())] = [attributes.st_dev, attributes.st_ino]
    return result


def begin(control, live):
    """Disable protected startups before acquiring or selecting recovery evidence."""
    with open_lease(control, exclusive=True):
        gate = {"state": "blocked", "attempt": uuid4().hex}
        record(control, gate)
        record(control, {**gate, "source_files": file_identities(live)})
        return gate["attempt"]


def seal_terminal(control, live, destination, revision):
    """Capture the surviving terminal authority during this stopped attempt."""
    with open_lease(control, exclusive=True):
        gate = status(control)
        require(gate["state"] == "blocked" and "terminal_pin" not in gate,
                "terminal authority already sealed or no blocked attempt")
        require(gate.get("source_files") == file_identities(live),
                "surviving canonical stores changed since recovery began")
        pin = snapshot(live, destination, revision)
        record(control, {**gate, "terminal_pin": pin, "terminal": str(destination.resolve())})
        return pin


def restore_isolated(source, destination, pin=None):
    manifest = load_bundle(source, pin)
    destination.mkdir(mode=0o700)
    for name in FILES:
        copy_verified(source / name, destination / name)
        same_rows(source / name, destination / name, name=name)
    artifacts = capture_artifacts(source, destination)
    require(artifacts == manifest["artifacts"], "approval artifacts changed during restore")
    packets = transfer_archive.capture(source / "transfer", destination / "transfer")
    require(transfer_archive.hashes(packets) == manifest.get("transfers", {}),
            "transfer publications changed during restore")
    write_status(destination / "manifest.json", {
        **manifest, "files": {name: digest(destination / name) for name in FILES},
    })
    fsync_dir(destination)
    fsync_dir(destination.parent)
    return load_bundle(destination)


def prepare(control, stale, authoritative, pin, staging, expected):
    with open_lease(control, exclusive=True):
        gate = status(control)
        require(gate["state"] == "blocked", "begin a new blocked recovery attempt first")
        require(isinstance(pin, str) and HEX.fullmatch(pin), "independent authoritative coverage pin required")
        require(gate.get("terminal_pin") == pin and gate.get("terminal") == str(authoritative.resolve()),
                "current recovery attempt has no matching terminal seal")
        first, latest = load_bundle(stale)["state"], load_bundle(authoritative, pin)["state"]
        compatible(first, expected)
        compatible(latest, expected)
        for key in ("account", "ledger", "owner", "learning", "supervisor_path", "identities"):
            require(first[key] == latest[key], "backup and authoritative store identities differ")
        for key in ("generation", "learning_sequence", "checkpoint"):
            require(first[key] <= latest[key], "authoritative coverage precedes backup")
        for name in FILES:
            same_rows(stale / name, authoritative / name, protected=True, name=name)
        restore_isolated(authoritative, staging, pin)
        record(control, {**gate, "state": "verified", "staging": str(staging.resolve()),
                         "manifest": digest(staging / "manifest.json")})


def install(control, live, expected):
    """Populate vacant destinations. An interrupted run may repeat identical copies."""
    with open_lease(control, exclusive=True):
        gate = status(control)
        require(gate["state"] == "verified", "no verified recovery attempt")
        staging = Path(gate["staging"])
        covered = load_bundle(staging, gate["manifest"])["state"]
        compatible(covered, expected)
        require(str(live[FILES[0]].resolve()) == covered["supervisor_path"],
                "restored supervisor path conflicts with the host fence")
        owners = {}
        for name, path in live.items():
            parent = path.parent
            info = parent.lstat()
            require(parent.is_dir() and not parent.is_symlink() and not info.st_mode & 0o077,
                    "live destination parent must already be private")
            require(not path.is_symlink() and not any(Path(str(path) + suffix).exists()
                        for suffix in ("-wal", "-shm", "-journal")), "destination has live SQLite artifacts")
            if path.exists():
                require(path.is_file() and path.stat().st_nlink == 1, "destination is not a private file")
                same_rows(staging / name, path, name=name)
            owners[name] = (info.st_uid, info.st_gid)
        for name, path in live.items():
            if not path.exists():
                copy_verified(staging / name, path)
            if os.geteuid() == 0:
                os.chown(path, *owners[name])
            os.chmod(path, 0o600)
        supervisor_path = live[FILES[0]]
        supervisor_owner = owners[FILES[0]]
        capture_artifacts(staging, supervisor_path.parent, owner=supervisor_owner)
        manifest = load_bundle(staging)
        require(artifact_digests(supervisor_path.parent) == manifest["artifacts"],
                "installed approval artifacts differ")
        packets = transfer_archive.capture(staging / "transfer", live_transfer(live), installed=True)
        require(transfer_archive.hashes(packets) == manifest.get("transfers", {}),
                "installed transfer publications differ")
        require(inspect(live, supervisor_path.resolve()) == covered, "installed set changes verified identity")
        fence = {key: covered[key] for key in ("account", "ledger", "generation", "supervisor_path")}
        record(control, {**gate, "state": "installed", "fence": fence})


def advance_fence(control, supervisor, account):
    """Run the published Agent 2 account fence as the supervisor service UID."""
    from supervisor_fence import SupervisorFence, fence_root
    with open_lease(control, exclusive=True):
        gate = status(control)
        require(gate["state"] == "installed", "no installed recovery attempt")
        covered = gate["fence"]
        require(account and hashlib.sha256(account.encode()).hexdigest() == covered["account"]
                and str(supervisor.resolve()) == covered["supervisor_path"], "wrong supervisor account or path")
        # The supervisor cannot read the research stores. Its authority state
        # and durable account registry are sufficient for this bounded step.
        registry = fence_root() / "accounts.sqlite"
        if gate.get("format") == "phoenix-managed-recovery/v3":
            visible = file_identities({"supervisor": supervisor, "registry": registry})
            require(all(gate["source_files"].get(path) == identity for path, identity in visible.items()),
                    "prepared v3 supervisor or registry identity changed")
        with closing(sqlite3.connect(uri(registry), uri=True)) as connection:
            host = connection.execute("SELECT generation,pending FROM ownership WHERE account=? AND ledger=? AND path=?",
                                      (covered["account"], covered["ledger"], str(supervisor.resolve()))).fetchone()
        with closing(sqlite3.connect(uri(supervisor), uri=True)) as connection:
            generation = int(connection.execute(
                "SELECT v FROM meta WHERE k='writer_generation'").fetchone()[0])
        previous = covered["generation"]
        if (generation, host) == (previous + 1, (previous + 1, None)):
            return
        require(host in ((previous, None), (previous, previous + 1))
                and (generation == previous or host[1] == generation == previous + 1),
                "unexpected host fence state")
        fence = SupervisorFence(supervisor, account)
        try:
            with advancing_fence(supervisor), fence.operation():
                require(fence.generation == previous + 1, "unexpected fence generation")
        finally:
            fence.close()


def finish(control, live, expected):
    """Admit only an exact covered set after Agent 2's committed generation advance."""
    with open_lease(control, exclusive=True):
        gate = status(control)
        require(gate["state"] == "installed", "no installed recovery attempt")
        staging = Path(gate["staging"])
        manifest = load_bundle(staging, gate["manifest"])
        old = manifest["state"]
        require(artifact_digests(live[FILES[0]].parent) == manifest["artifacts"],
                "live approved evidence differs from verified coverage")
        packets = transfer_archive.inventory(live_transfer(live))
        require(transfer_archive.hashes(packets) == manifest.get("transfers", {}),
                "live transfer publications differ from verified coverage")
        transfer_archive.validate_receipts(packets, live)
        current = inspect(live, live[FILES[0]].resolve())
        compatible(current, expected)
        require(current == {**old, "generation": old["generation"] + 1},
                "coverage identity or required recovery generation missing")
        for name in FILES:
            same_rows(staging / name, live[name], generation_advance=True, name=name)
        record(control, {**gate, "state": "ready", "generation": current["generation"],
                         "files": file_identities(live)})


def admit(control, generation):
    gate = status(control)
    require(type(generation) is int and generation > 0
            and gate["state"] == "ready" and gate["generation"] == generation,
            "protected writes blocked pending verified restore cutover")


def online_snapshot(control, live, destination, revision):
    """Optimistically pin a common boundary without taking the writers' lease.

    Independent SQLite monitor handles detect commits across the entire pin
    interval. Only WAL readers may stay pinned while a large copy runs.
    """
    require(re.fullmatch(r"[a-f0-9]{40}", revision) is not None, "exact source revision required")
    require(not destination.exists(), "backup destination already exists")
    needed = sum(path.stat().st_size for path in live.values())
    require(shutil.disk_usage(destination.parent).free >= 2 * needed + (1 << 30), "insufficient backup space")
    with open_lease(control, exclusive=False), tempfile.TemporaryDirectory(
            dir=destination.parent, prefix=".online-") as folder:
        check_replay_coverage(live[FILES[1]])
        gate = status(control)
        identities = file_identities(live)
        require(gate["state"] == "ready" and gate.get("files") == identities,
                "online backup requires the admitted store set")
        staging = Path(folder) / "snapshot"
        staging.mkdir(mode=0o700)
        artifacts = capture_artifacts(live[FILES[0]].parent, staging)
        packets = transfer_archive.capture(live_transfer(live), staging / "transfer")
        outputs = stores_in(staging)
        with ExitStack() as stack:
            observers = {name: stack.enter_context(closing(sqlite3.connect(uri(path), uri=True, timeout=0)))
                         for name, path in live.items()}
            versions = {name: c.execute("PRAGMA data_version").fetchone()[0] for name, c in observers.items()}
            pinned = {}
            deadline = time.monotonic() + 0.25
            for name, path in live.items():
                reader = stack.enter_context(closing(sqlite3.connect(uri(path), uri=True, timeout=0)))
                journal = reader.execute("PRAGMA journal_mode").fetchone()[0]
                reader.execute("BEGIN")
                reader.execute("SELECT count(*) FROM sqlite_schema").fetchone()
                if journal == "wal":
                    pinned[name] = reader
                else:
                    # Bound time with any reader that could delay a writer commit.
                    pages = reader.execute("PRAGMA page_count").fetchone()[0]
                    page_size = reader.execute("PRAGMA page_size").fetchone()[0]
                    if pages * page_size > 8 * 1024 * 1024:
                        raise ValueError("large online backup source must use WAL")
                    remaining = deadline - time.monotonic()
                    require(remaining > 0, "online backup pin deadline exceeded")
                    copy_connection(reader, outputs[name], timeout=remaining, sleep=0, validate=False, unpin=True)
            require(time.monotonic() <= deadline, "online backup pin deadline exceeded")
            require(all(c.execute("PRAGMA data_version").fetchone()[0] == versions[name]
                        for name, c in observers.items()), "a store changed while pinning the backup")
            require(file_identities(live) == identities, "live store file replaced while pinning")
            for name, reader in pinned.items():
                copy_connection(reader, outputs[name], unpin=True)
        require(artifact_digests(live[FILES[0]].parent) == artifacts,
                "approved evidence changed during online capture")
        require(file_identities(live) == identities, "live store file replaced during backup")
        require(transfer_archive.inventory(live_transfer(live)) == packets,
                "transfer publications changed during online capture")
        check_replay_coverage(live[FILES[1]])
        pin = seal_bundle(live, staging, revision, artifacts, packets, online=True)
        load_bundle(staging, pin)
        staging.rename(destination)
        fsync_dir(destination.parent)
        return pin


def prune_scheduled(root, clock):
    """Expire only timer-produced archives after a new verified capture."""
    candidates = []
    for path in root.iterdir():
        if not NAME.fullmatch(path.name) or path.is_symlink() or not path.is_dir():
            continue
        manifest = path / "manifest.json"
        if manifest.is_symlink() or not manifest.is_file():
            continue
        try:
            stamp = datetime.strptime(path.name, "%Y%m%dT%H%M%S%fZ").replace(tzinfo=timezone.utc)
            data = json.loads(manifest.read_bytes())
            if stamp <= clock and data.get("format") == 2 and data.get("boundary") == "online":
                candidates.append(path)
        except (OSError, ValueError, AttributeError):
            continue
    keep = keep_names([path.name for path in candidates], clock, hourly=True)
    for path in candidates:
        if path.name not in keep:
            shutil.rmtree(path)


def scheduled(control, live, root, output, revision):
    report = {"state": "failed", "attempted_at": now(), "offsite": "unconfigured"}
    try:
        with (root / ".scheduled.lock").open("ab") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            clock = datetime.now(timezone.utc)
            destination = root / clock.strftime("%Y%m%dT%H%M%S%fZ")
            pin = online_snapshot(control, live, destination, revision)
            report.update(state="verified", verified_at=now(), snapshot=destination.name,
                          manifest_sha256=pin)
            prune_scheduled(root, clock)
    except ReplayArchiveUnavailable:
        report["reason"] = "replay_archive_coverage_missing"
    except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
        report["reason"] = "recovery_busy" if isinstance(exc, BlockingIOError) else type(exc).__name__
    write_status(output, report)
    return int(report["state"] != "verified" or "reason" in report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--control", type=Path, default=CONTROL)
    sub = parser.add_subparsers(dest="command", required=True)
    restore = sub.add_parser("restore-isolated")
    restore.add_argument("source", type=Path)
    restore.add_argument("destination", type=Path)
    advance = sub.add_parser("advance-fence")
    advance.add_argument("supervisor", type=Path)
    for command in ("begin", "seal-terminal", "snapshot", "scheduled", "install", "finish", "inventory", "compatibility"):
        p = sub.add_parser(command)
        for name in ("supervisor", "research", "registry"):
            p.add_argument(name, type=Path)
        if command in ("snapshot", "seal-terminal"):
            p.add_argument("destination", type=Path)
            p.add_argument("revision")
        elif command == "scheduled":
            p.add_argument("root", type=Path)
            p.add_argument("output", type=Path)
        elif command not in ("begin", "inventory"):
            p.add_argument("expected", type=Path)
    prepare_parser = sub.add_parser("prepare")
    for name in ("stale", "authoritative", "staging", "expected"):
        prepare_parser.add_argument(name, type=Path)
    prepare_parser.add_argument("--pin", required=True)
    args = parser.parse_args()
    if args.command == "advance-fence":
        if os.geteuid() == 0:
            parser.error("advance-fence requires the supervisor service user")
        advance_fence(args.control, args.supervisor, os.environ.get("PHOENIX_PAPER_ACCOUNT_ID"))
        return
    if os.geteuid() != 0:
        parser.error("administrative recovery commands require root")
    if args.command == "restore-isolated":
        restore_isolated(args.source, args.destination)
        return
    if args.command not in ("snapshot", "scheduled", "seal-terminal", "begin", "inventory"):
        expected = json.loads(args.expected.read_text(encoding="utf-8"))
    if args.command == "prepare":
        prepare(args.control, args.stale, args.authoritative, args.pin, args.staging, expected)
        return
    live = live_stores(args.supervisor, args.research, args.registry)
    if args.command == "begin":
        print(begin(args.control, live))
    elif args.command == "seal-terminal":
        print(seal_terminal(args.control, live, args.destination, args.revision))
    elif args.command == "snapshot":
        with open_lease(args.control, exclusive=True):
            require(status(args.control)["state"] in {"blocked", "ready"}, "finish the current verification first")
            print(snapshot(live, args.destination, args.revision))
    elif args.command == "scheduled":
        return scheduled(args.control, live, args.root, args.output, os.getenv("PHOENIX_REVISION", ""))
    elif args.command == "install":
        install(args.control, live, expected)
    elif args.command == "finish":
        finish(args.control, live, expected)
    else:
        with open_lease(args.control, exclusive=True):
            found = inspect(live, args.supervisor.resolve())
            if args.command == "inventory":
                print(json.dumps(found["schemas"], sort_keys=True))
            else:
                compatible(found, expected)


if __name__ == "__main__":
    raise SystemExit(main())
