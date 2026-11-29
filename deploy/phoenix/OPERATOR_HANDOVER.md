# Phoenix final engineering candidate operator handover

The pinned release is the full head SHA recorded in draft PR #12. Check out that exact commit before using these commands. PR #16 at `296c9103d8e40a242a494ad0ca2ec432851bcd5b` is preserved as an ancestor. The original 296-test integration tree and all five owners' evidence remain available through [the integration record](../../coordination/FINAL_PHASE.md). The release disposition is **held for runtime and statistical qualification**. F16 is active, the release allowlist is empty, and the Alpaca gateway uses GET only. The fixed limits are $10 allocated capital, $1 entry and position caps, $0.50 daily loss, and a persistent 10% drawdown halt.

Commands below apply to an **authorized disposable Ubuntu 24.04 VM only**. Keep broker and model egress denied. Use synthetic accounts, stores and keys. Fresh state on an existing account or corrupted authority requires independent recovery, as described below.

## Evidence and prerequisites

| Step | Current disposition | Required operator input |
|---|---|---|
| Exact source, offline application, scope and security | Verified engineering evidence in [TEST_RESULTS](../../TEST_RESULTS.md) | Read the pinned head and verify signed or independently reviewed provenance. |
| Unix separation and static units | Passed hosted named-user fixture and static checks | Authorized Ubuntu VM with systemd as PID 1, cgroup v2 controllers, sudo, Python 3.12 and venv, Git, SQLite, curl, OpenSSH and util-linux. |
| Installed runtime and rollback | Blocked | Review independently generated schema inventories for the candidate and a compatible rollback SHA. Provide an approved offline stimulus to create current broker and research observations. Stock units without a source will correctly report unavailable data. |
| Private mailboxes | Software verified, installed activation pending | Provision reciprocal distinct directional keys and exact source/destination store, account, policy, owner and recovery bindings. Rebind after any owner advance. The optional configuration contract is in [the operations procedure](OPERATIONS.md). |
| Off-host backup and disaster cutover | Local encrypted round trip verified | Authorized TLS storage, an `rclone crypt` remote, independent credential custody and separate manifest pins. If complete stopped authority is unavailable, an independently retained authenticated event journal and reviewed replay are required. |
| Phone and alerts | Blocked | Authorized private SSH/VPN endpoint, host key verified out of band, Android device and approved test-only HTTPS heartbeat destination. |
| Installed continuous soak | Blocked | Persistent eligible VM, approved healthy offline fixture input, current online backups, independently pinned approval and fault schedule. |
| Market and paper acceptance | Blocked | Separately authorized account/asset capability, observation credentials, data rights, independent verifier, recorded fee/cancel/protection evidence and release review. Confirm real paper account and ownership without orders before any future broker-capability trial. |

## 1. Stage the exact revisions and verify denied egress

Run in Bash. Set `CANDIDATE_SHA` to the full pinned PR #12 head. Set `ROLLBACK_SHA` to the separately reviewed full rollback SHA. The preceding integrated revision `d625c9e040035cbae5b91c040b510f7aa4d69c61` can be evaluated as a disposable rehearsal input. Independently verify its exact schema and units before using it.

```bash
set -euo pipefail
candidate=${CANDIDATE_SHA:?Supply the exact reviewed 40-character candidate SHA}
previous=${ROLLBACK_SHA:?Supply the independently reviewed rollback SHA}
[[ $candidate =~ ^[0-9a-f]{40}$ && $previous =~ ^[0-9a-f]{40}$ && $candidate != "$previous" ]]
. /etc/os-release
test "$ID" = ubuntu
test "$VERSION_ID" = 24.04
test "$(ps -p 1 -o comm=)" = systemd
test "$(stat -fc %T /sys/fs/cgroup)" = cgroup2fs
for c in cpu memory pids; do grep -qw "$c" /sys/fs/cgroup/cgroup.controllers; done
python3.12 --version
sudo -v

git clone https://github.com/asadtft789-netizen/pc_ai_trading.git phoenix-qualification
cd phoenix-qualification
checkout=$(pwd -P)
git switch --detach "$candidate"
test "$(git rev-parse HEAD)" = "$candidate"
test -z "$(git status --porcelain --untracked-files=all)"
git cat-file -e "$previous^{commit}"

sudo bash deploy/phoenix/verify-units.sh
sudo bash deploy/phoenix/verify-state-isolation.sh --fixture
sudo bash deploy/phoenix/test-private-layout.sh --disposable
sudo bash deploy/phoenix/phoenix-control stage "$checkout" "$previous"
sudo bash deploy/phoenix/phoenix-control stage "$checkout" "$candidate"
sudo bash deploy/phoenix/phoenix-control install-units "$candidate"

# This first-install section assumes no canonical stores and no previous account.
for path in /var/lib/phoenix/state/operational.sqlite /var/lib/phoenix/authorization/operational.sqlite \
    /var/lib/phoenix/research/research.sqlite /var/lib/phoenix/research/learning_loop.sqlite \
    /var/lib/phoenix-paper-supervisor/accounts.sqlite /var/lib/phoenix/recovery/status.json; do
    sudo test ! -e "$path"
done
sudo test ! -e /etc/phoenix/supervisor.env
sudo install -m 0600 /dev/null /etc/phoenix/supervisor.env
for role in supervise research backup monitor; do
    sudo install -d -m 0755 "/etc/systemd/system/phoenix-$role.service.d"
    printf '[Service]\nIPAddressDeny=any\nIPAddressAllow=\n' |
        sudo tee "/etc/systemd/system/phoenix-$role.service.d/10-acceptance.conf" >/dev/null
done
sudo systemctl daemon-reload
sudo phoenix-control activate "$previous"
sudo phoenix-control activate "$candidate"
test "$(readlink -f /opt/phoenix/current)" = "/opt/phoenix/releases/$candidate"
test "$(readlink -f /opt/phoenix/previous)" = "/opt/phoenix/releases/$previous"
```

The commands select release code while the stores are absent. Once any canonical store exists, the controller requires an independent compatible schema inventory before a pointer change. The VM firewall must deny broker and provider egress independently of the unit settings.

## 2. Prepare synthetic state and verify its authority

Generate a candidate profile and a rollback profile separately from each exact release initializer, in clean scratch directories. The scratch registry binds only to its scratch database. Review the printed schema maps independently before copying them into the operator-controlled allowlist. Never derive allowed shapes from a suspicious restored database.

```bash
profiles=$(mktemp -d)
for sha in "$candidate" "$previous"; do
    (cd "/opt/phoenix/releases/$sha" &&
     env -i PATH=/usr/bin:/bin PYTHON_DOTENV_DISABLED=1 \
        "/opt/phoenix/releases/$sha/venv/bin/python" - "$profiles/$sha.json" <<'PY'
import json, sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from config import Settings
from learning_runtime import observe_new_bars
from paper_store import init
from recovery_cutover import inspect, live_stores
from supervisor_fence import SupervisorFence
with TemporaryDirectory(prefix="phoenix-schema-inventory-") as work:
    root = Path(work)
    supervisor = init(root / "operational.sqlite", role="supervisor")
    research = init(root / "research.sqlite", role="research")
    observe_new_bars(research, Settings.load(), clock=lambda: 1764334800)
    with patch("supervisor_fence.fence_root", return_value=root / "fence"):
        fence = SupervisorFence(supervisor, "disposable-inventory-account")
        try:
            with fence.operation():
                pass
        finally:
            fence.close()
    shapes = inspect(live_stores(supervisor, research, root / "fence/accounts.sqlite"), supervisor)["schemas"]
    Path(sys.argv[1]).write_text(json.dumps(shapes, indent=2) + "\n")
PY
    )
done
sha256sum "$profiles/$candidate.json" "$profiles/$previous.json"
```

After independent inventory approval, install the approved JSON maps and create the brand-new synthetic canonical state with all services stopped. Use the same fixture account throughout this drill.

```bash
sudo install -d -m 0700 /etc/phoenix/compatibility
for sha in "$candidate" "$previous"; do
    sudo install -m 0600 -o root -g root "$profiles/$sha.json" "/etc/phoenix/compatibility/$sha.json"
done
set -euo pipefail
cd /opt/phoenix/current
py=/opt/phoenix/current/venv/bin/python
for path in /var/lib/phoenix/state /var/lib/phoenix/authorization/operational.sqlite \
    /var/lib/phoenix/research/research.sqlite /var/lib/phoenix/research/learning_loop.sqlite \
    /var/lib/phoenix-paper-supervisor/accounts.sqlite /var/lib/phoenix/recovery/status.json; do
    sudo test ! -e "$path"
done
scratch=$(sudo mktemp -d /var/tmp/phoenix-new.XXXXXXXX)
sudo env -i PATH=/usr/bin:/bin PYTHON_DOTENV_DISABLED=1 "$py" - "$scratch" <<'PYTHON'
from pathlib import Path
import sys
from config import Settings
from learning_runtime import observe_new_bars
from paper_store import init

root = Path(sys.argv[1])
init(root / "operational.sqlite", role="supervisor")
research = init(root / "research.sqlite", role="research")
observe_new_bars(research, Settings.load(), clock=lambda: 1764334800)
PYTHON
sudo install -m 0600 -o phoenix-supervisor -g phoenix-supervisor "$scratch/operational.sqlite" \
    /var/lib/phoenix/authorization/operational.sqlite
for database in research.sqlite learning_loop.sqlite; do
    sudo install -m 0600 -o phoenix-research -g phoenix-research "$scratch/$database" \
        "/var/lib/phoenix/research/$database"
done
sudo -u phoenix-supervisor "$py" - <<'PYTHON'
from pathlib import Path
from recovery_admission import advancing_fence
from supervisor_fence import SupervisorFence, fence_root

assert not (fence_root() / "accounts.sqlite").exists()
path = Path("/var/lib/phoenix/authorization/operational.sqlite")
fence = SupervisorFence(path, "disposable-acceptance-account")
try:
    with advancing_fence(path), fence.operation():
        assert fence.generation == 1
finally:
    fence.close()
PYTHON

supervisor=/var/lib/phoenix/authorization/operational.sqlite
research=/var/lib/phoenix/research/research.sqlite
registry=/var/lib/phoenix-paper-supervisor/accounts.sqlite
stores=("$supervisor" "$research" "$registry")
expected="/etc/phoenix/compatibility/$candidate.json"
fixture_account=disposable-acceptance-account
stop_units() {
    sudo systemctl stop phoenix-backup.timer phoenix-monitor.timer phoenix-backup.service phoenix-monitor.service \
        phoenix-dashboard.service phoenix-research.service phoenix-supervise.service
}
stop_units
sudo "$py" -m recovery_cutover begin "${stores[@]}"
session=$(sudo mktemp -d /var/backups/phoenix/cutover.XXXXXXXX)
terminal_pin=$(sudo "$py" -m recovery_cutover seal-terminal "${stores[@]}" "$session/terminal" "$candidate")
# Record this fresh pin independently before prepare.
earlier="$session/terminal" # For this first-install synthetic drill only.
sudo "$py" -m recovery_cutover restore-isolated "$earlier" "$session/earlier-readable"
sudo "$py" -m recovery_cutover prepare "$session/earlier-readable" "$session/terminal" \
    "$session/reconciled" "$expected" --pin "$terminal_pin"
```

For a restore drill against a deliberately older backup, set `earlier` to its independently verified archive instead. After successful prepare, confirm all four directories below are on the same device as the preserved originals path. If they differ, stop and review an approved preservation procedure. Keep originals, sidecars, journals, approvals and mailboxes together. If no complete stopped terminal authority exists, keep protected writes closed.

```bash
sudo install -m 0700 -d "$session/originals"
device=$(sudo stat -c %d "$session/originals")
for d in /var/lib/phoenix/authorization /var/lib/phoenix/research /var/lib/phoenix/transfer /var/lib/phoenix-paper-supervisor; do
    test "$(sudo stat -c %d "$d")" = "$device"
done
sudo mv -T /var/lib/phoenix/authorization "$session/originals/authorization"
sudo mv -T /var/lib/phoenix/research "$session/originals/research"
sudo mv -T /var/lib/phoenix/transfer "$session/originals/transfer"
sudo mv -T /var/lib/phoenix-paper-supervisor "$session/originals/host-fence"
sudo bash deploy/phoenix/private-layout.sh
sudo "$py" -m recovery_cutover install "${stores[@]}" "$expected"
sudo -u phoenix-supervisor env PHOENIX_PAPER_ACCOUNT_ID="$fixture_account" \
    "$py" -m recovery_cutover advance-fence "$supervisor"
sudo "$py" -m recovery_cutover finish "${stores[@]}" "$expected"
```

A restore or retry must preserve all pending and consumed authority. Advance the fence through the tool, and reissue only settled-authority transfer records under fresh trusted bindings. The [cutover details](RESTORE_CUTOVER.md) explain interrupted prepare/install, stale archives, and legacy split approval. The separately provisioned [mailbox configuration](OPERATIONS.md#transfer-provisioning) is required to qualify actual ACLs, credential delivery, and successor resend. Keys and production datasets stay outside the repository and evidence archives.

## 3. Qualify real units and rehearse installed rollback

Use the approved offline fixture and explicit egress controls. Validate actual UID, cgroup limits, alert behavior and file-level enforcement. Confirm dashboard reports missing broker or research evidence when the configured source is unavailable, then restore the independently reviewed fixture stimulus. Never seed a successful health report by hand. If no reproducible healthy stimulus exists, the positive health and elapsed qualification remain blocked.

```bash
sudo systemctl start phoenix-supervise.service phoenix-research.service phoenix-dashboard.service
sudo systemctl start phoenix-backup.service phoenix-monitor.service
sudo systemctl start phoenix-backup.timer phoenix-monitor.timer
for role in supervise research dashboard; do
    service="phoenix-$role.service"
    systemctl is-active "$service"
    systemctl show "$service" -p User -p Group -p MainPID -p ControlGroup \
        -p NoNewPrivileges -p ReadWritePaths -p NeedDaemonReload
    group=$(systemctl show "$service" -p ControlGroup --value)
    sudo cat "/sys/fs/cgroup$group/memory.max" "/sys/fs/cgroup$group/cpu.max" "/sys/fs/cgroup$group/pids.max"
done
systemctl list-timers --all 'phoenix-*'
curl --fail --silent --show-error http://127.0.0.1:8787/api/health
sudo journalctl --namespace=phoenix -u phoenix-monitor.service --no-pager -n 30
```

Run the installed permission probe when the reviewed fixture has supplied the scoped routing projection. In the held/cash case check the unknown-route display and use the scoped permission fixture without claiming a statistical route.

```bash
sudo bash "$checkout/deploy/phoenix/verify-state-isolation.sh" --installed --disposable \
    "$supervisor" /var/lib/phoenix/research /etc/phoenix/supervisor.env \
    /var/lib/phoenix/telemetry/routing/status.json
pid=$(systemctl show phoenix-supervise.service -p MainPID --value)
sudo runuser -u phoenix-research -- test ! -r "/proc/$pid/environ"
```

Run the bounded CPU/memory checks in [Ubuntu acceptance](UBUNTU_ACCEPTANCE.md#enforce-identities-limits-and-recovery). After recording the positive fixture result, confirm active-unit rollback is rejected and repeat with stopped units. Reinstall the selected release's matching unit files before restarting so the pointer and loaded services describe the same revision.

```bash
if sudo phoenix-control rollback "$previous"; then exit 1; fi
test "$(readlink -f /opt/phoenix/current)" = "/opt/phoenix/releases/$candidate"
stop_units
state=("$supervisor" "$research" "${research%/*}/learning_loop.sqlite" "$registry")
before=$(sudo sha256sum "${state[@]}")
sudo phoenix-control rollback "$previous"
sudo phoenix-control install-units "$previous"
test "$(readlink -f /opt/phoenix/current)" = "/opt/phoenix/releases/$previous"
test "$(sudo sha256sum "${state[@]}")" = "$before"
# Restart the reviewed previous units on the fixture, verify bindings, then stop them.
sudo systemctl start phoenix-supervise.service phoenix-research.service phoenix-dashboard.service
systemctl is-active phoenix-supervise.service phoenix-research.service phoenix-dashboard.service
stop_units
sudo phoenix-control activate "$candidate"
sudo phoenix-control install-units "$candidate"
test "$(readlink -f /opt/phoenix/current)" = "/opt/phoenix/releases/$candidate"
```

Record post-restart reconciliation, recovery admission, protected state and mailbox binding. Repeat with incompatible learning schema **only on a second disposable copy**. The [negative rollback procedure](UBUNTU_ACCEPTANCE.md#rehearse-rollback-and-database-compatibility) records the pre-fault archive and confirms refusal. Dynamic fixture drops and successor keys must be reviewed independently of the unit binaries.

## 4. Verify backup, encrypted copy and private Android access

Once both services are admitted and running, capture an online backup without stopping them. For trustworthy restore evidence, record the emitted SHA in an independent operator record, then verify the locally restored copy against that expected manifest and its logical inventory. An online archive by itself does not supply stopped terminal authority.

```bash
sudo systemctl start phoenix-backup.service
sudo cat /var/lib/phoenix/telemetry/backup/status.json
archive=/var/backups/phoenix/${VERIFIED_ARCHIVE_NAME:?Take snapshot name from the successful status record}
trusted_pin=${TRUSTED_MANIFEST_SHA:?Use the independently retained manifest pin}
sudo bash -c 'printf "%s  %s\n" "$1" "$2/manifest.json" | sha256sum --check' _ "$trusted_pin" "$archive"
verify_dir=$(sudo mktemp -d /var/backups/phoenix/verify.XXXXXXXX)
sudo "$py" -m recovery_cutover restore-isolated "$archive" "$verify_dir/readable"
sudo sqlite3 "$verify_dir/readable/supervisor.sqlite" 'PRAGMA integrity_check;'
sudo sqlite3 "$verify_dir/readable/learning_loop.sqlite" 'PRAGMA integrity_check;'
```

With an authorized private remote and approved crypt configuration, independently capture upload, retention and restore timings. Separately retain the crypt credentials and manifest pin. Confirm at least seven daily and four weekly off-host backups before any release claim. Measure recovery point and recovery time against the one-hour targets.

```bash
remote=${AUTHORIZED_CRYPT_REMOTE:?Use the approved rclone crypt endpoint}
crypt_config=${PRIVATE_RCLONE_CONFIG:?Use the authorized operator-only config file}
archive_name=${archive##*/}
sudo "$py" -m recovery_transport "$remote" --config "$crypt_config" --pin "$trusted_pin" send "$archive"
sudo "$py" -m recovery_transport "$remote" --config "$crypt_config" --pin "$trusted_pin" fetch \
    "$archive_name" "$verify_dir/off-host-restored"
```

Keep port 8787 bound to loopback. On Android, install/import the independently verified host key in a dedicated known-hosts file. Use the approved disposable host over an authenticated private route. For an OpenSSH-capable client such as Termux:

```bash
ssh -NT -o StrictHostKeyChecking=yes -o UserKnownHostsFile="$ANDROID_VERIFIED_HOSTS" \
    -o ExitOnForwardFailure=yes -L 127.0.0.1:8787:127.0.0.1:8787 "$APPROVED_USER@$APPROVED_PRIVATE_HOST"
```

Open `http://127.0.0.1:8787` in the Android browser while the tunnel is active. Inspect paper mode, F16, unknown routing, a research-owned lesson, separate health/learning status and Decimal allocation. Confirm public reachability is denied. For approved alert testing, use a test-only HTTPS endpoint via the restricted monitor configuration. Provoke one recorded missing-input or stale-reconciliation fault, verify receipt of failure and recovery at the independent endpoint, then restore the fixture configuration. Keep URLs and tokens out of the evidence.

## 5. Run genuine continuous 48-hour installed qualification

Start only after the above Ubuntu checks pass, both timers are active, the monitor reports the approved healthy offline fixture, and backup restoration is current. Obtain a persistent authorized runner. Pin the clean Git SHA, loaded units, effective configuration files and fault windows. Approve every fixture override and its exact source artifact, attach the approval externally and retain its SHA-256 independently. The example window below is a request for reviewer approval before the run.

```bash
cd "$checkout"
test "$(git rev-parse HEAD)" = "$candidate"
test -z "$(git status --porcelain --untracked-files=all)"
approval_workspace=$(sudo mktemp -d /var/tmp/phoenix-soak-approval.XXXXXXXX)
approval="$approval_workspace/approval.json"
sudo "$py" - "$candidate" "$approval" <<'PY'
import json, sys
from pathlib import Path
from installed_soak import CONFIGURATION, UNITS, sha, systemctl
revision, destination = sys.argv[1:]
files = (*CONFIGURATION, f"/etc/phoenix/compatibility/{revision}.json")
configuration = {p: sha(Path(p).read_bytes()) if Path(p).exists() else None for p in files}
Path(destination).write_text(json.dumps({
    "revision": revision,
    "offline_disposable_fixture": True,
    "unit_sha256": {unit: sha(systemctl("cat", unit)) for unit in UNITS},
    "configuration_sha256": configuration,
    "fault_windows": {"supervisor-restart": [1800, 1900]},
}, sort_keys=True, indent=2) + "\n")
PY
sudo chmod 0600 "$approval"
# Obtain APPROVAL_PIN independently from the authorized reviewer.
approval_pin=${APPROVAL_PIN:?Supply the independently approved SHA-256 of the exact bytes}
evidence="$approval_workspace/evidence"
sudo env GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0="$checkout" \
    "$py" installed_soak.py "$evidence" --approval "$approval" --pin "$approval_pin"
```

Use a second authorized terminal to record the start and perform the one approved disposable fault inside the window, allowing for the service's 30-second restart delay.

```bash
sudo tail -n 1 "$evidence/installed.jsonl"
sudo systemctl kill --kill-whom=main --signal=SIGKILL phoenix-supervise.service
systemctl show phoenix-supervise.service -p ActiveState -p MainPID -p NRestarts
```

Retain the append-only log, backup restore evidence, configuration review, source SHA and fault time. Only a `qualified` event with at least 172,800 continuous seconds earns the elapsed gate. The checker rejects stale configuration, inactive timers, unapproved restarts and altered recovery admission. Interruption with the same inputs starts a fresh interval. Use a new evidence directory for changed inputs. The historical component smoke provides software evidence only.

## Release sequence after engineering

An authorized operator must independently establish account and instrument identity, order/position ownership, data eligibility and broker capabilities before any release discussion. Confirm native protection from first partial fill and across supervisor/network loss, exact fractional minimums and precision, reduce-only interlock, cancellation/fill races, activity completeness and auditable fees. Confirm externally delivered alerts, one-hour recovery objectives, backup retention and private phone access on the eligible installation. Preserve holds on any uncertain ownership or recovery.

F16 requires authorized independent point-in-time quote and feature archives, real source and fee coverage, a separate replay/verifier, an untouched model-check partition, and independently justified dependence, tail and stability assumptions with calibrated size and power. Keep the old frozen campaign ledger and spent holdouts. Any new approved protocol must use its own frozen identity and fresh prospective registration. A real account evaluation requires separate authorization, a dedicated observation-only startup, passed protection gates and two controlled equity paper sessions before the broader evaluation. The 21-day operational assessment and separate 30-session prospective confirmation remain outstanding. See [the plan audit](../../coordination/IMPLEMENTATION_AUDIT.md).
