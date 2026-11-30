# Recovery
Before a migration or restoration pause new exposure through the verified control and preserve supervision of every existing position. Confirm the actual database paths and ledger ownership. Investigate uncertain requests using their original client order ID and independently confirmed fills. A timeout or missing lookup is insufficient evidence for replay.

Create a unique destination outside the project checkout for each database. Run python sqlite_snapshot.py backup SOURCE NEW_SNAPSHOT for the operational store and its bound learning store. Record the time, revision, schema, store identity and receipt sequence for each. These snapshots are individually consistent; they occur at different instants. Keep the pair and verify watermark agreement.

Run python sqlite_snapshot.py restore SNAPSHOT NEW_PATH into isolated files. Verify integrity, receipt ownership, snapshots and all post-backup broker events before cutover. Keep old files. Compare confirmed events with the account and quarantine unexplained differences. Do not roll the ledger back over newer fills. Linux release restore time, hourly scheduling, encrypted off-host retention and outage alert delivery are outstanding.

## Legacy pair backups

For an existing legacy layout, the legacy command `python -m backup_sets backup DATABASE BACKUP_ROOT STATUS_FILE` captures a bound pair using the release revision from `PHOENIX_REVISION`. Each pair uses SQLite's backup API and checks integrity, foreign keys, checksums and receipt coverage before publication. Use the matching legacy revision when examining a legacy archive.

Recover a local set into a new, private directory with `python -m backup_sets restore SNAPSHOT NEW_DIRECTORY`. With a configured encrypted rclone remote and separately stored recovery key, use `python -m backup_sets restore-remote SNAPSHOT_NAME NEW_DIRECTORY`. The uploader downloads for comparison and publishes a verification marker after the check. Local retention keeps approximately 25 hours of hourly sets plus the latest daily sets across seven observed days and the latest weekly sets across four observed ISO weeks. After an observed remote restore and policy review, run `python -m backup_sets prune-remote` in the dedicated remote prefix. This intentionally deletes old, complete remote sets. Apply the policy from an authorized maintenance path. Keep access to the backup decryption material separate from the backup destination.

## Incident and rollback sequence

1. Record UTC detection time, release SHA, last successful reconciliation and learning receipt, service state, pending order uncertainty, dashboard status, backup age and a sanitized journal excerpt.
2. Preserve observation and any independently established position protection. For reconciliation or ownership incidents, record the original client order identities in the restricted incident record and halt entry eligibility. Never infer an order outcome from a timeout.
3. On disk or database incidents, preserve the original files. Restore a verified pair in isolation, compare schema, binding and checkpoints, then reconcile broker facts newer than the snapshot. A restore to the canonical production paths requires a separate authorized cutover.
4. Use `sudo phoenix-control rollback PREVIOUS_FULL_SHA` only with the Phoenix units already stopped, their position ownership and protection accounted for, and the current database compatible with the previous release. A pointer rollback keeps all current private stores. Reinstall the matching units before restarting. A schema disagreement requires a specific migration or recovery plan.
5. Record recovery time, recovered checkpoint, cause, owner and follow-up. Reverify reconciliation, learning, external alert delivery, and the latest scheduled backup before clearing the operational incident.

## Private-state authority

The final hourly timer makes format 2 archives of all private stores online at a validated common SQLite boundary. To recover protected writers, seal the stopped, surviving authority for the current attempt. Preserve terminal rows and file identities, pending activation, consumed certificates, signed approvals, outboxes, inboxes, applied facts and acknowledgments. Keep unresolved facts and their stable IDs. Reissue under a trusted successor binding. An older mailbox or verified archive supplies no permission to approve a certificate, reset a receipt or reopen protected writes. [Cutover](deploy/phoenix/RESTORE_CUTOVER.md) · [Online backups and encrypted transport](deploy/phoenix/OPERATIONS.md).

The format 2 archive also validates the published mailbox files against the committed outbox and inbox bytes. The successor stage preserves prior source facts and reissues unsettled ones under the newly admitted binding without a second research effect. Credential custody and a complete authenticated external terminal archive or journal remain separate from backup checksums. Use the [operator handover](deploy/phoenix/OPERATOR_HANDOVER.md) for the pinned restore procedure.

## Paper pilot observation and learning

Preserve the admitted supervisor/research identities, exact order and fill history, unsettled acknowledgements, risk latches and the original authority generation. A former supervisor must refuse both positive and failure-side state writes after a generation change. Reconcile an ambiguous send by its original client order ID. A timeout or unconfirmed 404 supplies no retry authority.

Retain collector journal, independently pinned copies and all pending publications. An unrelated journal cannot reuse a collector-bound inbox. Include confirmation catalogs, independent source evidence, paper facts, revocations, lot revisions, pending receipts and both mailbox sides when qualifying recovery. Managed replay stays held. No pilot writer or development permit is released. [Collector](handoffs/MARKET_DATA_COLLECTOR_V1.md) · [Paper learning](handoffs/PAPER_LEARNING_V1.md) · [Integration handover](handoffs/PAPER_PILOT_INTEGRATION_V1.md)

## Experimental paper profile

The separately authorized `PAPER_EXPERIMENTAL_V1` requires an admitted v3 recovery attempt at the exact running revision. The stopped archive covers original permits, consumed entry reservations, retained revocations, qualification and reviewer artifacts, feature sources and the matching quote receipt. Before admitting the surviving originals, verify all six schema maps, original file identities, transfer and collector publications, authoritative rows and the one-step host fence advance. Isolated replacement copies retain the closed gate. A restarted supervisor can drain a previously owned lot under current authority and cannot reuse an older permit for entry. See the [experimental authorization and operator procedure](coordination/EXPERIMENTAL_PAPER_AUTHORIZATION_V1.md).
