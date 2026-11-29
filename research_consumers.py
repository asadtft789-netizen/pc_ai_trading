"""Persistent retry state for independent, idempotent research consumers."""
import json
import sqlite3
import time

from paper_store import db, get, put


class ResearchRetry(RuntimeError):
    """A known transient conflict with a safe retry at the next checkpoint."""


def sqlite_contended(error):
    code = getattr(error, 'sqlite_errorcode', 0)
    return (code & 0xff) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)


def run_consumer(path, name, work, *, clock=time.time):
    """Attempt at most once per tick. The consumer owns its atomic work units."""
    key = 'research_consumer/' + name
    with db(path) as connection:
        previous = json.loads(get(connection, key, '{}'))
    at = clock()
    if previous.get('retry_at', 0) > at:
        return dict(previous, state='retry_wait')
    try:
        result = work()
    except (ResearchRetry, TimeoutError, ConnectionError, sqlite3.OperationalError) as error:
        if isinstance(error, sqlite3.OperationalError) and not sqlite_contended(error):
            raise
        failures = min(previous.get('failures', 0) + 1, 6)
        status = dict(previous, state='retry_pending', reason=type(error).__name__,
                      failures=failures, last_attempt_at=at,
                      retry_at=clock() + min(60 * 2 ** (failures - 1), 1800))
        with db(path, True) as connection:
            put(connection, key, json.dumps(status))
        return status
    status = dict(state='completed', failures=0, last_attempt_at=at, last_completed_at=clock())
    with db(path, True) as connection:
        put(connection, key, json.dumps(status))
    return result
