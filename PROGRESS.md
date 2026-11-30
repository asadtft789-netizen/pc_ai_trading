# Work-package status

The original package table and integration notes below record the reviewed development milestones. The current closeout follows them.

| Package | Evidence in this checkout | Remaining release work |
|---|---|---|
| WP0 | Baseline reproduced at the audit SHA. Oracle inventory recorded. | Reconfirm account identity, external orders and ownership before cutover. |
| WP1 | Versioned migration, WAL snapshot, restore-to-new-file, raw history quarantine and independent receipts tested. | Verify all production-era schema shapes from sanitized copies and complete correction review. |
| WP2 | XNYS sessions, minute aggregation, anchor-specific regimes, history readiness and gap tests. | Long history reconstruction, corporate actions and measured prospective arrival latency. |
| WP3 | Shared quote policy and Decimal accounting pass historical, shadow and fake-supervisor parity on exercised tapes. Frozen v1/v2 shadow regressions pass; dashboard uses the authoritative accounting projection. | Production quote coverage, immutable tape-prefix lineage, runtime policy bindings, independent replay and broker fee/protection evidence. |
| WP4 | Fake-broker reservation, ambiguity, reconciliation, gating and fencing tests pass in the combined tree. Real adapter remains GET-only. | Supervisor-only authorization storage and fenced certificate activation; broker identity and partial-fill protection; released paper writer. |
| WP5 | Durable five-lane research, numerical specifications, bounded jobs/retries, evidence-linked learning, cooldowns and registry integration pass offline. Decimal episode and drift evidence is compatible with accounting schema v3. | Interior protected-session windows and independent-consumer fault isolation need focused regressions. Production data, verified providers and a supported statistical protocol remain open. |
| WP6 | Combined four-PR tree passes 219 application tests without skips, including actual marked-session/registry and backup/registry contracts. Fresh and v2-to-v3 accounting migrations and F16 rejection are exercised. | Trusted prospective collector and independent replay, supervisor activation transaction, authenticated recovery reconciliation and release verification. |
| WP7 | Linux staging/service definitions, private dashboard, paired backups and restore contracts integrate with Decimal accounting and F16 reporting. Earlier CI verified permission fixtures and static units. | Installed state isolation, stale-snapshot cutover gate, actual Ubuntu enforcement/rollback, real 48-hour final candidate soak, off-host restore, delivered alerts and private Android route. |
| WP8 | Strict-key Oracle inventory only. | All release gates, 48 elapsed hours on a frozen eligible candidate, two actual controlled sessions, 21-day evaluation and 30-session campaign. |

Continue from handoffs/INTEGRATION_REVIEW_20261129.md. Preserve the five existing work-package owners. Prioritize the supervisor authority boundary, recovery cutover, producer lineage and research fault handling. No deployment or dispatch is released by this integration preview.

## Final integration candidate

PR #12 combines the six pinned reviewed inputs. It incorporates the corrected portfolio lineage and compatibility work in PR #13, independent verifier in PR #14 and private research intake in PR #15. Configuration and source cutover remain review-held. See the [final acceptance matrix](coordination/FINAL_PHASE.md).

- WP3/WP5. Frozen compatibility, first-admission source identity, exact Decimal portfolio parity and the protected research calendar are exercised offline.
- WP4/WP6. Synthetic authenticated provisioning, activation, independent feature intake, fake transport reconciliation and committed fill and fee intake run through the combined code. The real gateway stays GET-only. F16 remains held.
- WP7/WP8. Private-store permissions were exercised on disposable Ubuntu. Installed systemd runtime, successor mailbox credentials and external terminal archive, off-host restore, real market/broker evidence and elapsed qualification remain open.

## Engineering closeout

- WP0–WP2. Baseline, private schema migration and point-in-time observation/market-time tests are complete for the exercised inputs. Production data reconstruction and current host inventory remain open.
- WP3–WP4. Shared Decimal replay, fake-broker fencing/protection, evidence admission and mailboxes are integrated. Venue capabilities, direct order authority and real fee/protection evidence remain release gates.
- WP5–WP6. Durable research jobs, bounded StrategySpec, frozen protocol/replay continuity, committed learning receipts and independent verification are exercised. Statistical release and real source acquisition remain held.
- WP7. PR #16 adds role-specific mailboxes, online snapshots, archive/transport validation, installed soak collection and separate health views. Named-user and static checks pass in hosted CI. Actual installed Ubuntu lifecycle, compatibility/rollback, off-host delivery and private access remain open.
- WP8. The candidate is release-held. Start with the disposable [operator handover](deploy/phoenix/OPERATOR_HANDOVER.md) and the [complete plan audit](coordination/IMPLEMENTATION_AUDIT.md).

## Paper pilot integration

Collector, observation-only quote and account checks, frozen order identity and ownership repairs, independent paper learning, and statistical and recovery probes are integrated on the draft [paper pilot candidate](https://github.com/asadtft789-netizen/pc_ai_trading/pull/30). The documented Alpaca bracket protection and sibling semantics fail the venue prerequisite. Real Alpaca stays GET-only, all risk limits are preserved, and F16 continues to block statistical promotion. Genuine feeds, dedicated account observation, installed qualification and off-host terminal custody remain external. [Operator handover](handoffs/PAPER_PILOT_INTEGRATION_V1.md)

## Experimental paper authorization

Agent 5's PR #36 adds six-store archive and collector isolation fixtures. The separately approved `PAPER_EXPERIMENTAL_V1` adds a fixed-origin supervisor transport, immutable one-attempt permits, explicit software-managed exposure, and a v3 surviving-store admission path. The strict GET-only profile preserves native-protection refusal. Dispatch is held pending Agent 4's exact-revision independent review and Agent 5's installed account, data, sizing, ownership and recovery evidence. [Authorization and operator procedure](coordination/EXPERIMENTAL_PAPER_AUTHORIZATION_V1.md)
