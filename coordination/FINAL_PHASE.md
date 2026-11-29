# Phoenix final engineering phase

Base final owner branches on `phoenix/final-integration-v1`, assembled source commit `798549f26c802aa17de91921f517598260241be3`. Its tree is exactly `de225b6a1dafbd21546603ba2d047f4defb001bc`, the reviewed 296-test source tree. The coordination commit adds this file only. Submit owner changes as separate drafts or immutable SHAs against this candidate. Report the exact head, dependency SHAs, test commands and independent review findings before integration. Preserve the original PRs.

| Owner | Reviewed input | Pinned SHA |
|---|---|---|
| Shared | PR #6 | `20eead77cda83cafe5f3101dd32756bd97896b13` |
| Agent 1 | PR #7 | `11c5f850506f1270de2cfccc01fff190028963a1` |
| Agent 3 | PR #8 | `345965000a9c9e3b1283c66b5505c0c8b0762da0` |
| Agent 4 | PR #9 | `12418f520a9d3aacd3e19b126a7e88f58c8f3088` |
| Agent 2 | PR #10 | `eff7bf87be817aed9525a873c5bbe9427e71b7e4` |
| Agent 5 | PR #11 | `9749558f40aaa40bf9ffe3e9267bd59f97a1d94c` |

PR #11 carries PR #10 as an ancestor and its statistical recovery helper has the same Git blob `03e1aa427083bcaacf0e20543a0c981dd1762713` as PR #9. The candidate integrates the commits by ancestry.

## Owner boundaries

| Owner | Owns | Contract and dependency |
|---|---|---|
| Agent 1 | `portfolio_events.py`, `portfolio_lineage.py`, `operational_account.py`, portfolio parity | Quote portfolio v3, Decimal account projection, lineage-sealed replay. Keep existing frozen meanings. Flag any shared executor hunks for Agent 2. |
| Agent 2 | `executor.py`, `supervisor_activation.py`, `paper_store.py`, shared transfer and authority contracts | Schema 4 foundation. Preserve two-phase fence and canonical accounting. Own `main.py` role startup and execution hooks. |
| Agent 3 | `research_*.py`, `learning_runtime.py`, research hooks in `main.py` | Own the research consumer, durable learning receipts, and outcome intake. Consume approved envelopes via a private research transaction. No supervisor database attachment. |
| Agent 4 | Statistical registry and verification, frozen protocol compatibility, independent review | EvidenceCertificate/v1 with F16 and empty protocol allowlist. Review artifact closure, strategy interoperability, and rollback. Preserve the approved recovery helper lineage. |
| Agent 5 | `deploy/phoenix/`, `recovery_*.py`, service wiring and read-only projections | Private stores and recovery manifest v2 foundation. Bind transfers, pending activation, approvals and receipts to exact stopped authority and successor generations. |

## Planned transfer contract

The shared envelope v1 will carry a kind, source and destination role-bound store identities, account binding, policy identity, strictly increasing sequence, event and publication times, routing generation and recovery generation. Decisions and execution facts use separate directional streams. The sender commits an outbox event with its source fact and publishes immutable bytes after commit. The receiver authenticates the source, validates the binding, applies its local mutation and writes the inbox receipt in one transaction. Acknowledgments are authenticated and durable. Replay of an identical envelope returns the original receipt. Conflicts, gaps, invalid ownership and stale generations stop the affected stream. Agent 5 owns the provisioned channel paths and credentials. Agent 3 owns the research-side intake effect and sidecar retry. Implementation and integration tests will pin the exact API before service wiring.

## Acceptance matrix

| Gate | Status at assembled baseline | Required final evidence |
|---|---|---|
| Six inputs and reviewed source tree | PASS | Compare exact ancestors and tree before edits. |
| Pinned integrated application suite | 296 passes in prior review | Reproduce on assembled tree and rerun after reviewed changes. |
| Accounting and protected execution | PASS for tested fixtures | Cross-store decisions, fills, fees, partial cancellations and restart without double counting. |
| Artifact closure and routing | BLOCKED | Authenticated provisioning, complete session/verification/calibration evidence, supported strategy identity, F16 checked at final write. |
| Transfers and restore authority | BLOCKED | Replay-safe publications, apply/ack crashes, wrong-generation rejection, and exact cutover coverage. |
| Production and statistical release | BLOCKED | Independent statistical calibration and replay, installed service/cgroup drill, authenticated off-host recovery, broker capability, alert delivery and elapsed soak. |

The branch stays review-only. Alpaca transport is GET-only. The $10 allocation, $1 entry and position limits, $0.50 daily loss and persistent 10% drawdown halt remain in force.

## Transfer API for Agent 3 and Agent 5

`execution_transfer.Channel` v1 pins direction, the role-bound source and destination store IDs, dedicated account hash, frozen policy digest, owner generation, recovery generation and a directional authentication key. Use separate secrets for each direction. Configure the binding from trusted service state. The packet cannot choose the channel or keys.

- Sender `stage(c, channel, fact=..., event_at=..., published_at=..., routing_generation=..., payload=...)` commits an immutable outbox entry with its source fact. After commit, open a local read transaction and enumerate `pending(c, channel)`. Publish through `publish(directory, packet)`.
- Receiver `receive(c, channel, packet, apply, checked_at=...)` calls the local intake callback as `apply(c, body)`. Store durable research intake and its local checkpoint in that callback. Replay to a separate learning database from that checkpoint. Return an acknowledgment only after the outer SQLite transaction commits. Publish acknowledgments with the same publication primitive. Accept them with `acknowledge(c, channel, acknowledgment)` in the sender's own write transaction.
- `execution_fact/v1` payloads have `type` equal to `fill` or `fee`. Each carries `fill_id`, `client_order_id`, `lot_id`, `symbol`, `side`, `strategy`, `fill_at`, `quantity` and `price`. Fee payloads also carry `fee` and `observed_at`. Amounts are Decimal strings. A fee correction confirms or replaces the earlier estimate for the exact fill. Confirmed fee records are immutable. Neither downstream sidecar writes nor inferred outcomes acknowledge a missing source event.

Both stores' append-only experiment projections cover the outboxes, inboxes, acknowledgments and applied-fact IDs. Retain protected publication files until acknowledged and terminal recovery coverage is verified. After a generation change, old packets fail closed. Reissue unsettled facts through the new trusted binding using their original stable fact IDs. Agent 5 owns publication directory ACLs and installed key delivery.

## Integrated service boundaries

PR #13's `039eadb` is included by ancestry through PR #15 at `76ab636`. PR #14 at `493086e` provides the independent `statistical_evidence.verify_for_provisioning` implementation. The portfolio runner retains v2 source segments, volume/quote identity and corrections. The versioned frozen-protocol compatibility code keeps the exact older campaign identity and adjudication for reviewed fingerprints. Agent 3's installed learning-sidecar checks, committed outcome receipts and stale projection fixes are included.

The supervisor consumes authenticated decisions only when their route, strategy spec, independent completed-feature evidence, time and account/policy/owner/recovery bindings match. The enrollment ID in the certificate and the strategy specification digest used in routing have different meanings. The actual evaluator accepts the supported Boolean and canonical typed forms, and rejects unsupported forms. The mailbox can read observations and transfer facts without enabling dispatch. The actual Alpaca adapter has no order writer.

`evidence_provision.provision(directory, registry, cert_id, **inputs)` is the trusted archive adapter entry point. It calls Agent 4's real verifier with content and dataset resolvers and signed producer, verifier and approval statements. Three separately provisioned principals bind the closure and the final approval to the account, ledger, writer generation, recovery generation, policy and time window. The small private JSON contains the signed verification receipt and original certificate package. Provisioning, admission and final activation all enforce F16. Restore retains the signed receipt and the independent source archive. It must also reconcile any duplicate consumption before enabling writes. Staged requests from a previous owner require fresh approval, with the prior receipt retained for audit.

Agent 5 owns ACLs and keys for four mailboxes: research decisions, supervisor decision acknowledgments, supervisor execution facts, and research execution acknowledgments. Each publisher has write access to its directory. Its receiver has read access to 0640 objects. Supply private config files through `PHOENIX_TRANSFER_CONFIG` and `PHOENIX_RESEARCH_TRANSFER_CONFIG`. Supervisor config names the four directories and research store ID with two keys. Research config names the reciprocal directories and exact trusted channels, with owner and recovery generations obtained from the admitted service context. The status/lease does not itself contain keys. Files and config from a previous generation are not accepted. Durable confirmed fills and fees drive regeneration of missing outbox entries without blocking protection.

The two operational ledgers contain exact outboxes, inboxes, receipts, provenance, approval bundles and activation events. The stopped-source bundle already verifies all protected experiment rows and the exact terminal table contents. Mailbox files can be regenerated from the confirmed source and receipt journals. Retain the terminal approval archive and source keys outside a restored historical set. Check independent artifact retention, sender/receiver identity, abandoned prepared requests and the successor writer/recovery generation before rebinding the mailboxes. Provisioned systemd startup, successor key delivery and remote terminal replay remain Agent 5 runtime gates.

## Verified candidate matrix

| Status | Gate | Exact evidence or blocker |
|---|---|---|
| PASS | Common candidate | All six inputs are ancestors of `798549f`; exact tree match to the independently exercised 296-test tree. |
| PASS | Combined software | `c01303a209bf179a34a31c9b5cd1a597ce25e30f` passed 331 application tests locally without skips. Includes PR #13 through #15 head `76ab636`, PR #14 head `493086e`, and the pinned PR #11 recovery dependency. |
| PASS | Old campaign identity | Exact PR #6 source and candidate produced identical manifest, budget, receipts, comparisons, certificates and record inventory. |
| PASS | Exercised execution/learning recovery | Loss of acknowledgment, two private ledgers, certified synthetic activation, confirmed fill, fee and cancel, research notes and idempotent sidecar mirroring. Stopped-source cutover preserves pending activation and receipt records and rejects replay from the old generation. |
| FAIL, repaired | Intermediate routing fixture | The enrollment ID differs from the routed StrategySpec digest. The candidate records both and checks the routed strategy against trusted features and the actual evaluator. |
| BLOCKED | Installed transfer and recovery | Agent 5's successor ACL/key wiring and installed runtime evidence are required. A surviving stopped terminal set is exercised. The remote authenticated journal/terminal path remains external. |
| BLOCKED | Production evidence | F16 has no released protocol. Obtain independently controlled signer keys, genuine point-in-time source archives, independent replay and justified calibration. Artifact interfaces and tests are synthetic. |
| BLOCKED | Operational release | Requires actual disposable systemd/cgroup and rollback evidence, off-host restore, private dashboard and alert evidence, real 48-hour qualification, then separately authorized broker capability and paper assessment. |

The current exporter sends confirmed fills, fees and terminal observed cancellation remainders. A late confirmation replaces the prior estimate in the canonical accounting projection. An inconsistent second confirmed fee stays blocked pending explicit provider correction provenance and the canonical accounting rule.

The tested successor-reissue head is `fa3b3c322dbd041f906fbf5ea6a9bbfcaba1dbd6` with 331 application passes and no skips. The exporter regenerates unsettled facts from the prior immutable outbox under the successor binding. Research proposals must be newly attributable to current features and authority.

## Final closeout

The exact PR #16 head `296c9103d8e40a242a494ad0ca2ec432851bcd5b` is integrated by fast-forward from `d625c9e040035cbae5b91c040b510f7aa4d69c61`. This retains the five owner histories, dependency pins and the unchanged statistical recovery helper. The final application revision `107c146c37bc7f49e2285a331fe6fc21de13d176` adds a regression for unloaded configuration and inactive timers in the installed soak. The full head of draft PR #12 is the final engineering pin. Closeout also adds the Ubuntu rclone fixture dependency to CI so the hosted suite executes the encrypted archive test.

| Status | Gate | Evidence or blocker |
|---|---|---|
| PASS | Integration and exact ancestry | All named owner commits and PR #16 are ancestors. The original common source tree matched the reviewed Git tree. |
| PASS | Application and security checks | 343 local tests with no skips on the final application revision. GitHub PR #16 verified the application, named-user permissions, static unit validation, dependency audit and secret scan. That runner lacked rclone and skipped the encrypted fixture, which passed locally. See the [run](https://github.com/asadtft789-netizen/pc_ai_trading/actions/runs/46235253655) and [test record](../TEST_RESULTS.md). |
| PASS | Recovery and transfer fixtures | Verified four-store online/stopped capture, receipt-bound publication, immutable learning history, stale rejection, successor reissue and encrypted local transport. |
| FAIL, repaired | Soak evidence could approve unloaded unit files or stopped timers | Regression verifies the collector rejects either condition with unchanged approved file bytes. |
| FAIL, repaired | Hosted encrypted-transport coverage | CI now installs and reports the Ubuntu rclone fixture dependency before the application suite. |
| BLOCKED | Installed lifecycle | Authorized disposable Ubuntu, healthy offline stimulus, compatible inventories, live systemd/cgroups, successor credentials/mailbox ACLs and actual rollback. |
| BLOCKED | Off-host and elapsed gates | Authorized remote storage and authenticated terminal evidence, measured recovery, actual external alerts and Android access, persistent runner and genuine 48-hour qualification. |
| BLOCKED | Statistical and paper approval | F16 active with empty allowlist. Independent source/replay and calibration, dedicated account and broker-native protection/fees, then separately authorized controlled sessions and evaluations. |

Use the single [operator handover](../deploy/phoenix/OPERATOR_HANDOVER.md) and [all-plan audit](IMPLEMENTATION_AUDIT.md).
