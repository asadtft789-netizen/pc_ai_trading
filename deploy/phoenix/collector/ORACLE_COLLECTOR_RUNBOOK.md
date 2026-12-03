# Oracle collector operator procedure

Managed release `2ab813f99ddf043ddc4723c06eb5a499a0e76f09`. Use the existing verified Android SSH session. The operator reported that Oracle, the private phone dashboard, backup restoration, genuine IEX connectivity and corrected installed isolation tests passed. This record adds no independent acceptance or market approval. Keep the legacy installation, every existing database, F16, risk limits and paper-only controls in place. This procedure starts only a data collector and, in a separately approved intake window, reloads the research reader.

The isolation script at `f87e4524ae7d2104dec4815851cb1262aa0a2779` changes only the forbidden-target test. It supplies `Host: data.alpaca.markets` so that the target is rejected by the path check (`400`). The separate broker Host check still requires `421`. The TLS gateway and all Ubuntu runtime rules are byte-for-byte unchanged. Retain the actual installed test output and the exact script or patch digest for Agent 4. [Corrected script](https://github.com/asadtft789-netizen/pc_ai_trading/blob/f87e4524ae7d2104dec4815851cb1262aa0a2779/deploy/phoenix/collector/phoenix-md-isolation.sh)

## 1. Verify the existing boundary and stage a separate credential

Run from Oracle as the operator. The blocks below share these variables. Stop the procedure if a check fails. The installation should already point to the pinned source. A read-only check of account authority and the absence of an experimental permit is separate from this data procedure.

```bash
revision=2ab813f99ddf043ddc4723c06eb5a499a0e76f09
release="/opt/phoenix/releases/$revision"
py="$release/venv/bin/python"
collector=phoenix-market-data.service
research=phoenix-research.service
base=/srv/phoenix-market-data
journal="$base/private/collector.sqlite"
inbox="$base/inbox"
credential="$base/private/alpaca-data.json"
gate=/run/phoenix-md-isolation
netns=/run/netns/phoenix-md-reviewed
sudo -v
test "$(readlink -f /opt/phoenix/current)" = "$release"
test "$(cat "$release/revision.env")" = "PHOENIX_REVISION=$revision"
test -x "$py"
sudo test ! -e /etc/phoenix/experimental-paper/permit.json
sudo test -f "$gate/ready"
sudo test -e "$netns"
test "$(systemctl show "$collector" -p NetworkNamespacePath --value)" = "$netns"
test "$(systemctl show "$collector" -p User --value)" = phoenix-md
sudo stat -c '%A %U:%G %n' "$base" "$base/private" "$inbox"
```

Use the approved IEX entitlement and a separately issued collector pair from its trusted custodian. Prefer a credential scoped by the provider to data. If the provider requires broader credentials, proceed only under the independently approved separate data-account and installed network boundary. The paper supervisor's keys and exposed trading keys are outside collector custody. The gateway handles the data credential in memory to relay HTTPS. Its local TLS trust remains service-scoped. Keep credential values out of chat, shell arguments, shell history, env files, journals, research and backups.

Use the following only for a new credential while the collector is inactive. It prompts without echo in the existing terminal and atomically publishes a `0400` file owned by `phoenix-md`. Create the pair through the authorized provider or custodian first. An existing file causes refusal. For an authorized rotation, revoke the superseded pair with its custodian, then invoke the same block with `credential_action=rotate`. Rotation replaces only a private, single-link file owned by this collector and leaves the superseded pair out of operator backup archives. Keep the collector inactive and treat a failed new-key probe as a hold. If a correctly issued separate pair is already installed, use the file metadata and the authorized probe in section 2. [Credential contract](../../../handoffs/MARKET_DATA_COLLECTOR_V1.md#agent-5-operator-procedure)

```bash
credential_action=new
sudo /usr/bin/python3 -IB - "$credential_action" <<'PY'
import getpass
import json
import os
from pathlib import Path
import pwd
import re
import resource
import secrets
import stat
import subprocess
import sys
import warnings

action = sys.argv[1]
if action not in ('new', 'rotate'):
    raise SystemExit('use new or rotate')
resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
state = subprocess.check_output(['systemctl', 'show', 'phoenix-market-data.service',
                                 '-p', 'ActiveState', '--value'], text=True).strip()
role = pwd.getpwnam('phoenix-md')
active = subprocess.run(['pgrep', '-u', str(role.pw_uid)], stdout=subprocess.DEVNULL).returncode
if state not in ('inactive', 'failed') or active != 1:
    raise SystemExit('collector or one-shot processes still present')
base = Path('/srv/phoenix-market-data')
parent = base.lstat()
if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != 0 or parent.st_mode & 0o022:
    raise SystemExit('collector parent needs controlled root ownership')
directory = os.open(base / 'private', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
name = 'alpaca-data.json'
temp = '.credential-' + secrets.token_hex(16)
try:
    private = os.fstat(directory)
    if (private.st_uid, private.st_gid, stat.S_IMODE(private.st_mode)) != (role.pw_uid, role.pw_gid, 0o700):
        raise SystemExit('collector directory must be owned by its role with mode 0700')
    try:
        old = os.stat(name, dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        old = None
    if action == 'new' and old is not None:
        raise SystemExit('existing credential preserved')
    if action == 'rotate' and (old is None or not stat.S_ISREG(old.st_mode) or old.st_nlink != 1
                               or old.st_uid != role.pw_uid or stat.S_IMODE(old.st_mode) not in (0o400, 0o600)):
        raise SystemExit('existing credential is outside the rotation contract')
    warnings.simplefilter('error', getpass.GetPassWarning)
    with open('/dev/tty', 'w') as terminal:
        values = {name: getpass.getpass(prompt, stream=terminal) for name, prompt in
                  [('key_id', 'Dedicated IEX data key ID: '), ('secret_key', 'Dedicated IEX data secret: ')]}
    if any(not re.fullmatch(r'[A-Za-z0-9_+=/-]{1,512}', value) for value in values.values()):
        raise SystemExit('credential does not meet the collector format')
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o400, dir_fd=directory)
    with os.fdopen(fd, 'w') as stream:
        json.dump(values, stream, separators=(',', ':'))
        stream.flush()
        os.fchown(stream.fileno(), role.pw_uid, role.pw_gid)
        os.fchmod(stream.fileno(), 0o400)
        os.fsync(stream.fileno())
    if action == 'new':
        os.link(temp, name, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
        os.unlink(temp, dir_fd=directory)
    else:
        os.replace(temp, name, src_dir_fd=directory, dst_dir_fd=directory)
    os.fsync(directory)
finally:
    try:
        os.unlink(temp, dir_fd=directory)
    except FileNotFoundError:
        pass
    os.close(directory)
print('Collector credential installed with owner-only permissions.')
PY
sudo stat -c '%A %U:%G %n' "$credential"
```

## 2. Probe the approved entitlement under the installed isolation

Use this on the first use of a dedicated pair or after its authorized rotation. Reuse prior verified genuine source evidence if it already covers this exact pair, installed boundary and approved scope. The probe uses the existing journal and inbox, walks the same collector identity, namespace, trust and filesystem boundary, and intentionally records the provider originals. Run it with the collector daemon inactive in a regular XNYS session. Select a recent completed *minute start* expressed in UTC with an offset. Verify entitlement and publication rights independently. This step does not require a development calendar and does not publish these probe bars to research.

```bash
(
set -euo pipefail
minute=${APPROVED_COMPLETED_MINUTE:?Set the approved completed XNYS minute start, with UTC offset}
case $(systemctl show "$collector" -p ActiveState --value) in inactive|failed) ;; *) exit 2 ;; esac
sudo test -f "$gate/ready"
sudo test -e "$netns"
sudo systemctl is-active --quiet phoenix-md-isolated-bridge.service
sudo systemd-run --quiet --wait --pipe --collect --uid=phoenix-md --gid=phoenix-md \
  -p "WorkingDirectory=$release" -p "NetworkNamespacePath=$netns" \
  -p "BindReadOnlyPaths=$gate/hosts:/etc/hosts $gate/nsswitch.conf:/etc/nsswitch.conf" \
  -p "EnvironmentFile=$gate/trust.env" -p "ReadWritePaths=$base/private $inbox" \
  -p "InaccessiblePaths=$gate/upstream.sock -/etc/phoenix -/var/lib/phoenix -/var/lib/phoenix-paper-supervisor" \
  -p RestrictAddressFamilies=AF_INET -p RestrictNamespaces=yes -p NoNewPrivileges=yes \
  -p ProtectSystem=strict -p ProtectHome=yes -p PrivateTmp=yes -p CapabilityBoundingSet= \
  -p 'UnsetEnvironment=ALPACA_API_KEY ALPACA_API_SECRET APCA_API_KEY_ID APCA_API_SECRET_KEY PHOENIX_PAPER_ACCOUNT_ID' \
  -p CPUQuota=30% -p MemoryHigh=128M -p MemoryMax=192M -p MemorySwapMax=0 -p TasksMax=12 \
  -p UMask=0077 -p LimitCORE=0 -p Nice=15 --setenv=PYTHON_DOTENV_DISABLED=1 \
  --setenv=OPENBLAS_NUM_THREADS=1 --setenv=OMP_NUM_THREADS=1 \
  --setenv=MKL_NUM_THREADS=1 --setenv=NUMEXPR_NUM_THREADS=1 \
  "$py" -B -m market_data_collector probe --journal "$journal" --inbox "$inbox" \
  --credentials "$credential" --feed iex --minute "$minute"
)
```

Require both lanes to report `observed` for the six-symbol cohort. Investigate unauthorized, stale, incomplete, rate-limited or unavailable responses using the original retained receipt IDs, acquisition times and provider-side evidence. A 401 or 403 can latch the lane; after checking the key and entitlement use the same authorized probe to clear it. Keep IEX labeled as IEX. IEX does not establish SIP/NBBO, quote path completeness or paper entry eligibility. [Collector custody and freshness](../../../handoffs/MARKET_DATA_COLLECTOR_V1.md#independent-verification-and-custody)

## 3. Start capture-only collection

Require separate root-controlled collector approval from the trusted operations handoff. Check the artifact's identity and scope privately. Leave the development calendar off until section 4 passes. Check clock synchronization, resource headroom and existing service health. Wait if available memory is below the existing 400 MiB staging threshold or supervision is degraded. The original daemon remains in place.

```bash
(
set -euo pipefail
sudo test -f "$gate/ready"
sudo test -f /etc/phoenix-market-data/approved
sudo test ! -e /etc/phoenix/experimental-paper/permit.json
sudo /usr/bin/python3 -IB - <<'PY'
from pathlib import Path
import stat
path = Path('/etc/phoenix-market-data/feed.env')
info = path.lstat()
if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022
        or info.st_size > 128 or path.read_text().splitlines() != ['PHOENIX_DATA_FEED=iex']):
    raise SystemExit('expected the root-controlled IEX-only feed setting')
PY
test "$(timedatectl show -p NTPSynchronized --value)" = yes
awk '/^MemAvailable:/ {mem=$2} END {exit !(mem >= 400*1024)}' /proc/meminfo
[[ $(systemctl show "$collector" -p ExecStart --value) != *--development-calendar* ]]
sudo systemctl start "$collector"
test "$(systemctl show "$collector" -p ActiveState --value)" = active
)
```

## 4. Enable verified research intake after the independent review

Require Agent 4's authenticated review of the source, entitlement, vintage, scope, original response evidence, calendar and development-partition authority. Supply a reviewer-signed or independently pinned original calendar and the matching **existing** development records in the private research ledger. An operator calendar only gates publication. It does not authorize a missing partition. A consumed, reserved or prospective campaign session is excluded. If a partition or its authorized provisioning path is missing, stay capture-only and return the gap to its owner. Preserve the numbered inbox and its existing generation. [Research intake contract](../../../handoffs/MARKET_DATA_COLLECTOR_V1.md)

The following preflight opens the managed research ledger in read-only mode and uses its existing development guard. Confirm the calendar's digest through independent custody before installing a copy. Use the separately authenticated file and pin as `APPROVED_IEX_CALENDAR` and `APPROVED_IEX_CALENDAR_SHA256`. No raw source data, pin inventory or credentials belongs in Git.

```bash
(
set -euo pipefail
calendar_input=${APPROVED_IEX_CALENDAR:?Supply independently reviewed calendar file}
pin=${APPROVED_IEX_CALENDAR_SHA256:?Supply separately verified SHA-256}
[[ $pin =~ ^[0-9a-f]{64}$ ]]
test "$(sha256sum -- "$calendar_input" | cut -d' ' -f1)" = "$pin"
cd "$release"
sudo "$py" -B - "$calendar_input" "$pin" <<'PY'
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
from discovery_validation import _guard
from market_data_collector import development_days

days = sorted(development_days(Path(sys.argv[1]), sys.argv[2]))
if not days:
    raise SystemExit('calendar contains no approved dates')
database = Path('/var/lib/phoenix/research/research.sqlite')
with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True, timeout=2)) as c:
    c.execute('PRAGMA query_only=ON')
    c.execute('BEGIN')
    _guard(c, [('equity', date.isoformat()) for date in days])
print(f'{len(days)} approved dates pass the existing research-ledger partition guard.')
PY
)
```

Once the collector is capturing and publishes `collector-identity.json`, check the proposed research account can read this projection and cannot modify it, the inbox, or read the credential. Confirm the dashboard cannot traverse the inbox. These are named-role DAC checks. The approved restart below also requires the service to load its effective `ReadOnlyPaths` and `InaccessiblePaths` rules. The operator must compare the new collector and research settings against any existing overrides. If an override already controls the same setting, keep the current running units and review the conflict.

```bash
sudo runuser -u phoenix-research -g phoenix-research -G phoenix-md-read -- test -r "$inbox/collector-identity.json"
sudo runuser -u phoenix-research -g phoenix-research -G phoenix-md-read -- test ! -w "$inbox"
sudo runuser -u phoenix-research -g phoenix-research -G phoenix-md-read -- test ! -w "$inbox/collector-identity.json"
sudo runuser -u phoenix-research -g phoenix-research -G phoenix-md-read -- test ! -r "$credential"
sudo runuser -u phoenix-dashboard -- test ! -x "$inbox"
```

Stage new, distinctly named files only. Use the approved intake window to restart **only** the collector and research reader. Do not perform this step if stopping collection would impair required supervision. The production supervisor, legacy processes and dashboards are outside this change. Check for later managed research environment files or `UnsetEnvironment` directives that would override the new `PHOENIX_EQUITY_*` settings. Never print the service's whole environment. Keep the root-controlled calendar and verify its installed digest. This command uses the IEX feed and the same collector journal, inbox, service identity and isolation.

```bash
(
set -euo pipefail
pin=${APPROVED_IEX_CALENDAR_SHA256:?}
[[ $pin =~ ^[0-9a-f]{64}$ ]]
calendar=/etc/phoenix-market-data/reviewed-iex-development.json
collector_drop=/etc/systemd/system/$collector.d/60-reviewed-iex-calendar.conf
research_drop=/etc/systemd/system/$research.d/60-reviewed-iex-inbox.conf
research_env=/etc/phoenix/reviewed-iex-intake.env
for path in "$calendar" "$collector_drop" "$research_drop" "$research_env"; do
  sudo test ! -e "$path" && sudo test ! -L "$path" || exit 2
done
sudo install -d -o root -g root -m 0755 "${collector_drop%/*}" "${research_drop%/*}"
sudo install -o root -g phoenix-md -m 0640 "${APPROVED_IEX_CALENDAR:?}" "$calendar"
test "$(sudo sha256sum "$calendar" | cut -d' ' -f1)" = "$pin"
sudo tee "$collector_drop" >/dev/null <<CONF
[Service]
ExecStart=
ExecStart=/opt/phoenix/current/venv/bin/python -B -m market_data_collector run --journal $journal --inbox $inbox --credentials $credential --feed iex --development-calendar $calendar --calendar-sha256 $pin
CONF
sudo tee "$research_env" >/dev/null <<CONF
PHOENIX_EQUITY_INBOX=$inbox
PHOENIX_EQUITY_COLLECTOR_UID=$(id -u phoenix-md)
PHOENIX_EQUITY_SOURCE=alpaca-iex-raw-v1
CONF
sudo tee "$research_drop" >/dev/null <<CONF
[Service]
SupplementaryGroups=phoenix-md-read
ReadOnlyPaths=$inbox
InaccessiblePaths=$base/private
EnvironmentFile=$research_env
CONF
sudo systemd-analyze verify "$collector" "$research"
sudo systemctl daemon-reload
[[ $(systemctl show "$collector" -p ExecStart --value) == *"$calendar"* ]]
[[ $(systemctl show "$research" -p ReadOnlyPaths --value) == *"$inbox"* ]]
[[ $(systemctl show "$research" -p InaccessiblePaths --value) == *"$base/private"* ]]
[[ $(systemctl show "$research" -p EnvironmentFiles --value) == *"$research_env"* ]]
sudo systemctl restart "$collector"
sudo systemctl restart "$research"
)
```

The reviewed intake environment file follows the stock research environment file. In case of failure, hold publication and revert only the new drop-ins in an approved window. Preserve the calendar, pending numbered packets, originals and ledger receipts. Do not skip a refused sequence or clear its retry/status record to force progress.

## 5. Observe genuine progress and resource pressure

Use during regular XNYS hours and check against the approved schedule and early closes. `collector-status.json` exposes the UTC timestamp, generation, lane states, missing bars and quote quality. Fresh process liveness alone supplies no feed or research evidence. Compare quote observation and acquisition times against freshness limits and confirm `catchup_gap`, gaps, disputes or stale members stay visible. Inspect from the authorized operator account and keep original receipts private.

```bash
systemctl show "$collector" "$research" -p ActiveState -p MainPID -p NRestarts \
  -p ControlGroup -p CPUUsageNSec -p CPUQuotaPerSecUSec -p MemoryCurrent -p MemoryPeak \
  -p MemoryHigh -p MemoryMax -p MemorySwapMax -p TasksCurrent -p TasksMax
awk '/^(MemAvailable|SwapFree):/' /proc/meminfo
df -hP "$base" /var/lib/phoenix
sudo du -sh "$base/private" "$inbox"
sudo python3 -IB -m json.tool "$inbox/collector-status.json"
sudo journalctl --namespace=phoenix -u "$collector" --since '20 minutes ago' --no-pager
```

Confirm monotonic intake and spot-check the accepted packet digest against its retained original in the collector. Repeat over genuinely advancing observations, including a closed-session transition and restart recovery. A same-boot restart of **only** the collector in an approved idle window must keep generation and cursor, keep the old receipts and resume the correct XNYS session. Check critical research/legacy supervision first. Budget or storage holds, stale source and repeated failure are reasons to pause the affected workload and keep evidence. Do not restart the legacy supervisor. Use the private mobile dashboard and health projection for independent research liveness, learning receipts, failures and reconciliation status.

```bash
cd "$release"
sudo "$py" -B - "$inbox" <<'PY'
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from equity_intake import BATCH, BINDING, CURSOR, STATUS
from experiment_store import read
from paper_store import get

database = Path('/var/lib/phoenix/research/research.sqlite')
with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True, timeout=2)) as c:
    c.execute('PRAGMA query_only=ON')
    c.execute('BEGIN')
    seq = int(get(c, CURSOR, '0'))
    status = json.loads(get(c, STATUS, '{}'))
    receipt = read(c, BATCH, str(seq)) if seq else None
    if seq:
        source = 'alpaca-iex-raw-v1'
        expected = {'source': source, 'origin': 'authorized_equity'}
        if read(c, BINDING, 'equity') != expected or not receipt or receipt['source'] != source:
            raise SystemExit('intake cursor lacks the approved immutable IEX binding or receipt')
    checked = False
    if receipt:
        packet = Path(sys.argv[1]) / f'{seq:016d}.json'
        if packet.is_file():
            with packet.open('rb') as stream:
                checked = sha256(stream.read(1_048_577)).hexdigest() == receipt['sha256']
            if not checked:
                raise SystemExit('current intake packet differs from its immutable receipt')
    print(json.dumps({'cursor': seq, 'intake_state': status.get('state', 'unknown'),
                      'last_session': receipt['session'] if receipt else None,
                      'last_received': receipt['acquired_by_research_at'] if receipt else None,
                      'live_packet_verified': checked}))
PY
```

A pruned packet needs its independently sealed archive and digest. A zero cursor, unchanged cursor during eligible stimulus, repeated candidate, stale heartbeat, missing feature or damaged data remains a hold for the affected claim. Research receipts do not establish the independent feature inputs needed by paper execution.

## 6. Recover and qualify the installed service

- Make a WAL-consistent collector journal evidence copy to a new private path under normal operation. The copy by itself establishes no cross-store or off-host authority. Preserve the original collector-bound mailbox, cursors, corrections and quote history. Pair them in the reviewed stopped v3 boundary when taking the full managed archive. Run a controlled restore into a vacant path, compare independent pins and generation, and retain the original. Never reinitialize a missing store or move an isolated replacement over a managed ledger. Only the verified surviving-store procedure can advance the current v3 fence. Retain the existing backup/restore evidence as scoped by its original manifest and destination. [V3 authority and encrypted off-host procedure](../MANAGED_RECOVERY_V3.md)
- After each boot the namespace, scoped TLS trust, helpers and readiness marker are gone. An approved collector can start only after installing the corrected isolation for that boot and passing its credential-free tests. No reboot is needed for this procedure. After a reboot verify the installed revision, headroom and legacy health first. Keep the data credential, calendar, journal, inbox and independent approval under their original ownership. Start the collector using its reviewed state from sections 3–4 after isolation passes. Review the first genuine status and receipt for stale quotes or gaps before accepting progress. Keep the installer local in a root-controlled path for repeated use.
- Installed acceptance must record exact source, effective unit/configuration and isolation script pins, account scope, approved feed and collector generation, trusted time, cgroup limits, no cross-role DB/credential writes, normal-session and early-close coverage, actual research receipts, restart continuity, alert behavior and independent off-host restore. Keep the qualification clock pending until a reviewed observer covers actual collector/research inputs, monitoring and v3 recovery. `installed_soak.py` on this pin requires an offline disposable fixture and validates format 2. It cannot qualify this installed v3 deployment. Count 48 hours only after at least 172,800 measured continuous seconds on the unchanged approved configuration. A reboot or invalidating source, configuration or observation gap requires accounting under the reviewed qualification protocol. Keep all activation and paper permit controls unchanged. [Exact recovery distinction](../../../coordination/EXPERIMENTAL_PAPER_AUTHORIZATION_V1.md#operator-sequence)

Make and verify a standalone journal evidence copy as follows. Use an independently authorized encrypted destination and independently retained pin for any off-host claim. Verify the actual returned detached copy and work only in its new path. The full v3 archive is a separate stopped operation.

```bash
cd "$release"
evidence=$(sudo mktemp -d /var/backups/phoenix/collector-evidence.XXXXXXXX)
snapshot="$evidence/collector.sqlite"
sudo nice -n 15 "$py" -B -m sqlite_snapshot backup "$journal" "$snapshot"
sudo sha256sum "$snapshot"
# Set COLLECTOR_EVIDENCE_PIN from independent custody before verifying the returned copy.
sudo nice -n 15 "$py" -B -m market_data_collector verify \
  --snapshot "${COLLECTOR_RETURNED_COPY:?Use the detached copy returned from approved storage}" \
  --sha256 "${COLLECTOR_EVIDENCE_PIN:?Use the independently retained snapshot digest}"
```

Use the following to retain the corrected installer out of the immutable release. These commands download and verify it once, then run `install` only when the runtime namespace is absent and the collector is inactive. A passing same-boot installation can continue. For explicit removal, first establish safe collector inactivity, then run `sudo "$isolation_script" rollback`. Rollback removes only this script's volatile configuration.

```bash
isolation_script=/usr/local/sbin/phoenix-md-isolation-f87e452
(
set -euo pipefail
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
curl --proto '=https' --proto-redir '=https' --tlsv1.2 -fsSL \
  https://raw.githubusercontent.com/asadtft789-netizen/pc_ai_trading/f87e4524ae7d2104dec4815851cb1262aa0a2779/deploy/phoenix/collector/phoenix-md-isolation.sh \
  -o "$stage/phoenix-md-isolation.sh"
printf '%s  %s\n' 39f175580159cbb57471b47b2951c48b273f478421554b64c1adc04b277dd543 "$stage/phoenix-md-isolation.sh" | sha256sum -c -
sudo test ! -e "$isolation_script"
sudo install -o root -g root -m 0755 "$stage/phoenix-md-isolation.sh" "$isolation_script"
)
```

After a reboot, use the checked installer only once per boot when the old volatile namespace and readiness marker are absent. Start the collector only if the prior approved capture or intake configuration is current and the legacy health and resource checks still pass.

```bash
sudo "$isolation_script" install &&
sudo test -f "$gate/ready" &&
sudo test -f /etc/phoenix-market-data/approved &&
sudo test ! -e /etc/phoenix/experimental-paper/permit.json &&
sudo systemctl start "$collector"
```
