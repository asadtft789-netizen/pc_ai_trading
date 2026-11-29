"""File layout for an owner-private and explicitly disposable research session."""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile

ROOT = Path(__file__).resolve().parent
FORBIDDEN = (ROOT, Path("/var/lib"), Path("/var/backups"), Path("/opt/phoenix"),
             Path("/etc"), Path("/proc"), Path("/sys"), Path("/dev"), Path("/run"))
RESEARCH = "research.sqlite"
LEARNING = "learning_loop.sqlite"
SESSION = "session.json"
LIMIT_BYTES = 128 * 1024**2
MAX_JSON = 256 * 1024


def location(path):
    resolved = path.absolute()
    if resolved != path.resolve() or any(resolved == root or root in resolved.parents for root in FORBIDDEN):
        raise ValueError("choose a canonical disposable path outside the checkout and installed state")
    return resolved


def private_dir(path):
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError("portable directory must be private and owned by the worker")


def private_file(path):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
            or info.st_mode & 0o077 or info.st_nlink != 1):
        raise ValueError("portable file has unexpected access or aliases")
    return info


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def checked_json(path):
    if private_file(path).st_size > MAX_JSON:
        raise ValueError("portable metadata is too large")
    return json.loads(path.read_bytes())


def encoded(data):
    return (json.dumps(data, sort_keys=True, allow_nan=False) + "\n").encode()


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def publish(path, data):
    body = encoded(data)
    if len(body) > MAX_JSON:
        raise ValueError("portable projection exceeds its size cap")
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".portable-")
    temporary = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(body)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    sync_dir(path.parent)


def source_digest():
    files = sorted(file for file in ROOT.glob("*.py") if not file.name.startswith("test_"))
    files += [ROOT / "requirements-verified.txt"]
    return hashlib.sha256(encoded({file.name: sha(file) for file in files})).hexdigest()


@contextmanager
def lease(root):
    private_dir(root)
    flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(root / "session.lock", flags, 0o600), "rb+") as stream:
        private_file(root / "session.lock")
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def load_session(root):
    private_dir(root)
    private_dir(root / "store")
    manifest = checked_json(root / SESSION)
    if (manifest.get("format") != "phoenix-portable-research-session/v1"
            or manifest.get("origin") != "synthetic"):
        raise ValueError("a disposable portable session is required")
    private_file(root / "store" / RESEARCH)
    return manifest


def storage(root):
    """Count logical and allocated bytes including SQLite WAL and SHM."""
    private_dir(root / "store")
    permitted = {name + suffix for name in (RESEARCH, LEARNING) for suffix in ("", "-wal", "-shm", "-journal")}
    permitted.add(RESEARCH + ".research.writer.lock")
    used = physical = 0
    for file in (root / "store").iterdir():
        if file.name not in permitted:
            raise ValueError("unexpected file in portable SQLite directory")
        try:
            info = private_file(file)
        except FileNotFoundError:
            if not file.name.endswith(("-wal", "-shm", "-journal")):
                raise
            continue  # Last SQLite connection checkpointed and closed the journal.
        used += info.st_size
        physical += info.st_blocks * 512
    return {"store_bytes": used, "allocated_bytes": physical, "limit_bytes": LIMIT_BYTES}
