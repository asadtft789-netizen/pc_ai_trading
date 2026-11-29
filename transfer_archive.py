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


def require(condition, message):
    if not condition:
        raise ValueError(message)


def inventory(root):
    """Read immutable, bounded packet bytes. A partial publication defers capture."""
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
        for file in sorted(directory.iterdir()):
            attributes = file.lstat()
            require(re.fullmatch(r"[a-f0-9]{64}\.json", file.name)
                    and stat.S_ISREG(attributes.st_mode) and attributes.st_nlink == 1
                    and not attributes.st_mode & 0o037
                    and attributes.st_size <= execution_transfer.MAX_WIRE, "unsafe or partial transfer packet")
            raw = file.read_bytes()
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


def publish_shared(directory, packet):
    """Expose native immutable publication to the peer only after its fsync."""
    details = directory.lstat()
    require(directory.name in MAILBOX and stat.S_ISDIR(details.st_mode)
            and details.st_mode & stat.S_ISGID and not details.st_mode & 0o027,
            "unsafe installed transfer mailbox")
    path = execution_transfer.publish(directory, packet)
    # A retry of an interrupted publication may grant the same read permission.
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        saved = os.fstat(descriptor)
        require(saved.st_gid == details.st_gid and saved.st_uid == details.st_uid and saved.st_nlink == 1,
                "unexpected transfer packet ownership")
        os.fchmod(descriptor, 0o640)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    return path
