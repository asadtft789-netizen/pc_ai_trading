# Phoenix V2.2.3 future research

The procedure uses separate service identities, a new isolated collector generation and an empty research ledger. December 4 and all earlier records remain under their existing dispositions. The old collector, databases, credentials, F16 and broker authority stay in place.

For a sole human owner without an independent reviewer, use the separately authorized [owner-supervised exploratory profile](OWNER_SUPERVISED.md) after staging. Its signed records use a distinct trust setting and signature namespace.

## Stage both servers from Termux

Use the exact commit, script SHA-256 and release-archive SHA-256 from the release handoff on draft PR #41. Run from the Termux prompt. The operator connections must already work with the trusted host keys for both numeric addresses and noninteractive `sudo -n`. Set `PHOENIX_KNOWN_HOSTS` if those pins are outside `$HOME/.ssh/known_hosts`. Set `VERIFIED_RESCUE_EGRESS_IP` to the already verified public address seen by Server 1 or enter it at the prompt. The rescue server's inbound address alone does not establish its outbound address. Use the existing host-key custody process if a pin is missing.

```bash
(
set -euo pipefail
revision=${V223_REVISION:?Release commit from PR 41}
archive_sha=${V223_ARCHIVE_SHA256:?Archive SHA-256 from PR 41}
script_sha=${V223_SCRIPT_SHA256:?Script SHA-256 from PR 41}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
curl --proto '=https' --proto-redir '=https' --tlsv1.2 -fsSL \
  "https://raw.githubusercontent.com/asadtft789-netizen/pc_ai_trading/$revision/deploy/phoenix/future/termux-stage.sh" \
  -o "$work/termux-stage.sh"
printf '%s  %s\n' "$script_sha" "$work/termux-stage.sh" | sha256sum -c -
bash "$work/termux-stage.sh" "$revision" "$archive_sha"
)
```

1. The script verifies the archive in Termux and on both hosts. It stages root-owned files under `/opt/phoenix-v22/<commit>/app`, verifies the installed Python dependency pins, and initializes new state offline. A compliant empty partial stage can be resumed without changing the collector generation or transfer key. An active future unit, signed authority, populated ledger or unrecognized file halts staging. A minimum of 384 MiB available memory is required during staging.
2. On Oracle Linux, root generates a dedicated Ed25519 key in root-only temporary storage and installs it as `phoenix-future-fetch:phoenix-future-fetch` with private mode `0600`. Only the public key crosses Termux. On Ubuntu it is restricted to the verified rescue egress address and the fixed page-reader command. On rescue, the sandbox starts the existing Python interpreter, which invokes OpenSSH as a child with strict host-key checking. Success requires exit 2 from the remote forced command with the exact forbidden-command response and no stdout. A systemd `203/EXEC`, SSH trust failure or unexpected command response is a failure.

Both tasks leave the new collector and its timers inactive and preserve the original collector PID. No dependency or operating-system packages are installed. Source collector/export limits are 192 MiB/30% and 64 MiB/20%. Rescue fetch/research limits are 64 MiB/15% and 256 MiB/35%. Research retains 900 MiB virtual address space, single-thread numerical libraries and the existing admission holds. The new units use zero swap. If staging stops, preserve the partial state and identify the failed prerequisite. Keep SSH, PAM, SELinux and firewall protections enabled.

## Install authenticated public trust before admission

The canonical append-only register is Server 2 `/etc/phoenix-future/authority`. Server 1 has a verified replica. The owner and Agent 4 authenticate their public Ed25519 fingerprints separately through the trusted handoff and retain their private keys. A transfer key cannot be used as a decision key. Once those identities are verified, run on each server with the same two public files and independent fingerprints. If trust is already provisioned, compare it to the authenticated fingerprint and pin under the existing custody procedure before any change.

```bash
(
set -euo pipefail
cfg=/etc/phoenix-future
for file in review-signers owner-signers authority.env; do
  sudo -n test ! -e "$cfg/$file"
  sudo -n test ! -L "$cfg/$file"
done
reviewer=${REVIEWER_PUBLIC_KEY:?Authenticated Agent 4 public key file}
owner=${OWNER_PUBLIC_KEY:?Authenticated owner public key file}
test "$(ssh-keygen -lf "$reviewer" -E sha256 | awk '{print $2}')" = "${REVIEWER_FINGERPRINT:?}"
test "$(ssh-keygen -lf "$owner" -E sha256 | awk '{print $2}')" = "${OWNER_FINGERPRINT:?}"
test "$REVIEWER_FINGERPRINT" != "$OWNER_FINGERPRINT"
test "$(wc -l < "$reviewer")" -eq 1
test "$(wc -l < "$owner")" -eq 1
read -r reviewer_type reviewer_key _ < "$reviewer"
read -r owner_type owner_key _ < "$owner"
[[ $reviewer_type == ssh-ed25519 && $reviewer_key =~ ^[A-Za-z0-9+/=]+$ ]]
[[ $owner_type == ssh-ed25519 && $owner_key =~ ^[A-Za-z0-9+/=]+$ ]]
printf 'phoenix-agent-4 %s %s\n' "$reviewer_type" "$reviewer_key" |
  sudo -n install -o root -g root -m 0644 /dev/stdin "$cfg/review-signers"
printf 'phoenix-owner %s %s\n' "$owner_type" "$owner_key" |
  sudo -n install -o root -g root -m 0644 /dev/stdin "$cfg/owner-signers"
reviewer_pin=$(sudo -n sha256sum "$cfg/review-signers" | cut -d' ' -f1)
owner_pin=$(sudo -n sha256sum "$cfg/owner-signers" | cut -d' ' -f1)
printf 'AUTHORITY_PIN=%s\nAUTHORITY_OWNER_PIN=%s\n' "$reviewer_pin" "$owner_pin" |
  sudo -n install -o root -g root -m 0644 /dev/stdin "$cfg/authority.env"
)
```

### Exploratory authority

Agent 4 must independently review the exact generation and proposed cohort. Document which historical records were checked, the commitments that remain unresolved and the disposition of any known overlap. Retain this document in independent custody. Approval under `phoenix-future-exploration/v1` explicitly accepts the residual uncertainty for development only. A known overlap is a reason to exclude the session. Each approved session is permanently marked exposed, even when no pages arrive. The cohort never supports a holdout, a confirmatory claim, activation or routing. Before any other register accepts a future claim on these dates, its custodian must consult this canonical exposure history.

Use one reviewed genesis body with these exact fields.

| Field | Value |
| --- | --- |
| `profile` | `phoenix-future-exploration/v1` |
| `source` | `alpaca-iex-raw-v1` |
| `generation` | Exact 32-character generation printed by source staging |
| `commitments` | SHA-256 of the independently retained owner/reviewer disposition |
| `decision` | `accept_unresolved_historical_commitments` |
| `cohort` | One to three distinct ordered objects with `session` and UTC `opens_at` for the actual XNYS opens |

The register only accepts the fixed cohort as its first record. Sessions must be after December 4 and still unopened at canonical append. Expired sessions, extensions and a switch to strict registration are refused. The strict `reviewed_future_non_overlap` procedure remains available on an empty register when that separate finding is actually established.

Run in a private operator workspace on Server 2 with `V223_REVISION` set to the staged code. Generate the canonical bytes from the independently reviewed body, then send those exact bytes to the two signers. Each signs off-host with the corresponding custody key under SSH namespace `phoenix-future-exploration/v1`. Only return the detached signatures.

```bash
app=/opt/phoenix-v22/${V223_REVISION:?}/app
py=/opt/phoenix-v22/9cd9d8a9dc365f7b93a99988b654c6c97e2f8503/venv/bin/python
cfg=/etc/phoenix-future
pin=$(sudo -n sed -n 's/^AUTHORITY_PIN=//p' "$cfg/authority.env")
owner_pin=$(sudo -n sed -n 's/^AUTHORITY_OWNER_PIN=//p' "$cfg/authority.env")
authority=(sudo -n "$py" -B "$app/future_authority.py" "$cfg/authority" "$cfg/review-signers" "$pin" --owner-pin "$owner_pin")
umask 077
"${authority[@]}" draft exploration "${REVIEWED_COHORT_BODY:?}" > "${PRIVATE_RECORD_OUT:?}"
```

Each authentic signer runs `ssh-keygen -Y sign -n phoenix-future-exploration/v1 -f "$CUSTODY_SIGNING_KEY" "$EXACT_CANONICAL_RECORD"` in their own signing environment. After both signatures return and before the first market open, append using the same `authority` shell array.

```bash
"${authority[@]}" append "${PRIVATE_RECORD_OUT:?}" "${AGENT4_DETACHED_SIGNATURE:?}" \
  --owner-signature "${OWNER_DETACHED_SIGNATURE:?}"
"${authority[@]}" status
```

### Replicate the exact signed authority prefix

Set `V223_REVISION` and `FUTURE_AUTHORITY_INDEX` in Termux for each signed record, in order. Compare the final head on both servers. The replica checks the signatures and predecessor and accepts repetition of identical records. Keep the highest accepted heads and all verification pins independently retained.

```bash
(
set -euo pipefail
record=${FUTURE_AUTHORITY_INDEX:?8-digit canonical index}
rev=${V223_REVISION:?Staged code revision}
[[ $record =~ ^[0-9]{8}$ && $rev =~ ^[0-9a-f]{40}$ ]]
known=${PHOENIX_KNOWN_HOSTS:-$HOME/.ssh/known_hosts}
ssh_opts=(-T -p 22 -o StrictHostKeyChecking=yes -o UserKnownHostsFile="$known" -o GlobalKnownHostsFile=/dev/null -o UpdateHostKeys=no)
read_command='set -e
cfg=/etc/phoenix-future
pin=$(sudo -n sed -n "s/^AUTHORITY_PIN=//p" "$cfg/authority.env")
owner_pin=$(sudo -n sed -n "s/^AUTHORITY_OWNER_PIN=//p" "$cfg/authority.env")
sudo -n /opt/phoenix/current/venv/bin/python -B "$1" "$cfg/authority" "$cfg/review-signers" "$pin" --owner-pin "$owner_pin" mirror-record'
printf -v command '%q ' /bin/bash -c "$read_command" phoenix-mirror "/opt/phoenix-v22/$rev/app/future_authority.py"
ssh "${ssh_opts[@]}" opc@51.170.86.71 "sudo -n cat /etc/phoenix-future/authority/$record.json" |
  ssh "${ssh_opts[@]}" ubuntu@129.151.146.152 "$command"
)
```

### Late-discovered overlap

Pause the new cohort as soon as credible conflicting evidence appears. Stop only the future workers and timers if already running. Preserve the discovered original records, the new archive and all previous outcomes. Have Agent 4 verify the conflict and sign a `quarantine` record using `future_authority.py draft quarantine`. Its exact body fields are `session` (a roster date), `reason=late_discovered_overlap` and `evidence` (the independently retained evidence SHA-256). Agent 4 signs its canonical bytes under `phoenix-future-authority/v1`. Append with the reviewer signature and mirror the record to Server 1. This disables the whole cohort because derived learning can combine sessions. The next research authority refresh commits the quarantine and stops before intake or new reports. It retains source receipts, cursor, prior reports, learned records and permanent exposure. Do not restore a stale prefix or use the affected artifacts on another ledger. Preserve the quarantined cohort for review. Its sessions cannot be reissued on this register.

## Separately authorized operation and page verification

Start only after the independently approved decision and both copies of the register agree, the new service identities and resource limits are verified, and the dedicated IEX data credential is separately authorized and privately provisioned. Use mode `0400`, owner `phoenix-future-md`, at `/srv/phoenix-future-source/private/alpaca-data.json`. On Server 1, verify the existing approved IEX network namespace and ready marker from the current boot. Reapply the approved isolation after reboot before restarting the new collector. Verify synchronized time, fresh entitlement evidence, memory headroom and the existing collector's cadence and PID. In that separate window the admitted units are `phoenix-future-collector.service` and `phoenix-future-export.timer` on Server 1, and `phoenix-future-fetch.timer` and `phoenix-future-research.service` on Server 2. Pause only V2.2.3 if the old workload degrades.

The capture-only collector polls after the `:15` grace boundary. Each successful poll schedules the next absolute minute boundary. Failed polls retain provider backoff and report gaps. The quote lane stays off. `future_transfer.py seal /absolute/vacant/collector.sqlite` snapshots only the new journal and prints a candidate digest. Carry the exact detached copy, candidate pages and original evidence through private custody. The reviewer independently obtains the journal pin, verifies the originals and runs the following against an authenticated authority copy.

```bash
sudo "${REVIEW_PYTHON:?}" -B "${REVIEWED_APP:?}/future_transfer.py" \
  --authority "${PRIVATE_AUTHORITY_COPY:?}" --signers "${TRUSTED_REVIEW_SIGNERS:?}" --pin "${REVIEW_SIGNERS_SHA256:?}" \
  --owner-signers "${TRUSTED_OWNER_SIGNERS:?}" --owner-pin "${OWNER_SIGNERS_SHA256:?}" \
  review-batch "${INDEPENDENT_JOURNAL_COPY:?}" "${INDEPENDENT_JOURNAL_SHA256:?}" \
  "${PRIVATE_CANDIDATE_PAGES_DIR:?}" --limit 64 > "${PRIVATE_COVERAGE_RECORD:?}"
```

The verifier reconstructs up to 64 contiguous candidate pages and checks their provider bodies, session, source, generation and cursor. Agent 4 signs the exact coverage record once under `phoenix-future-authority/v1`. Append and mirror it through the same register. Fetch and research accept only the independently signed page bytes and repeat their own checks. Gaps or revoked sessions halt the prefix.

On Server 2, inspect `future_research.py status` as `phoenix-future-research` through the pinned Python. Confirm the committed cursor, reports for completed UTC dates, visible gaps and resource-admission status. Preserve the new journal, original receipts, immutable pages, signed prefix, independent pins and research ledger plus sidecars in recoverable custody. Compare retained heads before any restore, and keep this cohort separate from production recovery authority. Installed authentication, live intake, restart and continuous-runtime qualification require their own observed evidence.
