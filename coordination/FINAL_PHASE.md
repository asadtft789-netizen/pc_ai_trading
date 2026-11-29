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
