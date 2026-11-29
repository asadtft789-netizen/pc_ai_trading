"""One host-wide paper supervisor per pinned account, with a durable ledger binding."""
import hashlib
import os
import sqlite3
import threading
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import uuid4

from paper_order_policy import WriterBusy, exclusive_file, writer_lock
from paper_store import db, get, put


def fence_root():
    # Ledger paths, environment overrides and temporary directories can differ
    # between supervisors on the same host. Use a machine-wide namespace.
    if os.name == "nt":
        import ctypes
        common_app_data = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 35, None, 0, common_app_data):
            raise WriterBusy("machine application data directory unavailable")
        return Path(common_app_data.value) / "PhoenixPaperSupervisor"
    return Path("/var/lib/phoenix-paper-supervisor")


class SupervisorFence:
    def __init__(self, path, account):
        self.path = Path(path).resolve()
        self.account = account
        self.generation = None
        self.ledger_id = None
        self._pid = os.getpid()
        self._handle = None
        self._guard = threading.Lock()
        self._operation_thread = None
        self._closed = False

    def _acquire(self):
        if not isinstance(self.account, str) or not self.account or self.account != self.account.strip():
            raise WriterBusy("expected paper account required")
        root = fence_root()
        root.mkdir(mode=0o700, exist_ok=True)
        if root.is_symlink() or (os.name != "nt" and
                (root.stat().st_uid != os.geteuid() or root.stat().st_mode & 0o077)):
            raise WriterBusy("supervisor fence directory is not private")
        account_hash = hashlib.sha256(self.account.encode()).hexdigest()
        guard = exclusive_file(root / (account_hash + ".lock"))
        guard.__enter__()
        try:
            with db(self.path, True) as c:
                if get(c, 'writer_account_hash', account_hash) != account_hash:
                    raise WriterBusy("operational ledger already bound to another account")
                put(c, 'writer_account_hash', account_hash)
                ledger = get(c, 'writer_ledger_identity') or get(c, 'operational_store_id') or uuid4().hex
                put(c, 'writer_ledger_identity', ledger)
                ledger_generation = int(get(c, 'writer_generation', 0))
            # Persist a pending increment first. If the process dies between the
            # two databases, the next owner can finish that same increment.
            with closing(sqlite3.connect(root / "accounts.sqlite")) as registry:
                with registry:
                    registry.execute("begin immediate")
                    registry.execute("""create table if not exists ownership (
                        account text primary key, ledger text not null, path text not null,
                        generation integer not null, pending integer)""")
                    row = registry.execute("""select ledger,path,generation,pending from ownership
                        where account=?""", (account_hash,)).fetchone()
                    if row and row[:2] != (ledger, str(self.path)):
                        raise WriterBusy("account already bound to another operational ledger")
                    previous, pending = row[2:] if row else (0, None)
                    if ledger_generation not in (previous, pending):
                        raise WriterBusy("ledger generation disagrees with host registry")
                    generation = pending or previous + 1
                    registry.execute("""insert into ownership values(?,?,?,?,?)
                        on conflict(account) do update set pending=excluded.pending""",
                                     (account_hash, ledger, str(self.path), previous, generation))
                with db(self.path, True) as c:
                    put(c, 'writer_generation', generation)
                with registry:
                    registry.execute("update ownership set generation=?,pending=null where account=?",
                                     (generation, account_hash))
            self.generation, self.ledger_id = generation, ledger
            self._handle = guard
        except BaseException:
            guard.__exit__(None, None, None)
            raise

    @contextmanager
    def operation(self):
        if not self._guard.acquire(blocking=False):
            raise WriterBusy("supervisor operation in progress")
        try:
            if self._closed or os.getpid() != self._pid:
                raise WriterBusy("retired or inherited supervisor")
            with writer_lock(self.path):
                if self._handle is None:
                    try:
                        self._acquire()
                    except (OSError, sqlite3.Error) as exc:
                        raise WriterBusy("account fence unavailable") from exc
                with db(self.path) as c:
                    self._operation_thread = threading.get_ident()
                    if not self.current(c):
                        raise WriterBusy("writer generation changed")
                yield
        finally:
            self._operation_thread = None
            self._guard.release()

    def current(self, connection):
        return (self._operation_thread == threading.get_ident() and self._pid == os.getpid()
                and self._handle is not None and not self._closed
                and get(connection, "writer_generation") == str(self.generation)
                and get(connection, "writer_ledger_identity") == self.ledger_id)

    def close(self):
        with self._guard:
            self._closed = True
            if self._handle is not None:
                self._handle.__exit__(None, None, None)
                self._handle = None
