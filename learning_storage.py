"""Writer admission for the actual learning SQLite file."""
from contextlib import contextmanager
import os
from pathlib import Path
import sqlite3
import stat

import recovery_admission


def installed(path):
    lexical = Path(os.path.abspath(path))
    resolved = lexical.resolve()
    return any(parent in value.parents for parent in recovery_admission.PRIVATE
               for value in (lexical, resolved))


def file_identity(path):
    attrs = path.lstat()
    if not stat.S_ISREG(attrs.st_mode) or attrs.st_nlink != 1:
        raise PermissionError('learning sidecar must be a regular, single-link file')
    return attrs.st_dev, attrs.st_ino


class LearningConnection(sqlite3.Connection):
    """A sidecar connection bound to the observed file and its admission generation."""

    def check_writer(self):
        if self.path is None:
            return
        if self.managed:
            recovery_admission.require_installed_writer(self.path)
            if self.lease_epoch != lease_epoch():
                raise PermissionError('learning sidecar lease changed while open')
        if self.identity != file_identity(self.path):
            raise PermissionError('learning sidecar file changed while open')


def lease_epoch():
    return tuple(os.getenv('PHOENIX_RECOVERY_' + key) for key in ('LEASE_FD', 'ATTEMPT', 'GENERATION'))


def open_learning(path, *, create=False, timeout=10):
    memory = str(path) == ':memory:'
    lexical = None if memory else Path(os.path.abspath(path))
    managed = lexical is not None and installed(lexical)
    resolved = None if memory else lexical.resolve()
    if managed:
        if lexical != resolved:
            raise PermissionError('installed learning sidecar must use its canonical path')
        recovery_admission.require_installed_writer(resolved)
    epoch = lease_epoch() if managed else None
    identity = file_identity(resolved) if resolved is not None and resolved.exists() else None
    location = ':memory:' if memory else resolved.as_uri() + ('?mode=rwc' if create and not managed else '?mode=rw')
    connection = sqlite3.connect(location, uri=not memory, timeout=timeout,
                                 isolation_level=None, factory=LearningConnection)
    try:
        connection.path = resolved
        connection.managed = managed
        connection.lease_epoch = epoch
        connection.identity = file_identity(resolved) if identity is None and not memory else identity
        connection.check_writer()
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA foreign_keys=ON')
        if managed:
            connection.execute('PRAGMA query_only=ON')
        return connection
    except BaseException:
        connection.close()
        raise


@contextmanager
def learning_write(connection):
    """Recheck the lease and file at begin and commit, rolling back failed writes."""
    connection.check_writer()
    if connection.managed:
        connection.execute('PRAGMA query_only=OFF')
    try:
        connection.execute('BEGIN IMMEDIATE')
        try:
            yield
            connection.check_writer()
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
    finally:
        if connection.managed:
            connection.execute('PRAGMA query_only=ON')


def require_quote_writer(connection):
    if isinstance(connection, LearningConnection):
        connection.check_writer()
        if connection.managed and not connection.in_transaction:
            raise PermissionError('installed shadow quotes require a guarded transaction')
        return
    path = connection.execute('PRAGMA database_list').fetchone()[2]
    if path and installed(path):
        raise PermissionError('installed shadow quotes require a guarded connection')
