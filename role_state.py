"""Resolve service state before SQLite, logs or broker clients are opened."""
import os
import stat
from pathlib import Path


def private_state_path(role):
    """Require state directories provisioned for distinct service identities."""
    if os.name != 'posix' or os.geteuid() == 0:
        raise ValueError('Phoenix service state requires a non-root POSIX identity')
    variable = {
        'research': 'PHOENIX_RESEARCH_DB',
        'supervise': 'PHOENIX_SUPERVISOR_DB',
        'preflight': 'PHOENIX_SUPERVISOR_DB',
    }[role]
    configured = os.getenv(variable)
    if not configured:
        raise ValueError(f'{variable} must name an isolated service database')
    path = Path(configured)
    if not path.is_absolute() or '..' in path.parts:
        raise ValueError(f'{variable} must be absolute and canonical')
    counterpart = os.getenv('PHOENIX_SUPERVISOR_DB' if role == 'research' else 'PHOENIX_RESEARCH_DB')
    if counterpart and path.parent.resolve() == Path(counterpart).parent.resolve():
        raise ValueError('research and supervisor state directories must differ')
    directory = path.parent
    uid = os.geteuid()
    info = directory.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != uid or info.st_mode & 0o077):
        raise ValueError('service state directory must be owned by this service and private')
    trusted_owners = (0, Path('/').stat().st_uid)
    for ancestor in directory.parents:
        info = ancestor.lstat()
        sticky_root = info.st_uid in trusted_owners and info.st_mode & stat.S_ISVTX
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid not in (*trusted_owners, uid)
                or (info.st_mode & 0o022 and not sticky_root)):
            raise ValueError('service state has a writable or untrusted ancestor')
    for entry in directory.iterdir():
        info = entry.lstat()
        if (not (stat.S_ISREG(info.st_mode) and info.st_nlink == 1 or stat.S_ISDIR(info.st_mode))
                or info.st_uid != uid or info.st_mode & 0o077):
            raise ValueError('service state contains an unsafe file or directory')
    return path
