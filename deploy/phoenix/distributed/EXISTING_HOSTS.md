# V2.2 on the existing Oracle pair

Pinned application `9cd9d8a9dc365f7b93a99988b654c6c97e2f8503`. Use these batches in order, two tasks at a time, through the existing verified Termux SSH sessions. Stop a task on any failed check. The Server 1 collector continues capturing. All new V2.2 code and Python live under `/opt/phoenix-v22/9cd9d8a9dc365f7b93a99988b654c6c97e2f8503`. The existing `/home/opc/.local/bin/python3.12`, rescue venv, collector journal, legacy services and research history remain in their existing locations. The new distributed ledger is created at a vacant path only after independent approval. F16 and broker controls remain in force. [Distributed source and intake contract](INSTALL.md)

The archive SHA-256 is `4573429ae70a645f097ec32ad575f611b63da0a4d3fc607aba1b54b2c77d10a2`. Its 2,316 regular files matched the pinned Git checkout. The dependency manifest SHA-256 is `bac17ee34c6144a2e5b63f741ecb12058f3d000f2ddddff67e7a9c98ad1871b4`. The operator installer uses pinned UV 0.13.9 and the upstream documented CPython 3.12.16. These pins authenticate software bytes and establish no market-data authority.

## Batch 1: Stage both hosts without starting services

**Task 1. Stage Server 2.** At the `opc@phoenix-rescue-v2` prompt paste the entire block. The helper verifies Oracle Linux 9.8, x86-64, cgroup v2 and memory/disk headroom. It installs Python and binary wheels under root-controlled `/opt` using UV. A transient import checks the actual UID, `ProtectHome`, 900 MiB virtual address space, 256 MiB RAM cap, swap disabled for that service, and 35% CPU quota. It creates the dedicated fetch key in its private service directory and prints only the public fingerprint.

```bash
(
set -euo pipefail
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
installer="$work/stage-existing-host.sh"
curl --proto '=https' --proto-redir '=https' --tlsv1.2 -fsSL \
  https://raw.githubusercontent.com/asadtft789-netizen/pc_ai_trading/cd8ff7520f72b46a85fd797800770a25e65225b1/deploy/phoenix/distributed/stage-existing-host.sh \
  -o "$installer"
printf '%s  %s\n' 3e386c15ddf7aba4fa40f3daa5e51de669417be8955338adb3ddc1239a5e0b65 "$installer" | sha256sum -c -
sudo bash "$installer" rescue
)
```

**Task 2. Stage Server 1.** At the `ubuntu@vcn-trading` prompt use the same pinned download with `source`:

```bash
(
set -euo pipefail
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
installer="$work/stage-existing-host.sh"
curl --proto '=https' --proto-redir '=https' --tlsv1.2 -fsSL \
  https://raw.githubusercontent.com/asadtft789-netizen/pc_ai_trading/cd8ff7520f72b46a85fd797800770a25e65225b1/deploy/phoenix/distributed/stage-existing-host.sh \
  -o "$installer"
printf '%s  %s\n' 3e386c15ddf7aba4fa40f3daa5e51de669417be8955338adb3ddc1239a5e0b65 "$installer" | sha256sum -c -
sudo bash "$installer" source
)
```

Server 1 uses the stock Ubuntu system Python for the lightweight exporter and checks the collector's PID stayed the same. Server 2 retains host swap for existing workloads and applies `MemorySwapMax=0` to the V2.2 worker. The installer uses curl, tar and UV. It stages the isolated V2.2 software, identities and inactive unit definitions. An installer refusal preserves existing paths, service identities and data. Inspect any partial V2.2 staging before retrying, including paths created under `/opt/phoenix-v22`. Local installation of the 35 pinned binary wheels, dependency checking and importing V2.2 under the 900 MiB address-space limit passed with CPython 3.12.16. The transient `ProtectHome` and cgroup acceptance checks still need the actual rescue host.

## Batch 2: Authenticate the dedicated transfer before granting source access

**Task 3. Bind the public fetch key on Server 1.** On Server 2 obtain only `sudo cat /var/lib/phoenix-dist-fetch/transfer.pub` and its fingerprint with `sudo ssh-keygen -lf /var/lib/phoenix-dist-fetch/transfer.pub -E sha256`. Transport just that public line through the existing trusted operator channel to a private working file on Server 1. Set `TRANSFER_PUBLIC_KEY` to that path, `TRANSFER_KEY_FINGERPRINT` to the independently compared `SHA256:…` value and `VERIFIED_RESCUE_EGRESS_IP` to the verified source IP as seen by Server 1. The rescue host address `51.170.86.71` can be used if it is also the verified outbound address. Use the actual egress address if routing differs. Preserve any existing SSH account restrictions and firewall rules.

```bash
(
set -euo pipefail
app=/opt/phoenix-v22/9cd9d8a9dc365f7b93a99988b654c6c97e2f8503/app
public=${TRANSFER_PUBLIC_KEY:?Dedicated Server 2 public key file}
fingerprint=${TRANSFER_KEY_FINGERPRINT:?Verified public key fingerprint}
egress=${VERIFIED_RESCUE_EGRESS_IP:?Verified rescue egress IP}
/usr/bin/python3 -IB -c 'import ipaddress,sys; assert "%" not in sys.argv[1]; ipaddress.ip_address(sys.argv[1])' "$egress"
test "$(ssh-keygen -lf "$public" -E sha256 | awk '{print $2}')" = "$fingerprint"
test "$(wc -l < "$public")" -eq 1
read -r type key rest < "$public"
[[ $type == ssh-ed25519 && $key =~ ^[A-Za-z0-9+/=]+$ ]]
target=/var/lib/phoenix-export-reader/.ssh/authorized_keys
sudo test ! -e "$target" && sudo test ! -L "$target"
printf 'restrict,from="%s",command="/usr/bin/python3 -IB %s/distributed_transfer.py serve /srv/phoenix-dist-export/outbox" %s %s\n' \
  "$egress" "$app" "$type" "$key" |
  sudo install -o root -g root -m 0644 /dev/stdin "$target"
sudo -u phoenix-export-reader test ! -x /srv/phoenix-market-data/private
sudo -u phoenix-export-reader test ! -w /srv/phoenix-dist-export/outbox
systemctl is-active phoenix-market-data.service
)
```

**Task 4. Pin Server 1 on Server 2 and test the forced command.** Use a known-hosts file from the already authenticated Server 1 record, matching `129.151.146.152`, with its independently verified public host-key fingerprint. Set `COLLECTOR_KNOWN_HOSTS` and `COLLECTOR_HOST_FINGERPRINT`. The probe sends a deliberately disallowed command and must receive the application's exact refusal. It requires no page, source approval or broker connection. If SSH authentication itself fails, inspect `sshd -T` and SELinux for the actual dedicated account. Keep trust, PAM, host checking and credential restrictions in force.

```bash
(
set -euo pipefail
known=${COLLECTOR_KNOWN_HOSTS:?Verified Server 1 known-hosts file}
pin=${COLLECTOR_HOST_FINGERPRINT:?Verified Server 1 host fingerprint}
ssh-keygen -F 129.151.146.152 -f "$known" >/dev/null
test "$(ssh-keygen -lf "$known" -E sha256 | awk '{print $2}')" = "$pin"
for path in known_hosts ssh_config; do
  sudo test ! -e "/etc/phoenix-dist-transfer/$path" && sudo test ! -L "/etc/phoenix-dist-transfer/$path"
done
sudo install -o root -g phoenix-dist-fetch -m 0640 "$known" /etc/phoenix-dist-transfer/known_hosts
cat <<'CONF' | sudo install -o root -g phoenix-dist-fetch -m 0640 /dev/stdin /etc/phoenix-dist-transfer/ssh_config
Host phoenix-collector-export
  HostName 129.151.146.152
  Port 22
  User phoenix-export-reader
  IdentityFile /var/lib/phoenix-dist-fetch/transfer
  IdentitiesOnly yes
  IdentityAgent none
  UserKnownHostsFile /etc/phoenix-dist-transfer/known_hosts
  GlobalKnownHostsFile /dev/null
  StrictHostKeyChecking yes
  BatchMode yes
  PasswordAuthentication no
  KbdInteractiveAuthentication no
  RequestTTY no
  ClearAllForwardings yes
  ConnectTimeout 8
CONF
code=0
output=$(sudo systemd-run --quiet --wait --pipe --collect --uid=phoenix-dist-fetch --gid=phoenix-dist-inbox \
  -p SupplementaryGroups=phoenix-dist-fetch -p ProtectHome=yes -p ProtectSystem=strict \
  /usr/bin/ssh -F /etc/phoenix-dist-transfer/ssh_config phoenix-collector-export 'v22-denied-command' 2>&1) || code=$?
test "$code" -eq 2
[[ $output == *'Transfer blocked: only a numbered research page can be requested'* ]]
printf '%s\n' 'PASS: installed SSH trust and dedicated key accepted; the arbitrary command was refused.'
)
```

The stock fetch unit runs with effective group `phoenix-dist-inbox`. Its additional `phoenix-dist-fetch` group is necessary to read the private SSH configuration. The researcher receives the inbox group only. Its installed unit denies network access and hides the credential and transfer directories. Keep SELinux enforcing. Review any labeling or effective SSH-policy denial for these new paths in isolation. No daemon restart or firewall change is part of this handoff.

## Batch 3: Install independent source authority and receive the first approved page

**Task 5. Start export on Server 1 after approved stream selection.** Obtain the independently approved development declaration, verified collector generation, source identity `alpaca-iex-raw-v1` and first observation offset. `VERIFIED_COLLECTOR_GENERATION` and `APPROVED_COLLECTOR_AFTER` must come from that handoff. Match the collector's public identity and confirm its actual journal path. The exporter reads only stable DELETE-mode journal bytes. It waits on a live commit or incompatible layout. Preserve the original collector's service, isolation, journal mode and processes. The exporter creates candidate bars pages for review. It does not confer approval.

```bash
(
set -euo pipefail
generation=${VERIFIED_COLLECTOR_GENERATION:?Verified collector generation}
after=${APPROVED_COLLECTOR_AFTER:?Approved starting offset including 0}
[[ $generation =~ ^[0-9a-f]{32}$ && $after =~ ^(0|[1-9][0-9]*)$ ]]
collector=phoenix-market-data.service
journal=/srv/phoenix-market-data/private/collector.sqlite
credential=/srv/phoenix-market-data/private/alpaca-data.json
test "$(systemctl show "$collector" -p User --value)" = phoenix-md
command=$(systemctl show "$collector" -p ExecStart --value)
[[ $command == *"--journal $journal "* && $command == *"--credentials $credential "* ]]
sudo /usr/bin/python3 -IB - "$generation" <<'PY'
import json, sys
from pathlib import Path
identity = json.loads(Path('/srv/phoenix-market-data/inbox/collector-identity.json').read_bytes())
assert identity['source'] == 'alpaca-iex-raw-v1' and identity['generation'] == sys.argv[1]
PY
before=$(systemctl show "$collector" -p MainPID --value)
sudo test ! -e /etc/phoenix-dist-export/source.env
printf 'COLLECTOR_JOURNAL=%s\nCOLLECTOR_GENERATION=%s\nCOLLECTOR_AFTER=%s\n' "$journal" "$generation" "$after" |
  sudo install -o root -g root -m 0644 /dev/stdin /etc/phoenix-dist-export/source.env
sudo systemctl start phoenix-dist-export.service
test "$before" = "$(systemctl show "$collector" -p MainPID --value)"
systemctl is-active "$collector"
sudo journalctl -u phoenix-dist-export.service -n 12 --no-pager
)
```

The independent reviewer uses the upstream `review` command with independently retained original journal bytes and pin, generation, prior cursor and page sequence. Check the approved declaration against both hosts' authoritative protected, consumed and prospective partitions. The new empty ledger establishes no partition authority. The exporter's own digest grants no intake. Supply the approved declaration and its independent pin and each independent numbered page pin through the trusted handoff. Hold a page when its evidence or rights are incomplete. [Independent page review](INSTALL.md#prepare-approved-inputs)

**Task 6. Admit the initial verified page on Server 2.** Supply `DEVELOPMENT_FILE`, `DEVELOPMENT_SHA256` and `FIRST_APPROVED_PAGE_PIN_FILE` from the independent review. Create the ledger only in the prepared vacant state. The initial `fetch` verifies the independent hash before writing the spool. The research service independently re-decodes the original HTTP receipts, checks scope and development days, and writes through its own accepted cursor. Keep quote replay absent until its separate catalog and original-vintage approval are in place.

```bash
(
set -euo pipefail
base=/opt/phoenix-v22/9cd9d8a9dc365f7b93a99988b654c6c97e2f8503
py=$base/venv/bin/python
app=$base/app
root=/etc/phoenix-dist-approvals
ledger=/srv/phoenix-dist/research/research.sqlite
development=${DEVELOPMENT_FILE:?Independent declaration file}
sha=${DEVELOPMENT_SHA256:?Independent declaration digest}
first=$(cat "${FIRST_APPROVED_PAGE_PIN_FILE:?Independent first-page pin file}")
[[ $sha =~ ^[0-9a-f]{64}$ && $first =~ ^[0-9a-f]{64}$ ]]
test "$(sha256sum -- "$development" | cut -d' ' -f1)" = "$sha"
for path in "$root/development.json" "$root/0000000000000001.sha256" /etc/phoenix-dist-research/runtime.env "$ledger"; do
  sudo test ! -e "$path" && sudo test ! -L "$path"
done
sudo install -o root -g phoenix-dist-inbox -m 0640 "$development" "$root/development.json"
test "$(sudo sha256sum "$root/development.json" | cut -d' ' -f1)" = "$sha"
printf '%s\n' "$first" | sudo install -o root -g phoenix-dist-inbox -m 0640 /dev/stdin "$root/0000000000000001.sha256"
fetch_uid=$(id -u phoenix-dist-fetch)
sudo systemd-run --quiet --wait --pipe --collect --uid=phoenix-dist --gid=phoenix-dist \
  -p SupplementaryGroups=phoenix-dist-inbox -p ProtectHome=yes -p ProtectSystem=strict \
  -p PrivateNetwork=yes -p RestrictAddressFamilies=AF_UNIX -p NoNewPrivileges=yes \
  -p ReadWritePaths=/srv/phoenix-dist/research -p UMask=0077 -p MemoryMax=256M -p MemorySwapMax=0 \
  -p CPUQuota=35% -p LimitAS=943718400 --setenv=PYTHON_DOTENV_DISABLED=1 \
  --setenv=OPENBLAS_NUM_THREADS=1 --setenv=OMP_NUM_THREADS=1 --setenv=MKL_NUM_THREADS=1 --setenv=NUMEXPR_NUM_THREADS=1 \
  "$py" -B "$app/distributed_research.py" init "$ledger" \
  --spool /srv/phoenix-dist/inbox --spool-owner "$fetch_uid" --approvals "$root" --development-sha256 "$sha"
printf 'DIST_PYTHON=%s\nFETCH_OWNER=%s\nDEVELOPMENT_SHA256=%s\nPHOENIX_DIST_REPLAY_ARGS=\n' "$py" "$fetch_uid" "$sha" |
  sudo install -o root -g phoenix-dist -m 0640 /dev/stdin /etc/phoenix-dist-research/runtime.env
sudo systemctl start phoenix-dist-fetch.service
test "$(sudo sha256sum /srv/phoenix-dist/inbox/0000000000000001.json | cut -d' ' -f1)" = "$first"
sudo systemctl start phoenix-dist-research.service
sudo runuser -u phoenix-dist -- "$py" -B "$app/distributed_research.py" status "$ledger"
)
```

## Batch 4: Continue the admitted stream and check recovery

**Task 7. Start only the new timers after first-page acceptance.** Require the real researcher cursor to advance to sequence `1` with the approved source `through` value before enabling continuous transfer. On Server 1 run `sudo systemctl enable --now phoenix-dist-export.timer` and confirm the original collector stays active. On Server 2 run `sudo systemctl enable --now phoenix-dist-fetch.timer phoenix-dist-research.service`. New pages wait at their exact sequence for independent pins. Follow the upstream page-pin and status procedure. Monitor host and cgroup memory, missing bars, freshness, storage guards, and the existing 301-SPY-interval warm-up. The user's earlier 35 genuine bars and quote access show evidence of collection. Progress and readiness still depend on approved complete cohorts and source coverage. [Status and immutable page pin procedure](INSTALL.md#check-progress-and-restore)

**Task 8. Verify restart and archive independently.** In a reviewed window pause only the new Server 2 research and fetch timer, wait for any running fetch service to finish, and snapshot the bound ledger, sidecars, separate replay store if present, approved pages and original dependencies, immutable receipts and reports to vacant paths. Compare hashes with pins retained separately, verify the independently retrieved copy in isolation and confirm the same cursor before continuing. Keep both existing databases and all prior evidence. Leave the original collector active during backup drills and failsafe rollback. A partial deploy holds V2.2 without affecting legacy processes. An actual installed runtime or elapsed qualification requires evidence from these hosts. [Recovery boundary](INSTALL.md#check-progress-and-restore)

To hold a started V2.2 deployment, disable only its new units. Let in-flight export or fetch jobs finish. Preserve all data and the new directories for recovery.

```bash
# Server 2 only
sudo systemctl disable --now phoenix-dist-fetch.timer phoenix-dist-research.service
systemctl show -p ActiveState phoenix-dist-fetch.service
# Server 1 only
sudo systemctl disable --now phoenix-dist-export.timer
systemctl show -p ActiveState phoenix-dist-export.service
systemctl is-active phoenix-market-data.service
```

## Installed compatibility gates

- **Oracle Linux runtime.** This installer covers x86-64 with official UV CPython 3.12.16. The local x86-64 bundle's highest inspected GNU libc requirement is `GLIBC_2.27`. Resolve an ARM build through trusted custody before staging on a different architecture. The installed probe checks cgroup v2 CPU/memory enforcement and import under the actual sandbox. SELinux denial, missing OpenSSH tools, absent controllers or low available memory are explicit stops. Host swap stays available for other workloads. The normal research service retains its admission threshold and pauses below 256 MiB host availability or 64 MiB finite cgroup headroom.
- **SSH account policy.** The actual source account must accept the restricted key with root-owned `authorized_keys`, the verified egress address and correct SELinux/PAM/sshd policy. The rescue test establishes both authentication and forced-command refusal. Host identity and SSH success establish transport custody only.
- **Independent authority.** No source offset, declaration, protected partition disposition or page pin was generated. Only genuine authenticated approvals can enable the next phase. Keep the original collector, protected partitions, broker supervisor and F16 intact.
