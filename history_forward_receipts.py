"""Atomic, content-addressed transport for detached forward receipt pairs."""
from base64 import b64decode, b64encode
from binascii import Error
from errno import EACCES, EISDIR, ELOOP, EPERM
from hashlib import sha256
import os
import re
from tempfile import NamedTemporaryFile

import history_archive as archive
from history_discovery_inputs import parse
from history_inputs import encode

PACKET = re.compile(r'(observe-[0-9]{10}|outcome-[0-9]{10}-(?:BTCUSDT|ETHUSDT))\.([a-f0-9]{64})\.receipt')
MAX_PACKET = 112 * 1024


class Rejected(ValueError):
    """A receipt may be quarantined independently of the research authority."""


class Retry(ValueError):
    """A bounded retry can proceed while the approved prediction window remains open."""


def _sync_directory(path):
    fd = os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def publish(directory, name, document, signature):
    raw = (encode(dict(document=b64encode(document).decode('ascii'),signature=b64encode(signature).decode('ascii')))+'\n').encode('ascii')
    target = directory/f'{name}.{sha256(raw).hexdigest()}.receipt'
    if (not directory.is_absolute() or directory.resolve() != directory or directory.stat().st_mode & 0o077
            or not PACKET.fullmatch(target.name) or len(raw)>MAX_PACKET):
        raise Rejected('invalid atomic receipt destination or name')
    with NamedTemporaryFile(dir=directory,prefix='.receipt-') as temporary:
        temporary.write(raw)
        temporary.flush()
        os.fsync(temporary.fileno())
        try:
            os.link(temporary.name,target,follow_symlinks=False)
        except FileExistsError:
            if archive._bytes(target,MAX_PACKET) != raw:
                raise Rejected('existing atomic receipt bytes conflict')
        _sync_directory(directory)
    return target


def read(path):
    try:
        match = PACKET.fullmatch(path.name)
        raw = archive._bytes(path,MAX_PACKET)
        if match is None or match[2] != sha256(raw).hexdigest():
            raise Rejected('malformed receipt filename or content hash')
        body = parse(raw)
        if not isinstance(body,dict) or set(body) != {'document','signature'}:
            raise Rejected('missing signed receipt component')
        payload, signature = (b64decode(body[key],validate=True) for key in ('document','signature'))
        if not 0 < len(payload) <= archive.MAX_DOC or not 0 < len(signature) <= 8192:
            raise Rejected('signed receipt component exceeds its bound')
        document = parse(payload)
        if not isinstance(document,dict) or (encode(document)+'\n').encode('ascii') != payload:
            raise Rejected('signed receipt document is not canonical')
        return document,signature
    except OSError as error:
        if error.errno in (EACCES,EISDIR,ELOOP,EPERM):
            raise Rejected('atomic receipt is not a readable regular file') from error
        raise
    except (ValueError,TypeError,Error) as error:
        raise Rejected(str(error)) from error


def quarantine(path, reason):
    folder = path.parent.parent/'forward-quarantine'
    if not folder.is_dir() or folder.resolve() != folder or folder.stat().st_mode & 0o077:
        raise OSError('forward quarantine is unavailable')
    rejected = folder/path.name
    os.replace(path,rejected)
    _sync_directory(folder)
    _sync_directory(path.parent)
    # The original packet is retained. The caller records a bounded reason in the unit journal.
    return dict(packet=path.name,reason=str(reason)[:180])
