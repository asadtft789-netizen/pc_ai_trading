# Phoenix V2.2 distributed research

Install the explicitly named V2.2 units on the two hosts. The original `phoenix-market-data.service` stays in capture-only mode. The export job reads its DELETE-mode SQLite journal as bytes and discards a copy if a journal exists or the source changes during the read. It never takes a SQLite reader or writer lock on the original. The new researcher has no network namespace access, broker credentials, supervisor command, or trade permit. F16 remains active.

The exporter packages incremental **minute bars** with their original HTTP response bytes and receipt envelopes. It does not publish the capture-only quote journal as a replay tape. Quote replay uses the existing separately approved original-vintage quote catalog. Hourly bars cannot establish a bid/ask path. An independently issued research admission declaration plus per-page pins are required. Pending approvals are visible before intake and never authorize a protected session.

## Prepare approved inputs

Set these values from the existing installation and independent reviewers. Use a separate retained trust channel for hashes and SSH host keys. Neither SHA-256 of an incoming page nor an SSH host identity establishes source or partition approval.

- `RELEASE_SHA` is the reviewed V2.2 Git commit. Run staging commands in its repository checkout on each server.
- On Server 1, `COLLECTOR_JOURNAL` is the original collector journal and `COLLECTOR_GENERATION` is its 32-character generation from the current collector identity. Confirm the service user is `phoenix-md` and the journal is the supported DELETE-mode collector format. `COLLECTOR_AFTER` is the approved observation starting offset, with zero requesting the first retained bar. Agree on this offset before exporting. A stream beginning with an unapproved day will wait at that page.
- The independent approver supplies `DEVELOPMENT_FILE` and `DEVELOPMENT_SHA256`. Its JSON is `{"version":"phoenix-distributed-admission/v1","source":"alpaca-iex-raw-v1","generation":"<collector generation>","after":0,"development":["<approved YYYY-MM-DD>"]}`, with an explicitly approved, sorted set of dates and the actual starting offset. Verify development rights and check the dates against the authoritative protected and prospective partition inventory before approving them. The separate researcher records development partitions only from this declaration and enforces reservations, consumptions and prospective registrations recorded in its own ledger.
- For each numbered page, the independent reviewer verifies the original receipts, scope and cursor against independently held source evidence. Supply the exact page digest via a separate approval channel as `0000000000000001.sha256`, and so on, each containing just the lowercase SHA-256. The exporter prints candidate digests for comparison. Its output never populates the approval directory. A verifier may install successive authorized pins into that directory at any time. Use a reviewed new stream directory and policy if the collector generation changes. Never rebind an existing cursor.
- The SSH endpoints need `COLLECTOR_HOST`, the reviewed Server 1 host-key line in `COLLECTOR_KNOWN_HOSTS`, and the reviewed numeric Server 2 egress IP in `RESEARCH_EGRESS_IP` for the forced key restriction. The transfer uses a separate SSH key pair only.

An independent reviewer can compare a candidate page against original evidence in their custody. Use the SHA-256 of the separately retained journal from its custody manifest, with the generation and previous cursor from the approved stream. The following comparison prints the candidate digest and the next cursor. The reviewer separately authorizes the source and dates before issuing a pin.

~~~bash
python3 -IB distributed_transfer.py review "$CANDIDATE_PAGE" "$RETAINED_COLLECTOR_JOURNAL" \
    --journal-sha256 "$RETAINED_JOURNAL_SHA256" --generation "$COLLECTOR_GENERATION" \
    --sequence "$PAGE_SEQUENCE" --after "$PREVIOUS_OBSERVATION_CURSOR"
~~~

## Stage the same code on both hosts

~~~bash
set -euo pipefail
test "$(git rev-parse "${RELEASE_SHA:?reviewed commit}^{commit}")" = "$RELEASE_SHA"
sudo install -d -m 0755 /opt/phoenix-dist
test -z "$(sudo ls -A /opt/phoenix-dist)"
git archive "$RELEASE_SHA" | sudo tar --extract --no-same-owner --directory /opt/phoenix-dist
~~~

## Server 2, phoenix-rescue-v2, prepare the private identities and SSH key

Point `PINNED_PYTHON` at the existing absolute Python 3.12.16 interpreter with the project's verified dependencies. Its environment must be traversable by the two service accounts. An owner-private interpreter under a home directory will be inaccessible under these units. In that case stage the pinned environment under `/opt` with the existing verified wheelhouse.

~~~bash
set -euo pipefail
case "${PINNED_PYTHON:?absolute installed interpreter}" in /*) ;; *) exit 2 ;; esac
test -z "$(printf '%s' "$PINNED_PYTHON" | tr -d 'A-Za-z0-9_./-')"
"$PINNED_PYTHON" --version
"$PINNED_PYTHON" -m pip check
"$PINNED_PYTHON" - /opt/phoenix-dist/requirements-verified.txt <<'PY'
from importlib.metadata import version
from pathlib import Path
import sys
for line in Path(sys.argv[1]).read_text().splitlines():
    if line:
        package, expected = line.split("==")
        if version(package) != expected:
            raise SystemExit(f"{package} does not match its verified version")
PY

sudo groupadd --system phoenix-dist-inbox
sudo useradd --system --user-group --no-create-home --shell /sbin/nologin phoenix-dist
sudo useradd --system --user-group --no-create-home --shell /sbin/nologin phoenix-dist-fetch
sudo install -d -m 0755 -o root -g root /srv/phoenix-dist
sudo install -d -m 0750 -o phoenix-dist-fetch -g phoenix-dist-inbox /srv/phoenix-dist/inbox
sudo install -d -m 0700 -o phoenix-dist -g phoenix-dist /srv/phoenix-dist/research /srv/phoenix-dist/research/reports
sudo install -d -m 0750 -o root -g phoenix-dist-inbox /etc/phoenix-dist-approvals
sudo install -d -m 0750 -o root -g phoenix-dist-fetch /etc/phoenix-dist-transfer
sudo install -d -m 0750 -o root -g phoenix-dist /etc/phoenix-dist-research
printf 'DIST_PYTHON=%s\n' "$PINNED_PYTHON" |
    sudo install -m 0640 -o root -g phoenix-dist-fetch /dev/stdin /etc/phoenix-dist-transfer/python.env
sudo install -d -m 0700 -o phoenix-dist-fetch -g phoenix-dist-fetch /var/lib/phoenix-dist-fetch
sudo -u phoenix-dist-fetch ssh-keygen -q -t ed25519 -N '' -f /var/lib/phoenix-dist-fetch/transfer
sudo cat /var/lib/phoenix-dist-fetch/transfer.pub
~~~

Pass only that public line to the authorized Server 1 operator via the existing administrative channel. The transfer private key stays on Server 2. No broker credential is copied.

## Server 1, vcn-trading, install the exporter and restrict the reader

~~~bash
set -euo pipefail
test "$(systemctl show -P User phoenix-market-data.service)" = phoenix-md
test -f "${COLLECTOR_JOURNAL:?exact existing collector journal}"
[[ "${COLLECTOR_GENERATION:?verified generation}" =~ ^[a-f0-9]{32}$ ]]
[[ "${COLLECTOR_AFTER:?approved starting offset, including 0}" =~ ^(0|[1-9][0-9]*)$ ]]
[[ "${RESEARCH_EGRESS_IP:?approved numeric IP}" =~ ^[0-9A-Fa-f:.]+$ ]]
case "$COLLECTOR_JOURNAL" in /*) ;; *) exit 2 ;; esac
test -z "$(printf '%s' "$COLLECTOR_JOURNAL" | tr -d 'A-Za-z0-9_./-')"
ssh-keygen -lf "${TRANSFER_PUBLIC_KEY:?reviewed Server 2 public-key file}"

sudo groupadd --system phoenix-dist-read
sudo useradd --system --no-create-home --gid phoenix-dist-read \
    --home-dir /var/lib/phoenix-export-reader --shell /bin/sh phoenix-export-reader
sudo install -d -m 0755 /srv/phoenix-dist-export /var/lib/phoenix-export-reader
sudo install -d -m 0750 -o phoenix-md -g phoenix-dist-read /srv/phoenix-dist-export/outbox
sudo install -d -m 0755 -o root -g root /var/lib/phoenix-export-reader/.ssh /etc/phoenix-dist-export
read -r kind key _ < "$TRANSFER_PUBLIC_KEY"
test "$kind" = ssh-ed25519
[[ "$key" =~ ^[A-Za-z0-9+/=]+$ ]]
printf 'restrict,from="%s",command="/usr/bin/python3 -IB /opt/phoenix-dist/distributed_transfer.py serve /srv/phoenix-dist-export/outbox" %s %s\n' \
    "$RESEARCH_EGRESS_IP" "$kind" "$key" |
    sudo install -m 0644 -o root -g root /dev/stdin /var/lib/phoenix-export-reader/.ssh/authorized_keys
printf 'COLLECTOR_JOURNAL=%s\nCOLLECTOR_GENERATION=%s\nCOLLECTOR_AFTER=%s\n' \
    "$COLLECTOR_JOURNAL" "$COLLECTOR_GENERATION" "$COLLECTOR_AFTER" |
    sudo install -m 0644 -o root -g root /dev/stdin /etc/phoenix-dist-export/source.env

units=/opt/phoenix-dist/deploy/phoenix/distributed
sudo install -m 0644 "$units"/phoenix-dist-export.{service,timer} /etc/systemd/system/
sudo systemd-analyze verify /etc/systemd/system/phoenix-dist-export.{service,timer}
sudo systemctl daemon-reload
sudo systemctl enable --now phoenix-dist-export.timer
sudo systemctl start phoenix-dist-export.service
sudo journalctl -u phoenix-dist-export.service -n 12 --no-pager
systemctl is-active phoenix-market-data.service
~~~

OpenSSH uses the host's existing authorized-key policy and normal host keys. The forced reader has no login key for other commands, forwarding, interactive sessions or access to the private collector directory. Verify the existing SSH allowlist admits this dedicated account from Server 2 only. Include any locally customized collector credential path in the export unit's `InaccessiblePaths` before starting it. The exporter runs offline even if a path is misconfigured. The collector unit, credentials and inbox remain outside these commands.

## Server 2, finish approval and start the services

Install the reviewed known-hosts file with a line matching `COLLECTOR_HOST`. Use the pinned collector host key from independent custody, including its fingerprint, before connecting.

~~~bash
set -euo pipefail
[[ "${COLLECTOR_HOST:?reviewed collector DNS name or numeric address}" =~ ^[A-Za-z0-9.:-]+$ ]]
ssh-keygen -lf "${COLLECTOR_KNOWN_HOSTS:?independently verified known-hosts file}"
[[ "${DEVELOPMENT_SHA256:?independently held development digest}" =~ ^[a-f0-9]{64}$ ]]
test "$(sha256sum < "${DEVELOPMENT_FILE:?reviewed declaration}" | cut -d ' ' -f1)" = "$DEVELOPMENT_SHA256"
sudo install -o root -g phoenix-dist-fetch -m 0640 "$COLLECTOR_KNOWN_HOSTS" /etc/phoenix-dist-transfer/known_hosts
sudo install -o root -g phoenix-dist-inbox -m 0640 "$DEVELOPMENT_FILE" /etc/phoenix-dist-approvals/development.json
cat <<CONFIG | sudo install -o root -g phoenix-dist-fetch -m 0640 /dev/stdin /etc/phoenix-dist-transfer/ssh_config
Host phoenix-collector-export
  HostName $COLLECTOR_HOST
  User phoenix-export-reader
  IdentityFile /var/lib/phoenix-dist-fetch/transfer
  IdentitiesOnly yes
  IdentityAgent none
  UserKnownHostsFile /etc/phoenix-dist-transfer/known_hosts
  GlobalKnownHostsFile /dev/null
  StrictHostKeyChecking yes
  BatchMode yes
  PasswordAuthentication no
  RequestTTY no
  ClearAllForwardings yes
  ConnectTimeout 8
CONFIG
fetch_uid="$(id -u phoenix-dist-fetch)"
printf 'DIST_PYTHON=%s\nFETCH_OWNER=%s\nDEVELOPMENT_SHA256=%s\nPHOENIX_DIST_REPLAY_ARGS=\n' \
    "${PINNED_PYTHON:?same absolute verified interpreter}" "$fetch_uid" "$DEVELOPMENT_SHA256" |
    sudo install -m 0640 -o root -g phoenix-dist /dev/stdin /etc/phoenix-dist-research/runtime.env
py="$PINNED_PYTHON"
state=/srv/phoenix-dist/research/research.sqlite
sudo -u phoenix-dist -g phoenix-dist-inbox "$py" -B /opt/phoenix-dist/distributed_research.py init "$state" \
    --spool /srv/phoenix-dist/inbox --spool-owner "$fetch_uid" --approvals /etc/phoenix-dist-approvals \
    --development-sha256 "$DEVELOPMENT_SHA256"

units=/opt/phoenix-dist/deploy/phoenix/distributed
sudo install -m 0644 "$units"/phoenix-dist-fetch.{service,timer} "$units"/phoenix-dist-research.service /etc/systemd/system/
sudo systemd-analyze verify /etc/systemd/system/phoenix-dist-fetch.{service,timer} /etc/systemd/system/phoenix-dist-research.service
sudo systemctl daemon-reload
sudo systemctl enable --now phoenix-dist-fetch.timer phoenix-dist-research.service
sudo systemctl start phoenix-dist-fetch.service
sudo -u phoenix-dist "$py" -B /opt/phoenix-dist/distributed_research.py status "$state"
~~~

Install successive, externally verified pins from the independently approved directory. An unchanged, previously installed pin is a no-op. If a previously installed file differs, stop and review its source before any replacement. Example for page one, where the input already contains the reviewed digest:

~~~bash
pin_file="${FIRST_APPROVED_PAGE_PIN_FILE:?file from the independent reviewer}"
pin="$(cat "$pin_file")"
[[ "$pin" =~ ^[a-f0-9]{64}$ ]]
target=/etc/phoenix-dist-approvals/0000000000000001.sha256
if sudo test -e "$target"; then
    test "$(sudo cat "$target")" = "$pin"
else
    printf '%s\n' "$pin" | sudo install -o root -g phoenix-dist-inbox -m 0640 /dev/stdin "$target"
fi
~~~

Supply future page pins under their sequence filenames. To revise the development window, install only a new independently reviewed declaration and its digest while the V2.2 researcher is stopped. Keep the source, generation and starting offset identical, retain the previous declaration, then restart only `phoenix-dist-research.service`.

To use retained-quote replay, provision a separate existing v1 quote catalog, original source receipts, hashes and approved partitions from the quote custodian. Its dependency dates must already be admitted for development in the distributed ledger. Add `PHOENIX_DIST_REPLAY_ARGS=--replay-catalog /etc/phoenix-dist-approvals/quote/catalog.json --replay-sha256 <independent catalog SHA-256>` to the root-controlled runtime file and restart **only** the V2.2 researcher. Keep quote files read-only for research. Synthetic tape configurations are refused in this service. The managed supervisor/replay deployment is unaffected. [Replay contract](../../../coordination/V2_1_REPLAY.md)

## Check progress and restore

~~~bash
sudo systemctl status phoenix-dist-research.service --no-pager
sudo systemctl list-timers 'phoenix-dist-*'
sudo journalctl -u phoenix-dist-research.service -u phoenix-dist-fetch.service --since '30 minutes ago' --no-pager
sudo -u phoenix-dist "${PINNED_PYTHON:?absolute verified interpreter}" -B /opt/phoenix-dist/distributed_research.py \
    status /srv/phoenix-dist/research/research.sqlite
sudo ls -l /srv/phoenix-dist/research/reports
~~~

A missing SHA approval, unavailable page, incomplete XNYS cohort, unapproved development day or insufficient SPY warm-up is visible in status. The director requires 301 scheduled SPY intervals to certify a regime. An early-close session contributes fewer intervals. A protection or data gap breaks the window. Already admitted work remains research-only through nights and weekends. The same completed input earns no additional jobs or budget, and pending jobs retain the existing retry and expiry rules. Daily UTF-8 text digests use the prior completed UTC day. They backfill after a restart and label resource-related deferral.

The 945 MiB host uses a 256 MiB hard cgroup cap and 160 MiB soft limit for research, single-thread numerical libraries, 35% CPU quota, no swap and 384 MiB address space. Intake pauses below 256 MiB host availability or 64 MiB finite cgroup headroom. Host memory must recover to at least 384 MiB for five minutes. The existing research budget is shared by both engines. The research and replay stores each stop before their 128 MiB guard and preserve existing bytes. Export and fetch each have a 64 MiB service limit and independent 512 MiB spool guard. The collector's original journal cap and retention are unchanged. Monitor disk and the original collector. Archival rotation or a collector generation change requires independently held original coverage, a new namespace and a reviewed cursor handoff. No component automatically prunes its receipt evidence or unblocks an unapproved head.

For a backup or restore drill, stop only the V2.2 research service and the V2.2 fetch timer, and wait for the last fetch service to exit. Preserve the research SQLite file, separate experience journal when present, immutable staged pages, per-page pins, generation and cursor, reports, their checkpoint, current and older policy/quote artifacts, and source custody records. Use `python -m sqlite_snapshot backup SOURCE VACANT_COPY` for each SQLite file at this same stopped research boundary. Seal the copy inventory and hashes outside the writable research directory. Verify restored bytes in a separate V2.2 state directory and inspect `status` before running. Keep both original and restored evidence. A missing page below a committed cursor is an archive coverage incident, never permission to synthesize new receipt bytes. The original capture-only daemon must stay running during this drill. Consult the installed collector's own approved retention runbook separately.

## Offline verification

~~~sh
python offline_suite.py test_distributed_research test_market_data_collector test_equity_intake \
  test_replay_scheduler test_adaptive_research
~~~

These tests use disposable source and research stores. They exercise a capture-only transfer, packet re-decoding, restart, correction and partition refusal, one unchanged weekend cycle, actual director/replay calls, and memory-pressure reports. The existing 13-checkpoint server benchmark is outside this verification. Installed Oracle behavior, independent receipt approvals and market efficacy need their own evidence.
