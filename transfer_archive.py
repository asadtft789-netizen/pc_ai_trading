"""Archive protected publication bytes with their committed ledger receipts."""
from contextlib import closing, ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile

import execution_transfer
from experiment_store import needed
from learning_loop import digest

# Each mailbox has one writer. Its peer reads in phoenix-transfer.
MAILBOX = {
    "decisions": ("decision", "research.sqlite", False),
    "decision-acks": ("decision", "supervisor.sqlite", True),
    "execution-facts": ("execution_fact", "supervisor.sqlite", False),
    "execution-acks": ("execution_fact", "research.sqlite", True),
}
MAX_ARCHIVE_BYTES = 8 * 1024 * 1024
PENDING = re.compile(r"\.pending-[a-z0-9_]{8}")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def inventory(root):
    """Read committed filenames, ignoring the publisher's pre-link staging files."""
    if not root.exists() and not root.is_symlink():
        return {}
    info = root.lstat()
    require(stat.S_ISDIR(info.st_mode) and not info.st_mode & 0o027, "unsafe transfer root")
    packets = {}
    total = 0
    for directory in sorted(root.iterdir()):
        info = directory.lstat()
        require(directory.name in MAILBOX and stat.S_ISDIR(info.st_mode)
                and not info.st_mode & 0o027, "unknown or unsafe transfer mailbox")
        kind, _, acknowledgment = MAILBOX[directory.name]
        entries = sorted(directory.iterdir())
        staging_links = set()
        for file in entries:
            if not PENDING.fullmatch(file.name):
                continue
            try:
                stage = file.lstat()
            except FileNotFoundError:  # Native publication finished during the scan.
                continue
            require(stat.S_ISREG(stage.st_mode) and stage.st_uid == info.st_uid
                    and stage.st_gid == info.st_gid and not stage.st_mode & 0o037,
                    "unsafe transfer staging file")
            staging_links.add((stage.st_dev, stage.st_ino))
        for file in entries:
            if PENDING.fullmatch(file.name):
                continue
            require(re.fullmatch(r"[a-f0-9]{64}\.json", file.name), "unknown transfer packet filename")
            descriptor = os.open(file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(descriptor, "rb") as stream:
                attributes = os.fstat(stream.fileno())
                native_stage = (attributes.st_dev, attributes.st_ino) in staging_links
                require(stat.S_ISREG(attributes.st_mode)
                        and (attributes.st_nlink == 1 or (attributes.st_nlink == 2 and native_stage))
                        and not attributes.st_mode & 0o037 and attributes.st_size <= execution_transfer.MAX_WIRE,
                        "unsafe or partial transfer packet")
                raw = stream.read(execution_transfer.MAX_WIRE + 1)
            require(len(raw) <= execution_transfer.MAX_WIRE, "oversized transfer packet")
            total += len(raw)
            require(total <= MAX_ARCHIVE_BYTES, "transfer archive exceeds bound")
            packet = json.loads(raw)
            body = packet["body"]
            require(set(packet) == {"body", "mac"} and execution_transfer.sha(packet["mac"])
                    and execution_transfer.canonical(packet) == raw and digest(packet) == file.stem
                    and body["channel"]["kind"] == kind and ("event" in body) == acknowledgment,
                    "transfer packet identity or direction mismatch")
            packets[f"{directory.name}/{file.name}"] = raw
    return packets


def hashes(packets):
    return {filename: hashlib.sha256(raw).hexdigest() for filename, raw in packets.items()}


def validate_receipts(packets, stores):
    """Bind published bytes to the exact authority snapshot that created them."""
    with ExitStack() as stack:
        connections = {}
        for name, raw in packets.items():
            mailbox = name.split("/", 1)[0]
            _, store, acknowledgment = MAILBOX[mailbox]
            body = json.loads(raw)["body"]
            sequence = body["sequence"]
            require(type(sequence) is int and 1 <= sequence < 10**20, "invalid transfer receipt sequence")
            identity = f"{digest(body['channel'])}/{sequence:020d}"
            if store not in connections:
                uri = Path(stores[store]).resolve().as_uri() + "?mode=ro"
                connections[store] = stack.enter_context(closing(sqlite3.connect(uri, uri=True, timeout=2)))
            connection = connections[store]
            if acknowledgment:
                saved = needed(connection, "transfer_inbox", identity)["ack"]
            else:
                saved = needed(connection, "transfer_outbox", identity)
            require(execution_transfer.canonical(saved) == raw, "published transfer is not covered by its receipt")


def capture(source, destination, *, installed=False):
    packets = inventory(source)
    prior = inventory(destination)
    require(all(packets.get(name) == raw for name, raw in prior.items()),
            "existing transfer packet differs from coverage")
    if packets and not installed:
        destination.mkdir(mode=0o700, exist_ok=True)
    for name in packets.keys() - prior.keys():
        path = destination / name
        if not installed:
            path.parent.mkdir(mode=0o700, exist_ok=True)
        details = path.parent.lstat()
        with tempfile.NamedTemporaryFile(dir=destination, prefix=".packet-") as stream:
            stream.write(packets[name])
            stream.flush()
            if installed:
                os.fchown(stream.fileno(), details.st_uid, details.st_gid)
                os.fchmod(stream.fileno(), 0o640)
            os.fsync(stream.fileno())
            os.link(stream.name, path)
        directory = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    require(inventory(destination) == packets, "transfer packet copy changed")
    return packets
