# Phoenix final runtime handover

Use this procedure in order. Commands in sections 1–7 leave the legacy supervisor running and use separate lab paths. Section 8 is a future approved maintenance window. Start with the independently reviewed **full closeout SHA** from Agent 2 and its GitHub CI. The integrated parent is `2d827d8ece7b35aff657aa4329bef9d15f4091f6`. Keep the record of approval outside the checkout.

The operator reported Ubuntu 24.04.5 LTS, 2 vCPUs, 952 MiB RAM, about 462 MiB free at inspection, 41 GB free and no swap. The existing checkout is `/home/ubuntu/pc_ai_trading`, with reported legacy revision `5a57736`. Its private audit archive is `/home/ubuntu/phoenix-audit-20261129-113233`. These are planning inputs. Reconfirm live ownership and capacity. An empty local ledger never proves the broker account is flat.

## Predeployment checklist

| Gate | Evidence to record |
| --- | --- |
| Approved source | Full SHA, review, application CI and locked dependency hash. Stage a new immutable release directory. |
| Access | Independently verified SSH host fingerprint, a working replacement key in a second Termux session, and an independent recovery route before retiring an exposed key. |
| Legacy safety | Running PIDs, UIDs, start times, known open database inodes, time and source of reconciliation and independently confirmed account ownership and position/order protection. Unknown facts stay unknown. |
| Resource reserve | At least 400 MiB host availability before staging, quiet host load, at least 1 GiB free disk, and delegated CPU, memory and pids controllers. Stop only lab units if their presence causes pressure or worsens supervision. |
| Backup | Verify the selected detached SQLite copy with an independently retained digest and retain the original audit archive. Decide which source actually contains usable diagnostics. |
| Isolation | Unique lab UID, code and data paths, denied broker/provider egress for the synthetic runner, and loopback dashboard. Compare legacy observations before and after the first tick. |
| Release controls | F16 active, release allowlist empty, Alpaca GET-only, existing allocation/exposure and loss caps, no second broker writer. |
| Later gates | Approved live source, managed replay recovery contract, signed or independently reviewed rollback compatibility, independent backup restore and full installed qualification. |

## Immediate offline verification

Use the full SHA and hosted CI in [draft PR #17](https://github.com/asadtft789-netizen/pc_ai_trading/pull/17). The 442-test fallback is `2d827d8ece7b35aff657aa4329bef9d15f4091f6`. Run local fixture checks from that checkout. These checks require no server credentials.

```bash
python -m pip check
python offline_suite.py
PYTHONPATH=. python handoffs/v21_source_integrity_review.py
PYTHONPATH=. python handoffs/v21_replay_closeout_findings.py
PYTHONPATH=. python handoffs/v21_discovery_scheduler_review.py --characterize
```

## Existing authorized access only

The SSH and inspection commands below are for the operator. Key changes require authority over the account and a verified recovery route.

### 1. Verify the SSH host and rotate an exposed login key safely

Keep the original working shell open and keep independent provider-console or other recovery access available. Use the already trusted host entry. If it is missing, obtain the server's ED25519 host fingerprint from the provider console or an independently trusted operator, for example by running `sudo ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` there. Compare the candidate **public host key** fingerprint before adding the host entry. Treat any mismatch as a blocker.

In a fresh Termux tab, define the same host alias and known-hosts file used by that verification. Generate a new device-specific login key with a passphrase and with no overwrite.

```bash
set -e
umask 077
target=${PHOENIX_SSH_TARGET:?Set ubuntu@the-verified-host-or-alias}
known=${PHOENIX_KNOWN_HOSTS:?Set the verified known_hosts file}
new="$HOME/.ssh/phoenix-termux-v2"
mkdir -p "$HOME/.ssh"
chmod 0700 "$HOME/.ssh"
test -f "$known"
test ! -e "$new"
test ! -e "$new.pub"
ssh-keygen -t ed25519 -a 100 -f "$new"
ssh-keygen -lf "$new.pub" | awk '{print $2}'
ssh-copy-id -i "$new.pub" -o StrictHostKeyChecking=yes -o UserKnownHostsFile="$known" "$target"
ssh -o StrictHostKeyChecking=yes -o UserKnownHostsFile="$known" \
    -o ControlMaster=no -o ControlPath=none -o IdentityAgent=none -o IdentitiesOnly=yes \
    -o PreferredAuthentications=publickey -o PasswordAuthentication=no \
    -o KbdInteractiveAuthentication=no -i "$new" "$target"
```

Confirm the new shell is the expected operator and can use any required sudo permission. Keep both sessions open. From the verified server shell, use the effective `AuthorizedKeysFile` for the operator. This example assumes the default. Confirm the installed file exists before proceeding. Retain its private pre-change copy. Select the exact exposed fingerprint from the old public key or operator key inventory. Remove only that corresponding line using the editor. Preserve any authorized options and all other lines. If the fingerprint or durable new access is uncertain, retain the file unchanged and use independent recovery access to resolve it.

```bash
set -e
auth="$HOME/.ssh/authorized_keys"
test -f "$auth"
test ! -L "$auth"
umask 077
key_before=$(mktemp "$HOME/.ssh/authorized_keys.before.XXXXXXXX")
cp -p -- "$auth" "$key_before"
ssh-keygen -lf "$auth" | awk '{print $2}'
# After matching the compromised public key fingerprint, edit only that entry.
nano "$auth"
chmod 0600 "$auth"
ssh-keygen -lf "$auth" | awk '{print $2}'
```

Open another fresh Termux session with the same forced-new-key options. Confirm it authenticates, and check that the superseded fingerprint is absent from each applicable authorized-key source, including the provider if it injects login keys. Retire the compromised local key through the operator's custody process after recovery access is verified. The retained server file is private evidence and break-glass material. Keep all private keys out of chat, logs, Git and research archives. Editing a login-key file requires no SSH daemon restart or reboot.

### 2. Inspect and verify the legacy archive

In the server shell, use separate paths and a clean, detached checkout. Clone from the reviewed GitHub repository in a new directory. Use the approved SHA verbatim.

```bash
set -euo pipefail
umask 077
sha=${PHOENIX_APPROVED_SHA:?Use the exact full SHA signed off by Agent 2}
[[ $sha =~ ^[a-f0-9]{40}$ ]]
operator_dir=$(mktemp -d "$HOME/phoenix-handover.XXXXXXXX")
checkout="$operator_dir/source"
legacy=/home/ubuntu/pc_ai_trading
legacy_backup=/home/ubuntu/phoenix-audit-20261129-113233
git clone --no-checkout https://github.com/asadtft789-netizen/pc_ai_trading.git "$checkout"
git -C "$checkout" fetch origin "$sha"
git -C "$checkout" switch --detach "$sha"
test "$(git -C "$checkout" rev-parse HEAD)" = "$sha"
test -z "$(git -C "$checkout" status --porcelain --untracked-files=all)"
cd "$checkout"
python3 -B phoenix_inspect.py --repository "$legacy" | tee "$operator_dir/before.json"
```

Use the known live filename from the legacy inventory when available. Determine a backup's relative filename and independently held original digest privately. The scanner accepts selected SQLite files and does not scan or print environment files. A busy live WAL yields metadata-only status, preserving the existing journals. A stored revision or checkout hash does not establish the revision loaded by an old PID. Without a trustworthy process-bound record, keep it unknown. Likewise, local stored reconciliation and timestamps never substitute for authorized independent broker observation.

```bash
live_path=${LEGACY_LIVE_DB:?Use the confirmed legacy DB path}
legacy_rel=${LEGACY_COPY_REL:?Use the relative detached SQLite filename}
legacy_pin=${LEGACY_COPY_PIN:?Use the independently retained SHA-256}
[[ $legacy_pin =~ ^[a-f0-9]{64}$ ]]
python3 -B phoenix_inspect.py --repository "$legacy" --database "$live_path" \
    --backup "$legacy_backup" --backup-db "$legacy_rel=$legacy_pin" | tee "$operator_dir/verified-before.json"
```

Proceed to import only if the selected file reports `verified_copy`. An unavailable pin, altered copy, active journal, incompatible schema or SQLite damage is a stop for import. Keep the originals. Use a separately verified detached copy through the authorized snapshot procedure before retrying. Do not delete or modify legacy sidecars to make verification pass.

## Operator-approved parallel lab only

### 3. Install and initialize the independent lab

These steps create a **new** unprivileged user, immutable release and private state root. Never reuse the old checkout, old venv, old databases or the canonical supervisor directories. Stage only when host availability is at least 400 MiB and the existing supervisor is stable. The installation uses pinned wheels. Prefer an independently reviewed local wheelhouse with pip's `--no-index --find-links` when one is already available. A constrained build that runs out of memory is a reason to defer.

```bash
. /etc/os-release
test "$ID" = ubuntu
test "$VERSION_ID" = 24.04
test "$(ps -p 1 -o comm=)" = systemd
test "$(stat -fc %T /sys/fs/cgroup)" = cgroup2fs
for ctrl in cpu memory pids; do grep -qw "$ctrl" /sys/fs/cgroup/cgroup.controllers; done
awk '/^MemAvailable:/ {exit !($2 >= 400*1024)}' /proc/meminfo
base=/opt/phoenix-v2-lab
release="$base/releases/$sha"
lab=/srv/phoenix-v2-lab
account=phoenix-v21-lab
! getent passwd "$account"
! getent group "$account"
sudo test ! -e "$base"
sudo test ! -e "$lab"
sudo test ! -e /var/tmp/phoenix-v21-build
for unit in phoenix-v21-lab.service phoenix-v21-lab.timer phoenix-v21-lab-dashboard.service; do
    sudo test ! -e "/etc/systemd/system/$unit"
done
sudo useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin "$account"
sudo install -d -m 0755 "$base/releases"
sudo mkdir -m 0755 "$release"
git -C "$checkout" archive "$sha" -- . ':!skills' ':!example-hourly.sqlite' |
    sudo tar --no-same-owner --no-same-permissions -xf - -C "$release"
sudo install -d -m 0700 -o "$account" -g "$account" "$lab" "$lab/imports" "$lab/archives"
sudo mkdir -m 0700 /var/tmp/phoenix-v21-build

build_step() {
    sudo systemd-run --quiet --wait --pipe --collect -p CPUQuota=25% -p CPUWeight=10 \
        -p IOWeight=10 -p Nice=19 -p MemoryMax=128M -p MemorySwapMax=0 -p TasksMax=16 \
        /usr/bin/env -i PATH=/usr/bin:/bin TMPDIR=/var/tmp/phoenix-v21-build "$@"
}
build_step python3.12 -m venv "$release/venv"
py="$release/venv/bin/python"
build_step "$py" -m pip install --no-cache-dir --disable-pip-version-check --only-binary=:all: \
    --no-deps -r "$release/requirements-verified.txt"
build_step "$py" -m pip check
sudo chmod -R a+rX,go-w "$release"
sudo ln -s "$release" "$base/current"
for unit in phoenix-v21-lab.service phoenix-v21-lab.timer phoenix-v21-lab-dashboard.service; do
    sudo install -m 0644 "$release/deploy/phoenix/lab/$unit" "/etc/systemd/system/$unit"
done
sudo systemd-analyze verify /etc/systemd/system/phoenix-v21-lab{.service,.timer,-dashboard.service}
sudo systemctl daemon-reload
```

If any staging command fails, inspect the partial **new** lab as a separate operator action. The instructions require vacant destinations and will refuse an ambiguous reinstall. A daemon reload does not start the units. Define the following helper for one-shot lab commands. It runs them under the lab UID and a network-denied, low-priority cgroup. Its read-write exception covers only the dedicated lab root.

```bash
lab_exec() {
    sudo systemd-run --quiet --wait --pipe --collect --uid="$account" --gid="$account" \
        -p "WorkingDirectory=$release" -p ProtectSystem=strict -p ProtectHome=yes -p PrivateTmp=yes \
        -p NoNewPrivileges=yes -p IPAddressDeny=any -p RestrictAddressFamilies=AF_UNIX \
        -p "ReadWritePaths=$lab" \
        -p 'InaccessiblePaths=-/var/lib/phoenix -/etc/phoenix -/var/backups/phoenix -/var/lib/phoenix-paper-supervisor' \
        -p CPUQuota=35% -p CPUWeight=10 -p IOWeight=10 -p MemoryMax=256M \
        -p MemorySwapMax=0 -p TasksMax=16 -p Nice=15 -p UMask=0077 \
        /usr/bin/env -i PATH=/usr/bin:/bin LC_ALL=C.UTF-8 PYTHON_DOTENV_DISABLED=1 \
        OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1 "$@"
}
lab_py() { lab_exec "$py" -s "$@"; }
session="$lab/session"
lab_py portable_research.py init "$session" --disposable --small-host --max-address-mib 384
```

### 4. Import reviewed legacy diagnostics and verify the first synthetic ticks

The original diagnostic importer supports detached `hourly-paper-1` snapshots up to its documented bound. It preserves exact source attribution in a separate private JSON archive. Its staging step commits only typed diagnostic questions. The lab sees those in the synthetic research scope and never learns broker outcomes from them. Reject unsupported layouts and leave the original evidence intact.

```bash
case "$legacy_rel" in /*|*..*) exit 2 ;; esac
source_copy="$legacy_backup/$legacy_rel"
test "$(realpath -e "$source_copy")" = "$source_copy"
staged="$lab/imports/legacy.sqlite"
diag="$lab/imports/legacy-diagnostics.json"
sudo test ! -e "$staged"
sudo test ! -e "$diag"
sudo install -m 0400 -o "$account" -g "$account" "$source_copy" "$staged"
test "$(sudo sha256sum "$staged" | cut -d' ' -f1)" = "$legacy_pin"
lab_py -m legacy_research import "$staged" "$diag"
lab_py -m legacy_research report "$diag"
sudo sha256sum "$diag"
```

Record the diagnostic JSON pin separately from the copy, approve the provenance and findings, then stage with the same lease as the lab writer. Use the detached historical archive only for question design. Keep this source and its manifest separate from synthetic reports.

```bash
diag_pin=${DIAGNOSTIC_SHA256:?Use the independently recorded SHA-256 of the diagnostic JSON}
lab_py - "$session" "$diag" "$diag_pin" <<'PY'
from pathlib import Path
import sys
from legacy_research import load_archive
from paper_store import db
from portable_research import check_binding
from portable_session import lease, load_session, sha
from research_diagnostics import stage_questions
root, path = map(Path, sys.argv[1:3])
assert sha(path) == sys.argv[3], "diagnostic pin differs"
with lease(root):
    database = root / "store/research.sqlite"
    with db(database) as c:
        check_binding(c, load_session(root))
    result = stage_questions(database, load_archive(path), "synthetic", "trend_up")
    print("Staged quarantined diagnostic questions:", len(result["staged"]))
PY
sudo systemctl start phoenix-v21-lab.service
sudo -u "$account" cat "$session/admission.json"
sudo -u "$account" cat "$session/status.json"
python3 -B "$checkout/phoenix_inspect.py" --repository "$legacy" \
    --database "$live_path" | tee "$operator_dir/after-first-tick.json"
```

A paused admission is an expected safe result. For a passing synthetic tick verify checkpoint and terminal job IDs advanced and there are no scenario or store-integrity failures. The warm-up tick may produce zero learning receipts. Run a second admitted tick and require receipt progress after the first completed fixture session. Compare legacy PID, reconciliation and protection with independent evidence before proceeding. An unchanged lab heartbeat or successful service exit alone does not prove progress.

### 5. Read-only market-data configuration and an isolated replay pilot

**The installed lab runs a finite synthetic fixture.** Its 13 ticks use a frozen tape and deny network access. A timer can exercise bounded restart and resource checks with this data. Fresh collection requires a separate approved collector.

The closeout adds a read-only equity inbox supplied by a distinct collector UID. The reader requests no data, orders or account access. Before provisioning it, independently approve provider terms, collector identity, exact minute coverage, SPY and required cross-market peers, original provider receipts and the acquisition clock. Keep the original response or receipt bytes under each declared SHA-256 independently of the research ledger. Legacy hourly bars cannot establish original bid/ask paths, actual fills or earlier availability.

Provision a **separate, vacant research ledger** and an owner-controlled inbox only after provider authorization and an approved isolation drill. Use an existing independently controlled collector UID. Give the lab group read-only access and keep the parent directory and configuration outside the research UID's writable paths. This stages an intake qualification copy and starts no provider.

```bash
collector=${APPROVED_DATA_COLLECTOR:?Use the independently approved data-only service user}
collector_uid=$(id -u "$collector")
test "$collector_uid" != "$(id -u "$account")"
inbox=/srv/phoenix-approved-equity
sudo test ! -e "$inbox"
sudo install -d -m 2750 -o "$collector" -g "$account" "$inbox"
equity_pilot="$lab/equity-intake"
sudo test ! -e "$equity_pilot"
sudo install -d -m 0700 -o "$account" -g "$account" "$equity_pilot"
lab_py - "$equity_pilot/research.sqlite" <<'PY_EQ_INIT'
from pathlib import Path
import sys
from paper_store import init
path = Path(sys.argv[1])
if path.exists():
    raise SystemExit("use a vacant research ledger")
init(path, role="research")
PY_EQ_INIT
```

The approved collector publishes in sequence from `0000000000000001.json` via atomic rename. The file must be owned by the collector with no group or world write access. Each file is at most 1 MiB and contains `version="phoenix-equity-minute-batch/v1"`, `origin="authorized_equity"`, exact `source`, integer `sequence`, XNYS `session` as YYYY-MM-DD, and `rows`. Each row has `symbol`, `start`, `event_at`, `available_at`, `acquired_at`, `receipt` as the original receipt SHA-256, and numeric `open`, `high`, `low`, `close`, `volume`. Use explicit offsets, ordered clocks and complete minutes. Keep gaps unfilled. Approve the development partition independently before registering or polling it.

```bash
approved_day=${APPROVED_XNYS_DEVELOPMENT_DAY:?Use one independently approved unconsumed development date}
lab_py - "$equity_pilot/research.sqlite" "$approved_day" <<'PY_EQ_PARTITION'
from datetime import date, timedelta
import sys
from discovery_validation import _guard
from experiment_store import append
from market_time import equity_sessions
from paper_store import db
day = date.fromisoformat(sys.argv[2])
if not equity_sessions(day, day + timedelta(days=1)):
    raise SystemExit("select an approved calendar session")
with db(sys.argv[1], True) as conn:
    append(conn, "partition", "equity/" + day.isoformat(), {"role": "development"})
    _guard(conn, (("equity", day.isoformat()),))
PY_EQ_PARTITION
source_name=${APPROVED_EQUITY_SOURCE_ID:?Use the approved collector source identifier}
lab_py - "$equity_pilot/research.sqlite" "$inbox" "$collector_uid" "$source_name" <<'PY_EQ_POLL'
import json, sys
from equity_intake import EquityInbox
from research_admission import MemoryAdmission
ledger, inbox, uid, source = sys.argv[1:]
print(json.dumps(EquityInbox(inbox, int(uid), source).poll(ledger, MemoryAdmission(ledger))))
PY_EQ_POLL
```

One poll accepts at most one batch, applies a 60-second rate limit, and writes the raw records, batch digest and cursor together. Incomplete intervals stay unavailable. Corrections retain original content and clocks, keep a separate revision and quarantine affected aggregates. The research receipt records actual intake time. Three failing attempts hold the sequence for operator review. Preserve the input, ledger and status when resolving the issue.

For eligible continuous research set `PHOENIX_EQUITY_INBOX`, `PHOENIX_EQUITY_COLLECTOR_UID` and `PHOENIX_EQUITY_SOURCE` only in the separately approved research service configuration. This mode reads the inbox and approved local caches, including any separately approved cross-market data. It makes no provider requests. The parallel synthetic unit stays zero-egress. An authorized collector, independently verified receipts and installed runtime evidence remain prerequisites.

When the operator already has an independently approved **retained quote catalog**, the supported alternative is offline processing of newly approved batches in a distinct research-only pilot ledger. Provision the catalog, exact content-addressed tape files, originals/mapping and independent pin from the approved collector/reviewer. Keep the catalog and pins outside the worker's writable tree. Every retained source date requires an independently approved development partition in the pilot ledger. Distinct approved panel IDs are optional only when using the fixed cold-start arm. Complete any necessary dataset partition or panel admission in a separate review using the existing replay protocol. Without approved inputs and partitions stop at the synthetic result. [Input contract](../../coordination/V2_1_REPLAY.md)

```bash
pilot="$lab/retained-replay"
sudo test ! -e "$pilot"
sudo install -d -m 0700 -o "$account" -g "$account" "$pilot"
lab_py - "$pilot/research.sqlite" <<'PY'
from pathlib import Path
import sys
from paper_store import init
path = Path(sys.argv[1])
if path.exists():
    raise SystemExit("use a vacant isolated research DB")
init(path, role="research")
PY
catalog_pin=${INDEPENDENT_CATALOG_SHA256:?Use the independent catalog pin}
source_dir=${APPROVED_PRIVATE_REPLAY_DIR:?Use the reviewed catalog.json and SHA-named tapes}
[[ $catalog_pin =~ ^[a-f0-9]{64}$ ]]
catalog_root=/srv/phoenix-approved-replay
batch="$catalog_root/$catalog_pin"
test "$(sha256sum "$source_dir/catalog.json" | cut -d' ' -f1)" = "$catalog_pin"
# Every published filename is derived from the independently pinned catalog.
python3 -B - "$source_dir/catalog.json" "$catalog_pin" > "$operator_dir/approved-tapes" <<'PY'
import hashlib, json
from pathlib import Path
import sys
with Path(sys.argv[1]).open('rb') as stream:
    data = stream.read(65537)
if len(data) > 65536 or hashlib.sha256(data).hexdigest() != sys.argv[2]:
    raise SystemExit('catalog size or pin differs')
for tape in sorted({entry['tape'] for entry in json.loads(data)['entries']}):
    print(tape)
PY
if ! sudo test -d "$catalog_root"; then
    sudo install -d -m 0750 -o root -g "$account" "$catalog_root"
fi
sudo test ! -L "$catalog_root"
sudo mkdir -m 0750 "$batch"
sudo chgrp "$account" "$batch"
while IFS= read -r tape; do
    [[ $tape =~ ^[a-f0-9]{64}$ ]]
    test "$(sha256sum "$source_dir/$tape.json" | cut -d' ' -f1)" = "$tape"
    sudo install -m 0440 -o root -g "$account" "$source_dir/$tape.json" "$batch/$tape.json"
done < "$operator_dir/approved-tapes"
catalog="$batch/catalog.json"
sudo install -m 0440 -o root -g "$account" "$source_dir/catalog.json" "$catalog"
# Run after the separately reviewed partition and optional panel admission.
pilot_py() {
    lab_exec /usr/bin/flock -xn "$pilot/operator.lock" "$py" -s "$@"
}
pilot_py -m replay_scheduler "$pilot/research.sqlite" --catalog "$catalog" --pin "$catalog_pin"
pilot_py -m research_report "$pilot/research.sqlite" --origin retained_replay --scope trend_up
```

One scheduler invocation advances at most one action. Review its JSON and record the original catalog ID, stable queue job/experiment ID, result, debit, and independently verified receipt before the next batch. Repeat the same invocation until the pending queue and delivery settle. Use the catalog entry's scope for the report. `waiting` or `idle` may be correct and never count as a new experiment. `blocked` requires review. A catalog change is a separate approved handoff after the prior pending experiment is settled. Timing, outcome attribution and distinct input counts matter more than a heartbeat. Synthetic and retained-development reports have different provenances.

Keep `PHOENIX_REPLAY_CATALOG` and `PHOENIX_REPLAY_CATALOG_SHA256` unset in the **managed** service through this handover. Its four-store recovery format excludes `research.sqlite.experience.sqlite`, the pending replay queue's separate journal and its independently provisioned catalog/source coverage. The closeout rejects incomplete managed backups or recovery when replay exists. A separately reviewed all-store compatibility, fencing and restore procedure must cover the journal, approved catalog, tapes, pending identity, exact debit and delivery receipts before enabling it there. Preserve the pilot separately as described below.

### 6. Monitor, rehearse recovery and reach the dashboard

On the reported host the installed lab has a one-CPU affinity, 35% CPU quota, 160 MiB memory soft limit, 256 MiB cgroup ceiling, zero cgroup swap and a separate 384 MiB virtual address cap. It is intentionally low priority. Admission pauses before numerical imports or further heavy work below 256 MiB host availability, with less than 64 MiB finite cgroup headroom, less than 1 GiB free space, the 128 MiB SQLite cap, or when one-minute host load reaches the logical CPU count. Host-memory pauses require a five-minute continuous recovery at or above 384 MiB. If reconciliation worsens or OOM, resource pressure or unapproved process changes occur, stop only `phoenix-v21-lab.timer` and its worker after identifying the lab PIDs. Leave the legacy supervisor active.

```bash
sudo systemctl start phoenix-v21-lab-dashboard.service
sudo systemctl start --no-block phoenix-v21-lab.service
systemctl show phoenix-v21-lab.service -p User -p MainPID -p ControlGroup \
    -p CPUQuotaPerSecUSec -p MemoryHigh -p MemoryMax -p MemorySwapMax -p TasksMax
group=$(systemctl show phoenix-v21-lab.service -p ControlGroup --value)
if [[ -n $group && $group != / ]]; then
    sudo cat "/sys/fs/cgroup$group/"{cpu.max,cpu.stat,memory.current,memory.peak,memory.events,pids.max}
fi
sudo journalctl -u phoenix-v21-lab.service -n 20 --no-pager
sudo -u "$account" cat "$session/status.json"
lab_py -m research_report "$session/store/research.sqlite" --origin synthetic --scope trend_up
```

Observe stable job IDs, learning receipts, new or failed hypotheses, unresolved questions, and actual resource readings across ticks. Alerts expose empty memory, failed or stalled consumers, repeated candidates, damaged inputs and missing regime reviews. A completed fixture remains finite and cannot certify fresh market research. Start the half-hour fixture timer only after the quiet co-tenancy check. Pause it for manually timed fault drills. In a committed synthetic session with at least one remaining tick, confirm the active **lab-only** PID, interrupt the lab, restart it, and verify that cursor, experiments, receipts and budget continue without duplication.

```bash
sudo systemctl start phoenix-v21-lab.timer
systemctl list-timers phoenix-v21-lab.timer
# Manual restart test on the disposable lab only, with a reviewed active worker PID.
sudo systemctl stop phoenix-v21-lab.timer
sudo systemctl start --no-block phoenix-v21-lab.service
systemctl show phoenix-v21-lab.service -p MainPID -p ActiveState
# Run the next line only while the verified lab PID is active.
sudo systemctl kill --kill-whom=main --signal=SIGKILL phoenix-v21-lab.service
sudo systemctl start phoenix-v21-lab.service
sudo -u "$account" cat "$session/status.json"
```

From Termux, use the working replacement key and pinned host. Keep cloud and host ingress closed on 8789. The read-only dashboard is bound to server loopback.

```bash
ssh -NT -o StrictHostKeyChecking=yes -o UserKnownHostsFile="$known" -o IdentitiesOnly=yes \
    -o ExitOnForwardFailure=yes -i "$new" -L 127.0.0.1:8789:127.0.0.1:8789 "$target"
```

Open `http://127.0.0.1:8789` on Android. Confirm the synthetic label, F16 hold, learning receipt sequence, alerts and admission state. Verify port 8789 is unreachable from outside the private route. Record this as an actual Android test only after performing it.

### 7. Take an independent backup and verify restore

For the synthetic lab, export under its lease after at least one committed tick and preserve the emitted manifest SHA out of band. Retain the original diagnostic archive with its separate source pin. Copy the portable archive to an independently authorized private volume/host over a verified channel, retaining owner-only permissions. Verify and restore **from that copy**, into a vacant private destination. Do not represent a second same-disk copy as independently recoverable.

```bash
archive="$lab/archives/lab-$(date -u +%Y%m%dT%H%M%SZ)"
lab_py portable_research.py export "$session" --disposable --archive "$archive"
pin=${INDEPENDENT_RESEARCH_PIN:?Use the manifest digest retained separately}
lab_py portable_research.py verify "$archive" --disposable --pin "$pin"
# Run after restoring the independently stored copy into an owner-private incoming directory.
received=${LAB_PRIVATE_RECEIVED_ARCHIVE:?Use the verified independent copy accessible to the lab UID}
restored="$lab/restore-$(date -u +%Y%m%dT%H%M%SZ)"
lab_py portable_research.py verify "$received" --disposable --pin "$pin"
lab_py portable_research.py restore "$restored" --disposable --archive "$received" --pin "$pin"
sudo -u "$account" cat "$restored/status.json"
```

The retained replay pilot must keep its **research ledger and experience journal together**, the immutable catalog/tapes, original receipts and independent pins. Record pending jobs, exact debits, delivered prefixes and quarantine reasons with the restore evidence. Wait for pilot work to settle, then snapshot both SQLite files under the same pilot lock. The following command is only for that isolated replay pilot. It copies no production data.

```bash
pilot_snapshot="$lab/archives/retained-$(date -u +%Y%m%dT%H%M%SZ)"
pilot_py - "$pilot" "$pilot_snapshot" <<'PY'
from pathlib import Path
import sys
from sqlite_snapshot import copy_verified
source, dest = map(Path, sys.argv[1:])
names = ("research.sqlite", "research.sqlite.experience.sqlite")
if not all((source / name).is_file() for name in names):
    raise SystemExit("resolve missing pilot ledger before snapshot")
dest.mkdir(mode=0o700)
for name in names:
    copy_verified(source / name, dest / name)
PY
sudo sha256sum "$pilot_snapshot/"*.sqlite
```

Retain the two expected file hashes and the independently approved catalog/tape set separately. On the independent copy verify both byte hashes and SQLite integrity before restoring both files into a vacant pilot root. Recheck original queue IDs, simulation journal, debits and receipt counts, then run the independent verifier from the pinned inputs before any continuation. This manual snapshot is experimental evidence and does not adapt the managed recovery format. [Independent replay operator audit](../../handoffs/V2_1_VALIDATION.md)

```bash
pilot_received=${INDEPENDENT_PILOT_COPY:?Use an owner-private received copy readable by the lab UID}
pilot_restored="$lab/pilot-restore-$(date -u +%Y%m%dT%H%M%SZ)"
lab_py - "$pilot_received" "$pilot_restored" "$PILOT_RESEARCH_SHA256" "$PILOT_EXPERIENCE_SHA256" <<'PY'
from contextlib import closing
from pathlib import Path
import sqlite3, sys
from portable_session import private_dir, private_file, sha
from sqlite_snapshot import copy_verified, verify
source, dest = map(Path, sys.argv[1:3])
private_dir(source)
names = ("research.sqlite", "research.sqlite.experience.sqlite")
for name, pin in zip(names, sys.argv[3:]):
    file = source / name
    private_file(file)
    if sha(file) != pin or any(Path(str(file) + side).exists() for side in ("-wal", "-shm", "-journal")):
        raise SystemExit("pilot digest or detached boundary differs")
    with closing(sqlite3.connect(file.as_uri() + "?mode=ro&immutable=1", uri=True)) as c:
        verify(c)
dest.mkdir(mode=0o700)
for name in names:
    copy_verified(source / name, dest / name, source_immutable=True)
PY
```

## Approved maintenance window only

### 8. Managed cutover, rollback and genuine continuous qualification

Do not start another supervisor while the legacy account is under existing or uncertain ownership. Before any change, independently reconcile account, orders, fills, positions, pending facts and protection, using separately authorized read-only access. Require review of original-vintage source and statistical boundaries, the applicable all-store format and distinct target/rollback schema inventories. Keep production and the parallel lab independent. No legacy diagnostic input or portable archive grants a production writer lease.

Only after the operator has secured that approval use the [managed operator handover](OPERATOR_HANDOVER.md), the [stopped authority recovery procedure](RESTORE_CUTOVER.md) and the [Ubuntu acceptance drill](UBUNTU_ACCEPTANCE.md). They sequence staging, compatible selection, terminal seal, actual fence advance, launch and stopped managed rollback. Incompatible or incomplete terminal history leaves the gate closed. A rollback switches approved code against the current compatible authority. Preserve original data and all successor fills, fees, receipts and identity fences. Never overwrite the live ledger with stale files to make rollback work.

Use the following selection commands only after establishing reviewed compatibility, satisfying the stopped terminal and successor-fence procedure, and resolving the old owner's protection under the separate approved window. The rollback exercise below is for the disposable managed rehearsal. Any live rollback needs a separate operator decision and independently checked authority.

```bash
sudo phoenix-control activate "$PHOENIX_APPROVED_SHA"
sudo phoenix-control install-units "$PHOENIX_APPROVED_SHA"
test "$(readlink -f /opt/phoenix/current)" = "/opt/phoenix/releases/$PHOENIX_APPROVED_SHA"
# During the approved disposable rollback rehearsal, stop the managed test units first.
sudo systemctl stop phoenix-backup.timer phoenix-monitor.timer phoenix-backup.service \
    phoenix-monitor.service phoenix-dashboard.service phoenix-research.service phoenix-supervise.service
sudo phoenix-control rollback "$INDEPENDENTLY_REVIEWED_ROLLBACK_SHA"
sudo phoenix-control install-units "$INDEPENDENTLY_REVIEWED_ROLLBACK_SHA"
test "$(readlink -f /opt/phoenix/current)" = "/opt/phoenix/releases/$INDEPENDENTLY_REVIEWED_ROLLBACK_SHA"
```

Run actual Ubuntu service identity, filesystem permissions, systemd/cgroup, restart, compatible rollback, alert and private-access checks. Obtain authorized independent off-host backup and restoration evidence. For the genuine 48-hour interval, use an eligible persistent installed candidate with live health, fresh approved stimulus, active backup/monitor timers, independently reviewed fault windows and a pinned clean checkout. Pin effective loaded units and configuration, current recovery admission and separate backup prerequisites. The observer uses continuous elapsed time and verifies restored archives. Start from the clean approved checkout.

```bash
cd "$APPROVED_CANDIDATE_CHECKOUT"
test "$(git rev-parse HEAD)" = "$PHOENIX_APPROVED_SHA"
test -z "$(git status --porcelain --untracked-files=all)"
sudo "$APPROVED_CANDIDATE_PYTHON" installed_soak.py "$PRIVATE_EVIDENCE_DIR" \
    --approval "$INDEPENDENT_APPROVAL_JSON" --pin "$INDEPENDENT_APPROVAL_SHA256"
```

Require the observer's qualified event after at least 172,800 continuous elapsed seconds. A gap, changed source or configuration, or unscheduled intervention invalidates the interval. Perform the reviewed restart during its approved window and keep the backup restore evidence independent. Local fixtures, static unit validation, a running Termux session or a completed synthetic tape supply no elapsed acceptance credit. No installed runtime, Android, off-host or soak evidence has been collected by this closeout.
