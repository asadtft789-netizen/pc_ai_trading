# Phoenix V2.4.2 owner-supervised historical research

**Release state: HOLD.** PR #48 exposes the source change but GitHub has no accessible review, review comments or discussion containing Agent 4’s audit. The recovered robustness report documents 100 holdout evaluations across 18 instruments. The available records still do not establish the original 44-instrument research calendar, all consumed holdouts or all protected partitions. This release blocks acquisition, normalization, registration and execution even if an owner key is installed. An audit closeout requires a reviewed code release. No configuration value bypasses that requirement. [PR #48](https://github.com/asadtft789-netizen/pc_ai_trading/pull/48) · [Development calendar decision](DEVELOPMENT_CALENDAR.md)

The tracked `example-hourly.sqlite` has SHA-256 `99761bdd1dc1c7994061de98d2707123cd6772cc359f80a4713cb02ba8b64194` and provides zero original experiment-registry records. The supplied December 4 collector identity covers AAPL, MSFT, NVDA, QQQ, SPY and TSLA receipts. The supplied sandbox inventory covers BTCUSDT and ETHUSDT. These sources leave the full set of instrument and date reservations unresolved. The robustness CSV is retained as partial exposure evidence. No candidate market archive was acquired for this release.

The owner profile has its own identity, `phoenix-owner-historical-research-v242`, and one canonical registry, `/var/lib/phoenix-history-sandbox/alpha-owner-v242.sqlite`. It binds the existing prospective registry by path, device and inode. Legacy historical acquisition and development registration and execution commands return HOLD. Their reports remain available. The V2.4 prospective evaluator follows its separate protocol. [Prospective protocol](ALPHA_RESEARCH.md)

## What the owner can do now

Use the installed Python under `/opt` and the pinned release folder. Use consistent interpreter and service environment for all commands. This wrapper uses the sandbox account, one existing worker lock, and the installed sandbox's CPU and memory limits.

```sh
STATE=/var/lib/phoenix-history-sandbox
owner_research() {
  sudo systemd-run --quiet --wait --pipe --collect --uid=phoenix-history \
    -p CPUQuota=25% -p MemoryHigh=128M -p MemoryMax=192M -p MemorySwapMax=0 \
    -p TasksMax=8 -p TimeoutStartSec=300 -p NoNewPrivileges=yes -p PrivateNetwork=yes \
    -p PrivateTmp=yes -p ProtectHome=yes -p ProtectSystem=strict -p "ReadWritePaths=$STATE" \
    -p 'InaccessiblePaths=-/srv -/etc/phoenix -/var/lib/phoenix -/var/lib/phoenix-future' \
    --setenv=PYTHONNOUSERSITE=1 --setenv=PYTHON_DOTENV_DISABLED=1 \
    /usr/bin/env "$PINNED_PYTHON" -B "$RELEASE_DIR/history_owner_research.py" "$@"
}
owner_research status
owner_research inventory "$STATE/recovery/original-experiment-registry.sqlite" > inventory.json
```

For `inventory`, provide all available closed, read-only original ledger exports as separate arguments. First reconcile each database's WAL using the original trusted export procedure. The importer checks original record hashes, preserves actual instrument/date mappings and role or consumption evidence, and reports uncertainty across sources. A complete recovery needs the records for all 44 instruments, their registered session calendars, reserved partitions and consumptions. A legacy development cutoff without its lower bound or market scope remains unresolved. Keep the original export files private.

### Establish the sole owner's identity

When ready to provision recovery records, have the host administrator mount an independently retained witness filesystem at `$STATE/external-checkpoints`. The mount must be a different filesystem from the sandbox state directory and allow the sandbox account to create the checkpoint files. Configure off-host retention to preserve checkpoint versions and independently keep the latest authenticated head digest. A second directory under the same filesystem does not meet this requirement. The restore procedure assumes the retained storage and owner copy are controlled outside the database rollback boundary.

Use a dedicated Ed25519 OpenSSH signing key under the owner's control. Keep the private signing key off Server 2. The root-controlled directory `/etc/phoenix-history-owner` should be `0750 root:phoenix-history`. Install these regular files as `0640 root:phoenix-history`.

- `owner-signers` contains one OpenSSH allowed signer line consisting of the chosen owner principal and that owner's authentic public key.
- `checkpoint.key` contains exactly 32 random bytes generated for this registry. For example, an administrator can use `umask 077; openssl rand -out checkpoint.key 32` on the server before installing the file. Give the sandbox account read access and keep an independent protected recovery copy. The witness HMAC authenticates the authorized service.
- `site.json` and `site.json.sig` pin the site. The seven fields are `profile`, `registry_id`, `owner`, `prospective_registry`, `prospective_identity`, `witness_directory`, and `witness_key_sha256`. Generate a unique 64-hex registry ID with `openssl rand -hex 32`. Obtain the device and inode as decimal integers with `stat -c '%d %i' "$ALPHA_REGISTRY"` and the key digest with `sha256sum checkpoint.key`. Use the real canonical prospective SQLite path as `prospective_registry` and its `[device,inode]` as `prospective_identity`. Use `/var/lib/phoenix-history-sandbox/external-checkpoints` as the witness directory.

Sign canonical JSON with sorted keys, compact separators, ASCII escapes, and one final newline. An existing draft can be canonicalized on the owner's machine as follows.

```sh
python -c 'import json,sys; print(json.dumps(json.load(sys.stdin),sort_keys=True,separators=(",",":"),allow_nan=False))' \
  < site-draft.json > site.json
ssh-keygen -Y sign -f "$OWNER_PRIVATE_KEY" \
  -n phoenix-owner-historical-research-v242-site site.json
```

Once the authentic site files, prospective registry and external mount exist, `owner_research provision` initializes the empty canonical registry and its first checkpoint. It preserves the old research memory. Copy the checkpoint digest from `owner_research status` to owner-retained storage. Provisioning does not authorize acquisition.

To retain a recovered inventory, use a signed envelope with `profile`, `registry_id`, `owner`, `decision: "authorize"`, `purpose: "record-exposure"` and `inventory` equal to the SHA-256 of the canonical inventory JSON **without** its trailing newline. Sign the canonical envelope with namespace `phoenix-owner-historical-research-v242-record-exposure`. Place the signed envelope and closed sources where the sandbox can read them, then record the exact input files.

```sh
owner_research record-exposure "$STATE/recovery/exposure.json" "$STATE/recovery/exposure.json.sig" \
  "$STATE/recovery/original-experiment-registry.sqlite"
owner_research status
```

An incomplete inventory can be retained while the profile is on HOLD. The inventory and owner signature are evidence of what was recovered. Resolving the hold later requires the reviewed Agent 4 audit closeout, complete compatible exposure records and the owner's signed release tied to both digests.

## The two gates after a reviewed release clears HOLD

1. **Acquisition authorization.** Use the existing `history_archive.py draft` to prepare the exact settled bar-only plan. Use the genuine owner principal in its inherited `rights_reviewer` field. Inspect source terms, your actual rights, exclusions and the device and inode pin in the site record. The owner signs a canonical envelope with the common fields `profile`, `registry_id`, `owner`, `decision: "authorize"`, and also `purpose: "acquire"` and `plan`. Use namespace `phoenix-owner-historical-research-v242-acquire`. The command is `history_owner_research.py acquire AUTH AUTH.sig RIGHTS_EVIDENCE`. Keep the resource and filesystem controls in the wrapper and omit `PrivateNetwork=yes` for this one invocation. The program writes an authenticated reservation before any provider fetch. A retry uses the exact signed authorization and reuses a completed source directory. A differently signed overlapping calendar is refused.
2. **Receipt and campaign authorization.** Run `owner_research normalize ACQUISITION_ID`. Inspect the source checksums, actual missing bars, archive coverage and timing limits of the retained `owner-custody/ACQUISITION_ID/normalized/review.json`. The owner signs another canonical envelope with the same common fields, `purpose: "register"`, the `acquisition` identity, the exact `review` object, and the requested integer `budget` and `family`. Use namespace `phoenix-owner-historical-research-v242-register`. Run `owner_research register AUTH AUTH.sig`. Registration verifies the packet and coverage again, uses the fixed registry, and atomically binds the data to at most 10,000 hypotheses and at most 32 finalists. Both decisions are labelled `owner_authorized`. Independent review is available only through the separate prospective protocol.

Use `owner_research report CAMPAIGN_ID` after an authorized campaign has been registered. It reports frozen provenance and runtime, the search stop, negative and inconclusive outcomes, and the planning context. The existing timer advances one bounded unit per tick with one heavy worker. Development outcomes carry no promotion authority.

## Comparisons, cumulative memory and restore

The assessment keeps the existing risk gate and 0, 20 and 40 bps simulated round-trip costs. It tests candidate loss against the training-only unconditional forecast on the same selected clocks. It tests stressed excess returns against cash, equal-weight spot exposure at the same entry clocks and holding window, and a causal positive-momentum rule. The economic comparisons use a fixed target exposure proxy. The unchanged cash simulator separately measures sized positions, marked drawdown, costs and capital preservation. Four comparisons per possible finalist share the preregistered correction. Missing selected targets or inadequate statistical support result in an inconclusive assessment. Historical exchange-close timing is an approximation, so the report stays exploratory.

Same-calendar duplicates are excluded. Later campaigns inherit earlier disjoint fit and screen receipts only. Each cohort contributes at most one bounded priority score per mechanism. Assessment outcomes stay in the report and cannot alter those scores. The exact runtime, source provenance, hypotheses, attempts, forecasts and comparisons are retained in the registry.

For a backup, retain a SQLite-consistent snapshot and the matching witness head. Use the latest head digest already retained independently before considering restoration. A valid HMAC alone cannot demonstrate freshness. Restore verification reads a candidate and leaves the installation untouched.

```sh
owner_research verify-restore "$STATE/recovery/candidate.sqlite" "$OWNER_RETAINED_LATEST_HEAD"
```

A stale candidate, changed SQLite schema or data, broken witness chain, missing file or unfinished transaction intent keeps the system on HOLD. Keep the original database and witness for diagnosis. If a crash left an unfinished intent, this release provides detection but no automatic reconciliation. A different or restored prospective SQLite inode also requires adjudication before operations can resume.

The December campaign, F16, release allowlist and broker controls remain outside this research service.
