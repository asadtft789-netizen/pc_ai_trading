"""Admission for installed private SQLite writers. Disposable paths stay independent."""
from contextlib import contextmanager
from contextvars import ContextVar
import fcntl
import json
import os
from pathlib import Path

ROOT = Path("/var/lib/phoenix")
CONTROL = ROOT / "recovery"
PRIVATE = (ROOT / "authorization", ROOT / "research")
_maintenance = ContextVar("authorized_recovery_fence_path", default=None)


@contextmanager
def advancing_fence(path):
    token = _maintenance.set(path.resolve())
    try:
        yield
    finally:
        _maintenance.reset(token)


def require_installed_writer(path):
    path = Path(path).resolve()
    if not any(parent in path.parents for parent in PRIVATE) or path == _maintenance.get():
        return
    try:
        descriptor = int(os.environ["PHOENIX_RECOVERY_LEASE_FD"])
        lock = (CONTROL / "lock").stat()
        held = os.fstat(descriptor)
        if (held.st_dev, held.st_ino) != (lock.st_dev, lock.st_ino):
            raise ValueError("invalid recovery lease")
        fcntl.flock(descriptor, fcntl.LOCK_SH | fcntl.LOCK_NB)
        status = json.loads((CONTROL / "status.json").read_text())
        attributes = path.stat()
        if (status["files"].get(str(path)) != [attributes.st_dev, attributes.st_ino]
                or status["state"] != "ready" or status["attempt"] != os.environ["PHOENIX_RECOVERY_ATTEMPT"]
                or str(status["generation"]) != os.environ["PHOENIX_RECOVERY_GENERATION"]
                or (status.get("format") == "phoenix-managed-recovery/v3"
                    and status.get("admitted_revision") != os.getenv("PHOENIX_REVISION"))):
            raise ValueError("recovery generation changed")
    except (OSError, KeyError, TypeError, ValueError) as error:
        raise PermissionError("protected SQLite writes require the installed recovery lease") from error
