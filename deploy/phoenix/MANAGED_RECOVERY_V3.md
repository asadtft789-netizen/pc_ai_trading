# Stopped managed recovery rehearsal

`phoenix-managed-recovery/v3` seals all six stores at a stopped authority boundary and restores verified bytes to a vacant directory. This format is available for review and disposable rehearsal. Preserve the installed managed replay guards. Installing a v3 successor and advancing the account fence require the execution owner’s reviewed compatibility, producer restart and account reconciliation procedures. The v2 tools retain their existing contract. A v3 archive cannot pass v2 installation or admission.

## Prepare the rehearsal

1. Pin this source revision, requirements, role configuration, producer and consumer schemas, independently derived artifact inventory and separate restore destination. Record the authority generation and digests for both forward and rollback compatibility review. Use isolated service state with approved fixture accounts and keys. Keep the parallel experiment lab’s archives separate.
2. Collect retained artifacts from their approved custodians. Put each file in an operator-owned private directory under its lowercase SHA-256 filename. Use distinct hashes for each artifact rather than embedding credentials or an rclone configuration. Keep old approval and revocation manifests with the original independently retained venue receipts. Include every replay catalog referenced by the queue, every tape and original source referenced by those catalogs, and the applicable collector calendars. Include prior collector journals when publication history has been pruned. They must preserve the original collector binding and payloads for the missing prefix. The archive currently refuses more than 512 external files, 96 MiB per file, 512 MiB combined, or more than 120,000 collector sequences. Obtain a reviewed retention/format change before exceeding these bounds.
3. Use the existing stopped [recovery procedure](RESTORE_CUTOVER.md) to establish a safe boundary. Halt managed producers, consumers, scheduled backup/monitor work and the collector in the disposable drill. An installed rehearsal requires an approved maintenance window, supervisory protection/reconciliation and accounted-for orders and positions. Leave legacy services outside the rehearsal. The seal acquires the existing exclusive recovery lease and both private and inbox collector writer locks. Store all file paths under the operator’s control, on paths without aliases. Preserve journals and original store file identities.

Use a reviewed checkout and pinned interpreter. Substitute absolute paths inside the disposable environment. `control` is the rehearsal's existing recovery control directory. The six files are operational supervisor, research, learning sidecar, account registry, experience journal and collector journal. The learning and replay filenames derive from the research path. `inbox` identifies the collector-owned publication directory. `terminal`, `received` and `isolated` are vacant destinations within independent owner-private parent directories.

```bash
test "$(git rev-parse HEAD)" = "$approved_sha"
test -z "$(git status --porcelain --untracked-files=all)"
attempt=$("$py" -m managed_recovery --control "$control" begin \
  "$supervisor" "$research" "$registry" "$collector")
printf '%s\n' "$attempt"
```

Have the independent reviewer bind the exact attempt and revision in a plan with this JSON shape. Each artifact key is the full digest of its retained original bytes. The supported types are `collector_calendar`, `collector_history`, `replay_catalog`, `replay_tape`, `replay_source`, `paper_confirmation`, `paper_source`, `permit` and `policy`. Permit and policy entries pin exact approval bytes. Their presence conveys no dispatch authority. Pass the plan’s digest through a separate trusted channel.

```json
{
  "format": "phoenix-managed-evidence/v1",
  "attempt": "<32 lowercase hex characters>",
  "revision": "<40 lowercase hex characters>",
  "artifacts": {"<64 lowercase hex characters>": "collector_calendar"}
}
```

```bash
terminal_pin=$("$py" -m managed_recovery --control "$control" seal \
  "$supervisor" "$research" "$registry" "$collector" \
  "$inbox" "$artifacts" "$independent_plan" "$terminal" --plan-pin "$plan_pin")
"$py" -m managed_recovery verify "$terminal" --pin "$terminal_pin"
```

Retain the terminal pin, attempt, revision and independently observed account reconciliation separately from the archive and storage credentials. This point captures the terminal authority available from the surviving stopped stores. An integrity check or matching generation alone cannot replace the terminal pin. Later authoritative writes require a newly reconciled boundary. Partial or lost original coverage requires separately authenticated complete coverage and reviewed replay, including account reconciliation and persistent latches. Keep admission closed if any part is missing.

## Transport and verify isolation

With an existing authorized destination, use a private `0600` rclone configuration and a `crypt` remote over the independently authorized storage endpoint. The upload verifies a download and only then adds the completion receipt. Store pins out of band. Use a separate destination for received bytes and a separate vacant path for the rehearsal restore.

```bash
"$py" -m managed_recovery_transport "$crypt_remote" --config "$private_config" \
  --pin "$terminal_pin" send "$terminal"
"$py" -m managed_recovery_transport "$crypt_remote" --config "$private_config" \
  --pin "$terminal_pin" fetch "$(basename "$terminal")" "$received"
"$py" -m managed_recovery --control "$control" restore-isolated \
  "$received" "$isolated" --pin "$terminal_pin"
```

When remote storage is unavailable, use the sealed archive directly as the `restore-isolated` input for a local exercise and record the location of that copy. Keep the surviving state and successful archive separate. An interrupted seal or restore can leave a private orphan copy or an empty reserved destination. Preserve it for inspection and use a fresh vacant path after confirming the current attempt. A prior terminal archive may still verify for evidence. The isolated restore command rejects it once the current attempt differs. A successful restore leaves the installed gate blocked and all writer identities unchanged. Review the schemas, bindings, immutable histories, accepted replay prefixes, risk latches and mailbox receipts before any subsequent authority change.

## Experimental paper successor

The reviewed successor adds `prepare-surviving` and `finish-surviving` around the existing supervisor-only host-fence advance. These commands bind all six original file identities, exact rows, collector and transfer publications, approval sources and compatible forward/rollback schema fingerprints. Isolated replacement restores stay closed. Archive plans additionally support `experimental_feature` and `experimental_source`. Include the original permit, qualification, reviewer and revocation bytes as `permit` or `policy` as appropriate. Keep historical quote journals covering every persisted order witness. Follow the [exact experimental admission commands](../../coordination/EXPERIMENTAL_PAPER_AUTHORIZATION_V1.md#operator-sequence).
