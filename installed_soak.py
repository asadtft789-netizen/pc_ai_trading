"""Collect continuous installed-service evidence on an approved disposable Ubuntu VM."""
import argparse
import fcntl
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
import time
from types import SimpleNamespace

from integrated_soak import MAX_GAP, REQUIRED_SECONDS, assert_revision, read_last, record, worker_usage
from operational import freshness, read_status
from recovery_cutover import load_bundle, restore_isolated

UNITS = ("phoenix-supervise.service", "phoenix-research.service", "phoenix-dashboard.service",
         "phoenix-backup.service", "phoenix-backup.timer", "phoenix-monitor.service",
         "phoenix-monitor.timer")
STATE = Path("/var/lib/phoenix")
CONFIGURATION = ("/opt/phoenix/current/revision.env", "/etc/phoenix/supervisor.env",
                 "/etc/phoenix/research-data.env", "/etc/phoenix/dashboard.env",
                 "/etc/phoenix/monitor.env", "/etc/phoenix/transfer/supervisor.json",
                 "/etc/phoenix/transfer/research.json")


def systemctl(*args):
    return subprocess.check_output(["systemctl", *args], timeout=10)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def qualify(elapsed, restored, faults, observed):
    return elapsed >= REQUIRED_SECONDS and restored and set(faults) == set(observed)


def check_configuration(settings, revision):
    units = settings["unit_sha256"]
    if set(units) != set(UNITS) or any(sha(systemctl("cat", unit)) != units[unit] for unit in UNITS):
        raise ValueError("installed unit configuration changed or approval is incomplete")
    if any(systemctl("show", unit, "-p", "NeedDaemonReload", "--value").strip() != b"no"
           for unit in UNITS):
        raise ValueError("installed unit configuration requires a daemon reload")
    if any(systemctl("show", unit, "-p", "ActiveState", "--value").strip() != b"active"
           for unit in UNITS if unit.endswith(".timer")):
        raise ValueError("installed backup or monitor timer is inactive")
    files = (*CONFIGURATION, f"/etc/phoenix/compatibility/{revision}.json")
    expected = settings["configuration_sha256"]
    if set(expected) != set(files):
        raise ValueError("approval must bind the complete installed file configuration")
    for name in files:
        try:
            actual = sha(Path(name).read_bytes())
        except FileNotFoundError:
            actual = None
        if expected[name] != actual:
            raise ValueError("installed configuration file changed")


def unit_measurements():
    processes = {}
    for unit in UNITS[:3]:
        properties = dict(line.split("=", 1) for line in systemctl(
            "show", unit, "-p", "ActiveState", "-p", "MainPID", "-p", "NRestarts",
            "-p", "ControlGroup").decode().splitlines())
        pid = int(properties["MainPID"])
        if properties["ActiveState"] != "active" or not pid:
            processes[unit] = {"active": False}
            continue
        group = Path("/sys/fs/cgroup") / properties["ControlGroup"].lstrip("/")
        processes[unit] = {"active": True, **worker_usage(SimpleNamespace(pid=pid)),
                           "restarts": int(properties["NRestarts"]),
                           "cgroup": {name: (group / name).read_text().strip()
                                      for name in ("cpu.max", "memory.current", "memory.max", "pids.max")}}
    return processes


def host_identity():
    release = Path("/etc/os-release").read_text().splitlines()
    controllers = Path("/sys/fs/cgroup/cgroup.controllers").read_text().split()
    if (not {"ID=ubuntu", 'VERSION_ID="24.04"'} <= set(release)
            or Path("/proc/1/comm").read_text().strip() != "systemd"
            or not {"cpu", "memory", "pids"} <= set(controllers)):
        raise ValueError("eligible installed Ubuntu runtime unavailable")
    return {"boot": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
            "controllers": sorted(controllers), "release": "Ubuntu 24.04"}


def verify_backup(report, directory):
    name = report.get("snapshot", "")
    pin = report.get("manifest_sha256", "")
    if not re.fullmatch(r"[0-9]{8}T[0-9]{12}Z", name) or not re.fullmatch(r"[a-f0-9]{64}", pin):
        raise ValueError("missing verified backup identity")
    archive = Path("/var/backups/phoenix") / name
    load_bundle(archive, pin)
    with tempfile.TemporaryDirectory(dir=directory, prefix=".restore-") as folder:
        restore_isolated(archive, Path(folder) / "verified", pin)
    return name


def observe(log, directory, revision, approval, settings, previous):
    host = host_identity()
    faults = settings["fault_windows"]
    if not isinstance(faults, dict) or not faults:
        raise ValueError("preapproved fault windows required")
    ordered_windows = sorted(faults.values())
    for earlier, later in zip(ordered_windows, ordered_windows[1:]):
        if earlier[1] >= later[0]:
            raise ValueError("approved fault windows overlap")
    for window in ordered_windows:
        if not (len(window) == 2 and 0 < window[0] <= window[1] < REQUIRED_SECONDS
                and window[1] - window[0] <= 120):
            raise ValueError("invalid fault window")
    check_configuration(settings, revision)
    common = {"revision": revision, "approval": approval, "host": host}
    record(log, **common, event="resumed" if previous else "started", continuous_seconds=0,
           installed_configuration=settings["unit_sha256"])
    clock = lambda: time.clock_gettime(time.CLOCK_BOOTTIME)
    start = last = clock()
    observed, prior_pid, restored, admission = {}, None, None, None
    while True:
        tick = clock()
        elapsed = tick - start
        try:
            if tick - last > MAX_GAP:
                raise ValueError("continuous observation gap")
            assert_revision(revision)
            if Path("/opt/phoenix/current").resolve().name != revision:
                raise ValueError("installed release pointer changed")
            last = tick
            check_configuration(settings, revision)
            processes = unit_measurements()
            active = processes[UNITS[0]]
            expected = next((name for name, (first, end) in faults.items() if first <= elapsed <= end), None)
            if active["active"]:
                if prior_pid is not None and active["pid"] != prior_pid:
                    if expected is None:
                        raise ValueError("unscheduled supervisor restart")
                    observed[expected] = active["pid"]
                prior_pid = active["pid"]
            telemetry = read_status(STATE / "telemetry/monitor/health.json")
            if freshness(telemetry.get("at"), 90) != "current":
                raise ValueError("monitor evidence unavailable")
            gate = read_status(STATE / "recovery/status.json")
            supervisor = read_status(STATE / "telemetry/dashboard/view.json")
            if (gate.get("state") != "ready" or supervisor.get("attempt") != gate.get("attempt")
                    or supervisor.get("revision") != revision):
                raise ValueError("recovery or deployed revision evidence changed")
            current = (gate["attempt"], gate["generation"])
            if admission is not None and admission != current:
                raise ValueError("recovery admission changed during qualification")
            admission = current
            alerts = set(telemetry["alerts"])
            allowed = {"broker_reconciliation_unhealthy"} if expected else set()
            if alerts - allowed or (not active["active"] and expected is None):
                raise ValueError("unexpected operational degradation")
            if not all(processes[unit]["active"] for unit in UNITS[1:3]):
                raise ValueError("research or dashboard process unavailable")
            backup = telemetry["backup"]
            if backup.get("state") != "verified" or freshness(backup.get("verified_at"), 3900) != "current":
                raise ValueError("online backup has no current verification")
            if restored != backup.get("snapshot"):
                restored = verify_backup(backup, directory)
                record(log, **common, event="backup_restored", archive=restored)
            record(log, **common, event="sample", continuous_seconds=elapsed,
                   processes=processes, host_resources=telemetry["resources"], alerts=sorted(alerts),
                   verified_restarts=observed, backup=restored, recovery_admission=admission)
            if elapsed >= REQUIRED_SECONDS:
                if not qualify(elapsed, restored, faults, observed) or alerts:
                    raise ValueError("48-hour interval lacks required recovery evidence")
                record(log, **common, event="qualified", continuous_seconds=elapsed)
                return
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
            record(log, **common, event="failed", continuous_seconds=elapsed, reason=str(error))
            raise
        time.sleep(5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--approval", type=Path, required=True)
    parser.add_argument("--pin", required=True)
    args = parser.parse_args()
    content = args.approval.read_bytes()
    if sha(content) != args.pin:
        raise ValueError("independent approval digest mismatch")
    settings = json.loads(content)
    revision = settings["revision"]
    if not re.fullmatch(r"[a-f0-9]{40}", revision) or settings.get("offline_disposable_fixture") is not True:
        raise ValueError("requires an approved offline disposable fixture and pinned revision")
    assert_revision(revision)
    directory = args.evidence.resolve()
    from integrated_soak import ROOT
    if directory.is_relative_to(ROOT):
        raise ValueError("evidence must be outside the clean release checkout")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if directory.stat().st_mode & 0o077:
        raise ValueError("soak evidence directory must be private")
    with (directory / "installed.lock").open("ab") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with (directory / "installed.jsonl").open("a+", encoding="utf-8") as log:
            previous = read_last(log)
            if previous and (previous["revision"], previous["approval"]) != (revision, args.pin):
                raise ValueError("use a new evidence directory for changed inputs")
            if previous.get("event") == "qualified":
                return
            observe(log, directory, revision, args.pin, settings, previous)


if __name__ == "__main__":
    main()
