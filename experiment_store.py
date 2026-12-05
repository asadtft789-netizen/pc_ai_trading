"""Append-only experiment records in the single operational SQLite ledger."""
import json
from learning_loop import digest, encode

EXPLORATORY_SCOPE = "future_exploratory_scope/v1"
DEVELOPMENT_EXPOSURE = "future_development_exposure/v1"
OVERLAP_QUARANTINE = "future_overlap_quarantine/v1"
CONFIRMATORY_KINDS = frozenset(("dataset", "campaign", "budget", "consumption", "holdout_family", "certificate"))


class ExperimentIntegrityError(ValueError):
    """A required immutable record is missing, altered or internally inconsistent."""


def install(c):
    c.execute("""CREATE TABLE IF NOT EXISTS experiment_records(
        kind TEXT NOT NULL, id TEXT NOT NULL, body TEXT NOT NULL, sha256 TEXT NOT NULL,
        PRIMARY KEY(kind,id))""")
    for operation in ("UPDATE", "DELETE"):
        c.execute(f"""CREATE TRIGGER IF NOT EXISTS experiment_no_{operation}
            BEFORE {operation} ON experiment_records
            BEGIN SELECT RAISE(ABORT,'immutable experiment record'); END""")
    c.execute("""CREATE TRIGGER IF NOT EXISTS experiment_no_replace BEFORE INSERT ON experiment_records
        WHEN EXISTS(SELECT 1 FROM experiment_records WHERE kind=NEW.kind AND id=NEW.id)
        BEGIN SELECT RAISE(ABORT,'immutable experiment record'); END""")


def read(c, kind, identity):
    row = c.execute("SELECT body,sha256 FROM experiment_records WHERE kind=? AND id=?",
                    (kind, identity)).fetchone()
    if row is None:
        return None
    try:
        body = json.loads(row[0])
    except ValueError as exc:
        raise ExperimentIntegrityError("invalid experiment record encoding") from exc
    if row[1] != digest([kind, identity, body]):
        raise ExperimentIntegrityError("experiment record digest mismatch")
    return body


def append(c, kind, identity, body):
    if kind in CONFIRMATORY_KINDS and read(c, EXPLORATORY_SCOPE, "purpose") is not None:
        raise ExperimentIntegrityError("future exploration ledger cannot register confirmatory or holdout authority")
    previous = read(c, kind, identity)
    if previous is not None:
        if encode(previous) != encode(body):
            raise ExperimentIntegrityError(f"conflicting {kind} record")
        return
    c.execute("INSERT INTO experiment_records(kind,id,body,sha256) VALUES(?,?,?,?)",
              (kind, identity, encode(body), digest([kind, identity, body])))


def needed(c, kind, identity):
    record = read(c, kind, identity)
    if record is None:
        raise ExperimentIntegrityError(f"unregistered {kind}")
    return record


def require_unquarantined(c):
    if (read(c, EXPLORATORY_SCOPE, "purpose") is not None and c.execute(
            "SELECT 1 FROM experiment_records WHERE kind=? LIMIT 1", (OVERLAP_QUARANTINE,)).fetchone()):
        raise ExperimentIntegrityError("late-discovered overlap quarantined this exploratory ledger")
