# Phoenix V2.1 parallel research lab

This procedure is for the operator. The reported host was Ubuntu 24.04.5 with 2 vCPUs, 952 MiB RAM, about 462 MiB available at inspection, zero swap and approximately 41 GB free. The operator reported legacy checkout `5a57736`, no Phoenix systemd units and a private backup in `/home/ubuntu/phoenix-audit-20261129-113233`. Recheck before staging. Existing processes, supervisor credentials and databases stay outside the parallel lab. F16 stays active, Alpaca remains GET-only and the existing allocation, exposure and loss limits remain in force.

## 1. Inspect before staging

Use an independently verified SSH host key and an existing operator login. The inspection script uses only Python's standard library. Run it from a reviewed V2.1 checkout in a different directory from the legacy checkout. Select the known database paths from the operator's deployment inventory. Select the exact SQLite copies in the existing backup privately. Omit optional live paths or backup flags if they are unknown.

```bash
umask 077
legacy_checkout=/home/ubuntu/pc_ai_trading
legacy_backup=/home/ubuntu/phoenix-audit-20261129-113233
python3 -B phoenix_inspect.py --repository "$legacy_checkout"
# Fill these from the operator's inventory. Use a retained digest, when available.
python3 -B phoenix_inspect.py --repository "$legacy_checkout" \
    --database "${LEGACY_LIVE_DB:?}" \
    --backup "$legacy_backup" \
    --backup-db "${LEGACY_COPY_REL:?}=${LEGACY_COPY_PIN:?}"
```

Keep the JSON report private. The script reports the disk checkout SHA, process owner and start, and device/inode matches to the supplied databases. It never emits process arguments, environment variables, account IDs, balances or secret files. Legacy processes without a process-bound runtime attestation show `loaded_revision: null`. A stored revision is self-reported rather than proof of the image loaded by a PID. A committed disk checkout SHA is a separate observation.

The helper reads SQLite via an immutable, read-only connection. With a nonempty live journal it reports metadata and leaves reconciliation unknown rather than creating or updating journal files. With readable checkpointed state it reports the last locally stored reconciliation and its age. It makes no broker requests. Backups get bounded SQLite quick and foreign-key checks. A check without an independently held pin establishes local readability only. If the private copy is missing, changing, unsealed, outside the bound or untrusted, stop import. Preserve the backup and obtain reviewed detached evidence.

## 2. Stage the parallel lab

Confirm the legacy supervisor is stable. On the reported host, stage during low load with at least 400 MiB available and no memory pressure trend. If capacity is tight, prepare a reviewed wheelhouse on another authorized machine and install offline, or defer. This is a low-priority lab, so do not try to free resources by stopping legacy jobs or by changing swap. Use the exact reviewed draft head that passed tests.

```bash
set -euo pipefail
umask 077
. /etc/os-release
test "$ID" = ubuntu && test "$VERSION_ID" = 24.04
test "$(ps -p 1 -o comm=)" = systemd
test "$(stat -fc %T /sys/fs/cgroup)" = cgroup2fs
for c in cpu memory pids; do grep -qw "$c" /sys/fs/cgroup/cgroup.controllers; done
awk '/^MemAvailable:/ {exit !($2 >= 400*1024)}' /proc/meminfo
checkout=$(pwd -P)
sha=${V21_SHA:?Use the exact independently reviewed Git revision}
[[ $sha =~ ^[a-f0-9]{40}$ ]]
test "$(git -C "$checkout" rev-parse HEAD)" = "$sha"
test -z "$(git -C "$checkout" status --porcelain --untracked-files=all)"
base=/opt/phoenix-v2-lab
release="$base/releases/$sha"
lab=/srv/phoenix-v2-lab
lab_user=phoenix-v21-lab
! getent passwd "$lab_user"
! getent group "$lab_user"
sudo test ! -e "$base"
sudo test ! -e "$lab"
for unit in phoenix-v21-lab.service phoenix-v21-lab.timer phoenix-v21-lab-dashboard.service; do
    sudo test ! -e "/etc/systemd/system/$unit"
done
sudo useradd --system --user-group --no-create-home --home-dir /nonexistent \
    --shell /usr/sbin/nologin "$lab_user"
sudo install -d -m 0755 "$base/releases"
sudo mkdir -m 0755 "$release"
git -C "$checkout" archive "$sha" -- . ':!skills' ':!example-hourly.sqlite' |
    sudo tar --no-same-owner --no-same-permissions -xf - -C "$release"
sudo chmod -R go-w "$release"
sudo install -d -m 0700 -o "$lab_user" -g "$lab_user" "$lab" "$lab/imports" "$lab/archives"
sudo mkdir -m 0700 /var/tmp/phoenix-v21-build

# Install binary wheels with no dependency substitutions. Use a separately reviewed
# local wheelhouse with --no-index --find-links=/ABSOLUTE/PATH when available.
build_step() {
    sudo systemd-run --quiet --wait --pipe --collect --unit=phoenix-v21-build \
        -p CPUQuota=25% -p CPUWeight=10 -p IOWeight=10 -p Nice=19 \
        -p MemoryMax=128M -p MemorySwapMax=0 -p TasksMax=16 \
        /usr/bin/env -i PATH=/usr/bin:/bin TMPDIR=/var/tmp/phoenix-v21-build "$@"
}
build_step python3.12 -m venv "$release/venv"
build_step "$release/venv/bin/python" -m pip install --no-cache-dir --disable-pip-version-check \
    --only-binary=:all: --no-deps -r "$release/requirements-verified.txt"
build_step "$release/venv/bin/python" -m pip check
sudo chmod -R a+rX,go-w "$release"
sudo ln -s "$release" "$base/current"
for unit in phoenix-v21-lab.service phoenix-v21-lab.timer phoenix-v21-lab-dashboard.service; do
    sudo install -m 0644 "$release/deploy/phoenix/lab/$unit" "/etc/systemd/system/$unit"
done
sudo systemd-analyze verify /etc/systemd/system/phoenix-v21-lab{.service,.timer,-dashboard.service}
sudo systemctl daemon-reload
```

This install requires vacant destinations. If staging is interrupted, inspect the dedicated paths and resolve the partial lab manually. Leave the old checkout, old services, `/opt/phoenix`, `/var/lib/phoenix` and the audited backup in place. A daemon reload reads unit definitions and does not start the new units. The lab unit blocks network sockets and access to legacy home and installed authority directories. It runs at low priority with a 35% CPU quota, one-CPU affinity, a 256 MiB cgroup ceiling and zero cgroup swap. Its Python worker independently uses a 384 MiB address-space limit and checks disk, host CPU and memory before loading numerical libraries and before each heavy phase.

Use a restricted transient unit for the one-time initialization and later archive maintenance. Define this helper in the operator shell. It is separate from the research timer and the legacy process.

```bash
lab_cli() {
    local step=$1
    shift
    sudo systemd-run --quiet --wait --pipe --collect --unit="phoenix-v21-admin-$step" \
        --uid=phoenix-v21-lab --gid=phoenix-v21-lab -p "WorkingDirectory=$release" \
        -p ProtectSystem=strict -p ProtectHome=yes -p NoNewPrivileges=yes -p PrivateTmp=yes \
        -p IPAddressDeny=any -p RestrictAddressFamilies=AF_UNIX -p 'ReadWritePaths=/srv/phoenix-v2-lab' \
        -p 'InaccessiblePaths=-/var/lib/phoenix -/etc/phoenix -/var/backups/phoenix -/var/lib/phoenix-paper-supervisor' \
        -p CPUQuota=35% -p MemoryMax=256M -p MemorySwapMax=0 -p TasksMax=16 -p Nice=15 \
        "$release/venv/bin/python" -s "$release/portable_research.py" "$step" "$@"
}
lab_cli init "$lab/session" --disposable --small-host --max-address-mib 384
sudo systemctl start phoenix-v21-lab.service
sudo journalctl -u phoenix-v21-lab.service -n 15 --no-pager
sudo -u "$lab_user" cat "$lab/session/admission.json"
sudo systemctl start phoenix-v21-lab-dashboard.service
```

Start the lab timer only after the one-step trial and the legacy supervisor review below. The cadence is one attempted tick after one minute and every 30 minutes after the previous run finishes. The fixture has 13 ticks. When complete the dashboard identifies it as complete and further ticks do no research work. It remains suitable for a finite software and resource pilot.

```bash
sudo systemctl start phoenix-v21-lab.timer
systemctl list-timers phoenix-v21-lab.timer
```

## 3. Measure resource admission and learning health

Compare before, during and after readings from the same inspection command and the legacy evidence source. In a second operator terminal watch the lab cgroup during a manual tick. Keep its quota and limits unchanged on this pilot. Require no OOM or unexpected change in legacy process identities, reconciliation freshness or position protection. Resource admission defers with exit 75 below 256 MiB of host availability, on busy CPU, low disk or below 64 MiB of finite cgroup headroom. A host-memory pause clears only after five consistent minutes at at least 384 MiB. At any resource or supervision incident, review the legacy supervisor first and stop only the lab timer and lab worker through their explicit unit names. If the incident persists with the lab stopped, treat it separately from these measurements.

```bash
systemctl show phoenix-v21-lab.service -p User -p MainPID -p ControlGroup \
    -p CPUQuotaPerSecUSec -p MemoryHigh -p MemoryMax -p MemorySwapMax -p TasksMax
group=$(systemctl show phoenix-v21-lab.service -p ControlGroup --value)
test -n "$group" && test "$group" != /
sudo cat "/sys/fs/cgroup$group/"{cpu.max,cpu.stat,memory.current,memory.peak,memory.events,pids.max}
sudo -u phoenix-v21-lab cat /srv/phoenix-v2-lab/session/admission.json
sudo -u phoenix-v21-lab cat /srv/phoenix-v2-lab/session/status.json
```

Sample private learning projections separately from service liveness. Memory-empty and stalled or inactive review alerts require a classified opportunity and a completed research tick. An unfinished tick receives a 90-second grace period. The repeated-candidate alert requires three duplicate dispositions over at least two of the last five scoped batches. Recent quarantined intervals, missing inputs and recovery-required learning trigger the damaged-data alert. The fixture computes real learning receipts from its synthetic tape and reports uncertainty with results. Report an expired or stale projection and unchanged counters separately from a heartbeat. Leave the lab free of production alert credentials. The existing installed monitor consumes the same learning alerts through the role-owned projection after a separately authorized production cutover.

## 4. Verify an archive and rehearse migration into an isolated copy

Export under the lab lease after at least one committed tick. A busy lease means wait for the lab worker to finish. Preserve the independent pin separately from the archive directory. A restore creates a new path and verifies both research SQLite stores, experiment provenance and learning checkpoints.

```bash
archive="$lab/archives/session-$(date -u +%Y%m%dT%H%M%SZ)"
lab_cli export "$lab/session" --disposable --archive "$archive"
pin=${RESEARCH_ARCHIVE_PIN:?Use the independently retained SHA-256}
lab_cli verify "$archive" --disposable --pin "$pin"
restored="$lab/restored-$(date -u +%Y%m%dT%H%M%SZ)"
lab_cli restore "$restored" --disposable --archive "$archive" --pin "$pin"
```

Review the detached legacy SQLite copy from step 1. The supported legacy importer reads old `rules.rule_text` or `rules.text` and keeps each retained rule explicitly unattributed. It supplies no strategy or account authority. Keep the whole original archive separately, including other tables. Historical bars, decisions, outcomes, pending orders, broker state and shared-ledger authority need reviewed lineage and an independent migration decision. Do not merge them into this synthetic lab.

```bash
case "$LEGACY_COPY_REL" in /*|*..*) exit 2;; esac
source_copy="$legacy_backup/$LEGACY_COPY_REL"
test "$(realpath -e "$source_copy")" = "$source_copy"
sudo test ! -e "$lab/imports/legacy.sqlite"
sudo install -m 0400 -o "$lab_user" -g "$lab_user" "$source_copy" "$lab/imports/legacy.sqlite"
lab_cli import-legacy "$restored" --disposable --legacy-db "$lab/imports/legacy.sqlite" \
    --pin "$LEGACY_COPY_PIN"
lab_cli run "$restored" --disposable --small-host --max-address-mib 384 --steps 1 --wait-memory
```

Re-export the restored copy under a new archive name. Check its independently held pin and verify it in a second vacant directory. For a recovery drill retain a verified copy in a separately authorized private backup location or on an existing encrypted remote and verify restored bytes there. The local archive and an operator-held pin are required for the test but supply no disaster or production terminal authority.

## 5. Open the lab dashboard from an Android device

Keep the lab listener on server loopback port 8789. Use Termux or an OpenSSH-compatible Android client. Obtain the host key independently before adding it to the dedicated known-hosts file. Keep firewall and cloud ingress closed on 8789.

```bash
ssh -NT -o StrictHostKeyChecking=yes -o UserKnownHostsFile="$ANDROID_VERIFIED_HOSTS" \
    -o ExitOnForwardFailure=yes -L 127.0.0.1:8789:127.0.0.1:8789 "$APPROVED_USER@$APPROVED_PRIVATE_HOST"
```

Open `http://127.0.0.1:8789` on the phone while the tunnel is active. Verify synthetic status, F16 hold, experiment progress, failures and admission state. The dashboard gets read-only filesystem access to the projection and cannot reach the lab SQLite directory or legacy home. Record success only when the phone drill and public reachability check are performed.

## 6. Later controlled cutover and genuine qualification

This lab creates no cutover authority. A supervised candidate installation needs separate operator approval, a currently identified account owner and an independent check of all positions, orders, pending facts and protection. Verify compatible forward and rollback inventories from separately initialized exact revisions. Freeze and seal the relevant authority only in that approved maintenance window. Follow the [stopped authority recovery procedure](RESTORE_CUTOVER.md) before opening any successor generation. Where the legacy layout cannot satisfy the contract, retain both copies and hold the gate closed. The legacy rule import and the archived research evidence cannot substitute for that step.

For the eventual managed rollout use an exact reviewed candidate and compatible previous managed release. With the managed units stopped after independent ownership and protection checks, select the candidate with `sudo phoenix-control activate "$CANDIDATE_SHA"`, install its matching units with `sudo phoenix-control install-units "$CANDIDATE_SHA"`, check the loaded revision and start observation only. To rehearse rollback on disposable state, record the current database identities and checksums, stop the managed units, run `sudo phoenix-control rollback "$ROLLBACK_SHA"` and install the matching units. Verify admission and preserve the same authority files. The tool must refuse incompatible schema or active managed units. A return to the standalone legacy supervisor needs separate owner and protection review. Never swap in an older authority database to make legacy restart work.

On an authorized Ubuntu runner first verify the lab UID, cgroup limits, end-to-end checkpoint and dashboard, a controlled **lab-only** restart and recovery, and an isolated restore from an independently retained backup. Use a fixture with a committed checkpoint and at least one remaining tick. Keep the timer disabled during the manual fault drill. Commands refer only to the new lab unit.

```bash
sudo systemctl stop phoenix-v21-lab.timer
sudo -u phoenix-v21-lab cat /srv/phoenix-v2-lab/session/status.json
sudo systemctl start --no-block phoenix-v21-lab.service
systemctl show phoenix-v21-lab.service -p MainPID -p ActiveState
# Only while this lab tick is active and its PID has been confirmed.
sudo systemctl kill --kill-whom=main --signal=SIGKILL phoenix-v21-lab.service
sudo systemctl start phoenix-v21-lab.service
sudo -u phoenix-v21-lab cat /srv/phoenix-v2-lab/session/status.json
```

Record PIDs, monotonic timestamps, progress counters, preserved experiment/receipt identities and memory events. Restore the independently retained backup into a second vacant directory and verify its exact pin. Leave the old supervisor running throughout the lab rehearsal.

For production-shaped qualification follow sections 3 through 5 of the [operator handover](OPERATOR_HANDOVER.md). Pin the clean exact source, loaded units, environment and credentials without revealing their contents, approved fresh stimulus, fault windows and independent backup plan. Enable continuous active observation on the eligible persistent runner.

```bash
cd "$APPROVED_CLEAN_CANDIDATE_CHECKOUT"
sudo "$APPROVED_CANDIDATE_PYTHON" installed_soak.py "$PRIVATE_EVIDENCE_DIR" \
    --approval "$OPERATOR_APPROVAL_JSON" --pin "$INDEPENDENT_APPROVAL_SHA256"
```

The collector checks active timers, backup restore, recovery lineage and restart observations. A qualifying interval must report at least 172,800 continuous elapsed seconds. A gap, source or configuration change, or unapproved intervention invalidates the interval. The bounded synthetic lab rehearsal earns no 48-hour credit.

No installed Oracle, Android, external alert or production-shaped soak evidence is available from the development assignment. Local tests used a Debian development process and disposable stores. This runbook requires operator execution and evidence before any installed acceptance status changes.
