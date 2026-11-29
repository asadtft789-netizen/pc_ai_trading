"""Durable development requests. All deadlines are Unix seconds in UTC."""
import json
import math
import signal
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from experiment_store import ExperimentIntegrityError
from research_consumers import ResearchRetry, sqlite_contended
from paper_order_policy import WriterBusy as WorkerBusy, writer_lock
from paper_store import db, get, put
from research_admission import reserve_variants


MAX_ATTEMPTS = 2
BATCH_SECONDS = 90
TERMINAL = ("completed", "failed", "expired")
INTEGRITY_HOLD = "research_queue_integrity_hold"


def install_jobs(c):
    c.execute("""CREATE TABLE IF NOT EXISTS research_jobs (
        id TEXT PRIMARY KEY, batch TEXT NOT NULL, lane INTEGER NOT NULL CHECK(lane BETWEEN 0 AND 4),
        priority INTEGER NOT NULL, registered_at REAL NOT NULL, deadline REAL NOT NULL,
        request TEXT NOT NULL, state TEXT NOT NULL
            CHECK(state IN ('queued','running','retry','completed','failed','expired')),
        attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts BETWEEN 0 AND 2),
        reason TEXT, result TEXT, terminal_seq INTEGER UNIQUE)""")
    c.execute("""CREATE TABLE IF NOT EXISTS research_candidate_slots (
        id TEXT PRIMARY KEY, issued_at REAL NOT NULL, deadline REAL NOT NULL, reason TEXT, state TEXT NOT NULL
            CHECK(state IN ('reserved','registered','duplicate','invalid','unavailable','expired')),
        job TEXT UNIQUE REFERENCES research_jobs(id))""")
    c.execute("""CREATE INDEX IF NOT EXISTS pending_candidate_slots
                 ON research_candidate_slots(deadline) WHERE state='reserved'""")
    c.execute("""CREATE UNIQUE INDEX IF NOT EXISTS one_running_research_job
                 ON research_jobs(state) WHERE state='running'""")
    c.execute("""CREATE INDEX IF NOT EXISTS pending_research_batch ON research_jobs(batch,state)""")
    c.execute("""CREATE INDEX IF NOT EXISTS pending_research_deadline ON research_jobs(state,deadline)""")
    c.execute("""CREATE TABLE IF NOT EXISTS research_job_events (
        seq INTEGER PRIMARY KEY, job TEXT NOT NULL REFERENCES research_jobs(id), at REAL NOT NULL,
        state TEXT NOT NULL, attempt INTEGER NOT NULL, reason TEXT)""")
    c.execute("""CREATE TRIGGER IF NOT EXISTS frozen_research_request
        BEFORE UPDATE OF id,batch,lane,priority,registered_at,deadline,request ON research_jobs
        BEGIN SELECT RAISE(ABORT,'immutable development request'); END""")
    c.execute("""CREATE TRIGGER IF NOT EXISTS final_research_job
        BEFORE UPDATE ON research_jobs WHEN OLD.terminal_seq IS NOT NULL
        BEGIN SELECT RAISE(ABORT,'terminal development result'); END""")


def _encode(payload):
    if not isinstance(payload, dict):
        raise ValueError("expected a structured research record")
    return json.dumps(payload, sort_keys=True, allow_nan=False, separators=(",", ":"))


def candidate_slot(c, slot_id):
    row = c.execute("SELECT * FROM research_candidate_slots WHERE id=?", (slot_id,)).fetchone()
    return dict(row) if row else None


def reserve_candidate(c, slot_id, *, now=None, deadline=None):
    """Debit a deterministic proposal slot *before* generating, including failed attempts.

    Only the caller receiving True may generate. An interruption after this commit
    consumes the slot. The next worker expires abandoned slots without reissuing them.
    """
    now = time.time() if now is None else now
    deadline = now + BATCH_SECONDS if deadline is None else deadline
    if (not isinstance(slot_id, str) or not slot_id
            or not math.isfinite(now) or not math.isfinite(deadline) or deadline <= now):
        raise ValueError("invalid candidate reservation")
    if c.execute("SELECT 1 FROM research_candidate_slots WHERE id=?", (slot_id,)).fetchone():
        return False
    day = datetime.fromtimestamp(now, timezone.utc).date().isoformat()
    if not reserve_variants(c, 1, day):
        return False
    c.execute("""INSERT INTO research_candidate_slots(id,issued_at,deadline,state)
                 VALUES(?,?,?,'reserved')""", (slot_id, now, min(deadline, now + BATCH_SECONDS)))
    return True


def close_candidate(c, slot_id, reason):
    """Record why a spent proposal slot produced no request."""
    if reason not in ("duplicate", "invalid", "unavailable"):
        raise ValueError("invalid candidate disposition")
    changed = c.execute("""UPDATE research_candidate_slots SET state=?,reason=?
                           WHERE id=? AND state='reserved'""", (reason, reason, slot_id))
    if not changed.rowcount:
        prior = c.execute("SELECT state FROM research_candidate_slots WHERE id=?", (slot_id,)).fetchone()
        if prior is None or prior[0] not in (reason, "expired"):
            raise ValueError("candidate reservation unavailable")


def register_job(c, job_id, request, *, batch, lane, priority, deadline, now=None, slot_id=None):
    """Register once, freeze the priority/deadline and debit before evaluating a candidate."""
    now = time.time() if now is None else now
    if (not isinstance(job_id, str) or not job_id or not isinstance(batch, str) or not batch
            or type(lane) is not int or not 0 <= lane < 5 or type(priority) is not int
            or not math.isfinite(now) or not math.isfinite(deadline)):
        raise ValueError("invalid development request")
    payload = _encode(request)
    old = c.execute("SELECT request,batch,lane FROM research_jobs WHERE id=?", (job_id,)).fetchone()
    slot = None
    if slot_id is not None:
        slot = c.execute("SELECT state,job,deadline FROM research_candidate_slots WHERE id=?",
                         (slot_id,)).fetchone()
        if slot is None:
            raise ValueError("missing candidate reservation")
    if old:
        if tuple(old) != (payload, batch, lane) or (slot and slot["job"] != job_id):
            raise ValueError("development request ID collision")
        return True
    if slot is None:
        day = datetime.fromtimestamp(now, timezone.utc).date().isoformat()
        if not reserve_variants(c, 1, day):
            return False
    else:
        if slot["state"] == "expired":
            return False
        if slot["state"] != "reserved":
            raise ValueError("candidate reservation already spent")
        if slot["deadline"] <= now:
            c.execute("""UPDATE research_candidate_slots SET state='expired',reason='proposal_deadline'
                         WHERE id=?""", (slot_id,))
            return False
        deadline = min(deadline, slot["deadline"])
    c.execute("""INSERT INTO research_jobs
        (id,batch,lane,priority,registered_at,deadline,request,state)
        VALUES(?,?,?,?,?,?,?,'queued')""",
              (job_id, batch, lane, priority, now, min(deadline, now + BATCH_SECONDS), payload))
    if slot is not None:
        c.execute("UPDATE research_candidate_slots SET state='registered',job=? WHERE id=?", (job_id, slot_id))
    c.execute("""INSERT INTO research_job_events(job,at,state,attempt)
        VALUES(?,?,'queued',0)""", (job_id, now))
    return True


def _record(row):
    if row is None:
        return None
    result = dict(row)
    result["request"] = json.loads(row["request"])
    result["result"] = json.loads(row["result"]) if row["result"] is not None else None
    return result


def job_record(c, job_id):
    return _record(c.execute("SELECT * FROM research_jobs WHERE id=?", (job_id,)).fetchone())


def terminal_records(c, *, batch=None, after=0, limit=100):
    """Cursor over committed terminal transitions for crash-safe, independent lesson consumers."""
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError("invalid terminal record page size")
    rows = c.execute("""SELECT * FROM research_jobs WHERE terminal_seq > ?
        AND (? IS NULL OR batch=?) ORDER BY terminal_seq LIMIT ?""", (after, batch, batch, limit))
    return [_record(row) for row in rows]


def heavy_worker(path):
    """One evaluation owner per operational store, separate from the supervisor's lock."""
    database = Path(path).resolve()
    return writer_lock(database.with_name(database.name + ".research.worker"))


def _transition(c, job_id, state, at, attempts, reason=None, result=None):
    event = c.execute("""INSERT INTO research_job_events(job,at,state,attempt,reason)
                         VALUES(?,?,?,?,?)""", (job_id, at, state, attempts, reason))
    seq = event.lastrowid if state in TERMINAL else None
    c.execute("""UPDATE research_jobs SET state=?,attempts=?,reason=?,result=?,terminal_seq=?
                 WHERE id=?""", (state, attempts, reason, result, seq, job_id))


def _recover(c, at):
    if get(c, INTEGRITY_HOLD) is not None:
        raise ExperimentIntegrityError("research queue integrity hold")
    c.execute("""UPDATE research_candidate_slots SET state='expired',reason='proposal_deadline'
                 WHERE state='reserved' AND deadline <= ?""", (at,))
    # The OS lock proves that a recorded running job lost its previous owner.
    for row in c.execute("""SELECT id,attempts,deadline FROM research_jobs
            WHERE state='running' OR (state IN ('queued','retry') AND deadline <= ?)
            ORDER BY registered_at,id""", (at,)).fetchall():
        if row["deadline"] <= at:
            state, reason = "expired", "deadline"
        else:
            state = "retry" if row["attempts"] < MAX_ATTEMPTS else "failed"
            reason = "worker_interrupted"
        _transition(c, row["id"], state, at, row["attempts"], reason)


def recover_jobs(path, *, clock=time.time):
    """Expire abandoned work even when the next tick has no usable market inputs."""
    try:
        with heavy_worker(path), db(path, True) as c:
            _recover(c, clock())
    except WorkerBusy:
        return


def _claim(c, batch, at):
    _recover(c, at)
    row = c.execute("""SELECT id,deadline,request,attempts FROM research_jobs
        WHERE state IN ('queued','retry') AND (? IS NULL OR batch=?)
        ORDER BY priority DESC, attempts, registered_at, id LIMIT 1""", (batch, batch)).fetchone()
    if row:
        _transition(c, row["id"], "running", at, row["attempts"] + 1)
    return row


class _Deadline(BaseException):
    """Skip evaluator exception handlers when the Oracle worker exhausts its deadline."""


@contextmanager
def _alarm(seconds):
    # The Linux daemon evaluates in its main thread. Preserve existing application alarms.
    supported = hasattr(signal, "setitimer") and threading.current_thread() is threading.main_thread()
    if not supported or signal.getitimer(signal.ITIMER_REAL) != (0.0, 0.0):
        yield
        return

    def interrupt(signum, frame):
        raise _Deadline()

    previous = signal.signal(signal.SIGALRM, interrupt)
    try:
        signal.setitimer(signal.ITIMER_REAL, seconds)
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def run_next(path, evaluate, *, batch=None, clock=time.time):
    """Run one frozen request outside write transactions. Return None when busy or idle.

    Evaluation callbacks must be replayable and must have no external side effects.
    A killed process may recompute a request, while only one terminal result can commit.
    Unix main-thread workers interrupt Python evaluation at deadline. Other threads and
    platforms retain exclusive ownership until return and discard any late result.
    """
    try:
        with heavy_worker(path):
            with db(path, True) as c:
                row = _claim(c, batch, clock())
            if row is None:
                return None
            result = reason = None
            attempt = row["attempts"] + 1
            remaining = min(BATCH_SECONDS, row["deadline"] - clock())
            monotonic_deadline = time.monotonic() + remaining
            try:
                if remaining <= 0:
                    raise _Deadline()
                with _alarm(remaining):
                    result = _encode(evaluate(json.loads(row["request"])))
                state = "completed"
            except _Deadline:
                state, reason, result = "expired", "deadline", None
            except (TimeoutError, ConnectionError, ResearchRetry, sqlite3.OperationalError) as exc:
                if isinstance(exc, sqlite3.OperationalError) and not sqlite_contended(exc):
                    raise
                state = "retry" if attempt < MAX_ATTEMPTS else "failed"
                reason = type(exc).__name__
            except (ExperimentIntegrityError, PermissionError) as exc:
                # A restart must not turn a known authority/integrity failure into an ordinary expiry.
                with db(path, True) as c:
                    put(c, INTEGRITY_HOLD, _encode({"job": row["id"], "reason": type(exc).__name__}))
                raise
            except sqlite3.Error:
                raise
            except Exception as exc:
                state, reason = "failed", type(exc).__name__
            with db(path, True) as c:
                finished = clock()
                if finished >= row["deadline"] or time.monotonic() >= monotonic_deadline:
                    state, reason, result = "expired", "deadline", None
                _transition(c, row["id"], state, finished, attempt, reason, result)
                return job_record(c, row["id"])
    except WorkerBusy:
        return None
