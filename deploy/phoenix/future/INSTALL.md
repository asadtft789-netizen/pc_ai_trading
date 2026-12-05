# V2.2.3 future-only operator handoff

Stage the candidate `7badaee9049aa387d4fbf4257d4eb85d12222141` beside all current releases. The December 4 dataset and all earlier history stay held and unchanged. The new authority rejects those dates even if a valid signature names them. Existing broker services, F16, current credentials, the collector and both servers' legacy databases remain outside this procedure.

## Batch 1. Stage the new source and rescue roles

**Task 1, Server 1** and **Task 2, Server 2** use the same paste. Leave `role=source` at the `ubuntu@vcn-trading` prompt. Change only that line to `role=rescue` at `opc@phoenix-rescue-v2`. Use the existing authenticated Termux SSH sessions. The helper uses existing root-controlled Python and verifies the existing dependency pins. It initializes only empty V2.2.3 state under an offline transient unit. No provider connection or approval is needed.

```bash
(
set -euo pipefail
role=source
revision=7badaee9049aa387d4fbf4257d4eb85d12222141
archive_pin=d3abcdd40b52b269fb7f55597b323a5397a1c874fbe6e272f7c011c227b05ec0
base=/opt/phoenix-v22/$revision
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
case "$role" in
  source) py=/opt/phoenix/current/venv/bin/python ;;
  rescue) py=/opt/phoenix-v22/9cd9d8a9dc365f7b93a99988b654c6c97e2f8503/venv/bin/python ;;
  *) exit 2 ;;
esac
test -x "$py"
curl --proto '=https' --proto-redir '=https' --tlsv1.2 -fsSL \
  "https://codeload.github.com/asadtft789-netizen/pc_ai_trading/tar.gz/$revision" -o "$work/release.tar.gz"
printf '%s  %s\n' "$archive_pin" "$work/release.tar.gz" | sha256sum -c -
if ! sudo test -e /opt/phoenix-v22; then
  sudo install -d -o root -g root -m 0755 /opt/phoenix-v22
fi
sudo test ! -L /opt/phoenix-v22
test "$(sudo stat -c '%u:%g:%a' /opt/phoenix-v22)" = 0:0:755
sudo test ! -e "$base" && sudo test ! -L "$base"
sudo install -d -o root -g root -m 0755 "$base" "$base/app"
sudo tar -xzf "$work/release.tar.gz" --strip-components=1 --no-same-owner --no-same-permissions -C "$base/app"
sudo bash "$base/app/deploy/phoenix/future/stage.sh" "$role" "$base/app" "$py"
)
```

Task 1 prints the new collector generation and verifies the original collector PID did not change. Task 2 prints the new transfer public fingerprint and creates a research-only ledger with zero partitions, no admitted source or cursor, and no imported history. Both write inactive unit files. Source collector/export limits are 192 MiB/30% and 64 MiB/20%. Rescue fetch/research limits are 64 MiB/15% and 256 MiB/35%. Research retains 900 MiB virtual address space, single-thread numerical libraries and the existing admission holds. Swap is disabled only for the new units. If the helper stops, preserve its partial new stage for inspection. Keep old paths and units untouched.

## Batch 2. Prepare transfer authentication before admission

**Task 3, Server 1.** From Server 2, export only `sudo cat /var/lib/phoenix-future-fetch/transfer.pub` and its verified public fingerprint. Transfer that public line through the existing operator SSH channel. Set `FUTURE_TRANSFER_PUBLIC_KEY`, `FUTURE_TRANSFER_FINGERPRINT` and `VERIFIED_RESCUE_EGRESS_IP` from trusted evidence. `51.170.86.71` is the rescue server address. Use it in the key restriction only if it is the verified outbound address seen by Server 1. Existing SSH daemon settings and deployed keys stay unchanged.

```bash
(
set -euo pipefail
app=/opt/phoenix-v22/7badaee9049aa387d4fbf4257d4eb85d12222141/app
py=/opt/phoenix/current/venv/bin/python
key_file=${FUTURE_TRANSFER_PUBLIC_KEY:?Trusted public-key file}
egress=${VERIFIED_RESCUE_EGRESS_IP:?Trusted observed source IP}
/usr/bin/python3 -IB -c 'import ipaddress,sys; assert "%" not in sys.argv[1]; ipaddress.ip_address(sys.argv[1])' "$egress"
test "$(ssh-keygen -lf "$key_file" -E sha256 | awk '{print $2}')" = "${FUTURE_TRANSFER_FINGERPRINT:?}"
test "$(wc -l < "$key_file")" -eq 1
read -r keytype key _ < "$key_file"
[[ $keytype == ssh-ed25519 && $key =~ ^[A-Za-z0-9+/=]+$ ]]
authorized=/var/lib/phoenix-future-reader/.ssh/authorized_keys
sudo test ! -e "$authorized" && sudo test ! -L "$authorized"
printf 'restrict,from="%s",command="/usr/bin/env -u PYTHONPATH -u PYTHONHOME %s -B %s/future_transfer.py serve" %s %s\n' \
  "$egress" "$py" "$app" "$keytype" "$key" | sudo install -o root -g root -m 0644 /dev/stdin "$authorized"
sudo -u phoenix-future-reader test ! -x /srv/phoenix-future-source/private
sudo -u phoenix-future-reader test ! -w /srv/phoenix-future-source/outbox
)
```

**Task 4, Server 2.** Set `COLLECTOR_KNOWN_HOSTS` to the exact verified Server 1 entry and `COLLECTOR_HOST_FINGERPRINT` to its independently compared fingerprint. Test authentication and forced-command denial without starting a service timer or accepting a page.

```bash
(
set -euo pipefail
known=${COLLECTOR_KNOWN_HOSTS:?Trusted single Server 1 known-hosts entry}
ssh-keygen -F 129.151.146.152 -f "$known" >/dev/null
test "$(ssh-keygen -lf "$known" -E sha256 | awk '{print $2}')" = "${COLLECTOR_HOST_FINGERPRINT:?}"
cfg=/etc/phoenix-future
for file in known_hosts ssh_config research.env; do
  sudo test ! -e "$cfg/$file" && sudo test ! -L "$cfg/$file"
done
sudo install -o root -g phoenix-future-fetch -m 0640 "$known" "$cfg/known_hosts"
cat <<'CONF' | sudo install -o root -g phoenix-future-fetch -m 0640 /dev/stdin "$cfg/ssh_config"
Host phoenix-collector-export
  HostName 129.151.146.152
  Port 22
  User phoenix-future-reader
  IdentityFile /var/lib/phoenix-future-fetch/transfer
  IdentitiesOnly yes
  IdentityAgent none
  UserKnownHostsFile /etc/phoenix-future/known_hosts
  GlobalKnownHostsFile /dev/null
  StrictHostKeyChecking yes
  BatchMode yes
  PasswordAuthentication no
  KbdInteractiveAuthentication no
  RequestTTY no
  ClearAllForwardings yes
  ConnectTimeout 8
CONF
printf 'FETCH_UID=%s\n' "$(id -u phoenix-future-fetch)" |
  sudo install -o root -g root -m 0644 /dev/stdin "$cfg/research.env"
code=0
out=$(sudo systemd-run --quiet --wait --pipe --collect --uid=phoenix-future-fetch --gid=phoenix-future-inbox \
  -p SupplementaryGroups=phoenix-future-fetch -p ProtectHome=yes \
  /usr/bin/ssh -F "$cfg/ssh_config" phoenix-collector-export v223-forbidden-command 2>&1) || code=$?
test "$code" -eq 2
[[ $out == *'only a numbered future research page can be requested'* ]]
printf '%s\n' 'Restricted authenticated transport passed.'
)
```

Missing root-controlled Python, SELinux/PAM restrictions on the new SSH reader, cgroup controllers, low memory, or a missing Server 1 isolation bridge are installed checks. Keep current host protections in force. The future collector reuses the already reviewed network-only IEX gateway. It uses its own UID, journal and freshly authorized data credential. Its unit requires the current boot's namespace and ready marker. Reapply the existing approved isolation procedure after any reboot before restarting the new collector. Monitor original collector cadence under co-tenancy and pause only V2.2.3 if the original workload degrades.

## Batch 3. Install trust and agree future authority before activation

**Task 5, both hosts.** Install only the public Agent 4 key whose fingerprint was separately authenticated. The canonical register is Server 2 `/etc/phoenix-future/authority`. Server 1 is a verified replica of the same chain. Set `REVIEWER_PUBLIC_KEY` and `REVIEWER_FINGERPRINT` from the trusted handoff. This task establishes identity and generates no approval.

```bash
(
set -euo pipefail
public=${REVIEWER_PUBLIC_KEY:?Authenticated Agent 4 public key file}
test "$(ssh-keygen -lf "$public" -E sha256 | awk '{print $2}')" = "${REVIEWER_FINGERPRINT:?}"
test "$(wc -l < "$public")" -eq 1
read -r type key _ < "$public"
[[ $type == ssh-ed25519 && $key =~ ^[A-Za-z0-9+/=]+$ ]]
cfg=/etc/phoenix-future
for file in review-signers authority.env; do sudo test ! -e "$cfg/$file" && sudo test ! -L "$cfg/$file"; done
printf 'phoenix-agent-4 %s %s\n' "$type" "$key" |
  sudo install -o root -g root -m 0644 /dev/stdin "$cfg/review-signers"
pin=$(sudo sha256sum "$cfg/review-signers" | cut -d' ' -f1)
printf 'AUTHORITY_PIN=%s\n' "$pin" | sudo install -o root -g root -m 0644 /dev/stdin "$cfg/authority.env"
)
```

**Task 6, Agent 4 and owner.** Review, preserve and attest the disposition of unknown historical commitments. Historical archive completeness and a possible long-dated registration cannot be inferred from time elapsed. If a specific future date's non-overlap is unresolved, it stays on HOLD. The boundary body binds the new exact collector `generation`, `source=alpaca-iex-raw-v1`, exact future `first_session`, independent SHA-256 `commitments` of the owner/reviewer disposition, and `decision=reviewed_future_non_overlap`. A separate `development` body binds each `session`, actual XNYS `opens_at` in UTC and independently retained `review` SHA-256. It must be canonically appended before the real market open. The boundary alone permits no session. The code refuses December 4 by date even with a valid signature. Preserve any authoritative files discovered later and apply a signed `hold` if they conflict. Quiesce only the future units before adding a HOLD affecting used evidence. Retain issued decisions, stable cursors and old outcomes for review.

After verified review, draft the authorized body on Server 2. Agent 4 signs the exact canonical bytes off-host in namespace `phoenix-future-authority/v1`, then returns the detached signature. The authenticated key remains with its custodian. Use the same path for successive approvals. Never author the review body from the example alone.

```bash
app=/opt/phoenix-v22/7badaee9049aa387d4fbf4257d4eb85d12222141/app
py=/opt/phoenix-v22/9cd9d8a9dc365f7b93a99988b654c6c97e2f8503/venv/bin/python
cfg=/etc/phoenix-future
pin=$(sudo sed -n 's/^AUTHORITY_PIN=//p' "$cfg/authority.env")
sudo "$py" -B "$app/future_authority.py" "$cfg/authority" "$cfg/review-signers" "$pin" \
  draft "${REVIEWED_KIND:?boundary, development, or hold}" "${VERIFIED_REVIEW_BODY:?}" > "${PRIVATE_RECORD_OUT:?}"
# Agent 4 only, on the separate signing system after reviewing the exact bytes:
# ssh-keygen -Y sign -n phoenix-future-authority/v1 -f "$AGENT4_SIGNING_KEY" "$PRIVATE_RECORD_OUT"
# After the authentic detached signature is returned from the reviewer:
sudo "$py" -B "$app/future_authority.py" "$cfg/authority" "$cfg/review-signers" "$pin" \
  append "${PRIVATE_RECORD_OUT:?}" "${INDEPENDENT_SIGNATURE:?}"
```

Mirror each newly appended record through the same trusted Termux SSH route. Pass the exact 8-digit index displayed in the canonical head. The replica verifies the signature and previous record hash, refuses gaps, and accepts identical replay. For a sequence, run in ascending order. Keep any rejected replica controlled; forging a later approval or discarding its high-water mark cannot repair a gap.

```bash
(
set -euo pipefail
record=${FUTURE_AUTHORITY_INDEX:?8-digit canonical record index}
[[ $record =~ ^[0-9]{8}$ ]]
known=${PHOENIX_KNOWN_HOSTS:-$HOME/.ssh/known_hosts}
ssh_opts=(-T -o StrictHostKeyChecking=yes -o UserKnownHostsFile="$known" -o GlobalKnownHostsFile=/dev/null -o UpdateHostKeys=no)
ssh "${ssh_opts[@]}" opc@51.170.86.71 "sudo -n cat /etc/phoenix-future/authority/$record.json" |
  ssh "${ssh_opts[@]}" ubuntu@129.151.146.152 \
  'set -e; cfg=/etc/phoenix-future; pin=$(sudo -n sed -n "s/^AUTHORITY_PIN=//p" "$cfg/authority.env"); sudo -n /opt/phoenix/current/venv/bin/python -B /opt/phoenix-v22/7badaee9049aa387d4fbf4257d4eb85d12222141/app/future_authority.py "$cfg/authority" "$cfg/review-signers" "$pin" mirror-record'
)
```

## Batch 4. Start the admitted stream and review pages in batches

**Task 7, controlled start.** Only after Agent 4's signed boundary and at least one signed session are present on both hosts, provision a separately authorized dedicated data credential with trusted private delivery, mode `0400`, owner `phoenix-future-md`, at `/srv/phoenix-future-source/private/alpaca-data.json`. Use the authorized secret-custody procedure, with the new role and path. Do not copy a prior exposed/trading key, guess entitlement, or expose its contents. On Server 1 verify the existing collector PID before and after, confirm synchronized UTC and adequate headroom, then run `sudo systemctl enable --now phoenix-future-collector.service phoenix-future-export.timer`. On Server 2 run `sudo systemctl enable --now phoenix-future-fetch.timer phoenix-future-research.service`. The capture-only collector polls bars after the `:15` grace boundary, using the next absolute minute boundary after a successful request. The quotes lane stays off. Failed polls retain provider backoff and visible gaps. The old collector runs throughout.

**Task 8, batch verify and release pages.** Carry genuine original collector evidence to the independent reviewer via the trusted custody route. The source command `future_transfer.py seal /absolute/vacant/collector.sqlite` creates a detached candidate copy of the **new** collector journal. Its printed digest marks an unadmitted candidate. Authenticate the actual journal pin separately and verify provider originals. Provide the candidate numbered export pages in a private read-only spool. On the independent reviewer host use the frozen candidate and the authentic copy of the canonical register. This command reconstructs the next contiguous pages from that exact pinned journal, re-decodes the original HTTP bodies and validates source, generation, session and cursor. It produces a single unsigned coverage record for up to 64 pages. After independent review sign that record once, then append and mirror through the same authority path. The fetch timer retrieves only signed pages, and the researcher repeats the checks before committing its durable cursor.

```bash
sudo "${REVIEW_PYTHON:?}" -B "${REVIEWED_APP:?}/future_transfer.py" \
  --authority "${PRIVATE_AUTHORITY_COPY:?}" --signers "${TRUSTED_SIGNERS:?}" --pin "${SIGNERS_SHA256:?}" \
  review-batch "${INDEPENDENT_JOURNAL_COPY:?}" "${INDEPENDENT_JOURNAL_SHA256:?}" \
  "${PRIVATE_CANDIDATE_PAGES_DIR:?}" --limit 64 > "${PRIVATE_COVERAGE_RECORD:?}"
```

Gaps or unapproved sessions stop the prefix. Early closure, receipt timing and missing market minutes remain visible to the V2.2.2 engine. Daily intelligence reports, durable lessons, job budgets, immutable receipts and research checkpoints live only in the new role's own ledger and report directory. Status on Server 2 is `sudo -u phoenix-future-research /opt/phoenix-v22/9cd9d8a9dc365f7b93a99988b654c6c97e2f8503/venv/bin/python -B /opt/phoenix-v22/7badaee9049aa387d4fbf4257d4eb85d12222141/app/future_research.py status`. Daily reports use completed UTC dates. Keep all original captures, page bytes, signed records and trusted public key, cursor, previous states, and independent pins in recoverable backup custody. Compare retained accepted heads before any restore. Stop only V2.2.3 services/timers to exercise restart or backup. Preserve F16 and the existing broker authority. This procedure establishes no installed or elapsed qualification until its actual evidence is recorded.
