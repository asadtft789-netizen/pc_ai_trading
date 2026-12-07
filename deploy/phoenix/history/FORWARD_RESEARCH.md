# Forward-only exploratory research

This is the operator-authorized development path for fresh BTCUSDT and ETHUSDT five-minute spot bars. It uses the versioned forward ledger, a receipt watcher, a minute retry timer and the existing settled capital policy. The first settled four-hour path can enter development memory immediately. New candidates can be screened once sufficient earlier market clocks are available. Statistical validation still uses the separate independent prospective protocol, including its original calendar, sample and comparison requirements. The sandbox holds no broker authority.

## Calendar and custody

- The operator's recovered inventory reports 44 instruments and 299,081 cleaned rows. Inventory SHA-256 `6d6bf0f751bf586070c557706d4dce8763c2697866b179e4240d1931def33552`. The 2018–2019 proposals overlap BTC_USD, ETH_USD and other recorded instrument spans. Inventory bounds alone do not establish the original partitions or resolve the historical HOLD.
- A forward cohort spans 1–31 whole UTC days and starts no earlier than January 1, 2027 UTC (05:00 PKT). Register it before its start. Reserve each subsequent disjoint cohort ahead of time. The existing canonical prospective registry atomically excludes overlap in both directions. A forward reservation cannot run as a validation manifest. December 14–16 is outside this path.
- Use a licensed capture with original ingestion clocks for both symbols. Review the grant for automated collection, simulation, retention and reuse for subsequent development. Keep the actual grant, original provider artifacts and their hashes in source custody. No source is approved by this release. The research worker has no network access. The separate capture program has a review-gated HTTPS GET adapter.
- Use the signed V2.5.1 site profile and both checkpoint mounts. Store the authenticated freshness head on the external-checkpoints mount and its journal on the independent-checkpoints mount. Retain the freshness head outside the rollback and backup set for the database and journal. The forecast head must be durable and read back before the trusted host clock reaches entry. An interrupted preparation that never committed is marked aborted. A late retry cannot reuse its verification time.

## Shortest operator path after review

Use the reviewed release tree and existing pinned interpreter. The commands below are for the existing research service on Server 2. They assume its V2.5.1 site declaration is signed and the state, witness and canonical prospective registry are installed. Retain the delegated receipt private key on the approved capture side, and the owner private key in owner custody. Neither is required on Server 2.

1. Ask the checkpoint custodian to create `forward-development-v1` separately under the existing `external-checkpoints` and `independent-checkpoints` mounts, with service write access. Keep the two mounts independently retained. Create the new ledger only after re-audit. This revision preserves any `forward-v1.sqlite` in custody and refuses to provision over it. An existing v1 deployment needs explicit migration review. Install the delegated **public** key allowlist out of band as a root-owned, non-writable-by-service file at `/etc/phoenix-history-owner/forward-receipt-signers`. OpenSSH `allowed_signers` rows have the registered principal followed by its public key. The cohort pins the allowlist's exact bytes. Prepare the private inbox and provision once.

   ```sh
   sudo install -d -m 0700 -o phoenix-history -g phoenix-history \
     /var/lib/phoenix-history-sandbox/forward-inbox \
     /var/lib/phoenix-history-sandbox/forward-quarantine
   sudo -u phoenix-history /usr/bin/env "$PINNED_PYTHON" -B "$RELEASE_DIR/history_forward.py" provision
   ```

2. On a review workstation with the same release bytes, set `START_UTC` to the approved date (`YYYY-MM-DD`), `DAYS` to its approved length, `SOURCE` to the approved capture identifier, `GRANT` and `FORWARD_TRUST` to the exact reviewed files, and `CAPTURE_PRINCIPAL` to its installed receipt principal. Set `REGISTRY_ID` and `OWNER` to the signed site values. Draft and sign the exact owner envelope.

   ```sh
   START=$(date -u -d "$START_UTC 00:00:00 UTC" +%s)
   RIGHTS_SHA=$(sha256sum "$GRANT" | cut -d ' ' -f1)
   TRUST_SHA=$(sha256sum "$FORWARD_TRUST" | cut -d ' ' -f1)
   /usr/bin/env "$PINNED_PYTHON" -B "$RELEASE_DIR/history_forward.py" \
     draft "$START" "$DAYS" "$SOURCE" "$RIGHTS_SHA" "$CAPTURE_PRINCIPAL" "$TRUST_SHA" > manifest.json
   /usr/bin/env "$PINNED_PYTHON" - "$REGISTRY_ID" "$OWNER" <<'PY' > cohort.json
   import json
   import sys
   with open('manifest.json', encoding='ascii') as stream:
       manifest = json.load(stream)
   body = dict(profile='phoenix-owner-historical-research-v242', purpose='forward-register',
               registry_id=sys.argv[1], owner=sys.argv[2], decision='authorize', manifest=manifest)
   print(json.dumps(body, sort_keys=True, separators=(',', ':'), ensure_ascii=True))
   PY
   ssh-keygen -Y sign -f "$OWNER_KEY" -n phoenix-owner-historical-research-v242-forward-register cohort.json
   ```

   Transfer the approved envelope, its `.sig` and exact grant through the existing authenticated file-transfer channel. From Server 2 register the copied files from an absolute path accessible to the service account. Keep the returned `cohort` identity (the command prints it as a JSON string).

   ```sh
   sudo -u phoenix-history /usr/bin/env "$PINNED_PYTHON" -B "$RELEASE_DIR/history_forward.py" \
     register "$COHORT_JSON" "$COPIED_GRANT"
   ```

3. Before starting the receiver, check the exact commit and qualification run and render the forward units from the reviewed release. Install and enable these three units only after the independent re-audit. The historical sandbox keeps its existing schedule. The new unit uses the shared worker lock and the same 192 MiB, 25% CPU and eight-task limits.

   ```sh
   forward() { sudo -u phoenix-history /usr/bin/env "$PINNED_PYTHON" -B "$RELEASE_DIR/history_forward.py" "$@"; }
   units=$(mktemp -d)
   sed -e "s|@PYTHON@|$PINNED_PYTHON|g" -e "s|@APP@|$RELEASE_DIR|g" \
     "$RELEASE_DIR/phoenix-history-forward.service" > "$units/phoenix-history-forward.service"
   cp "$RELEASE_DIR"/phoenix-history-forward.{path,timer} "$units/"
   sudo systemd-analyze verify "$units"/phoenix-history-forward.{service,path,timer}
   sudo install -o root -g root -m 0644 "$units"/phoenix-history-forward.{service,path,timer} /etc/systemd/system/
   sudo systemctl daemon-reload
   forward audit-witness
   forward report
   sudo systemctl enable --now phoenix-history-forward.path phoenix-history-forward.timer
   ```

   The watcher wakes the worker when a complete packet is renamed into the inbox. The minute timer retries throughout the entire prediction window, including the five minutes before the four-hour clock. The worker quarantines malformed packets and continues with other eligible input. Expired entries without a witnessed forecast become durable `misses` records. Review `forward report` and the forward service journal before authorizing live capture.

### Restore admission

Pause the forward path and timer and let the service finish. Obtain the current head digest directly from the independent custodian of `external-checkpoints/forward-development-v1/head.json`. Keep the current journal and freshness head in place. Use the restored copy on the same filesystem as the service ledger. The verifier checks its full projection against the authenticated latest head. An older matching database and journal are insufficient.

```sh
sudo systemctl stop phoenix-history-forward.path phoenix-history-forward.timer
while systemctl is-active --quiet phoenix-history-forward.service; do sleep 1; done
forward verify-restore "$CANDIDATE_ABSOLUTE_PATH" "$LATEST_CUSTODIAN_HEAD" > restoration.json
```

On the review workstation, include `freshness` and `file_identity` from the verified result in a canonical owner authorization. Use `profile=phoenix-owner-historical-research-v242`, `purpose=forward-resume-restored`, `decision=authorize` and the signed site `registry_id` and `owner`. Sign with `ssh-keygen -Y sign -f "$OWNER_KEY" -n phoenix-owner-historical-research-v242-forward-resume-restored restore-approval.json`. Preserve the previous file separately and move the approved copy into the canonical `forward-v3.sqlite` path on the same filesystem, retaining its inode. Then run `forward resume-restored "$RESTORE_APPROVAL_JSON"`, `forward audit-witness` and `forward report` successfully before restarting the timers. A missing, stale or unverifiable independent head keeps the pathway closed.

### Automated capture and delivery after review

The supported adapter source identifier is `binance-spot-klines-forward-v1`. Obtain applicable written permission for that endpoint and workflow before selecting it. The existing equity collector has a different source identity and needs no changes. This optional capture process runs under a separate account with access to the dedicated forward receipt key. Keep its private 0700 journal and outbox in a new directory per approved cohort. Its only provider boundary is the fixed HTTPS candle GET endpoint. It refuses redirects, proxy settings and requests outside the approved calendar.

1. Use `SOURCE=binance-spot-klines-forward-v1` for the registered cohort. Before its first observation, obtain the exact witnessed canonical export. The owner reviews the export against the grant and signs it as a second, capture-side authorization.

   ```sh
   forward capture-release "$COHORT" > capture-release.json
   ssh-keygen -Y sign -f "$OWNER_KEY" -n phoenix-owner-historical-research-v242-forward-capture capture-release.json
   ```

2. Provide the release, its `.sig` and the exact rights file to the capture account. Provision the root-controlled owner and receipt **public** allowlists on the capture host under `/etc/phoenix-history-owner/owner-signers` and `/etc/phoenix-history-owner/forward-receipt-signers`. Use the same pinned release bytes on both hosts. On the capture host, schedule this command sequence once a minute as the capture account. Use an absolute, private `CAPTURE_LOCK` path. The capture CLI gates each provider request by the signed release and exact rights bytes. Loss of scope or trust stops authorization. Remove the capture release from the account to withdraw permission.

   ```sh
   /usr/bin/flock -n "$CAPTURE_LOCK" /usr/bin/env "$PINNED_PYTHON" -B "$RELEASE_DIR/history_forward_capture.py" \
     "$CAPTURE_RELEASE_JSON" "$CAPTURE_RIGHTS_FILE" "$CAPTURE_JOURNAL_DIR" "$CAPTURE_OUTBOX" "$CAPTURE_KEY" &&
   bash "$RELEASE_DIR/deploy/phoenix/history/forward-capture-transfer.sh" "$CAPTURE_OUTBOX" "$RESEARCH_INBOX_ALIAS"
   ```

   For the transfer helper, configure a verified SSH alias and a receiving account restricted to the existing private research inbox. The helper uses `rsync` on both ends and transfers each complete signed receipt as one immutable file. Its temporary-file rename keeps incomplete transfers out of the ready inbox. Retries preserve bytes already in the inbox. Keep the minute capture job within the forecast intake window. The receipt key stays on the capture side.

3. Audit a receipt by reading its `catalogs` row in the capture database using the envelope's `receipt` hash. The catalog lists provider-response identities and raw SHA-256 hashes. `raw` holds the original URL, response bytes and acquisition clock for each identity. A revision visible at the applicable cutoff leaves the bar missing. Each emitted packet and its catalog commit before publication and a restart resumes the same bytes.

## Capture handoff

Use canonical compact sorted-key ASCII JSON followed by one newline for the signed bytes. Use the original provider-response SHA-256 (`receipt`) and stable first acquisition times for each bar. The capture signer is responsible for linking the normalized bars to those artifacts and excluding disputed revisions. The sandbox verifies the signed envelope, scope and consistency with already retained overlapping bars. It does not independently retrieve provider artifacts. No credential should be included in these files. Bar arrays have this order.

```
[open_time_utc_seconds, acquired_at_utc_seconds, open, high, low, close, volume, trade_count, taker_buy_volume, disputed_flag]
```

Both envelopes contain `profile` (`forward-development-v1`), `registry_id`, `purpose`, `cohort`, `source` and `entry` (integer UTC seconds). Additional fields and timing are fixed.

| Purpose | Additional fields | Schedule and signature namespace |
|---|---|---|
| `observe` | `observations` with two ordered records (BTCUSDT then ETHUSDT), each with `symbol`, `receipt` and `warmup` | Entry is 00:10, 04:10, 08:10, 12:10, 16:10 or 20:10 UTC. Cutoff is entry minus 15 minutes. Supply 24 bars with opens from cutoff minus 125 minutes through cutoff minus 10 minutes. Missing slots are `null`. Deliver before entry. Sign using `forward-development-v1-observe`. |
| `outcome` | `symbol`, `receipt` and `target` | Supply the 48 five-minute bars with opens from entry through entry plus 235 minutes. Use `null` for gaps. Deliver after entry plus four hours and within the following 24 hours. Sign using `forward-development-v1-outcome`. |

The capture program signs the canonical document using `ssh-keygen -Y sign` and stores the original document and detached signature together as base64 fields inside one content-addressed `.receipt` file. The inbox accepts `observe-<entry>.<packet-sha256>.receipt` and `outcome-<entry>-<symbol>.<packet-sha256>.receipt`. The worker verifies content hashes, the original detached signature, the calendar reservation and source identity. Moving invalid packets to private quarantine leaves other receipts available for settlement. Late, missing and contradictory paths remain unresolved.

## What the report measures

The worker stores immutable hypotheses, forecasts, checkpoint seals and individual settlements. It derives prediction error and compares aggregate pre-entry forecast RMSE to a zero forecast on the same settled labels. Use `forward report --candidate "$HYPOTHESIS_ID"` for one strategy. Reports separate synthetic and observed inputs. The P&L summary adds results across separate per-hypothesis simulation accounts. Simulation uses the same 0/20/40 bps scenarios and the existing adaptive policy with its 4% cap, 16-settlement monitor, robust recovery and 2% settled loss trigger. An extreme move or price gap can overshoot that trigger.

The versioned batch evaluator spends at most 32 new slots per market decision, 100 per trusted UTC processing day and 10,000 across the lifetime of the same ledger. It uses up to 504 settled symbol labels available before the feature cutoff. Screening first requires 48 distinct prior clocks. Each screen requires at least 24 matching fit clocks and 12 matched clocks in each later chronological segment. A rule must show positive results after 40 bps and an incremental gain over a same-clock equal-weight market basket in both segments. Duplicate behavior on the same screen is recorded and excluded from the shortlist. The planner reserves roughly 30% of new slots for alternatives when it has measured leaders and favors refinements only with positive settled net results and positive matched returns.

The worker seals up to 24 candidate forecasts with one retained pre-entry checkpoint. Each candidate chooses at most one shadow position per horizon and shares the market labels with all other candidates on that clock. The report exposes forecast counts and shared market-clock counts separately. Serial dependence can remain across clocks as well. Screen scores, error summaries and shadow results carry no statistical inference or promotion authority. Existing risk and unit limits still govern the single worker. Forward cohorts signed for an older evaluator remain frozen to that evaluator and their evidence is retained. If the batch revisits a retained hypothesis, its same-source legacy settlements still count toward its risk state.

The worker verifies the authenticated head and at most one forward recovery record on the active path. It streams a typed, length-delimited SQLite projection on verification and mutation. A full journal-prefix audit is available through `forward audit-witness` and runs separately from forecasting. An index on the actual processing clock accounts for the daily limit even when the forecast entry is after midnight. A preparation crossing midnight is rolled back and recalculated against the new day’s budget.

Reproduce the six activation regression cases with `python offline_suite.py test_history_forward_activation`. The [forward qualification workflow](../../../.github/workflows/phoenix-forward-qualification.yml) runs the signed transfer, forecast, settlement and duplicate-intake path with a simulated year of growth in an enforced 192 MiB, 25% CPU systemd cgroup. Its log reports checkpoint and database growth, peak memory and measured latency. The tests use synthetic fixtures and local receipt transfer. Oracle storage and licensed provider behavior need separate approval and measurement.

Forward results are adaptive development evidence. Positive shadow P&L, favorable RMSE or a long learning history cannot authorize promotion. Any prospective validation must freeze the candidate and comparisons before collecting disjoint independent evidence.
