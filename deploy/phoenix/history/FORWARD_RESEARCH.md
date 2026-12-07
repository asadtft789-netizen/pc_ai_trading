# Forward-only exploratory research

This is the operator-authorized development path for fresh BTCUSDT and ETHUSDT five-minute spot bars. It uses a separate ledger and the existing sandbox timer and settled capital policy. After approval, the first pre-entry receipt can register a hypothesis immediately and the first settled four-hour path can enter development memory. Statistical validation still uses the separate independent prospective protocol, including its original calendar, sample and comparison requirements. The sandbox holds no broker authority.

## Calendar and custody

- The operator's recovered inventory reports 44 instruments and 299,081 cleaned rows. Inventory SHA-256 `6d6bf0f751bf586070c557706d4dce8763c2697866b179e4240d1931def33552`. The 2018–2019 proposals overlap BTC_USD, ETH_USD and other recorded instrument spans. Inventory bounds alone do not establish the original partitions or resolve the historical HOLD.
- A forward cohort spans 1–31 whole UTC days and starts no earlier than January 1, 2027 UTC (05:00 PKT). Register it before its start. Reserve each subsequent disjoint cohort ahead of time. The existing canonical prospective registry atomically excludes overlap in both directions. A forward reservation cannot run as a validation manifest. December 14–16 is outside this path.
- Use a licensed capture with original ingestion clocks for both symbols. Review the grant for automated collection, simulation, retention and reuse for subsequent development. Keep the actual grant, original provider artifacts and their hashes in source custody. No source is approved by this release. There is no historical or live provider downloader in the forward worker.
- Use the signed V2.5.1 site profile and its mounted independent journal. The forecaster publishes its first completed head there and then records a pre-entry verification of that head. The independently retained journal must remain outside the database's rollback domain. This proves ordering under the trusted host clock and delegated capture contract. It is not a third-party timestamp attestation.

## Shortest operator path after review

Use the reviewed release tree and existing pinned interpreter. The commands below are for the existing research service on Server 2. They assume its V2.5.1 site declaration is signed and the state, witness and canonical prospective registry are installed. Retain the delegated receipt private key on the approved capture side, and the owner private key in owner custody. Neither is required on Server 2.

1. Ask the checkpoint custodian to create `forward-development-v1` in the independently retained journal with service write access. Install the delegated **public** key allowlist out of band as a root-owned, non-writable-by-service file at `/etc/phoenix-history-owner/forward-receipt-signers`. OpenSSH `allowed_signers` rows have the registered principal followed by its public key. The cohort pins the allowlist's exact bytes. Prepare the private inbox and provision once.

   ```sh
   sudo install -d -m 0700 -o phoenix-history -g phoenix-history \
     /var/lib/phoenix-history-sandbox/forward-inbox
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

3. Deliver delegated receipt envelopes as described below. The existing timer drives intake every 15 minutes, including nights and weekends. An operator processing the inbox immediately can run the same one-item tick. Read the report and preserve the externally retained head before taking an offsite snapshot. Confirm a restored copy against the latest head obtained independently from the custodian **before** replacing the canonical database.

   ```sh
   forward() { sudo -u phoenix-history /usr/bin/env "$PINNED_PYTHON" -B "$RELEASE_DIR/history_forward.py" "$@"; }
   forward tick
   forward report
   forward verify-restore "$CANDIDATE_ABSOLUTE_PATH" "$LATEST_OFFSITE_HEAD"
   ```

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

Sign using `ssh-keygen -Y sign -f "$CAPTURE_KEY" -n "$NAMESPACE" "$RECEIPT_JSON"`. Transfer the signature before atomically renaming the final JSON in the private service inbox. Use `observe-<entry>.json` or `outcome-<entry>-<symbol>.json`, with `.sig` appended to the complete JSON filename. Preserve the received inputs through restart. Late, missing and contradictory paths are recorded as unresolved. If a malformed pending file blocks intake before its deadline, inspect and move it out of the inbox or have the authorized capture signer resend the exact approved packet. The timer records an unresolved settlement once the deadline passes. A pending authenticated commit can only resume its exact input.

## What the report measures

The worker stores immutable hypotheses, forecasts, checkpoint seals and individual settlements. It derives prediction error and compares aggregate pre-entry forecast RMSE to a zero forecast on the same settled labels. It keeps separate evidence for synthetic and observed inputs. The P&L summary adds results across separate per-hypothesis simulations. It does not represent one shared live portfolio. Simulation uses the same 0/20/40 bps scenarios and the existing adaptive policy with its 4% cap, 16-settlement monitor, robust recovery and 2% settled loss trigger. An extreme move or price gap can overshoot that trigger.

Training and prioritization draw on previously arrived labels for the same authorized source and evidence origin. Cold-start forecasts have no fitted edge and stay in cash. The planner tries a new registered bar mechanism at bounded intervals and allocates other decisions to testing or refining older ones. The lifetime ledger admits at most 10,000 distinct forward hypothesis identities across all cohorts, with no per-cohort reset. The single existing worker handles at most one inbox item per tick under the existing CPU and memory restrictions. The full SQLite projection is streamed for each witnessed mutation. Throughput and RSS on Server 2 remain unmeasured.

Forward results are adaptive development evidence. Positive shadow P&L, favorable RMSE or a long learning history cannot authorize promotion. Any prospective validation must freeze the candidate and comparisons before collecting disjoint independent evidence.
