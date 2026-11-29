# Phoenix V2 portable research

This runs the same `main.research_tick` callback used by the research service, with a deterministic, entirely synthetic market feed. It creates its own versioned research database and bound learning sidecar. The dashboard reads a separate, bounded synthetic projection. Fixture outcomes carry exploratory provenance. F16 and the empty release list remain in effect, and the existing Alpaca gateway remains GET-only.

## Start on temporary Linux or an existing Codespace

Use an unprivileged Linux account, Python 3.12, and a reviewed checkout of this branch. The pinned dependencies install before the offline worker starts. No provider credentials are required.

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install --only-binary=:all: --no-deps -r requirements-verified.txt
.venv/bin/python -m pip check
py=.venv/bin/python
work=$(mktemp -d /tmp/phoenix-v2.XXXXXXXX)
session="$work/session"
"$py" portable_research.py init "$session" --disposable
"$py" portable_research.py run "$session" --disposable --steps 3
```

For a longer-lived lab choose a private, user-controlled directory outside the checkout, for example a private sibling under an existing writable Codespaces workspace volume. The command requires a brand-new session path and refuses the installed state, source checkout, aliases or another active writer. A process replacement can run the same `run` command again. It loads the durable cursor and checks the source and store identities before resuming. A hard interruption can leave the current tick partly committed. Replaying that tick uses the original observation, proposal and receipt identities. Existing job deadlines, retries and daily reservations remain effective across downtime. A graceful SIGTERM lets the current tick reach its checkpoint and starts no further tick. The fixture stops after 13 steps, including the pre-session initialization.

The synthetic tape covers actual XNYS session boundaries, includes indicator warm-up and supplies separate training and test intervals with ordered receipts. A healthy fixture shows an observed learning campaign and new receipts without missing batches or unavailable features. It contains synthetic OHLCV only. It cannot qualify provider minute completeness, broker health, live quote/protection capability or statistical superiority.

## View or measure a run

```bash
"$py" portable_research.py dashboard "$session" --disposable --port 8789
```

Open `http://127.0.0.1:8789`. Use a private authenticated port forward in an existing Codespace and verify the port visibility is **Private** before opening it from a browser. On an authorized SSH host, forward your local port to server loopback and require its independently verified host key. The dashboard binds loopback and serves the fixed projection only. It has no database route or write operation. It displays fixture progress, feature conditions under test, open hypotheses and retest criteria, experiment outcomes and uncertainty, and measured CPU, RSS, storage and throughput. The page displays the last saved checkpoint when the worker is stopped.

Each checkpoint retains CPU and wall time, the worker's peak RSS, child RSS if any, SQLite bytes including journals, cache bytes, terminal experiments and terminal jobs per minute. The phase counters time ingestion, sidecar processing, campaign expiry, experience and the director. Phase RSS is a cumulative process high-water mark. CPU time includes waited children and throughput includes terminal failures and expirations. These timings are host-dependent and measure finite fixture work.

The launcher uses up to two CPUs by affinity, one numerical-library thread, sequential heavy evaluation, the existing 250-row SQLite write batches, one bounded deterministic feature panel and only newly completed observations after the initial warm-up. The director reuses the persisted examination on retry. The default 900 MiB address-space ceiling is a worker limit. Choose `--max-address-mib 384` for the tighter measured profile. Admission checks the smaller of OS memory availability and finite cgroup headroom, pauses below 256 MiB, and retains the five-minute recovery threshold above 384 MiB. `--wait-memory` can observe that recovery window, for at most 310 seconds per attempted tick. It also requires 1 GiB free disk and pauses at the 128 MiB SQLite limit.

Use separate, newly initialized sessions for a baseline comparison. Run each with `--steps 13 --max-address-mib 384`, adding `--full-ingest` to one session to write the complete observation window every tick. Save each JSON line output separately. Compare terminal experiment IDs and outcomes before interpreting resource differences.

## Verified knowledge handoff

Stop the worker or wait for its current invocation to finish. An export takes the same exclusive session lease and verifies both database copies, their schema fingerprints, the learning binding and receipt checkpoint.

```bash
archive="$work/research-archive"
"$py" portable_research.py export "$session" --disposable --archive "$archive"
# Retain the printed SHA-256 independently of the transferred archive.
restored="$work/restored"
"$py" portable_research.py restore "$restored" --disposable --archive "$archive" --pin "$TRUSTED_RESEARCH_PIN"
"$py" portable_research.py run "$restored" --disposable --steps 2
```

The portable archive contains only the two research stores and a manifest. It preserves the original session, fixture and source fingerprints, research and learning identities, committed research jobs, memory and measured checkpoints. An independently retained manifest pin detects altered contents. It carries no production recovery authority, fence generation, credentials, supervisor store or release approval. Use a vacant restore path and keep one writable continuation of a session. Retain the previous copy for audit.

On an authorized persistent Ubuntu host use the same reviewed source files and pinned dependency set, a dedicated unprivileged user and an independent private lab directory. Move an intact archive over a separately authorized private path with the manifest pin retained out of band. Verify and continue through the portable commands above. An incompatible source may inspect the verified archive but cannot resume that session. Keep this lab separate from the canonical stores in the [production recovery procedure](RESTORE_CUTOVER.md).

## Installed synthetic callback fixture

The following drill needs an already authorized disposable Ubuntu 24.04 VM with systemd as PID 1, cgroup v2 CPU, memory and pids controllers, sudo, an egress-denied sandbox, and the `phoenix-research` service user. Stage the exact reviewed V2 revision with `phoenix-control stage` from the reviewed checkout. Use its immutable release directory below. The transient unit executes that release's installed Python and callback with synthetic provenance and independent state. The unit writes nothing to the installed production-shaped lab or telemetry directories. Finish the [operator handover lifecycle procedure](OPERATOR_HANDOVER.md) separately when authorized.

```bash
. /etc/os-release
test "$ID" = ubuntu && test "$VERSION_ID" = 24.04
test "$(ps -p 1 -o comm=)" = systemd
test "$(stat -fc %T /sys/fs/cgroup)" = cgroup2fs
for c in cpu memory pids; do grep -qw "$c" /sys/fs/cgroup/cgroup.controllers; done
sudo -v
release="/opt/phoenix/releases/${V2_SHA:?Use the approved full revision}"
fixture=$(sudo mktemp -d /srv/phoenix-v2-installed.XXXXXXXX)
sudo chown phoenix-research:phoenix-research "$fixture"

fixture_unit() {
    local operation=$1
    shift
    sudo systemd-run --wait --pipe --collect --unit="phoenix-v2-fixture-$operation" \
        --uid=phoenix-research --gid=phoenix-research \
        -p "WorkingDirectory=$release" -p NoNewPrivileges=yes -p ProtectSystem=strict -p PrivateTmp=yes \
        -p IPAddressDeny=any -p "RestrictAddressFamilies=AF_UNIX" \
        -p "InaccessiblePaths=-/var/lib/phoenix -/var/lib/phoenix-paper-supervisor -/etc/phoenix -/var/backups/phoenix" \
        -p "ReadWritePaths=$fixture" -p UMask=0077 -p CPUQuota=75% -p MemoryMax=384M -p TasksMax=24 \
        "$release/venv/bin/python" "$release/portable_research.py" "$operation" \
        "$fixture/session" --disposable --max-address-mib 384 "$@"
}
fixture_unit init
fixture_unit run --steps 3
sudo -u phoenix-research cat "$fixture/session/status.json"
sudo journalctl -u phoenix-v2-fixture-run.service --no-pager
```

Use a second terminal during a longer run to inspect `systemctl show phoenix-v2-fixture-run.service -p User -p MainPID -p ControlGroup` and the effective `cpu.max`, `memory.max` and `pids.max` in that cgroup. To test interruption of this fixture, stop only the transient fixture unit, rerun the fixture command and compare the retained checkpoint, job IDs and receipts. Check that canonical stores and installed health projections were untouched. A positive fixture run establishes callback and resource evidence for that isolated unit. It does not start the supervised production-shaped stack or qualify the system's installed rollback or elapsed soak.

The development runner available for this milestone was Debian 13 with PID 1 `tail`. It could run the callback and resource benchmarks, but could not exercise actual Ubuntu systemd lifecycle or cgroup isolation. Temporary Codespaces uptime is resumable at best. Suspension or deletion can interrupt work or remove the environment. The 13-tick accelerated fixture has zero credit toward the genuine installed 48-hour qualification.
