# Offline private-store recovery

Use this procedure only on a reviewed release with the private role paths and on a separately authorized machine. For an acceptance drill, use a disposable Ubuntu 24.04 VM, a synthetic paper account identity and synthetic recorded facts. Keep broker egress denied and use no API keys. Do not run on Oracle as part of development verification.

## Authority and prerequisites

Freeze all writers, including standalone research and maintenance commands and prior service versions. Confirm no unguarded writer remains. Managed services hold a shared recovery lease for their lifetime. Recovery needs that lease exclusively. Before choosing a snapshot, `begin` disables admission and binds the current canonical file identities; `seal-terminal` takes the one terminal seal for that attempt from those surviving files. Capture it only after the last authoritative commit and preserve the pin through a trusted independent path. A historical backup's own checksum or generation is insufficient. If surviving complete authority is missing, leave the gate blocked. Agent 4's ordered suffix verifier is available for a future authenticated journal adapter, but this procedure does not import events from arbitrary journal files.

The four SQLite stores are the supervisor's private operational ledger, the research ledger, its bound learning sidecar and Agent 2's host account fence registry. The supervisor's approved evidence is copied by file digest and verified certificate identity. The transfer mailboxes retain published packets and acknowledgments matched byte-for-byte to committed outboxes and inbox receipts. Durable transfer facts in both SQLite stores remain part of the immutable experiment inventory. Keys are held separately and never archived. Authority locks and runtime telemetry are recreated locally and do not supply ledger facts. The manifest covers the four schema shapes, bound store IDs, learning receipts/checkpoint, experiment record digests, order/fill/fee coverage, activation fences and host generation. Every copy uses SQLite's backup API and validates physical integrity. Capturing the set with stopped writers supplies the cross-store boundary. An unresolved host registry pending generation blocks sealing.

Require a reviewed compatibility inventory made from the **target release's** independently initialized compatible fixture and its toolchain. `inventory` prints the shape map from a complete, bound set. Compare and approve it separately before installing it under `/etc/phoenix/compatibility/<FULL_SHA>.json` as a root-owned file. Never derive an allowlist from the suspicious restore. Repeat independently for both forward and rollback revisions. Version numbers alone miss schema differences within the same SQLite user version. The earlier archive must retain its immutable learning events, rule definitions, observations, quote polls, note replay identities, and frozen trial inputs in the terminal set. A later terminal seal can carry legitimate trial-state changes and campaign rollover while preserving that history.

## Offline cutover

In the following commands, set the uppercase values to the reviewed inputs. The backup must be format 2. Older paired backups can still be inspected with the legacy tool, and need independent private-store migration evidence before they can participate in a cutover.

```bash
set -euo pipefail
cd /opt/phoenix/current
python=/opt/phoenix/current/venv/bin/python
supervisor=/var/lib/phoenix/authorization/operational.sqlite
research=/var/lib/phoenix/research/research.sqlite
host_registry=/var/lib/phoenix-paper-supervisor/accounts.sqlite
stores=("$supervisor" "$research" "$host_registry")

release=REPLACE_WITH_FULL_SHA
backup=REPLACE_WITH_ABSOLUTE_STALE_BUNDLE_PATH
fixture_account=REPLACE_WITH_ALREADY_BOUND_DISPOSABLE_ACCOUNT_ID
expected="/etc/phoenix/compatibility/$release.json"

sudo systemctl stop phoenix-backup.timer phoenix-monitor.timer phoenix-backup.service phoenix-monitor.service \
    phoenix-dashboard.service phoenix-research.service phoenix-supervise.service
sudo "$python" -m recovery_cutover begin "${stores[@]}"
session=$(sudo mktemp -d /var/backups/phoenix/cutover.XXXXXXXX)
terminal_pin=$(sudo "$python" -m recovery_cutover seal-terminal "${stores[@]}" "$session/terminal" "$release")
sudo "$python" -m recovery_cutover restore-isolated "$backup" "$session/earlier-readable"
sudo "$python" -m recovery_cutover prepare "$session/earlier-readable" "$session/terminal" \
    "$session/reconciled" "$expected" --pin "$terminal_pin"
```

Stop here if any command fails. Confirm the terminal pin came from the frozen canonical source, the manifests match their reviewed schema inventory, and every earlier immutable record still matches. The blocked phase stays in force even if the process stops here. Preserve the entire original directories, including WAL, SHM, approved evidence, and earlier migration backups. The commands below assume the production locations are the exact disposable paths established above, and move data only after prepare has succeeded.

```bash
sudo install -m 0700 -d "$session/originals"
archive_device=$(sudo stat -c %d "$session/originals")
for directory in /var/lib/phoenix/authorization /var/lib/phoenix/research /var/lib/phoenix/transfer /var/lib/phoenix-paper-supervisor; do
    test "$(sudo stat -c %d "$directory")" = "$archive_device"
done
sudo mv -T /var/lib/phoenix/authorization "$session/originals/authorization"
sudo mv -T /var/lib/phoenix/research "$session/originals/research"
sudo mv -T /var/lib/phoenix-paper-supervisor "$session/originals/host-fence"
sudo mv -T /var/lib/phoenix/transfer "$session/originals/transfer"
sudo bash /opt/phoenix/current/deploy/phoenix/private-layout.sh
sudo "$python" -m recovery_cutover install "${stores[@]}" "$expected"
sudo -u phoenix-supervisor env PHOENIX_PAPER_ACCOUNT_ID="$fixture_account" \
    "$python" -m recovery_cutover advance-fence "$supervisor"
sudo "$python" -m recovery_cutover finish "${stores[@]}" "$expected"
```

An interrupted install can repeat against the same verified staging directory and exact already placed files after reconciling any partial archives. The installer refuses to overwrite a different destination or follow database aliases. An interrupted Agent 2 fence advance resumes its own pending generation. A duplicate completed advance reuses the committed result. `finish` compares the live state against the authenticated staged state, allowing only the single required host/ledger generation advance. It permits ordinary service startup only after matching installed file identities have been recorded. Keep the original, isolated earlier restore, terminal archive and reconciled copy. Use a fresh attempt and fresh terminal seal for a second cutover. Never reuse an old ready record or truncate a budget, consumption receipt or replay fence. The reinstalled mailboxes retain old-generation bytes for recovery evidence. Native receivers must reject them under the successor binding. Reissue unsettled committed facts through an authorized new channel with their original stable fact IDs and keep acknowledgments idempotent.

No takeover procedure is provided for missing or unauthenticated authority. Keep holds in effect and obtain independent evidence. Direct database edits or copies into canonical locations bypass the managed procedure and invalidate the acceptance evidence.
