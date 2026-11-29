"""Encrypted transport of format 2 archives with an independent manifest pin."""
import argparse
from pathlib import Path
import re
import tempfile

from backup_sets import encrypted_remote, remote_run, upload
from recovery_cutover import FILES, HEX, load_bundle, require, restore_isolated


def verify_layout(source, manifest, *, received=False):
    allowed = {*FILES, "manifest.json"}
    if manifest["artifacts"]:
        allowed.add("approved-evidence")
    if manifest.get("transfers"):
        allowed.add("transfer")
    if received:
        allowed.add("verified.json")
    require({path.name for path in source.iterdir()} == allowed, "unexpected transport contents")
    require(not any(path.is_symlink() for path in source.iterdir()), "transport aliases are forbidden")


def send(source, remote, config, pin):
    require(HEX.fullmatch(pin), "trusted manifest pin required")
    verify_layout(source, load_bundle(source, pin))
    upload(source, remote, config)


def fetch(remote, config, name, destination, pin):
    require(HEX.fullmatch(pin), "trusted manifest pin required")
    require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", name), "invalid archive name")
    encrypted_remote(remote, config)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".transport-") as work:
        source = Path(work)
        remote_run(config, "copy", f"{remote.rstrip('/')}/{name}", str(source))
        require((source / "verified.json").read_bytes() == (source / "manifest.json").read_bytes(),
                "remote verification receipt missing or mismatched")
        verify_layout(source, load_bundle(source, pin), received=True)
        restore_isolated(source, destination, pin)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("remote")
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--pin", required=True)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("send").add_argument("source", type=Path)
    receive = sub.add_parser("fetch")
    receive.add_argument("name")
    receive.add_argument("destination", type=Path)
    args = parser.parse_args()
    if args.command == "send":
        send(args.source, args.remote, args.config, args.pin)
    else:
        fetch(args.remote, args.config, args.name, args.destination, args.pin)


if __name__ == "__main__":
    main()
