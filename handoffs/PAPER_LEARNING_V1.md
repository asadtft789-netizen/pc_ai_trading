# Paper learning v1

Base `9511f148d285688cbd83520fd11d71615fcd4f4c`. Branch `phoenix/paper-learning-v1` for `phoenix/paper-pilot-integration-v1`. This work uses the existing research mailbox, transfer inbox, adaptive planner, replay verifier and durable jobs. [Agent 2 pilot contract](https://github.com/asadtft789-netizen/pc_ai_trading/pull/30) · [Agent 4 review](https://github.com/asadtft789-netizen/pc_ai_trading/pull/31)

## Required evidence and interface

The supervisor publishes the existing authenticated `Channel(kind="execution_fact")` v1 envelope. Research has no access to the supervisor SQLite database or broker credentials. The channel binds source and destination stores, account, policy, owner/recovery generations and a contiguous sequence. The packet binds the fact ID, routing generation, broker event time, publication time and payload. Research separately retains the originating evidence hash, independent receipt time, local receipt time and frozen strategy version.

Paper admission requires independent corroboration in addition to the mailbox MAC. Provision `PHOENIX_PAPER_CONFIRMATION` as the absolute path and `PHOENIX_PAPER_CONFIRMATION_SHA256` as the SHA-256 of the exact approved JSON bytes. An authority separate from the publisher and research process retains the pin and source bytes. That authority compares the facts with reconciled broker order and activity receipts, checks asset/account, policy and strategy bindings, and establishes complete lot coverage where applicable. Hashing the inbox packet does not establish independent corroboration. No signing or approval capability is given to research.

The JSON root has `version: "phoenix-paper-confirmation/v1"` and a `facts` object keyed by the original envelope's `body.fact`. A confirmed entry has these fields.

| Field | Contract |
| --- | --- |
| `state` | `confirmed`. A separately approved successor artifact can use `revoked` with the accepted fingerprint and a new retained source hash. |
| `fingerprint` | `paper_confirmation.fingerprint(body)` after the independent comparison. It binds the original fact, scope, payload, event time, execution policy, source/destination, account and routing. The same fact can be reissued across permitted writer or recovery generations. |
| `evidence_type` | `broker_fill`, `broker_fee`, `broker_cancel`, or `supervisor_abstention` and must match the packet's type. An estimate is not confirmed fees. |
| `source_sha256` | Hash of the retained independent source evidence. Preserve the original receipts and order/activity/asset mappings outside the research ledger. |
| `received_at` | Confirmed original availability time, UTC with offset. The broker's event precedes independent receipt, and the fact's publication and source receipt precede research intake. |
| `strategy_version` | Immutable frozen strategy SHA-256. Null is allowed only on a recorded unassigned abstention. |
| `estimated_fee_usd` | Optional estimate as exact decimal text, or null. Estimates attach only to fills and never enter confirmed net. |
| `closed_fill_ids` | Null except on a terminal sell with independently complete lot coverage. List every fill in actual accounting order, ending in that sell. |

The catalog is bounded to 1 MiB and 4,096 claims. Keep the current approved catalog and the prior pinned artifacts needed by unsettled or reissued facts in independent custody. The configuration selects the current authoritative pin; review source removal or revocation before replacing it. The research mailbox observes explicit revocations even when their packets have already been acknowledged. Previously accepted entries remain audit history. Revoked dependencies block new linked experiments and suppress affected current paper outcomes. Old unverified inbox rows cannot be upgraded to verified receipts by replay.

Missing confirmation or missing predecessors get an independently checkpointed bounded retry. Rejected facts remain unacknowledged and the report exposes the block. An invalid packet cannot skip an ordered position. A committed acknowledgment survives retry, and a genuinely missing acknowledgment can be republished. Approval, evidence, question references, immutable lot revisions and inbox acknowledgment commit together. Sidecar delivery remains separately idempotent. Local research-stored historical decisions cannot create paper outcomes in the private research role.

## Attribution and research

Each verified fill is an execution observation. A cancel reports its unfilled quantity and opens an investigation without creating a financial result. A recorded abstention preserves its reason and has no executed return. An unassigned strategy stays unassigned. An unrecognized historical regime label is kept as supplied and categorized as unknown for research.

An independently complete lot must conserve the exact confirmed quantity. A terminal sell arriving before preceding fills waits for full coverage. While any fee is missing, the report shows gross, known confirmed fees, unresolved fee count, optional estimates and unknown net. A broker-confirmed late fee or adjustment appends a new revision. Corrections must cite the previous confirmed fee event and match the underlying verified fill context. A change in outcome sign marks the lot contested and opens a sensitivity question. All revisions share one lot dependence identity. Reported win/loss is descriptive and does not add a causal strategy vote.

Use the existing approved replay catalog to investigate a paper question against a separately approved quote tape. An entry may include `"paper_question": {"question": "<research question id>", "evidence": "<paper evidence receipt>"}`. Research verifies the exact independently admitted scoped link at registration and at each verified delivery. The scheduler, replay store, resource admission, original daily budget and independent rebuild remain in use. A replay can produce a descriptive counterfactual and a subsequent registered sensitivity experiment. It cannot report a simulated missed opportunity as realized paper profit. Evidence origins remain `paper`, `retained_replay`, `historical`, `synthetic` or existing shadow/diagnostic contexts.

Managed replay stays disabled under the integrated recovery boundary. For a separately approved isolated research pilot, use the existing scheduler and its own independent catalog pin. No paper approval is inferred from replay success. [Scheduler and source contract](../coordination/V2_1_REPLAY.md)

## Read-only reporting and reproduction

~~~sh
python -m research_report "$RESEARCH_DB" --origin paper --scope trend_up
python -m research_report "$RESEARCH_DB" --origin retained_replay --scope trend_up
python offline_suite.py test_paper_learning test_research_outcomes test_supervisor_activation \
  test_research_experience test_replay_scheduler test_adaptive_research test_final_learning \
  test_legacy_research test_research_resilience test_posted_view handoffs.v2_learning_independent
python offline_suite.py
~~~

Use `--scope unknown` to see unclassified but corroborated facts. The paper section shows the latest lot revisions and recent verified observations, opens/blocks are visible in the research status, and no-data or fixture completion is reported separately from fresh evidence.

The offline fixture ran the existing supervisor's fake-broker reconciliation and outbox through research acceptance. A partial fill and cancellation left zero closed outcomes and raised an execution question. A separate complete-lot fixture retained gross $0.020, optional estimates of $0.004, unknown net, then +$0.013 after both confirmed fees. A late correction gave −$0.013 and a contested revision. These were fake, isolated contract checks. A verified abstention from that test boundary motivated the approved synthetic replay, which delivered three baseline and three sensitivity receipts. It generated no paper profit or actual fill. An unlinked source was refused. Revocation preserved old accepted rows, invalidated the question source, and left existing synthetic receipts intact.

The suite exercises out-of-order delivery, late fill coverage, decimal fees and corrections, one lot dependence group, forged/rehashed/falsely paired claims, account and scope binding, restart between source effects and inbox commit, restored generation reissue, missing approval with the rest of research still available, the ordinary overlapping-archive regression, and empty/zero-trade operation.

## Recovery contract for Agent 5

- Preserve the separately owned supervisor and research SQLite stores at the admitted common WAL boundary, the bound `learning_loop.sqlite` sidecar and any other stores required by the managed four-store protocol. Preserve the current admitted device/inode, store IDs, policy/account binding and owner/recovery generations, the permit/route state under supervisor custody and terminal broker order, activity, fee and cancellation coverage.
- Preserve both sides of the transfer mailbox and their original bytes and signatures. Reconcile `transfer_outbox`, `transfer_source_fact`, `transfer_ack`, `transfer_inbox`, `transfer_applied_fact` and `supervisor_outcome_subscription` in `experiment_records`. The per-channel inbox sequence and generation-independent applied-fact ID are different checkpoints. Without surviving terminal coverage, hold protected writes closed.
- Preserve `paper_fact_confirmation/v1`, `paper_fact_revocation/v1`, `paper_lot_confirmation/v1`, `paper_episode_revision/v1`, `paper_question_source/v1`, all `supervisor_outcome_*` records and their linked research evidence, lessons and questions. Keep versioned original catalog bytes, independent pins and supporting broker sources separately. The stored fingerprint and previous/current revision links include accepted provenance and fee adjustments. Preserve experiment state digests under recovery admission.
- Preserve `supervisor_learning_note` and `supervisor_learning_mirror` receipts and corresponding sidecar note keys `supervisor-outcome/<record-id>`. Preserve the sidecar identity, journal, observation `learning_consumed_seq`, `research_consumer/supervisor_outcomes` retry state and durable research-job/candidate budget state. Restore commonly fenced copies, compare them with the independent terminal archive and reissue unsettled facts under the admitted successor binding. An idempotent confirmed reissue adds its new inbox acknowledgment without a second effect.
- Isolated replay also needs its separate experience journal, current pinned catalog and original quote/feature receipt bytes, archive dependence, manifest/verification IDs, queue, accepted page cursors, quarantine status and charged UTC budget. Managed backup does not cover that replay configuration. Keep the isolated archive separate and preserve its complete paired inventory.

The real legacy Oracle archive at `/home/ubuntu/phoenix-audit-20261129-113233` remains Agent 5's work with the detached, independently pinned copy. Preserve definitions, `rules.text`, reflections, metrics, original timestamps and hashes using the existing diagnostic-only procedure. A synthetic copy matching the old counts does not verify the real import. [Agent 5 coordination](https://github.com/asadtft789-netizen/pc_ai_trading/pull/28#issuecomment-7256781815) · [Pinned legacy import commands](FINAL_LEARNING_CLOSEOUT.md#import-the-oracle-audit-into-the-diagnostic-domain)

## Remaining real-evidence prerequisites

A dedicated eligible paper account, independent reconciled order/activity/asset and fees evidence, installed independent confirmation custody, Agent 5's Oracle import and restore verification, and venue-native protection from first partial fill remain external. Results in this handoff are offline verification. F16 is held, the release allowlist is empty, Alpaca remains GET-only and the existing risk controls are in force.

## Verification record

Application code and regressions are pinned at `1413fa7aa0ddbb141dcbb2af6461823ab30427ed`. The 79-check focused suite passed in 43.002 seconds and the seven paper boundary tests on the pinned code passed in 2.468 seconds. All 35 dependencies matched `requirements-verified.txt` under Python 3.12.14 and `pip check` passed. Early fixtures exposed the transport's leading-zero decimal format and a historical regime label. The final fixture uses the canonical Decimal text and retains the old label in the unknown scope. An intermediate suite spanning a source edit correctly refused to resume a portable fixture under a changed code hash. The branch review records the fixed-source full suite and hosted integration evidence.
