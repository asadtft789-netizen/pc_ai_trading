"""Single signed append-only authority for the isolated V2.2.3 stream."""
import argparse
import base64
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from functools import lru_cache
import json
from pathlib import Path
import re
import subprocess
import tempfile

from distributed_transfer import (GENERATION, HEX, SOURCE, _directory, checksum, encode, exclusive, read_file,
                                  require, strict, write_file)

VERSION = "phoenix-future-authority/v1"
EXPLORATION = "phoenix-future-exploration/v1"
OWNER_EXPLORATION = "phoenix-owner-supervised-exploration/v1"
OWNER_MODE = "owner-supervised"
EXPLORATION_PROFILES = {"exploration": EXPLORATION, "owner_exploration": OWNER_EXPLORATION}
OWNER_KINDS = frozenset(("owner_exploration", "coverage", "hold", "quarantine"))
PRINCIPAL = "phoenix-agent-4"
OWNER_PRINCIPAL = "phoenix-owner"
FIRST = "00000001.json"
HISTORICAL_HOLD = date(2026, 12, 4)
ZERO = "0" * 64
MAX_ROWS, MAX_BATCH, MAX_RECORD = 1024, 64, 64 * 1024
FILENAME = re.compile(r"[0-9]{8}\.json\Z")


def digest_ok(value):
    return isinstance(value, str) and HEX.fullmatch(value) is not None


def instant(value):
    moment = datetime.fromisoformat(value)
    require(moment.utcoffset() == timezone.utc.utcoffset(None), "authority timestamps must use UTC")
    return moment


def day(value):
    result = date.fromisoformat(value)
    require(result.isoformat() == value, "noncanonical session date")
    return result


@dataclass
class View:
    hashes: list = field(default_factory=lambda: [ZERO])
    generation: str | None = None
    first: str | None = None
    development: dict = field(default_factory=dict)
    holds: set = field(default_factory=set)
    exploration: str | None = None
    profile: str = VERSION
    commitments: str | None = None
    ledger: str | None = None
    overlaps: dict = field(default_factory=dict)
    pages: dict = field(default_factory=dict)
    through: int = 0
    issued: datetime | None = None

    @property
    def head(self):
        return len(self.hashes) - 1, self.hashes[-1]

    def require_prefix(self, prior):
        sequence, pin = prior
        require(type(sequence) is int and 0 <= sequence < len(self.hashes) and self.hashes[sequence] == pin,
                "authority was truncated or forked since the last accepted head")

    def eligible(self):
        return sorted(self.development.keys() - self.holds)

    def policy(self):
        require(self.generation, "no independently signed future boundary")
        policy = {"version": VERSION, "source": SOURCE, "generation": self.generation,
                  "after": 0, "authority": self.hashes[1], "development": self.eligible()}
        if self.exploration:
            policy["exploration"] = self.exploration
        if self.profile == OWNER_EXPLORATION:
            policy["exploration_profile"] = self.profile
        return policy

    def calendar(self):
        # Kept out of the lightweight authority/transfer process.
        from datetime import timedelta
        from market_time import equity_sessions

        sessions = self.development if self.exploration else self.eligible()
        for value in sessions:
            session = day(value)
            events = equity_sessions(session, session + timedelta(days=1))
            require(len(events) == 1 and instant(self.development[value]).timestamp() == events[0].opened,
                    "independent development approval does not match the XNYS open")

    def check_owner_coverage_close(self, record):
        from datetime import timedelta
        from market_time import equity_sessions

        session = day(record["body"]["provider_review"]["session"])
        events = equity_sessions(session, session + timedelta(days=1))
        require(len(events) == 1 and instant(record["issued_at"]).timestamp() >= events[0].cuts[-1],
                "owner coverage must follow the actual XNYS close")

    def apply(self, record, now):
        require(isinstance(record, dict) and set(record) == {"version", "sequence", "previous", "issued_at", "kind", "body"}
                and record["version"] == VERSION and type(record["sequence"]) is int
                and record["sequence"] == len(self.hashes) <= MAX_ROWS and record["previous"] == self.hashes[-1],
                "invalid authority sequence or predecessor")
        at = instant(record["issued_at"])
        require(at <= now and (self.issued is None or self.issued <= at), "authority clock moved backwards or into the future")
        body, kind = record["body"], record["kind"]
        require(isinstance(body, dict), "expected authority body")
        if kind == "boundary":
            require(not self.generation and set(body) == {"generation", "source", "first_session", "commitments", "decision"}
                    and body["source"] == SOURCE and isinstance(body["generation"], str)
                    and GENERATION.fullmatch(body["generation"]) and body["decision"] == "reviewed_future_non_overlap"
                    and digest_ok(body["commitments"]) and day(body["first_session"]) > max(HISTORICAL_HOLD, at.date()),
                    "boundary requires reviewed unknown-commitment disposition and a future-only generation")
            self.generation, self.first = body["generation"], body["first_session"]
        elif kind in EXPLORATION_PROFILES:
            profile = EXPLORATION_PROFILES[kind]
            fields = {"profile", "generation", "source", "commitments", "decision", "cohort"}
            if profile == OWNER_EXPLORATION:
                fields.add("ledger")
            require(not self.generation and set(body) == fields
                    and body["profile"] == profile and body["source"] == SOURCE and isinstance(body["generation"], str)
                    and GENERATION.fullmatch(body["generation"]) and body["decision"] == "accept_unresolved_historical_commitments"
                    and digest_ok(body["commitments"]) and isinstance(body["cohort"], list) and 1 <= len(body["cohort"]) <= 3,
                    "exploration requires a separate unresolved-commitments disposition and at most three sessions")
            if profile == OWNER_EXPLORATION:
                require(len(body["cohort"]) == 3 and isinstance(body["ledger"], str) and GENERATION.fullmatch(body["ledger"]),
                        "owner-supervised genesis requires exactly three sessions and a vacant ledger identity")
                self.ledger = body["ledger"]
            previous_day = HISTORICAL_HOLD
            for entry in body["cohort"]:
                require(isinstance(entry, dict) and set(entry) == {"session", "opens_at"}, "invalid exploratory session")
                value = day(entry["session"])
                opened = instant(entry["opens_at"])
                require(value > previous_day and opened.date() == value and opened > at,
                        "exploratory sessions must be distinct, ordered and strictly future")
                self.development[entry["session"]] = entry["opens_at"]
                previous_day = value
            self.generation, self.first = body["generation"], next(iter(self.development))
            self.exploration = checksum(encode(record))
            self.profile = profile
            self.commitments = body["commitments"]
        else:
            require(self.generation, "missing signed future boundary")
            if kind == "development":
                require(not self.exploration, "a signed exploratory cohort cannot be extended")
                require(set(body) == {"session", "opens_at", "review"} and digest_ok(body["review"]), "missing session review")
                value = body["session"]
                opened = instant(body["opens_at"])
                require(day(value) == opened.date() and value >= self.first and opened > at
                        and len(self.development) < 366 and value not in self.development and value not in self.holds,
                        "session is historical, held, duplicated, or approved after its open")
                self.development[value] = body["opens_at"]
            elif kind == "hold":
                require(set(body) == {"session", "review"} and digest_ok(body["review"]), "missing hold evidence")
                self.holds.add(day(body["session"]).isoformat())
            elif kind == "quarantine":
                require(self.exploration and set(body) == {"session", "evidence", "reason"}
                        and body["session"] in self.development and body["session"] not in self.overlaps
                        and body["reason"] == "late_discovered_overlap" and digest_ok(body["evidence"]),
                        "late overlap needs a reviewed cohort session and evidence")
                self.overlaps[body["session"]] = {**body, "record": checksum(encode(record))}
                # Learning can cross sessions. Quarantine the whole cohort and retain its exposure.
                self.holds.update(self.development)
            elif kind == "coverage":
                fields = {"journal_sha256", "pages"}
                owner_coverage = self.profile == OWNER_EXPLORATION
                if owner_coverage:
                    fields.add("provider_review")
                require(set(body) == fields and digest_ok(body["journal_sha256"])
                        and isinstance(body["pages"], list) and 0 < len(body["pages"]) <= MAX_BATCH,
                        "coverage needs a pinned detached journal and a bounded page inventory")
                if owner_coverage:
                    evidence = body["provider_review"]
                    require(isinstance(evidence, dict) and set(evidence) == {"sha256", "session", "terminal"}
                            and digest_ok(evidence["sha256"]) and evidence["session"] in self.development
                            and type(evidence["terminal"]) is int
                            and all(page["session"] != evidence["session"] for page in self.pages.values()),
                            "owner coverage requires one verified final-session provider report")
                for page in body["pages"]:
                    require(isinstance(page, dict) and set(page) == {"sequence", "after", "through", "session", "sha256"}
                            and type(page["sequence"]) is int and page["sequence"] == len(self.pages) + 1
                            and type(page["after"]) is int and page["after"] == self.through
                            and type(page["through"]) is int and self.through < page["through"] < 2**63
                            and digest_ok(page["sha256"]) and page["session"] in self.development
                            and page["session"] not in self.holds and instant(self.development[page["session"]]) <= at,
                            "page has a gap, changed cursor, or session outside the signed scope")
                    self.pages[page["sequence"]] = page
                    self.through = page["through"]
                if owner_coverage:
                    require(all(page["session"] == evidence["session"] for page in body["pages"])
                            and self.through == evidence["terminal"],
                            "owner coverage must reach the verified terminal cursor of exactly one session")
            else:
                raise ValueError("unknown authority event")
        self.issued = at
        self.hashes.append(checksum(encode(record)))


@lru_cache(maxsize=128)
def verify_signature(signers, record, signature, *, principal=PRINCIPAL, namespace=VERSION):
    with tempfile.TemporaryDirectory(prefix="phoenix-authority-") as folder:
        allowed, signed = (Path(folder) / name for name in ("allowed_signers", "record.sig"))
        allowed.write_bytes(signers)
        signed.write_bytes(signature)
        result = subprocess.run(["/usr/bin/ssh-keygen", "-Y", "verify", "-f", str(allowed), "-I", principal,
                                 "-n", namespace, "-s", str(signed)], input=record, capture_output=True, timeout=5)
    require(result.returncode == 0, f"unauthenticated authority signature for {principal}")


class Authority:
    def __init__(self, root, signers, pin, *, owner=0, owner_signers=None, owner_pin=None):
        self.root, self.signers, self.pin, self.owner = root, signers, pin, owner
        self.owner_signers, self.owner_pin = owner_signers, owner_pin
        self.cached = None

    @property
    def owner_supervised(self):
        return self.pin == OWNER_MODE

    def trust(self):
        if self.owner_supervised:
            return None, self.trusted(project_owner=True)
        return self.trusted(), self.trusted(project_owner=True) if self.owner_pin else None

    def trusted(self, *, project_owner=False):
        path = self.owner_signers if project_owner else self.signers
        pin = self.owner_pin if project_owner else self.pin
        principal = OWNER_PRINCIPAL if project_owner else PRINCIPAL
        require(path is not None and digest_ok(pin), f"missing authenticated trust pin for {principal}")
        raw = read_file(path, 2048, owner=self.owner)
        require(checksum(raw) == pin, f"authority trust pin differs for {principal}")
        require(re.fullmatch(principal.encode() + rb" ssh-ed25519 [A-Za-z0-9+/=]+\n?", raw), "expected one pinned authority key")
        return raw

    def verify_packet(self, packet, signers, project_owner):
        require(isinstance(packet, dict) and isinstance(packet.get("record"), dict), "invalid signed authority packet")
        record = packet["record"]
        kind = record.get("kind")
        require(kind in OWNER_KINDS if self.owner_supervised else kind != "owner_exploration",
                "record is outside the configured authority profile")
        needs_owner = kind == "exploration"
        fields = {"record", "signature", "owner_signature"} if needs_owner else {"record", "signature"}
        require(set(packet) == fields, "authority packet requires its exact signer set")
        data = encode(record)
        signature = base64.b64decode(packet["signature"], validate=True)
        if self.owner_supervised:
            verify_signature(project_owner, data, signature, principal=OWNER_PRINCIPAL, namespace=OWNER_EXPLORATION)
        elif needs_owner:
            require(project_owner and base64.b64decode(project_owner.split()[2], validate=True) !=
                    base64.b64decode(signers.split()[2], validate=True), "distinct authenticated owner and reviewer keys required")
            verify_signature(signers, data, signature, namespace=EXPLORATION)
            verify_signature(project_owner, data, base64.b64decode(packet["owner_signature"], validate=True),
                             principal=OWNER_PRINCIPAL, namespace=EXPLORATION)
        else:
            verify_signature(signers, data, signature)
        return record

    def load(self, now=None):
        _directory(self.root, self.owner)
        view = View()
        paths = sorted(p for p in self.root.iterdir() if FILENAME.fullmatch(p.name))
        if not paths:
            if self.owner_supervised:
                self.trust()
            return view
        require(len(paths) <= MAX_ROWS, "authority retention limit")
        signers, project_owner = self.trust()
        now = now or datetime.now(timezone.utc)
        stamps = []
        for path in paths:
            attributes = path.lstat()
            stamps.append((path.name, attributes.st_dev, attributes.st_ino, attributes.st_size,
                           attributes.st_ctime_ns, attributes.st_mtime_ns))
        stamp = (signers, project_owner, stamps)
        if self.cached is not None and self.cached[0] == stamp:
            current = self.cached[1]
            require(current.issued <= now, "authority clock moved backwards")
            return current
        for index, path in enumerate(paths, 1):
            require(path.name == f"{index:08d}.json", "authority prefix has a missing record")
            packet = json.loads(read_file(path, MAX_RECORD, owner=self.owner), object_pairs_hook=strict)
            view.apply(self.verify_packet(packet, signers, project_owner), now)
        self.cached = (stamp, view)
        return view

    def draft(self, kind, body, now):
        require(kind in OWNER_KINDS if self.owner_supervised else kind != "owner_exploration",
                "record is outside the configured authority profile")
        view = deepcopy(self.load(now))
        sequence, previous = view.head
        record = dict(version=VERSION, sequence=sequence + 1, previous=previous, issued_at=now.isoformat(),
                      kind=kind, body=body)
        view.apply(record, now)
        if kind in EXPLORATION_PROFILES:
            view.calendar()
        if self.owner_supervised and kind == "coverage":
            view.check_owner_coverage_close(record)
        return encode(record)

    def publish(self, path, blob):
        # Every publisher holds the same exclusive lock on this root-controlled
        # directory. Rename the single-link file once validation has succeeded.
        require(not path.exists() and not path.is_symlink(), "existing authority record cannot be replaced")
        write_file(path, blob, replace=True)

    def append(self, record, signature, now=None, *, owner_signature=None):
        _directory(self.root, self.owner)
        payload = {"record": record, "signature": base64.b64encode(signature).decode("ascii")}
        if owner_signature is not None:
            payload["owner_signature"] = base64.b64encode(owner_signature).decode("ascii")
        self.verify_packet(payload, *self.trust())
        now = now or datetime.now(timezone.utc)
        kind = record.get("kind")
        if kind == "development":
            require(instant(record["body"]["opens_at"]) > now, "canonical admission must precede the actual market open")
        if kind == "boundary":
            require(day(record["body"]["first_session"]) > now.date(), "canonical boundary must still be future")
        with exclusive(self.root / ".append.lock"):
            before = deepcopy(self.load(now))
            before.apply(record, now)
            if kind in EXPLORATION_PROFILES:
                require(all(instant(opens) > now for opens in before.development.values()), "canonical exploratory cohort must still be future")
                before.calendar()
            if self.owner_supervised and kind == "coverage":
                before.check_owner_coverage_close(record)
            packet = encode(payload)
            require(len(packet) <= MAX_RECORD, "authority record too large")
            self.publish(self.root / f"{record['sequence']:08d}.json", packet)
        return before.head

    def mirror(self, source, now=None):
        """Extend a read-only operational replica from the same signed register."""
        _directory(self.root, self.owner)
        candidate = Authority(source, self.signers, self.pin, owner=self.owner,
                              owner_signers=self.owner_signers, owner_pin=self.owner_pin).load(now)
        with exclusive(self.root / ".append.lock"):
            prior = self.load(now)
            candidate.require_prefix(prior.head)
            for index in range(prior.head[0] + 1, candidate.head[0] + 1):
                name = f"{index:08d}.json"
                blob = read_file(source / name, MAX_RECORD, owner=self.owner)
                packet = json.loads(blob, object_pairs_hook=strict)
                require(checksum(encode(packet["record"])) == candidate.hashes[index], "replica changed during copy")
                record = self.verify_packet(packet, *self.trust())
                if self.owner_supervised and record["kind"] == "coverage":
                    candidate.check_owner_coverage_close(record)
                self.publish(self.root / name, blob)
        return candidate.head

    def mirror_record(self, blob, now=None):
        """Append one verified replica record streamed over the existing trusted SSH channel."""
        _directory(self.root, self.owner)
        require(0 < len(blob) <= MAX_RECORD, "invalid replica record size")
        packet = json.loads(blob, object_pairs_hook=strict)
        record = self.verify_packet(packet, *self.trust())
        with exclusive(self.root / ".append.lock"):
            view = deepcopy(self.load(now))
            sequence = record["sequence"]
            if type(sequence) is int and 0 < sequence <= view.head[0]:
                view.require_prefix((sequence, checksum(encode(record))))
            else:
                view.apply(record, now or datetime.now(timezone.utc))
                if self.owner_supervised and record["kind"] in EXPLORATION_PROFILES:
                    view.calendar()
                if self.owner_supervised and record["kind"] == "coverage":
                    view.check_owner_coverage_close(record)
                self.publish(self.root / f"{sequence:08d}.json", blob)
        return view.head


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("signers", type=Path)
    parser.add_argument("pin")
    parser.add_argument("--owner-signers", type=Path, default=Path("/etc/phoenix-future/owner-signers"))
    parser.add_argument("--owner-pin")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status")
    draft = commands.add_parser("draft")
    draft.add_argument("kind", choices=("boundary", "development", "hold", "exploration", "owner_exploration", "quarantine"))
    draft.add_argument("body", type=Path)
    append = commands.add_parser("append")
    append.add_argument("record", type=Path)
    append.add_argument("signature", type=Path)
    append.add_argument("--owner-signature", type=Path)
    mirror = commands.add_parser("mirror")
    mirror.add_argument("source", type=Path)
    commands.add_parser("mirror-record")
    args = parser.parse_args()
    authority = Authority(args.root, args.signers, args.pin, owner_signers=args.owner_signers, owner_pin=args.owner_pin)
    if args.command == "draft":
        import sys

        sys.stdout.buffer.write(authority.draft(args.kind, json.loads(read_file(args.body, MAX_RECORD), object_pairs_hook=strict),
                                               datetime.now(timezone.utc)))
    elif args.command == "append":
        head = authority.append(json.loads(read_file(args.record, MAX_RECORD), object_pairs_hook=strict),
                                read_file(args.signature, 8192),
                                owner_signature=read_file(args.owner_signature, 8192) if args.owner_signature else None)
        print(json.dumps({"head": head}))
    elif args.command == "mirror":
        print(json.dumps({"head": authority.mirror(args.source)}))
    elif args.command == "mirror-record":
        import sys

        print(json.dumps({"head": authority.mirror_record(sys.stdin.buffer.read(MAX_RECORD + 1))}))
    else:
        view = authority.load()
        print(json.dumps(dict(head=view.head, generation=view.generation, first=view.first,
                              development=view.eligible(), holds=sorted(view.holds), verified_pages=len(view.pages),
                              profile=view.profile,
                              permanent_exposure=sorted(view.development) if view.exploration else [], overlaps=view.overlaps)))


if __name__ == "__main__":
    main()
