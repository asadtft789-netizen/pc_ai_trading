"""Version 3 stopped-authority archives and fenced admission of surviving stores."""
import argparse
from contextlib import ExitStack, closing, contextmanager
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import tempfile

from backup_sets import digest
import managed_recovery_evidence as evidence
import recovery_cutover as recovery
from replay_layout import replay_store_path
from sqlite_snapshot import verify
import transfer_archive

FORMAT = "phoenix-managed-recovery/v3"
PLAN = "phoenix-managed-evidence/v1"
MAX_PLAN = 96 * 1024
MAX_BLOB = 96 * 1024**2
MAX_TOTAL_BLOBS = 512 * 1024**2
STORES = (*recovery.FILES, "experience.sqlite", "collector.sqlite")
HEX = recovery.HEX
require = recovery.require


def regular(path):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and not info.st_mode & 0o022,
            "archive input must be a single-link regular file with protected writes")
    return info


def load_pinned_json(path, maximum, pin, mismatch):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and not info.st_mode & 0o022
                and info.st_size <= maximum, "archive metadata is unsafe or exceeds its bound")
        raw = stream.read(maximum + 1)
    require(len(raw) <= maximum and HEX.fullmatch(pin) and sha256(raw).hexdigest() == pin, mismatch)
    return json.loads(raw)


def read_plan(path, pin):
    require(regular(path).st_size <= MAX_PLAN, "independent evidence plan exceeds its bound")
    raw = path.read_bytes()
    require(HEX.fullmatch(pin) and sha256(raw).hexdigest() == pin, "independent evidence plan pin mismatch")
    value = json.loads(raw)
    require(isinstance(value, dict) and set(value) == {"format", "attempt", "revision", "artifacts"}
            and value["format"] == PLAN and isinstance(value["revision"], str)
            and re.fullmatch(r"[0-9a-f]{40}", value["revision"])
            and isinstance(value["attempt"], str) and re.fullmatch(r"[0-9a-f]{32}", value["attempt"]),
            "invalid managed evidence plan")
    artifacts = value["artifacts"]
    require(isinstance(artifacts, dict) and 0 < len(artifacts) <= 512
            and all(HEX.fullmatch(key) and isinstance(kind, str) and kind in evidence.KINDS
                    for key, kind in artifacts.items()),
            "unsupported managed dependency inventory")
    return value


def live_paths(supervisor, research, registry, collector):
    stores = recovery.live_stores(supervisor, research, registry)
    stores.update({"experience.sqlite": replay_store_path(research), "collector.sqlite": collector})
    return stores


@contextmanager
def collector_stopped(journal, inbox):
    # Collector.open takes the private and inbox writer locks in this order.
    require(journal.parent.resolve() != inbox.resolve(), "collector custody and inbox must be separate")
    with ExitStack() as stack:
        for directory in (journal.parent, inbox):
            require(directory.resolve() == directory.absolute(), "collector directory alias refused")
            path = directory / ".writer.lock"
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            stream = stack.enter_context(os.fdopen(descriptor, "rb"))
            lock_info = os.fstat(stream.fileno())
            require(stat.S_ISREG(lock_info.st_mode) and lock_info.st_nlink == 1
                    and not lock_info.st_mode & 0o077, "collector writer lock is unsafe")
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def copy_file(source, target, *, limit=MAX_BLOB, pin=None):
    attributes = regular(source)
    require(0 < attributes.st_size <= limit, "archive dependency exceeds size bound")
    with source.open("rb") as stream, target.open("xb") as out:
        shutil.copyfileobj(stream, out, length=128 * 1024)
        out.flush()
        os.fsync(out.fileno())
    current = regular(source)
    require((attributes.st_dev, attributes.st_ino, attributes.st_size, attributes.st_mtime_ns)
            == (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns)
            and (pin is None or digest(target) == pin), "pinned archive dependency changed")


def inventory(directory, plan, supervisor_path):
    core = recovery._inspect_bound_stores(recovery.stores_in(directory), supervisor_path, sealed=True)
    schemas = {}
    for name in STORES[4:]:
        with evidence.open_sealed(directory / name) as c:
            verify(c)
            schemas[name] = recovery.schema(c)
    with evidence.open_sealed(directory / "research.sqlite") as c:
        research = {
            "replay": evidence.verify_replay(directory, plan["artifacts"], c),
            "collector": evidence.verify_collector(directory, plan["artifacts"], c),
            "paper_confirmations": evidence.verify_paper(directory, plan["artifacts"], c,
                                                         core["identities"]["supervisor.sqlite"]),
        }
    result = {"core": core, "extra_schemas": schemas, **research}
    experimental = evidence.verify_experimental(directory, plan["artifacts"])
    if experimental:
        result["experimental_permits"] = experimental
    return result


def verify_artifacts(root, planned):
    directory = root / "artifacts"
    require(directory.is_dir() and not directory.is_symlink()
            and {p.name for p in directory.iterdir()} == set(planned), "source dependency set is incomplete")
    total = 0
    for pin in planned:
        path = directory / pin
        size = regular(path).st_size
        total += size
        require(0 < size <= MAX_BLOB and total <= MAX_TOTAL_BLOBS and digest(path) == pin,
                "pinned original dependency differs")


def verify_publications(root):
    directory = root / "collector-inbox"
    require(directory.is_dir() and not directory.is_symlink(), "collector mailbox missing")
    result, total = {}, 0
    for path in directory.iterdir():
        size = regular(path).st_size
        total += size
        require(0 < size <= 1_048_576 and total <= 64 * 1024**2 and len(result) < 12_003,
                "collector mailbox exceeds approved bounds")
        result[path.name] = digest(path)
    return result


def load_archive(root, terminal_pin):
    require(root.is_dir() and not root.is_symlink(), "terminal archive directory required")
    manifest = load_pinned_json(root / "manifest.json", 4 * 1024**2, terminal_pin,
                                "independent terminal pin mismatch")
    require(manifest.get("format") == FORMAT and set(manifest["files"]) == set(STORES),
            "unsupported managed archive format")
    plan = read_plan(root / "plan.json", manifest["plan_pin"])
    require(manifest["attempt"] == plan["attempt"] and manifest["revision"] == plan["revision"],
            "terminal attempt or source revision mismatch")
    allowed = {*STORES, "artifacts", "collector-inbox", "plan.json", "manifest.json"}
    if manifest["approvals"]:
        allowed.add("approved-evidence")
    if manifest["transfers"]:
        allowed.add("transfer")
    require({path.name for path in root.iterdir()} == allowed, "unexpected archive files or SQLite sidecars")
    for name in STORES:
        regular(root / name)
        require(digest(root / name) == manifest["files"][name], "archived store checksum mismatch")
    verify_artifacts(root, plan["artifacts"])
    require(verify_publications(root) == manifest["collector_inbox"], "collector mailbox checksum mismatch")
    require(recovery.artifact_digests(root) == manifest["approvals"], "supervisor approval inventory differs")
    packets = transfer_archive.inventory(root / "transfer")
    require(transfer_archive.hashes(packets) == manifest["transfers"], "transfer receipt inventory differs")
    transfer_archive.validate_receipts(packets, recovery.stores_in(root))
    actual = inventory(root, plan, manifest["state"]["core"]["supervisor_path"])
    require(actual == manifest["state"], "terminal store identities or evidence differ")
    return manifest


def publish_new(staging, destination):
    # Reserve the destination before moving an already verified set into it.
    destination.mkdir(mode=0o700)
    staging.rename(destination)
    recovery.fsync_dir(destination.parent)


def seal(control, stores, collector_inbox, source_artifacts, plan_path, plan_pin, destination):
    plan = read_plan(plan_path, plan_pin)
    with recovery.open_lease(control, exclusive=True), collector_stopped(stores["collector.sqlite"], collector_inbox):
        gate = recovery.status(control)
        identities = recovery.file_identities(stores)
        require(gate["state"] == "blocked" and gate["attempt"] == plan["attempt"] and "terminal_pin" not in gate
                and len(identities) == len(STORES) and gate.get("source_files") == identities,
                "current stopped attempt does not bind the complete surviving store set")
        require(source_artifacts.is_dir() and source_artifacts.resolve() == source_artifacts.absolute(),
                "operator-controlled source inventory directory required")
        estimated = sum(path.stat().st_size for path in stores.values())
        for path in stores.values():
            for suffix in ("-wal", "-journal"):
                sidecar = path.with_name(path.name + suffix)
                if sidecar.exists():
                    estimated += regular(sidecar).st_size
        publications = [path for path in collector_inbox.iterdir() if path.name != ".writer.lock"]
        published_bytes = sum(regular(path).st_size for path in publications)
        require(len(publications) <= 12_003 and published_bytes <= 64 * 1024**2,
                "collector mailbox exceeds approved bounds")
        estimated += sum(regular(source_artifacts / pin).st_size for pin in plan["artifacts"])
        require(shutil.disk_usage(destination.parent).free >= 2 * (estimated + published_bytes) + 1_073_741_824,
                "insufficient space for stopped archive and verification")
        with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".managed-seal-") as tmp:
            stage = Path(tmp) / "terminal"
            stage.mkdir(mode=0o700)
            for name, path in stores.items():
                recovery.copy_quiescent(path, stage / name)
            output = stage / "artifacts"
            output.mkdir(mode=0o700)
            for pin in plan["artifacts"]:
                copy_file(source_artifacts / pin, output / pin, pin=pin)
            copy_file(plan_path, stage / "plan.json", limit=MAX_PLAN, pin=plan_pin)
            inbox = stage / "collector-inbox"
            inbox.mkdir(mode=0o700)
            for path in publications:
                copy_file(path, inbox / path.name, limit=1_048_576)
            approvals = recovery.capture_artifacts(stores["supervisor.sqlite"].parent, stage)
            packets = transfer_archive.capture(recovery.live_transfer(stores), stage / "transfer")
            manifest = {
                "format": FORMAT, "revision": plan["revision"], "attempt": plan["attempt"], "plan_pin": plan_pin,
                "files": {name: digest(stage / name) for name in STORES}, "state": inventory(
                    stage, plan, str(stores["supervisor.sqlite"].resolve())),
                "collector_inbox": verify_publications(stage),
                "approvals": approvals, "transfers": transfer_archive.hashes(packets),
                "source_files": identities,
            }
            recovery.write_status(stage / "manifest.json", manifest)
            terminal_pin = digest(stage / "manifest.json")
            load_archive(stage, terminal_pin)
            require(recovery.file_identities(stores) == identities, "stopped store identities changed")
            sync_tree(stage)
            publish_new(stage, destination)
        recovery.record(control, {**gate, "terminal_pin": terminal_pin, "terminal": str(destination.resolve()),
                                  "format": FORMAT})
    return terminal_pin


def sync_tree(root):
    for directory, _, names in os.walk(root, topdown=False):
        for name in names:
            with (Path(directory) / name).open("rb") as stream:
                os.fsync(stream.fileno())
        recovery.fsync_dir(Path(directory))


def copy_archive(source, destination, pin):
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".managed-restore-") as tmp:
        staging = Path(tmp) / "isolated"
        shutil.copytree(source, staging, symlinks=True)
        load_archive(staging, pin)
        sync_tree(staging)
        publish_new(staging, destination)


def restore_isolated(control, source, destination, pin):
    with recovery.open_lease(control, exclusive=True):
        gate = recovery.status(control)
        require(gate["state"] == "blocked" and gate.get("format") == FORMAT and gate.get("terminal_pin") == pin,
                "archive lacks the current stopped terminal authority")
        terminal = load_archive(source, pin)
        require(terminal["attempt"] == gate["attempt"] and terminal["source_files"] == gate["source_files"],
                "past terminal archive cannot restore current authority")
        copy_archive(source, destination, pin)
        # Installed successor advancement remains the existing authority's responsibility.
        return terminal


def admit_surviving(control, stores, inbox, terminal, pin, compatibility, compatibility_pin, *, finish=False):
    """Admit the exact stopped originals after a single verified fence advance."""
    with recovery.open_lease(control, exclusive=True), collector_stopped(stores["collector.sqlite"], inbox):
        gate = recovery.status(control)
        state = "installed" if finish else "blocked"
        require(gate["state"] == state and gate.get("format") == FORMAT and gate.get("terminal_pin") == pin
                and gate.get("terminal") == str(terminal.resolve()), "current attempt lacks matching v3 terminal authority")
        manifest = load_archive(terminal, pin)
        identities = recovery.file_identities(stores)
        require(gate["attempt"] == manifest["attempt"] and gate["source_files"] == identities == manifest["source_files"],
                "surviving v3 store identities changed")
        accepted = load_pinned_json(compatibility, MAX_PLAN, compatibility_pin,
                                    "independent forward and rollback inventory pin missing")
        core = manifest["state"]["core"]
        schemas = {**core["schemas"], **manifest["state"]["extra_schemas"]}
        require(set(accepted) == {"attempt", "revision", "rollback_revision", "forward", "rollback"}
                and accepted["attempt"] == gate["attempt"] and re.fullmatch("[0-9a-f]{40}", accepted["revision"])
                and re.fullmatch("[0-9a-f]{40}", accepted["rollback_revision"])
                and accepted["forward"] == schemas == accepted["rollback"],
                "installed or rollback release schema is not verified")
        fence = {k: core[k] for k in ("account", "ledger", "generation", "supervisor_path")}
        if finish:
            require(gate["compatibility_pin"] == compatibility_pin and gate["fence"] == fence,
                    "verified v3 fence or compatibility pin changed")
        live_core = recovery._inspect_bound_stores(
            {name: stores[name] for name in recovery.FILES}, stores["supervisor.sqlite"].resolve())
        generation = core["generation"] + int(finish)
        require(live_core == {**core, "generation": generation}, "unexpected v3 host fence or canonical state")
        for name, path in stores.items():
            with closing(sqlite3.connect(recovery.uri(path), uri=True)) as connection:
                require(recovery.schema(connection) == schemas[name], "surviving store schema changed")
            recovery.same_rows(terminal / name, path, name=name, generation_advance=finish, include_sequences=True)
        require(recovery.artifact_digests(stores["supervisor.sqlite"].parent) == manifest["approvals"],
                "surviving supervisor approvals changed")
        packets = transfer_archive.inventory(recovery.live_transfer(stores))
        require(transfer_archive.hashes(packets) == manifest["transfers"], "surviving transfer packets changed")
        transfer_archive.validate_receipts(packets, stores)
        files = {}
        for path in inbox.iterdir():
            if path.name != ".writer.lock":
                regular(path)
                files[path.name] = digest(path)
        require(files == manifest["collector_inbox"], "surviving collector publications changed")
        if finish:
            recovery.record(control, {**gate, "state": "ready", "generation": generation, "files": identities,
                                      "admitted_revision": accepted["revision"]})
        else:
            recovery.record(control, {**gate, "state": "installed", "fence": fence,
                                      "compatibility_pin": compatibility_pin})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--control", type=Path, default=recovery.CONTROL)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("begin", "seal", "prepare-surviving", "finish-surviving"):
        p = sub.add_parser(name)
        for store in ("supervisor", "research", "registry", "collector"):
            p.add_argument(store, type=Path)
        if name == "seal":
            for path in ("inbox", "artifacts", "plan", "destination"):
                p.add_argument(path, type=Path)
            p.add_argument("--plan-pin", required=True)
        elif name in ("prepare-surviving", "finish-surviving"):
            for path in ("inbox", "terminal", "compatibility"):
                p.add_argument(path, type=Path)
            p.add_argument("--pin", required=True)
            p.add_argument("--compatibility-pin", required=True)
    for name in ("verify", "restore-isolated"):
        p = sub.add_parser(name)
        p.add_argument("source", type=Path)
        p.add_argument("--pin", required=True)
        if name == "restore-isolated":
            p.add_argument("destination", type=Path)
    args = parser.parse_args()
    if args.command != "verify" and args.control.resolve() == recovery.CONTROL and os.geteuid() != 0:
        parser.error("the installed recovery control requires the authorized maintenance identity")
    if args.command in ("verify", "restore-isolated"):
        manifest = (load_archive(args.source, args.pin) if args.command == "verify"
                    else restore_isolated(args.control, args.source, args.destination, args.pin))
        print(json.dumps({"format": FORMAT, "attempt": manifest["attempt"], "revision": manifest["revision"],
                          "admission_changed": False}))
        return
    stores = live_paths(args.supervisor, args.research, args.registry, args.collector)
    if args.command == "begin":
        print(recovery.begin(args.control, stores))
    elif args.command == "seal":
        print(seal(args.control, stores, args.inbox, args.artifacts, args.plan, args.plan_pin, args.destination))
    else:
        admit_surviving(args.control, stores, args.inbox, args.terminal, args.pin,
                        args.compatibility, args.compatibility_pin, finish=args.command == "finish-surviving")


if __name__ == "__main__":
    main()
