# Phoenix future-only exploratory amendment

This is the final amendment text proposed for adoption under `phoenix-future-exploration/v1`. The code reviewed for PR #41 is `64cc4d1bafe5f6795f6f4ffe246d311233fecd15`. Adoption requires the two custody signatures below. The companion provider reviewer runs separately from the staged release.

## Fixed cohort and disposition

| XNYS session | `opens_at` for genesis | Pakistan time |
| --- | --- | --- |
| 2026-12-14 | `2026-12-14T14:30:00+00:00` | December 14, 19:30 |
| 2026-12-15 | `2026-12-15T14:30:00+00:00` | December 15, 19:30 |
| 2026-12-16 | `2026-12-16T14:30:00+00:00` | December 16, 19:30 |

These are the entire proposed roster. Append and mirror the genesis before the first open. A missed opening requires a separately reviewed replacement roster and fresh genesis. There is no automatic date substitution or extension.

By signing, the owner and reviewer accept unresolved historical commitments for these three future dates **for exploratory use only**. The December 4 HOLD and historical archive pins remain in force. The legacy registrar can accept a campaign arbitrarily far ahead of its 30-session calendar. Neither waiting 30 sessions nor starting a fresh ledger establishes non-overlap. A verified known overlap before signing excludes the date and blocks this roster. Credible newly discovered evidence pauses the future units immediately. An independently verified overlap triggers a signed `quarantine` with the evidence pin, mirrored to both hosts. That suspends the whole cohort and all derived learning. Preserve the original calendar, old and new observations, and outcome lineage.

Treat all three dates as permanently development-exposed as soon as genesis is adopted, even if a session yields no pages. Record the exposure by `equity/<session>` in the canonical register and retain authenticated copies outside the receiver. Confirmatory registrars and recovery operators must honor that record across all generations. Preserve the historical and exploratory stores separately. F16 stays active, `RELEASED_PROTOCOLS` stays empty, and trading stays disabled.

Use a vacant collector journal with a fresh generation, a vacant spool and a vacant research ledger beginning at page sequence and observation cursor zero. Give the exploratory ledger its own UUID in the disposition and bind it to the checkpoint hash of the vacant SQLite file verified at staging. The signed genesis binds the disposition by hash. Agent 5 records the link between the UUID, empty checkpoint, signed head and installed receiver. The UUID is a custody identifier. V2.2.3 checks the generation and signed registry prefix in service, and the custodian checks the approved receiver checkpoint before installation or recovery.

Once a dataset is admitted, Phoenix may autonomously register and run exploratory experiments within the signed cohort, existing research budgets and resource limits. Individual strategies do not need approval. Preserve each evaluated variant, data lineage, blocked and inconclusive outcomes. Use chronological purging, matched baselines, point-in-time inputs, and explicit cost and sample limitations. Experience is private to this cohort. The ledger and its derivatives are ineligible for confirmatory inference, evidence certificates, promotion or routing. An insufficient cohort reports no eligible result.

## Custodians and exact signing sequence

- **Project owner** holds the `phoenix-owner` Ed25519 private key off Oracle and outside the repository. The owner, as Alpaca account custodian, authorizes dedicated collector and independent-review data credentials. The owner directly provisions the collector credential with Agent 5 for `phoenix-future-md` mode `0400`. Agent 5 operates the hosts and public trust files.
- **Named independent reviewer** holds the `phoenix-agent-4` Ed25519 key on a separate, access-controlled signing device. The owner enrolls this person and authenticates their public fingerprint privately. This reviewer controls the separate authorized IEX credential on a reviewer-operated verification runner. Store it privately under the runner UID and restrict its egress to the Alpaca data endpoint. The runner has no signing key. The owner and reviewer have distinct keys and custodians. Agent 5 and the application receive public keys and detached signatures through the authenticated handoff.
- **Current status.** The reviewer custodian, enrollment and independent IEX access have yet to be demonstrated. The GitHub author account, the SSH transfer key and the software test keys confer no approval.

Each signer can create a dedicated passphrase-protected key on their own device with `ssh-keygen -t ed25519 -f "$CUSTODY_KEY" -C "$PRINCIPAL"`. Authenticate only the public key and `ssh-keygen -lf "$CUSTODY_KEY.pub" -E sha256` fingerprint over the established private channel. Agent 5 installs the exact root-owned allowed-signers files and their pinned hashes from the [PR #41 runbook](../deploy/phoenix/future/INSTALL.md).

The two signers review one independently retained disposition file containing this roster, the historical uncertainty, the custody and source rights, the staged software SHA, the new collector generation and receiver UUID/checkpoint. Its SHA-256 is `commitments`. Use this exact genesis body shape and populate the two staging-dependent values privately.

```json
{
  "profile": "phoenix-future-exploration/v1",
  "source": "alpaca-iex-raw-v1",
  "generation": "<staged-collector-generation>",
  "commitments": "<sha256-of-reviewed-disposition>",
  "decision": "accept_unresolved_historical_commitments",
  "cohort": [
    {"session": "2026-12-14", "opens_at": "2026-12-14T14:30:00+00:00"},
    {"session": "2026-12-15", "opens_at": "2026-12-15T14:30:00+00:00"},
    {"session": "2026-12-16", "opens_at": "2026-12-16T14:30:00+00:00"}
  ]
}
```

Agent 5 runs `future_authority.py … draft exploration cohort.json` using the pinned trust file arguments in the runbook. Both signers compare the SHA-256 of the exact canonical record through the private channel, then independently run `ssh-keygen -Y sign -n phoenix-future-exploration/v1 -f "$CUSTODY_KEY" "$EXACT_CANONICAL_RECORD"` off-host. Agent 5 appends with the reviewer signature and `--owner-signature`, mirrors the signed record to Server 1, and checks both heads before the first market open. Archive the highest head independently. Keep authorizations, source records and fingerprints out of the public PR.

## Daily automated verification and page release

On each registered session, schedule the reviewer-owned job after the collector's final pass. Use the sealed copy for that session and a separately retained journal pin. The script in the companion review checkout uses the pinned Phoenix GET-only Alpaca transport, queries the full six-symbol XNYS grid as disjoint windows with pagination, and retains the response bodies, request IDs, query and acquisition times privately. It requires the target session's final collector cursor. Retry failed runs with a vacant per-attempt output path and retain failed evidence. Do not move to the next session's journal snapshot to make a pending day pass.

```bash
"$PINNED_PYTHON" -B "$REVIEW_CHECKOUT/review_future_provider.py" \
  --authority "$PRIVATE_AUTHORITY_COPY" \
  --review-signers "$REVIEW_SIGNERS" --review-pin "$REVIEW_SIGNERS_SHA256" \
  --owner-signers "$OWNER_SIGNERS" --owner-pin "$OWNER_SIGNERS_SHA256" \
  --credentials "$REVIEWER_DATA_CREDENTIAL_FILE" --session "$XNYS_SESSION" \
  --snapshot "$SEALED_COLLECTOR_COPY" --journal-sha256 "$JOURNAL_SHA256" \
  --output "$VACANT_PRIVATE_ATTEMPT_DIRECTORY"
```

The job emits no signature or approval. Require exit zero and `state=corroborated`. Shared gaps and retained revisions stay visible. A new mismatch, one-sided coverage, empty provider session, entitlement failure, unknown final cursor or changed authority holds the daily batch. Historical re-queries corroborate values and gaps. Original receipts establish which observations arrived in time. Both sources remain in private custody.

Use PR #41's `future_transfer.py … review-batch` on the same snapshot and signed prefix. Check it covers the correct session and reaches `expected_terminal` from `summary.json`, with no missing sequence. If multiple batches are required, verify the complete sequence plan before release. Record the report and snapshot pins alongside the exact proposed coverage bytes. The reviewer signs each reviewed coverage batch under `phoenix-future-authority/v1`. Agent 5 appends and mirrors it. The receiver verifies the signature, predecessor, page digest, cursor and original receipt reconstruction. An unsigned or altered page cannot advance the cursor. Duplicate delivery is safe only when the exact bytes and accepted cursor agree. The collector can continue capture while approval waits within the registered roster and existing resource limits.

## Acceptance before operation

- Owner and reviewer establish independent identities and controls. Both signed heads match, bind the approved generation and receiver, and precede all three actual XNYS opens. The December 4 archive remains intact. Recheck holds before releasing any batch.
- Agent 5 demonstrates the installed bars-only GET boundary on the current boot, dedicated credential entitlement and independent reviewer access, time synchronization, isolation, resource headroom, and forced-command refusal on the authenticated transfer. Keep the original collector stable. Approval applies to the tested revision and installed roles.
- Confirm that the receiver refuses missing, altered, out-of-order or out-of-scope pages and stale authority after restart. For a credible late conflict, stop future workers before signing or mirroring the quarantine. Verify that exposure records survive and the whole affected cohort stays blocked after restart. Preserve the final authority head separately from the recoverable store.
- Show that admitted jobs run without strategy-specific approvals, that reports are exploratory, and that the confirmatory and activation paths remain closed. Monitor daily verification, cursor backlog, memory, quality gaps and eligibility. The cohort may complete with no eligible experiment.

Independent offline verification on CPython 3.12.14 used the installed pinned dependency versions and fake provider responses for the companion tool. The exact PR code passed the 18 focused future and distributed tests. The companion tests cover IEX query scope, paginated receipts, entitlement refusal, shared gaps, revisions and disagreement. GitHub reports passing application, dependency-audit and secrets jobs on PR #41. No live credential, installed authority or trusted signature was exercised during this review.
