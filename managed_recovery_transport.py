"""Encrypted custody for verified v3 archives, with a separately retained terminal pin."""
import argparse
from pathlib import Path
import re
import tempfile

from backup_sets import encrypted_remote, remote_run, upload
from managed_recovery import copy_archive, load_archive, regular, require


def archive_name(name):
    require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", name) and ".." not in name,
            "invalid archive name")


def send(source, remote, config, pin):
    archive_name(source.name)
    load_archive(source, pin)
    upload(source, remote, config)


def fetch(remote, config, name, destination, pin):
    archive_name(name)
    encrypted_remote(remote, config)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".managed-custody-") as tmp:
        source = Path(tmp)
        remote_run(config, "copy", f"{remote.rstrip('/')}/{name}", str(source))
        receipt = source / "verified.json"
        manifest = source / "manifest.json"
        require(regular(receipt).st_size <= 4 * 1024**2 and regular(manifest).st_size <= 4 * 1024**2
                and receipt.read_bytes() == manifest.read_bytes(), "remote read-back receipt is absent or changed")
        receipt.unlink()
        load_archive(source, pin)
        copy_archive(source, destination, pin)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("remote")
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--pin", required=True)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("send").add_argument("source", type=Path)
    download = sub.add_parser("fetch")
    download.add_argument("name")
    download.add_argument("destination", type=Path)
    args = parser.parse_args()
    if args.command == "send":
        send(args.source, args.remote, args.config, args.pin)
    else:
        fetch(args.remote, args.config, args.name, args.destination, args.pin)


if __name__ == "__main__":
    main()
