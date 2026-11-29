"""Admit legacy knowledge as unattributed text from a pinned, detached copy."""
from contextlib import closing
import re
import sqlite3
import time

from phoenix_inspect import stable_attributes
from paper_store import db, get, put
from portable_research import check_binding
from portable_session import RESEARCH, load_session, private_dir, private_file, sha, source_digest
from rule_review import retain_unattributed

MAX_RULES = 5000


def import_legacy(root, source, pin):
    staging = root.parent / "imports"
    private_dir(staging)
    if (source.parent != staging or source.suffix not in (".db", ".sqlite", ".sqlite3")
            or not re.fullmatch(r"[a-f0-9]{64}", pin)):
        raise ValueError("stage a detached SQLite copy in the private imports directory")
    if private_file(source).st_size > 512 * 1024**2 or sha(source) != pin:
        raise ValueError("legacy source size or independent pin mismatch")
    stable_attributes(source)
    manifest = load_session(root)
    if source_digest() != manifest["source"]:
        raise ValueError("use the original source revision for this portable session")
    target = root / "store" / RESEARCH
    with db(target) as c:
        check_binding(c, manifest)
        if get(c, "portable_legacy_import/" + pin) is not None:
            return {"state": "already_imported", "authority": "unattributed"}
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro&immutable=1", uri=True)) as c:
        c.execute("PRAGMA trusted_schema=OFF")
        deadline = time.monotonic() + 8
        c.set_progress_handler(lambda: time.monotonic() > deadline, 10000)
        if (c.execute("PRAGMA quick_check").fetchall() != [("ok",)]
                or c.execute("PRAGMA foreign_key_check").fetchone()):
            raise ValueError("legacy SQLite integrity check failed")
        columns = {row[1] for row in c.execute("PRAGMA table_info(rules)")}
        text = next((name for name in ("rule_text", "text") if name in columns), None)
        if not text or "id" not in columns:
            raise ValueError("unrecognized legacy rule layout")
        if c.execute(f"""SELECT 1 FROM rules WHERE id IS NULL OR {text} IS NULL
                     OR length(CAST(id AS TEXT))>256 OR length({text})>8192 LIMIT 1""").fetchone():
            raise ValueError("legacy rule exceeds attribution budget")
        rows = c.execute(f"SELECT CAST(id AS TEXT),{text} FROM rules ORDER BY id LIMIT ?", (MAX_RULES + 1,)).fetchall()
        if len(rows) > MAX_RULES or any(not isinstance(body, str) for _, body in rows):
            raise ValueError("legacy rule exceeds attribution budget")
    stable_attributes(source)
    if sha(source) != pin:
        raise ValueError("staged legacy file changed while reading")
    # This importer writes only rules and unattributed reflections. If the
    # process stops before provenance is saved, the same IDs replay safely.
    retain_unattributed(target, rows)
    with db(target, True) as c:
        put(c, "portable_legacy_import/" + pin, len(rows))
    return {"state": "imported", "authority": "unattributed", "rules": len(rows), "source_sha256": pin}
