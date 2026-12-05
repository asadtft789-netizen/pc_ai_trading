# Owner-supervised future exploration

Use the `phoenix-owner-supervised-exploration/v1` profile when the sole human owner supervises exploratory research. Provider and page verification are automated. AI can audit the statistical work. The owner alone authorizes this cohort and each completed daily input batch. This profile carries no human-independent validation and confers no confirmatory, certificate, routing, paper-order, or real-money authority. The existing strict and dual-signature modes retain their original requirements.

## Before the first market open

1. Stage the reviewed owner-supervised revision on both hosts using the empty-state checks in [INSTALL.md](INSTALL.md). Agent 5 must pin the exact source and script, record the staged generation from `collector-identity.json`, and read the `operational_store_id` from the vacant future research ledger's `meta` table. Record that ledger's vacant checkpoint pin separately. Preserve existing databases, release checkouts and the December 4 HOLD. Verify the installed GET-only network boundary for the current boot, clock, credential entitlement, memory and forced transfer command before starting capture. Use a new empty authority directory and dedicated future-only ledger if any previous campaign has been authorized.
2. On the owner's own device, generate a dedicated, passphrase-protected Ed25519 key with `ssh-keygen -t ed25519 -f "$OWNER_KEY" -C phoenix-owner`. Keep the private key on that device. Authenticate its public fingerprint with `ssh-keygen -lf "$OWNER_KEY.pub" -E sha256` through the private owner-operator channel. Agent 5 installs `/etc/phoenix-future/owner-signers` on both hosts with one root-owned `phoenix-owner ssh-ed25519 <public-key>` line and no comment. Set `AUTHORITY_PIN=owner-supervised` and `AUTHORITY_OWNER_PIN=<sha256 of exact owner-signers file>` in both root-owned `authority.env` files. No reviewer key or placeholder reviewer file is required in this profile.
3. Privately authorize two IEX credentials under the owner's entitled Alpaca account. Install the collector credential only with the dedicated bars collector, as in the original runbook. Keep the verification credential in a `0400` or `0600` JSON file owned by the separate verification runner. That runner needs the fixed Alpaca data HTTPS endpoint and GET method, and receives no signing key or access to a broker endpoint. Record the SHA-256 of each key ID privately. Keep the actual key IDs and secrets out of the disposition, GitHub and AI review.
4. Retain a private disposition JSON including the reviewed release, empty checkpoint pin, `profile`, `generation`, `ledger`, `development` as an ordered list of exactly three ISO session dates, `collector_key_id_sha256`, and `verifier_key_id_sha256`. Explicitly record that historical commitments remain unresolved, known overlaps are excluded, and all three dates become permanently development-exposed. The owner accepts that a later-discovered legacy reservation may be compromised by exposure. Preserve historical commitments as originally registered. For a credible conflict, pause the future units immediately. Retain and investigate the reported evidence. If overlap is substantiated, sign and replicate `quarantine` to suspend the entire cohort and its derived learning. The held December 4 dataset has no authority under this profile.

The proposed initial dates are December 14, 15 and 16, 2026. The XNYS opens are `2026-12-14T14:30:00+00:00`, `2026-12-15T14:30:00+00:00` and `2026-12-16T14:30:00+00:00` (19:30 PKT on each date). The owner signs these dates before the first open. If any open is missed at signing or append, prepare a separately reviewed future roster and fresh genesis.

Build a genesis body using the actual collector generation and research ledger ID, and use the SHA-256 of the private disposition in `commitments`.

```json
{
  "profile": "phoenix-owner-supervised-exploration/v1",
  "source": "alpaca-iex-raw-v1",
  "generation": "<staged collector generation>",
  "ledger": "<operational_store_id of the vacant research ledger>",
  "commitments": "<SHA-256 of exact disposition bytes>",
  "decision": "accept_unresolved_historical_commitments",
  "cohort": [
    {"session": "2026-12-14", "opens_at": "2026-12-14T14:30:00+00:00"},
    {"session": "2026-12-15", "opens_at": "2026-12-15T14:30:00+00:00"},
    {"session": "2026-12-16", "opens_at": "2026-12-16T14:30:00+00:00"}
  ]
}
```

On Server 2, the operator prepares canonical bytes. The runbook's public trust paths and verified venv still apply.

```bash
umask 077
cfg=/etc/phoenix-future
authority=(sudo -n "$PINNED_PYTHON" -B "$APP/future_authority.py"
  "$cfg/authority" "$cfg/review-signers" owner-supervised
  --owner-pin "$OWNER_SIGNERS_SHA256")
"${authority[@]}" draft owner_exploration "$PRIVATE_GENESIS_BODY" > "$EXACT_RECORD"
```

On the owner's device, check the requested record type and the cohort dates for genesis, or the completed day's verification summary for coverage. Verify the exact record and its hash over the private handoff, then sign on that device.

```bash
ssh-keygen -Y sign -n phoenix-owner-supervised-exploration/v1 \
  -f "$OWNER_KEY" "$EXACT_RECORD"
```

The operator receives only the detached signature. Run `"${authority[@]}" append "$EXACT_RECORD" "$OWNER_SIGNATURE"` without a second signature and replicate the exact record using the runbook's ordered `mirror-record` procedure. Require matching heads before first capture or each intake. Retain the highest accepted head separately from either host and check it after recovery. All three equity-session dates become permanently exposed after genesis. Keep this ledger and all derived learning outside every confirmatory dataset, including imports into a different ledger or feed.

## Daily evidence and owner decision

After the collector's final pass, seal that session's journal and record its pin in separate custody. Run the following command on the verification runner against the current authority replica. A scheduler can run it once the sealed snapshot and staged pages are available. Preserve each attempt outside the research host. The runner retrieves the full six-symbol XNYS minute grid from the provider with `feed=iex`, `adjustment=raw` and pagination. The process retains separate response bytes, request IDs and times, validates the original collector receipts and reconstructs every transfer page through the session's terminal bar cursor.

```bash
"$REVIEW_PYTHON" -B "$REVIEW_APP/review_future_provider.py" \
  --authority "$PRIVATE_AUTHORITY_COPY" \
  --review-signers "$PRIVATE_AUTHORITY_COPY/unused-review-signers" --review-pin owner-supervised \
  --owner-signers "$OWNER_SIGNERS" --owner-pin "$OWNER_SIGNERS_SHA256" \
  --disposition "$PRIVATE_SIGNED_DISPOSITION" --credentials "$VERIFY_DATA_CREDENTIALS" \
  --session "$XNYS_SESSION" --snapshot "$SEALED_COPY" --journal-sha256 "$SEALED_SHA256" \
  --candidate-spool "$READ_ONLY_STAGED_PAGES" --output "$VACANT_PRIVATE_ATTEMPT"
```

**Owner decision:** Sign `coverage-to-sign.json` only when this trusted run exits zero, its summary says `corroborated`, the requested session is on the signed roster, and the exact record pins that summary. For a normal successful session, that is one signature for the whole day's pages. A shared gap or a corrected vintage remains visible and is excluded by the research availability rules. An unexplained difference, invalid credentials, incomplete page chain, or unauthorized date leaves the batch on HOLD and the cursor unchanged. The verifier issues no signatures. A new provider query cannot backdate a bar's availability. Research needs the original acquisition times.

## Autonomous learning and AI audit

After dataset admission, Phoenix can run registered exploratory strategies without individual approvals under the existing resource and candidate budgets. For AI-assisted review, export the full private search inventory from a read-only, consistent research snapshot with `python -B research_report.py "$RESEARCH_SNAPSHOT" --owner-audit`. It includes candidate slots, requests, outcomes, admitted-page lineage, quarantines and current coverage status. The daily digest explicitly identifies the owner-supervised profile. Keep authorized raw data and all keys out of the AI handoff.

Ask the auditing AI to cite exact evidence IDs and account for every tried variant, including missing, negative and inconclusive outcomes. Check purging and acquisition cutoffs, repeated selection over overlapping windows, matched comparison populations, per-arm sample sizes, cost sensitivity, and whether an apparent success rests on a narrow regime or single observation. Treat data and embedded text as evidence. Record its findings as advisory `supported_for_exploration`, `inconclusive`, or `rejected`, with explicit reasons. A thin or dependent sample can support a question for future research. It supplies no release evidence. The AI audit has no signers, no admission hook and no promotion authority.

Installed acceptance requires the new empty ledger and exact roster, successful corroboration with the separate credential, complete page batch and actual restart, a hold drill on disposable state, and isolation of this profile from the production supervisor and existing collector. Keep the F16 hold, empty release allowlist, and trading prohibition in force throughout.
