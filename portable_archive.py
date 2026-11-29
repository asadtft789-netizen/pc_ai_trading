"""Verified research-only paired archive with a separate manifest pin."""
from contextlib import closing
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile

from adaptive_research import CLAIM, EXAM, LINK, PLAN, RECEIPT
from experiment_store import needed
from legacy_research import CLASSIFICATION, FORMAT as DIAGNOSTIC_FORMAT, digest as diagnostic_digest
from paper_store import get
from portable_session import (LEARNING, LIMIT_BYTES, RESEARCH, SESSION, checked_json, load_session,
                              private_dir, private_file, publish, sha, storage, sync_dir)
from sqlite_snapshot import copy_verified, verify
from research_diagnostics import DESIGN, KIND as DIAGNOSTIC

FORMAT = "phoenix-portable-research-archive/v1"
MANIFEST = "manifest.json"
FILES = (RESEARCH, LEARNING)
FIXTURE_RECORDS = {"exploratory_registration", "exploratory_result", CLAIM, EXAM, LINK, PLAN, RECEIPT}


def schema(c):
    from recovery_cutover import schema as fingerprint
    return fingerprint(c)


def fixture_record(kind, identity, body):
    if body.get("origin") != "synthetic":
        return False
    if kind == DIAGNOSTIC:
        archive, source, scope, finding = (body.get(k) for k in ("archive_sha256", "source_sha256", "scope", "finding"))
        return (set(body) == {"format", "classification", "archive_sha256", "source_sha256", "origin", "scope", "finding"}
                and body["format"] == DIAGNOSTIC_FORMAT and body["classification"] == CLASSIFICATION
                and all(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) for value in (archive, source))
                and isinstance(finding, str) and finding in DESIGN
                and scope in ("trend_up", "trend_down", "range_quiet", "vol_expansion")
                and identity == diagnostic_digest([kind, DIAGNOSTIC_FORMAT, archive, "synthetic", scope, finding]))
    return kind in FIXTURE_RECORDS


def inventory(directory, session):
    # Check the provenance of committed facts and the two-store learning binding.
    from portable_research import check_binding

    with closing(sqlite3.connect((directory / RESEARCH).as_uri() + "?mode=ro", uri=True)) as c:
        c.execute("PRAGMA trusted_schema=OFF")
        verify(c)
        check_binding(c, session)
        if (any(c.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone()
                for table in ("intents", "fills", "strategies"))
                or c.execute("SELECT 1 FROM research_evidence WHERE origin != 'synthetic' LIMIT 1").fetchone()):
            raise ValueError("portable archive contains non-fixture or protected records")
        for kind, identity in c.execute("SELECT kind,id FROM experiment_records"):
            if not fixture_record(kind, identity, needed(c, kind, identity)):
                raise ValueError("portable archive contains non-fixture or protected records")
        checkpoint = int(get(c, "portable_next_step", 0))
        if not 1 <= checkpoint <= session["steps"]:
            raise ValueError("complete at least one fixture tick before export")
        last = json.loads(get(c, f"portable_measurement/{checkpoint:02d}", "{}"))
        if last.get("checkpoint") != checkpoint:
            raise ValueError("portable measurement checkpoint is missing")
        learning_id, owner = (get(c, key) for key in ("learning_store", "learning_owner"))
        sequence = int(get(c, "learning_consumed_seq", 0))
        shapes = {RESEARCH: schema(c)}
    with closing(sqlite3.connect((directory / LEARNING).as_uri() + "?mode=ro", uri=True)) as c:
        c.execute("PRAGMA trusted_schema=OFF")
        verify(c)
        shapes[LEARNING] = schema(c)
        bound = {k: json.loads(v) for k, v in c.execute("SELECT k,v FROM ll_meta WHERE k IN ('store_id','owner')")}
        receipts = c.execute("SELECT coalesce(max(seq),0) FROM ll_receipts").fetchone()[0]
        if not learning_id or not owner or bound != {"store_id": learning_id, "owner": owner} or receipts < sequence:
            raise ValueError("portable archive learning identity or checkpoint mismatch")
    return {"schemas": shapes, "checkpoint": checkpoint, "learning_store": learning_id,
            "learning_owner": owner, "learning_checkpoint": sequence, "learning_receipts": receipts}


def inspect(archive, pin):
    private_dir(archive)
    if {p.name for p in archive.iterdir()} != {*FILES, MANIFEST}:
        raise ValueError("portable archive has unexpected contents")
    manifest = checked_json(archive / MANIFEST)
    if not re.fullmatch(r"[a-f0-9]{64}", pin) or sha(archive / MANIFEST) != pin:
        raise ValueError("portable archive manifest does not match the trusted pin")
    session = manifest.get("session", {})
    if (manifest.get("format") != FORMAT or session.get("origin") != "synthetic"
            or session.get("format") != "phoenix-portable-research-session/v1"
            or manifest.get("authority") != "research-only"):
        raise ValueError("unsupported portable archive provenance")
    if set(manifest["sha256"]) != set(FILES) or sum(private_file(archive / name).st_size for name in FILES) > LIMIT_BYTES:
        raise ValueError("portable archive has invalid file inventory")
    if any(sha(archive / name) != manifest["sha256"][name] for name in FILES):
        raise ValueError("portable archive store checksum mismatch")
    if inventory(archive, session) != manifest["state"]:
        raise ValueError("portable archive state differs from its inventory")
    return manifest


def export(root, destination):
    """Caller holds the single session writer lease."""
    session = load_session(root)
    if storage(root)["store_bytes"] > LIMIT_BYTES:
        raise ValueError("portable session exceeds archive cap")
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".portable-export-") as work:
        stage = Path(work) / "archive"
        stage.mkdir(mode=0o700)
        for name in FILES:
            copy_verified(root / "store" / name, stage / name)
        manifest = {"format": FORMAT, "authority": "research-only", "session": session,
                    "state": inventory(stage, session), "sha256": {name: sha(stage / name) for name in FILES}}
        publish(stage / MANIFEST, manifest)
        pin = sha(stage / MANIFEST)
        inspect(stage, pin)
        destination.mkdir(mode=0o700)
        stage.rename(destination)  # Only replaces the empty directory this invocation reserved.
        sync_dir(destination.parent)
    return pin


def restore(archive, root, pin):
    manifest = inspect(archive, pin)
    root.mkdir(mode=0o700)
    store = root / "store"
    store.mkdir(mode=0o700)
    for name in FILES:
        # Copy exact bytes to retain the independently pinned source checksums.
        with (archive / name).open("rb") as source, (store / name).open("xb") as target:
            shutil.copyfileobj(source, target, length=128 * 1024)
            target.flush()
            os.fsync(target.fileno())
        if sha(store / name) != manifest["sha256"][name]:
            raise ValueError("portable archive changed during restore")
    if inventory(store, manifest["session"]) != manifest["state"]:
        raise ValueError("restored portable state differs from independently pinned archive")
    sync_dir(store)
    publish(root / SESSION, manifest["session"])
    sync_dir(root.parent)
    from portable_report import write_view
    write_view(root, manifest["session"])
