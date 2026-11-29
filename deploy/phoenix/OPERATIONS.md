# Final operations procedure

The installed root controller uses independent inventories for every source and target revision. Ubuntu runtime and rollback remain release gates. Use the commands below only on an authorized disposable host with the prerequisites in the [Ubuntu acceptance procedure](UBUNTU_ACCEPTANCE.md). Keep network egress to brokers denied and use synthetic stores and account identities.

## First installation and legacy layout

Stage the exact revision and install units using `phoenix-control`. Installation creates private paths and an empty recovery lease. The writer units refuse to initialize without a ready cutover receipt. Start them only after the procedures below.

1. Inventory existing shared or private layouts, external archives, previous fence registries and account bindings before provisioning. Existing state requires reconciliation. Do not use first-install initialization to bypass an older incomplete restore or to reset any sequence, account history, holdout, budget or activation.
2. For a truly new disposable acceptance fixture, initialize a supervisor store and research store under an isolated temporary directory using `paper_store.init(path, role=...)`. Use the application's tested research learning initializer to create the bound sidecar. Retain these inputs and independently obtain the target release's compatible schema inventory. Install the fixture SQLite bytes only into vacant role locations with each owner's permissions. The initial fake account binding must be established via Agent 2's `SupervisorFence` for the final canonical path during maintenance. Do not use a scratch-path host registry at the final path. The stopped [cutover procedure](RESTORE_CUTOVER.md) then seals this known terminal fixture, copies, verifies and advances the native fence. The default missing status leaves all writer services blocked during setup.
3. For a legacy shared layout, stop all old writers, keep the original directory and SQLite sidecars together and use `python -m backup_sets backup DATABASE ARCHIVES STATUS_FILE` from the reviewed legacy revision. Verify the isolated restore through that revision with all consumed records present. Migrate copies only. Use Agent 2's release migration for schema validation and separately review the split of research history and supervisor authority. Preserve established IDs and record which private store owns every protected fact. Research must receive no supervisor credentials, live account authority or consumed activation fences. There is no automatic legacy split. With no independently accepted split inventory and terminal coverage, leave the legacy files retained and the new gate closed. Only archive the old canonical paths after approval and complete the private-store cutover using the runbook.

### New synthetic fixture commands

Use only after staging, installing units, verifying they are stopped and confirming the VM has never owned a Phoenix account. Service configuration and broker egress must remain disabled or isolated. Repeat this setup only on a fresh disposable VM.

```bash
set -euo pipefail
cd /opt/phoenix/current
python=/opt/phoenix/current/venv/bin/python
for path in /var/lib/phoenix/state /var/lib/phoenix/authorization/operational.sqlite \
    /var/lib/phoenix/research/research.sqlite /var/lib/phoenix/research/learning_loop.sqlite \
    /var/lib/phoenix-paper-supervisor/accounts.sqlite /var/lib/phoenix/recovery/status.json; do
    sudo test ! -e "$path"
done
scratch=$(sudo mktemp -d /var/tmp/phoenix-new.XXXXXXXX)
sudo env -i PATH=/usr/bin:/bin PYTHON_DOTENV_DISABLED=1 "$python" - "$scratch" <<'PYTHON'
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
sudo -u phoenix-supervisor "$python" - <<'PYTHON'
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
```

The installed writer gate remains closed after these commands. Begin and seal the new disposable fixture through the [cutover procedure](RESTORE_CUTOVER.md). For this first-install drill alone, use the newly sealed complete fixture as the earlier archive too. Use the same synthetic account ID when advancing the fence. Independently approve schema inventories before selecting either release. Keep the scratch input for review.

## Transfer provisioning

The four canonical mailboxes live under `/var/lib/phoenix/transfer`. Research owns `decisions` and `execution-acks`. The supervisor owns `execution-facts` and `decision-acks`. Only the `phoenix-transfer` role group can traverse the parent and read ready packets. Each service can write only its own mailboxes. Dashboard users are outside that group. The backup gets read-only mount access. The peer cannot rewrite an acknowledged filename or install an approval artifact.

When authorized, provision two JSON files owned by root and mode `0600` under `/etc/phoenix/transfer`. Use distinct keys of at least 32 bytes, encoded as hex and retained by the authorized provisioner. The stock units leave transfer callbacks dormant until the operator adds these drop-ins. Set only the credential path in the environment. Keep the keys in the credential files.

```ini
# /etc/systemd/system/phoenix-supervise.service.d/20-transfer.conf
[Service]
LoadCredential=transfer.json:/etc/phoenix/transfer/supervisor.json
Environment=PHOENIX_TRANSFER_CONFIG=%d/transfer.json
```

```ini
# /etc/systemd/system/phoenix-research.service.d/20-transfer.conf
[Service]
LoadCredential=transfer.json:/etc/phoenix/transfer/research.json
Environment=PHOENIX_RESEARCH_TRANSFER_CONFIG=%d/transfer.json
```

The supervisor file has `research_store`, `decision_key`, `execution_key`, `decision_in`, `decision_ack_out`, `execution_out`, and `execution_ack_in`. The worker derives its own store ID, account, policy and generations under the actual fence. The research file has `decisions` and `execution`, each with `kind`, `source`, `destination`, `account`, `policy`, `owner_generation`, `recovery_generation`, and the directional `key`. Its other fields are `decision_out`, `decision_ack_in`, `execution_in`, and `execution_ack_out`. The pair must be reciprocal and share the exact account hash, policy digest and admitted generations. Use the canonical paths in this table.

| Publication | Supervisor field | Research field |
|---|---|---|
| `/var/lib/phoenix/transfer/decisions` | `decision_in` | `decision_out` |
| `/var/lib/phoenix/transfer/decision-acks` | `decision_ack_out` | `decision_ack_in` |
| `/var/lib/phoenix/transfer/execution-facts` | `execution_out` | `execution_in` |
| `/var/lib/phoenix/transfer/execution-acks` | `execution_ack_in` | `execution_ack_out` |

Use `systemctl daemon-reload` after editing drop-ins. During authorized first provisioning or generation change, leave the research transfer consumer disabled until an operator verifies the supervisor channel's account, live owner, recovery generation and policy against the intended binding. A supervisor restart can advance its owner generation. Reconcile pending receipts before reissuing under the new binding. Keep the supervisor's read-only reconciliation active. Automated installed generation re-provisioning requires separate joint review.

The actual `transfer_service` callbacks publish with native mode `0640`. Receivers authenticate the channel and commit a local durable receipt before publishing an acknowledgment. A backup captures committed outboxes regardless of publication interruption and verifies published bytes against the committed receipt. The backup ignores native temporary filenames and never archives credential files.

Check transfer-directory growth before backup. The archive limits the combined packet inventory to 8 MiB to fit the backup unit's memory limit. A larger inventory defers the backup. Retain published files until acknowledgment and independently verified terminal coverage, then archive eligible files under the reviewed retention procedure. Reissue unsettled facts after a generation change using their original stable fact identities and new trusted bindings.

## Scheduled snapshots and transport

The backup timer uses a shared recovery lease. It does not stop any managed worker. Independent SQLite observer handles must see the same `data_version` across the common read-pin interval. WAL readers can retain the snapshot while copying, so ordinary writers can continue. A small rollback-journal store uses a 250 ms shared pin budget and an 8 MiB database-page cap. A changed observer version, file identity, approval inventory or unresolved binding defers publication. A larger rollback-journal store must use an independently approved WAL upgrade or the stopped procedure. The temporary archive is private and the final directory appears only after schema, binding, digest and SQLite checks. A scheduled archive does not serve as the authoritative terminal seal required for cutover.

Following a successful capture, the timer retains hourly archives for 25 hours plus the newest archive for each of seven observed days and four observed ISO weeks. It expires only format 2 archives marked with an online boundary. Keep stopped terminal, migrated and incident archives under their separately approved retention plan. Remote retention remains separately administered at the authorized destination.

Compare a backup's independently retained manifest SHA with the operator's trust record. Transfer is separate from the local root backup service. The encrypted remote and its configuration are operator-provisioned. Keep the crypt credentials and trusted pin separate from the remote archive. Use an admitted `rclone crypt` remote over authenticated, TLS-protected storage. The adapter rejects extra archive files and aliases, performs immutable upload and read-back, and checks the independently supplied pin again before an isolated restore.

```bash
python -m recovery_transport "$remote" --config "$private_rclone_config" --pin "$trusted_pin" send "$archive"
python -m recovery_transport "$remote" --config "$private_rclone_config" --pin "$trusted_pin" fetch \
    "$archive_name" "$isolated_restore"
```

The fetched backup supplies integrity evidence at its recorded boundary. It supplies no startup authorization. With no complete stopped authority, an externally reviewed, authenticated ordered journal and replay implementation would be required before admitting any writes. Leave the gate closed while that evidence is missing.

## Installed soak

The component harness supports `--smoke` only. On a confirmed persistent, disposable Ubuntu runner, verify the installed lifecycle and pin the final clean source and effective unit configurations before any elapsed test. The installed soak needs a healthy offline fixture, real active supervisors and research, scheduled online backups and functioning monitor output. It does not send external alerts or trigger faults itself. Run only the preapproved fault schedule in an authorized flat synthetic fixture, never while supervision protects real exposure.

From the clean checkout at the installed SHA, build the approval record outside the checkout. Record hashes for exactly these seven names in `unit_sha256`, using `systemctl cat UNIT | sha256sum`.

```text
phoenix-supervise.service
phoenix-research.service
phoenix-dashboard.service
phoenix-backup.service
phoenix-backup.timer
phoenix-monitor.service
phoenix-monitor.timer
```

Set the record's `revision` to the exact full candidate SHA, `offline_disposable_fixture` to true, and `fault_windows` to a mapping of unique names to nonoverlapping `[start_seconds, end_seconds]` pairs within the 48-hour interval. Use windows no longer than 120 seconds. Independently approve, preserve and supply the exact SHA-256 of this record.

Include a `configuration_sha256` map with each canonical file below as a key. Hash the file bytes or set its value to `null` if the fixture does not use the file and it is absent. Do not publish the approval record or credential digests. Run the collector as the authorized operator who can read the fixture configuration and archives. Custom external fixture inputs require review and must be included in the pinned approval before qualification.

```text
/opt/phoenix/current/revision.env
/etc/phoenix/supervisor.env
/etc/phoenix/research-data.env
/etc/phoenix/dashboard.env
/etc/phoenix/monitor.env
/etc/phoenix/transfer/supervisor.json
/etc/phoenix/transfer/research.json
/etc/phoenix/compatibility/FULL_SHA.json
```

```bash
python installed_soak.py "$private_evidence_dir" --approval "$approved_json" --pin "$approval_sha"
```

Within each approved window the operator can inject the recorded disposable supervisor restart with `sudo systemctl kill --kill-whom=main --signal=SIGKILL phoenix-supervise.service`. Record the fault command and recoverable fixture state separately. The collector independently measures PID, restarts, cgroup limits, CPU, memory and health, verifies fresh backups through isolated restores, and records its own clock. Unauthorized degradation, changed source or configuration, or new recovery admission invalidates the interval. An interrupted run retaining the same approved inputs may resume in the same directory, but starts a fresh continuous 48-hour interval. Changed inputs require a new evidence directory. A verified negative or blocked run never earns elapsed qualification.
