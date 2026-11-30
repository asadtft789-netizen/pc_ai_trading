"""Installed authority and independently provisioned inputs for experimental paper."""
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from config import PAPER_EQUITIES, PAPER_ORIGIN
from execution_transfer import policy_id, require, sha
from experiment_store import read
from hourly_features import FEATURE_VERSION
from learning_loop import digest
from market_time import equity_sessions
from paper_order_policy import instant
from paper_store import amt, get
from strategy_worker import FEATURES

PROFILE = "PAPER_EXPERIMENTAL_V1"
PERMIT = "experimental_paper_permit/v1"
ATTEMPT = "experimental_paper_entry/v1"
REVOKED = "experimental_paper_revoked/v1"
AUTHORITY = Path("/etc/phoenix/experimental-paper")
SUPERVISOR_PATH = Path("/var/lib/phoenix/authorization/operational.sqlite")
INBOX = Path("/srv/phoenix-market-data/inbox")
QUALIFICATION = "phoenix-experimental-paper-qualification/v1"
EVIDENCE = {"account", "data", "sizing", "legacy_handover", "installed_runtime", "recovery",
            "independent_review", "review_signers", "review_signature"}


def _unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "duplicate authority field")
    return result


def _read_root(directory, name):
    """Only root may replace the fixed service inputs or their parent directories."""
    for parent in (directory, *directory.parents):
        info = parent.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022,
                "experimental authority directory is not root controlled")
    with os.fdopen(os.open(directory / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        info = os.fstat(f.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_nlink == 1
                and not info.st_mode & 0o022 and 0 < info.st_size <= 256 * 1024,
                "experimental authority artifact is unsafe")
        raw = f.read(256 * 1024 + 1)
    require(len(raw) <= 256 * 1024, "experimental authority artifact too large")
    return raw, sha256(raw).hexdigest()


def read_artifact(directory, name):
    raw, pin = _read_root(directory, name)
    return json.loads(raw, object_pairs_hook=_unique), pin


def verify_review(raw, signature, signers, revision):
    require(json.loads(raw, object_pairs_hook=_unique) ==
            {"profile": PROFILE, "revision": revision, "reviewer": "Agent 4", "decision": "pass"},
            "independent review does not cover this release")
    with TemporaryDirectory(prefix="phoenix-review-") as directory:
        allowed, signed = (Path(directory) / name for name in ("allowed-signers", "review.sig"))
        allowed.write_bytes(signers)
        signed.write_bytes(signature)
        result = subprocess.run(["/usr/bin/ssh-keygen", "-Y", "verify", "-f", str(allowed),
                                 "-I", "phoenix-agent-4", "-n", "phoenix-experimental-paper",
                                 "-s", str(signed)], input=raw, capture_output=True, timeout=3)
    require(result.returncode == 0, "experimental review signature is unverified")


def account_id(config):
    return sha256(config.expected_account_id.encode()).hexdigest()


def risk_id(policy):
    # Includes the persistent drawdown and exclusive long-only slot as well as Decimal sizing.
    return digest([PROFILE, policy_id(policy), "0.10", 1, "long_only"])


def regular_window(day):
    value = date.fromisoformat(day)
    sessions = equity_sessions(value, value + timedelta(days=1))
    require(value.isoformat() == day and len(sessions) == 1, "regular XNYS session required")
    session = sessions[0]
    return tuple(datetime.fromtimestamp(x, timezone.utc) for x in (session.opened, session.cuts[-1]))


def validate_qualification(body, config, policy, revision, gate):
    require(set(body) == {"version", "revision", "account", "risk", "attempt", "recovery_generation",
                          "terminal_pin", "evidence", "collector", "instruments"}
            and body["version"] == QUALIFICATION and body["revision"] == revision
            and re.fullmatch("[0-9a-f]{40}", revision or "")
            and config.base_url == PAPER_ORIGIN and config.expected_account_id
            and body["account"] == account_id(config) and body["risk"] == risk_id(policy)
            and body["attempt"] == gate["attempt"] and body["terminal_pin"] == gate["terminal_pin"]
            and sha(body["terminal_pin"]) and type(body["recovery_generation"]) is int
            and body["recovery_generation"] == gate["generation"]
            and set(body["evidence"]) == EVIDENCE and all(sha(x) for x in body["evidence"].values())
            and len(set(body["evidence"].values())) == len(EVIDENCE),
            "experimental runtime qualification does not match this authority")
    collector = body["collector"]
    require(set(collector) == {"source", "generation", "uid"}
            and collector["source"] in ("alpaca-iex-raw-v1", "alpaca-sip-raw-v1")
            and re.fullmatch("[0-9a-f]{32}", collector["generation"])
            and type(collector["uid"]) is int and collector["uid"] > 0,
            "experimental collector identity invalid")
    pins = dict(config.expected_asset_ids)
    require(0 < len(body["instruments"]) <= len(PAPER_EQUITIES), "missing instrument qualification")
    for symbol, info in body["instruments"].items():
        require(symbol in PAPER_EQUITIES and set(info) == {"asset", "minimum", "quantity_step", "price_step"}
                and info["asset"] and info["asset"] == pins.get(symbol)
                and all(isinstance(info[name], str) and len(info[name]) <= 24
                        for name in ("minimum", "quantity_step", "price_step"))
                and amt(info["minimum"], True) >= 1
                and amt(info["quantity_step"], True) % policy.quantity_step == 0
                and amt(info["price_step"], True) >= amt("0.0001"), "invalid instrument qualification")
    return body


def validate_permit(body, qualification, qualification_pin):
    from evidence_provision import supported_strategy

    require(set(body) == {"profile", "qualification", "revision", "account", "risk", "strategy", "spec", "symbols",
                          "collector", "ledger", "writer_generation", "recovery_generation", "session",
                          "starts_at", "ends_at", "expires_at"}
            and body["profile"] == PROFILE and body["qualification"] == qualification_pin
            and all(body[k] == qualification[k] for k in ("revision", "account", "risk", "collector",
                                                          "recovery_generation"))
            and type(body["writer_generation"]) is int and body["writer_generation"] > 0
            and isinstance(body["ledger"], str) and 0 < len(body["ledger"]) <= 80
            and isinstance(body["symbols"], list)
            and body["symbols"] == sorted(set(body["symbols"]))
            and 0 < len(body["symbols"]) <= len(PAPER_EQUITIES)
            and set(body["symbols"]) <= set(qualification["instruments"]), "experimental permit binding mismatch")
    opened, closed = regular_window(body["session"])
    starts, ends, expiry = (instant(body[name]) for name in ("starts_at", "ends_at", "expires_at"))
    require(opened <= starts < ends <= expiry <= closed, "invalid experimental session window")
    # The initial experiment supports the existing bounded Boolean evaluator.
    require(isinstance(body["spec"], dict) and "evaluator" not in body["spec"],
            "experimental paper requires a frozen Boolean strategy")
    supported_strategy(body["spec"], body["strategy"])
    return body


def allows_entry(c, permit, at):
    return (get(c, "state_role") == "supervisor"
            and get(c, "writer_account_hash") == permit["account"]
            and get(c, "writer_ledger_identity") == permit["ledger"]
            and get(c, "writer_generation") == str(permit["writer_generation"])
            and read(c, REVOKED, digest(permit)) is None
            and instant(permit["starts_at"]) <= at < min(instant(permit["ends_at"]), instant(permit["expires_at"])))


def derive_feature(body, pin, symbol, permit):
    from evidence_provision import supported_strategy

    require(symbol in permit["symbols"] and set(body) == {"permit", "symbol", "source", "generation", "version",
                      "original", "interval_start", "interval_end", "published_at", "decided_at", "atr", "flags"}
            and body["permit"] == digest(permit) and body["symbol"] == symbol and sha(body["original"])
            and body["source"] == permit["collector"]["source"]
            and body["generation"] == permit["collector"]["generation"] and body["version"] == FEATURE_VERSION
            and set(body["flags"]) == set(FEATURES) and all(type(x) is bool for x in body["flags"].values()),
            "experimental feature evidence incomplete or misbound")
    compiled = supported_strategy(permit["spec"], permit["strategy"])
    expected, = compiled.targets([SimpleNamespace(flags=tuple(body["flags"][f] for f in FEATURES))])
    return body | {"target": expected, "atr": str(amt(body["atr"], True)), "artifact_pin": pin}


class InstalledAuthority:
    def __init__(self, path, settings, policy):
        self.path, self.settings, self.policy = Path(path), settings, policy
        self.revision = os.getenv("PHOENIX_REVISION")
        self._verified_review = None
        self.qualification()

    def qualification(self):
        import pwd
        from managed_recovery import FORMAT
        from recovery_admission import CONTROL, require_installed_writer
        from recovery_cutover import status

        config = self.settings.alpaca
        require(self.path == SUPERVISOR_PATH and os.geteuid() == pwd.getpwnam("phoenix-supervisor").pw_uid
                and os.getenv("PHOENIX_EXECUTION_PROFILE") == PROFILE
                and config.api_key and config.api_secret
                and Path(__file__).resolve().parent == Path("/opt/phoenix/releases") / str(self.revision),
                "experimental writer requires the exact installed supervisor role")
        require_installed_writer(self.path)
        gate = status(CONTROL)
        require(gate["state"] == "ready" and gate.get("format") == FORMAT
                and gate.get("admitted_revision") == self.revision, "experimental writer requires v3 recovery")
        body, pin = read_artifact(AUTHORITY, "qualification.json")
        validated = validate_qualification(body, config, self.policy, self.revision, gate)
        collector_uid = pwd.getpwnam("phoenix-md").pw_uid
        require(validated["collector"]["uid"] == collector_uid
                and collector_uid not in (0, os.geteuid(), pwd.getpwnam("phoenix-research").pw_uid),
                "experimental collector requires an independently installed identity")
        files = {"independent_review": "independent-review.json",
                 "review_signers": "review-signers", "review_signature": "independent-review.sig"}
        signed = []
        for evidence, filename in files.items():
            raw, pin_value = _read_root(AUTHORITY, filename)
            require(pin_value == validated["evidence"][evidence], "independent reviewer evidence changed")
            signed.append(raw)
        review_identity = tuple(validated["evidence"][item] for item in files)
        if review_identity != self._verified_review:
            verify_review(*signed, self.revision)
            self._verified_review = review_identity
        return validated, pin

    def permit(self):
        qualification, pin = self.qualification()
        try:
            (AUTHORITY / "revoked").lstat()
        except FileNotFoundError:
            body, permit_pin = read_artifact(AUTHORITY, "permit.json")
            revoked, _ = self.revocations()
            require(digest(body) not in revoked, "experimental permit revoked")
            return validate_permit(body, qualification, pin), permit_pin
        raise ValueError("experimental permit revoked")

    def revocations(self):
        try:
            body, pin = read_artifact(AUTHORITY, "revocations.json")
        except FileNotFoundError:
            return (), None
        require(set(body) == {"profile", "permits"} and body["profile"] == PROFILE
                and isinstance(body["permits"], list) and len(body["permits"]) <= 4096
                and all(sha(x) for x in body["permits"]) and len(set(body["permits"])) == len(body["permits"]),
                "invalid experimental revocation inventory")
        return body["permits"], pin

    def feature(self, symbol, permit):
        # The independently approved collector verifier publishes this artifact.
        body, pin = read_artifact(AUTHORITY, f"feature-{symbol}.json")
        return derive_feature(body, pin, symbol, permit)


def main():
    """Print private permit bindings from the installed supervisor without broker I/O."""
    import argparse
    import pwd

    from config import Settings
    from executor import StrategyExecutor
    from managed_recovery import FORMAT
    from paper_store import db
    from recovery_cutover import CONTROL, status
    from role_state import private_state_path

    parser = argparse.ArgumentParser(description=main.__doc__)
    parser.add_argument("command", choices=("bindings",))
    parser.parse_args()
    try:
        path = private_state_path("preflight")
        settings = Settings.load()
        require(path == SUPERVISOR_PATH and os.geteuid() == pwd.getpwnam("phoenix-supervisor").pw_uid
                and settings.alpaca.base_url == PAPER_ORIGIN and settings.alpaca.expected_account_id,
                "installed experimental supervisor required")
        gate = status(CONTROL)
        require(gate["state"] == "ready" and gate.get("format") == FORMAT, "admitted v3 authority required")
        policy = StrategyExecutor(path, None, settings).policy
        with db(path) as c:
            account = account_id(settings.alpaca)
            require(get(c, "state_role") == "supervisor" and get(c, "writer_account_hash") == account,
                    "supervisor ledger owner mismatch")
            print(json.dumps({"profile": PROFILE, "account": account, "risk": risk_id(policy),
                              "ledger": get(c, "writer_ledger_identity"),
                              "writer_generation": int(get(c, "writer_generation")),
                              "recovery_generation": gate["generation"], "attempt": gate["attempt"],
                              "revision": gate["admitted_revision"], "terminal_pin": gate["terminal_pin"]},
                             sort_keys=True))
    except (OSError, ValueError, KeyError, TypeError):
        parser.exit(1, "Installed experimental paper bindings unavailable.\n")


if __name__ == "__main__":
    main()
