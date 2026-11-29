"""Run a private, resumable Phoenix research fixture without broker or model access."""
import argparse
import json
import os
from pathlib import Path
import resource
import signal
import sys
import time
from uuid import uuid4

from portable_session import (LEARNING, LIMIT_BYTES, RESEARCH, ROOT, SESSION, lease,
                              load_session, location, publish, source_digest, storage, sync_dir)

WORKER_ENV = {"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8", "PYTHON_DOTENV_DISABLED": "1",
              "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1",
              "NUMEXPR_NUM_THREADS": "1"}


def denied_network(event, args):
    if event.startswith("socket."):
        raise PermissionError("portable research is offline")
    if event in ("os.system", "os.exec", "os.posix_spawn", "os.fork", "os.forkpty"):
        raise PermissionError("portable research cannot launch shell commands")
    if event == "subprocess.Popen":
        executable, argv, _, _ = args
        if str(executable) != sys.executable or list(argv[:4]) != [
                sys.executable, "-I", "-S", str(ROOT / "strategy_worker.py")]:
            raise PermissionError("portable research allows only the isolated strategy worker")


def cgroup_available():
    from research_admission import available_mib

    free = available_mib()
    if free is None:
        return None
    try:
        group = next(line[3:] for line in Path("/proc/self/cgroup").read_text().splitlines()
                     if line.startswith("0::"))
    except (OSError, StopIteration):
        return free
    mount = Path("/sys/fs/cgroup")
    current = mount / group.lstrip("/")
    for directory in (current, *current.parents):
        if directory != mount and mount not in directory.parents:
            continue
        try:
            ceiling = (directory / "memory.max").read_text().strip()
            if ceiling != "max":
                spare = int(ceiling) - int((directory / "memory.current").read_text())
                free = min(free, max(0, spare) / 1024**2)
        except (OSError, ValueError):
            continue
    return free


def configure_process(address_mib):
    if not sys.platform.startswith("linux") or os.geteuid() == 0:
        raise ValueError("portable research requires Linux and an unprivileged worker")
    affinity = sorted(os.sched_getaffinity(0))[:2]
    os.sched_setaffinity(0, affinity)
    ceiling = address_mib * 1024**2
    _, hard = resource.getrlimit(resource.RLIMIT_AS)
    if hard != resource.RLIM_INFINITY:
        ceiling = min(hard, ceiling)
    resource.setrlimit(resource.RLIMIT_AS, (ceiling, ceiling))
    return {"allowed_cpus": len(affinity), "address_limit_bytes": ceiling}


def initialize(root):
    from paper_store import db, get, init, put
    from portable_market import FIXTURE, STEPS
    from research_director import install

    # mkdir exclusively reserves the named output. The manifest is the last commit.
    root.mkdir(mode=0o700)
    (root / "store").mkdir(mode=0o700)
    path = init(root / "store" / RESEARCH, role="research")
    identity = uuid4().hex
    with db(path, True) as c:
        install(c)
        put(c, "portable_session_id", identity)
        store = get(c, "operational_store_id")
    manifest = {"format": "phoenix-portable-research-session/v1", "origin": "synthetic", "fixture": FIXTURE,
                "steps": STEPS, "session": identity, "research_store": store, "source": source_digest()}
    sync_dir(root / "store")
    publish(root / SESSION, manifest)
    sync_dir(root.parent)
    return manifest


def check_binding(c, manifest):
    from paper_store import get
    if (get(c, "portable_session_id") != manifest["session"]
            or get(c, "operational_store_id") != manifest["research_store"]
            or get(c, "state_role") != "research"):
        raise ValueError("portable session and research store do not match")


def cpu_seconds():
    return sum(getattr(sample, f"ru_{key}") for sample in (
        resource.getrusage(resource.RUSAGE_SELF), resource.getrusage(resource.RUSAGE_CHILDREN))
        for key in ("utime", "stime"))


def run(root, steps, limits, *, full_ingest=False, wait_memory=False):
    from contextlib import contextmanager
    from dataclasses import replace
    from datetime import datetime, timezone
    from config import Settings, UniverseConfig
    from hourly_features import ALL_READY
    from llm_mutator import LLMMutator
    from main import research_tick
    from paper_store import db, get, put
    from portable_market import FIXTURE, STEPS, SYMBOLS, FixtureFeed, SyntheticMarket
    from portable_report import counts, write_view
    from research_admission import MemoryAdmission
    from research_status import report
    import shutil

    class Admission(MemoryAdmission):
        def eligible(self):
            return self.sample(cgroup_available(), time.monotonic()) and self.disk_ok()

        def disk_ok(self):
            return storage(root)["store_bytes"] < LIMIT_BYTES and shutil.disk_usage(root).free >= 1 << 30

    settings = replace(Settings.load(), universe=UniverseConfig(list(SYMBOLS)))
    path = root / "store" / RESEARCH
    manifest = load_session(root)
    if (manifest["source"], manifest["fixture"], manifest["steps"]) != (source_digest(), FIXTURE, STEPS):
        raise ValueError("resume with the original source and fixture")
    with db(path) as c:
        check_binding(c, manifest)
        step = int(get(c, "portable_next_step", 0))
        if not 0 <= step <= STEPS:
            raise ValueError("portable progress is invalid")
        if step and not (path.parent / LEARNING).is_file():
            raise ValueError("bound learning sidecar is missing")
    if not 0 <= steps <= STEPS:
        raise ValueError("choose at most 13 fixture ticks at once")

    interrupted = False

    def stop(signum, frame):
        nonlocal interrupted
        interrupted = True

    previous = signal.signal(signal.SIGTERM, stop)
    try:
        market = SyntheticMarket()
        admission = Admission(path)
        view = write_view(root, manifest)
        for index in range(step, min(STEPS, step + steps)):
            deadline = time.monotonic() + 310
            while (wait_memory and not interrupted and admission.disk_ok()
                   and not admission.eligible() and time.monotonic() < deadline):
                time.sleep(5)
            if interrupted:
                break
            if not admission.eligible():
                raise ValueError("research admission paused for memory or storage; resume after capacity recovers")
            start, cpu = time.monotonic(), cpu_seconds()
            with db(path) as c:
                before = counts(c)
            feed = FixtureFeed(market, index)
            batches = (feed.train, feed.test) if full_ingest else feed.writes
            phases = {}

            @contextmanager
            def measure(name):
                wall_start, cpu_start = time.monotonic(), cpu_seconds()
                try:
                    yield
                finally:
                    phases[name] = {"wall_seconds": round(time.monotonic() - wall_start, 4),
                                    "cpu_seconds": round(cpu_seconds() - cpu_start, 4),
                                    "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss}

            live = research_tick(path, settings, feed, LLMMutator(settings), admission, research_origin="synthetic",
                                 learning_clock=lambda: market.clock[index], observation_batch=batches,
                                 measure_phase=measure)
            with db(path) as c:
                health = report(c, live)
                after = counts(c)
            if (health["research_health"] != "observed" or
                    live.get("director", {}).get("state") != "development" or
                    any(isinstance(row, dict) and "error" in row for row in live.values())):
                write_view(root, manifest, live)
                raise ValueError("synthetic callback paused; see local research status")
            # Keep the durable measurement and cursor in one operational transaction.
            elapsed = time.monotonic() - start
            completed = after["terminal_jobs"] - before["terminal_jobs"]
            resources = {
                **limits, **storage(root), "headroom_mib": cgroup_available(),
                "wall_seconds": round(elapsed, 4), "cpu_seconds": round(cpu_seconds() - cpu, 4),
                "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                "peak_child_rss_kib": resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
                "completed_in_tick": completed, "jobs_per_minute": round(60 * completed / max(elapsed, .001), 2),
                "ingested_rows": sum(len(part) for part in batches), "ingest": "full" if full_ingest else "delta",
                "cached_panel_bytes": int(market.frame.memory_usage(index=True, deep=True).sum()),
                "phases": phases,
            }
            if resources["store_bytes"] >= LIMIT_BYTES:
                raise ValueError("portable store exceeded storage cap")

            measurement = {
                "checkpoint": index + 1, "interval": datetime.fromtimestamp(market.stop[index], timezone.utc).isoformat(),
                "resources": resources, "features": {
                    "train_rows": len(feed.train), "test_rows": len(feed.test),
                    "ready_train_rows": int((feed.train.history_ready & feed.train.readiness_mask.eq(ALL_READY)).sum()),
                },
            }
            with db(path, True) as c:
                put(c, f"portable_measurement/{index + 1:02d}", json.dumps(measurement, allow_nan=False))
                put(c, "portable_next_step", index + 1)
            view = write_view(root, manifest, live)
            print(json.dumps(measurement, allow_nan=False), flush=True)
        return view
    finally:
        signal.signal(signal.SIGTERM, previous)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("init", "run", "export", "restore", "dashboard"))
    parser.add_argument("session", type=Path)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--pin")
    parser.add_argument("--disposable", action="store_true", required=True)
    parser.add_argument("--steps", type=int, default=1)
    parser.add_argument("--max-address-mib", type=int, choices=range(384, 901), metavar="384..900", default=900)
    parser.add_argument("--port", type=int, default=8789)
    parser.add_argument("--full-ingest", action="store_true", help="benchmark repeated writes of the full input")
    parser.add_argument("--wait-memory", action="store_true", help="observe the memory recovery window before retry")
    args = parser.parse_args(argv)
    root = location(args.session)
    if args.action == "dashboard":
        from portable_dashboard import serve
        serve(root, args.port)
        return
    if os.environ != WORKER_ENV:
        command = [sys.executable, "-s", str(ROOT / "portable_research.py"), *(sys.argv[1:] if argv is None else argv)]
        os.execve(sys.executable, command, WORKER_ENV)
    os.umask(0o077)
    limits = configure_process(args.max_address_mib)
    sys.addaudithook(denied_network)
    if args.action == "init":
        print(json.dumps(initialize(root), sort_keys=True))
    elif args.action == "restore":
        from portable_archive import restore
        if args.archive is None or args.pin is None:
            parser.error("restore requires --archive and an independent --pin")
        restore(location(args.archive), root, args.pin)
    else:
        with lease(root):
            if args.action == "run":
                run(root, args.steps, limits, full_ingest=args.full_ingest, wait_memory=args.wait_memory)
            elif args.action == "export":
                from portable_archive import export
                if args.archive is None:
                    parser.error("export requires --archive")
                print(export(root, location(args.archive)))


if __name__ == "__main__":
    raise SystemExit(main())
