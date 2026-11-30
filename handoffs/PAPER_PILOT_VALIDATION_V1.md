# Phoenix paper pilot v1 independent validation

Scope begins at `9511f148d285688cbd83520fd11d71615fcd4f4c` (tree `428d7d449bb6c844d9145dd96bf05ddf85a8596b`). PR #17 records 463 application passes with zero skips, and hosted authority and isolation checks. The raw-observation, replay queue and alias-dependence repairs remain baseline evidence. All review execution here uses disposable stores and fixtures. [Baseline CI](https://github.com/asadtft789-netizen/pc_ai_trading/actions/runs/46263972088)

## Scientific decision

**Predictive performance is BLOCKED.** No authorized, independently retained untouched market archive was supplied. The 78 legacy evaluations averaged 6.32 completed trades, reached a maximum of 16 and had no positive PnL. Those windows remain consumed. Actual-paper engineering and synthetic detection cannot establish market advantage.

**Statistical release is BLOCKED by F16.** `RELEASED_PROTOCOLS` remains empty. The 30-session registered AR(1) null produced 25 false-positive families in 256 trials against a 0.05/12 family target. The new conditional design has a distinct identity and changes the null hypothesis. No frozen campaign, release code or risk parameter changed. [F16 original hold](STATISTICAL_RELEASE_HOLD.md) · [Prior horizon and sequential-design study](F16_HORIZON_AND_SEQUENTIAL_DESIGN.md)

The study `phoenix-shadow-conditional-e-v1` was frozen and pushed at `ee823d0659ac931ead68c3dfdc9e6afd4f0cc8cb` before running. Its manifest identity is `e8362b965c380f69276f8b042de01da0fddb1c6fd6113551faf98616a6991117`. The test uses scheduled looks 30, 60 and 120, a fixed Hoeffding e-value mixture and full-family Holm at 0.05/12. The claim is conditional nonpositive matched post-cost return and requires a valid fixed outcome bound. It supports arbitrary cross-comparison dependence under its hypotheses. A pilot notional cap supplies no such statistical bound.

| Synthetic case | Final events / 32,768 | Simultaneous 95% interval |
| --- | ---: | ---: |
| Global nulls, 3 and 12 comparisons, and both partial nulls | 0 each | 0–0.02056% each |
| All 3 effects detected | 6,675 | 19.699%–21.054% |
| All 12 effects detected | 2,107 | 6.026%–6.852% |
| Equal-and-opposite regime drift, zero unconditional average | 30,643 crossings | 93.092%–93.922% |

The conditional-null rows met the declared synthetic size criterion. Neither power row met the 80% criterion, and the reversal demonstrates the failure of interpreting the conditional test as a test of a full-calendar unconditional mean. The proposal is scientifically inconclusive for release. The archive retains all 21 prescribed rows, including each look and failed criterion. Intervals are Bonferroni-simultaneous exact binomial intervals over those rows. They describe simulation precision only. The hypotheses are unverified for market data. [Frozen plan](PAPER_PILOT_CALIBRATION_PLAN_V1.md) · [All results](PAPER_PILOT_CALIBRATION_RESULTS_V1.json)

Before any new confirmatory enrollment, independently verify the original-vintage data, a fixed post-cost bound, conditional null meaning, dependence, market stability and practical power over untouched data. Preregister the family and all looks before outcomes, commit every attempt and missed comparison, and preserve cash/incumbent baselines under a common marked calendar. Halt the proposed study as inconclusive on unmeasured dates, policy changes or a regime/assumption breach. The exploratory benchmark describes overlaps and compares against fixed baselines. It grants no additional independent looks and supplies no activation evidence.

```sh
PYTHONPATH=. OPENBLAS_NUM_THREADS=1 python handoffs/paper_pilot_calibration_v1.py NEW_RESULTS.json
python offline_suite.py test_paper_pilot_calibration
python -m development_benchmark --ledger /private/research.sqlite \
  --plan /private/PLAN.json --rows /private/SESSION_RECEIPTS.jsonl --out /private/NEW_REPORT.json
```

Use a private admitted research ledger, an authorized untouched evaluation partition and recorded development/holdout exclusions. The benchmark plan pins the original archive, normalized receipt bytes, full feature lineage, models, schedule, matched neutral/history/previous/rule baselines and the costs grid. For quote-based economic claims preserve bid, ask, depth where available, attributable fees, original source and policy IDs and the independent matched marked replay. Minute OHLCV cannot witness executable quotes or fills. Preserve wall-clock original receipt evidence for features and labels, without backdating a download. [Locked benchmark plan and receipt schema](V2_1_VALIDATION.md#operator-benchmark-on-newly-approved-data)

## Authority and acceptance inventory

The paper-pilot coordination starting head `b030db7aef565021b425d8093b5faf5c4ec605e2` declares separate collector, supervisor, learning, scientific and installed runtime ownership. The public Alpaca documentation referenced there does not establish first-partial native protection and sibling safety for the dedicated account. No broker credentials or live operations were used. Confirm the exact account, instrument increments, protected fills from first partial through loss of connectivity, caps, recovery and operator authorization before any independent venue enablement decision. [Paper-pilot contract](https://github.com/asadtft789-netizen/pc_ai_trading/blob/b030db7aef565021b425d8093b5faf5c4ec605e2/coordination/PAPER_PILOT_V1.md)

On the exact starting pin, the legacy authenticated receiver accepted an estimated fee as a measured fee and assigned a synthetic $0.040 gross close to the exit's conflicting scope. The historic test signs an explicitly synthetic payload and has no broker activity. The dedicated pilot reader must validate upstream source attribution, per-lot scope, exact fees and observation identity before closing an episode. Reproduce the baseline behavior with `PYTHONPATH=. python handoffs/paper_pilot_legacy_learning_probe.py`. Exit 1 records the legacy behavior. This is separate from the passing application tests and is not a new finding against an unreviewed owner branch.

## Read-only paper owner checkpoint

The exact application head `996a92497342623d53fc92e7b446bdd21ea73aff` implements a redacted GET-only account/instrument observation and a visible dispatch hold. Three independent tests intercepted the actual request construction with synthetic responses. A matched account with a fractionable asset still kept dispatch blocked, and submit raised before sending anything. The actual CLI refused a shared research/supervisor state directory before touching the transport. At a fixture price of $123.45, the floor quantity on the implemented grid was below the $1 venue minimum, while the next quantity exceeded the risk cap; the canonical sizer declined the order. The last grid quantity (0.008100445) costs $0.99999993525, and the next costs $1.00000005870. The existing F16 admission and pending-consumption test passed on the baseline. This checkpoint supplies no development permit consumer, positive dispatch path or installed account evidence. Permit replay, revocation, runtime and writer-generation binding must be reviewed separately on the implementation that consumes a permit.

Alpaca's public order documentation activates the bracket exits after full parent execution and acknowledges that both exits can execute before cancellation. The separately documented minimum starts at $1 and fractional orders use DAY terms. A valid account read and fractional flag do not independently demonstrate cap-safe first-partial protection. [Bracket semantics](https://docs.alpaca.markets/us/docs/orders-at-alpaca#bracket-orders) · [Fractional order profile](https://docs.alpaca.markets/us/docs/fractional-trading)

```sh
PYTHONPATH=../pilot-agent2:. python handoffs/paper_pilot_authority_review.py -v
```

## Baseline recovery checkpoint

The independent stopped-authority probe used the actual same-generation recovery workflow. A stale backup omitted a queued job, an unmaterialized reserved slot, both original debits, later holdout consumption/confirmatory budget records, and the drawdown and daily-loss latches. The old internally valid pin did not qualify as the terminal seal. With the surviving authority stopped and sealed, stage/install preserved those rows and the risk latches. Writers stayed blocked until the host fence moved to generation 2. The restored reserved identity could not debit again. The first fixture attempt compared different job table shapes and correctly failed schema compatibility; the corrected test uses identical schemas at both captures. A missing replay sidecar is still refused by the managed baseline. This passes the exercised stopped-source fixture, with pilot permit recovery and externally authenticated terminal completeness awaiting the actual owner extension.

```sh
python offline_suite.py test_paper_pilot_calibration test_paper_pilot_recovery_review \
  test_recovery_cutover test_statistical_recovery \
  test_supervisor_activation.SupervisorActivation.test_default_f16_blocks_admission_and_pending_consumption
```

## Collector owner review

The first reviewed collector was `4d752cc7b96b9ffd886750dbceb68f40a2247813`. Its archive quality failure also reproduced on `2d31ebc9b2e70ccc58b596b7f9b12d4930dab3c2`. The synthetic fixture captured two distinct raw response bodies. The bar event at 14:31 UTC kept the actual later receipt, the distinct quote kept its own acquisition and became stale, a correction changed volume from 37 to 46 in a new packet, and the real research inbox refused the consumed date despite collector publication approval. The fixed transport uses `data.alpaca.markets`, requested IEX or SIP and TLS. No feed entitlement, provider-side request or installed UID/egress evidence was available. The provider event time is retained with the original body and the collector stores its request start and local receive time separately. The provider publication clock is unknown when the payload omits it. Independent provider corroboration and custody establish origin beyond artifact integrity.

One independent rejection test failed. Changing a single persisted quote member from `stale` to `observed` under a recomputed archive digest still passed `verify_journal`. The original digest correctly rejected the altered file. The quote was 60 seconds old, with the collector's declared freshness threshold at 10 seconds. A fresh digest after receiving a candidate archive cannot replace re-derivation of that archive's quote quality. Agent 1 should verify membership quality with the original receipt clocks and revisions, and Agent 2 should derive eligibility independently at consumer time. The result establishes an offline verifier gap. The reviewed branch has no real order consumer, so the probe establishes no route to dispatch.

## Writer ownership failure at owner checkpoint

Owner checkpoint `c1311302a7d58c3b4cf471d199072a03edb7f550` correctly fences positive reconciliation writes, and distinguishes acknowledged orders from independently confirmed fills and from fee evidence. Its failure handlers do not consistently require the same fence. An independent fixture advanced `writer_generation` during a protection snapshot timeout. The old executor returned a blocked result, then overwrote the new owner's reconciled snapshot and verified protection, including its incident classification. It submitted zero orders. Agent 2 should fence protected mutations on every error path and return a local refusal after ownership loss. The defect remains relevant to handoff and restore while real dispatch is held.

```sh
PYTHONPATH=../pilot-agent1:. python handoffs/paper_pilot_source_review.py -v \
  SourceReview.test_old_minute_uses_actual_arrival_separate_from_quote_and_protected_intake \
  SourceReview.test_archive_rejects_quote_quality_incompatible_with_receipt_clock
PYTHONPATH=../pilot-agent2-current:. python handoffs/paper_pilot_writer_review.py -v
```

These standalone rejection probes fail on the named checkpoints and stay separate from the application test pass count.

## Combined quote-observation checkpoint

Agent 2 published `8dfcdaaef2922fb872b69d974ea0167476a114af` (tree `13db2e3189cfb75a1ba972a511adfb8a79b047cf`) with the collector and earlier statistical handoffs integrated. The actual `supervisor_quote_poll.validate_poll` returned observation-only for the fresh four-equity fixture. It refused foreign feed and generation pins and independently rejected the stale event times after the quality flags were changed to `observed`. The archive verification finding still reproduced on this historical revision. This consumer checks normalized observation digests and clocks. It does not claim independent provider authenticity, bind an execution permit or authorize routing. The separate read-only account probe also rejected a foreign account on the initial GET.

```sh
# Point at the detached combined checkout for the cross-owner consumer.
PYTHONPATH=../pilot-agent2-integrated:. python handoffs/paper_pilot_source_review.py -v
PYTHONPATH=../pilot-agent2-integrated:. python handoffs/paper_pilot_authority_review.py -v
```

The combined repro also advances the writer generation after a local intent reservation and during the next broker snapshot. The stale executor changes the durable state from `reserved_local` to `rejected_locally`. It submits zero orders. The new writer must own the disposition of that outstanding reservation.

## Actual paper learning receiver

On `4fbe94038b2793c5f5e68e684e3604b64df4482d`, the real receiver refused a signed, economically coherent but fabricated entry and exit with no independent claim. An independently cataloged but conflicting exit scope failed atomically. A three-fill fixture returned gross $0.028 ($0.440 + $0.588 less $1.000), unknown net under $0.027 of estimates, then net $0.017 after $0.011 of confirmed fees. Repeats returned the original acknowledgments. The lot produced a single dependence group and zero supporting or challenging votes.

Two independent rejection probes failed at that pin. A fee payload explicitly labeled `fee_basis=estimated` was persisted as a confirmed fee when the pinned claim contradicted it with `broker_fee`. A pinned confirmation JSON with a duplicate fact key containing both `revoked` and `confirmed` was accepted as confirmed by last-value parsing. Both cases use a fixture confirmation artifact and do not show that an unapproved sender can alter its pin. Agent 3 should reject internally contradictory fee inputs at admission and reject duplicate keys at every nesting level before interpreting an approved catalog. Until separately retained broker receipts, provenance and the installed confirmation custodian are verified, the software tests cannot establish genuine fills.

```sh
PYTHONPATH=../pilot-agent3:. python handoffs/paper_pilot_learning_review.py -v
```

## Verified repairs on the combined branch

Published integration `bd689e5665b76f888dc2c455e90ed5ed4e068597` (tree `1e76e59db29f1f1c2ebe53bfeecb5595a32137c1`) includes Agent 1 `2d31ebc9b2e70ccc58b596b7f9b12d4930dab3c2`, Agent 2's fence fix `644bd8f` and archive verification repair `0cb0165`, and Agent 3 `4fbe94038b2793c5f5e68e684e3604b64df4482d`. Its archive replays quote quality before admission and the altered stale fixture is refused. Both writer failure paths preserve the newer owner's status and outstanding reservation. Four independent account, three source and two writer tests passed on the combined head. The learning modified-pin refusal and three other learning checks passed. The two learning integrity failures still reproduced on this published combination. One attempted run via `python -m unittest` from the review checkout resolved imports from the base rather than the desired owner checkout. The direct script invocations below use the exact combined import path.

```sh
PYTHONPATH=../pilot-integrated-bd689e5:. python handoffs/paper_pilot_source_review.py -v
PYTHONPATH=../pilot-integrated-bd689e5:. python handoffs/paper_pilot_writer_review.py -v
PYTHONPATH=../pilot-integrated-bd689e5:. python handoffs/paper_pilot_learning_review.py -v
```

## Final owner fixes and installed boundary

Published combined checkpoint `a459decbfd91145ec54fe17228e62139c411a70a` (tree `4cdaf8af15e4cbff73ec51fc0779cd7f13575963`) includes fee consistency and strict catalog decoding. The regression requires refusal before a transfer acknowledgment or fee projection can commit. A contradictory explicit fee classification fails the receiver even if the pinned claim declares `broker_fee`. Duplicate keys are rejected before catalog interpretation. Keep both failed predecessor probes in the record. The successor still needs actual independently retained order, activity, asset and fee receipts and a custodian separate from the publisher and research. [Execution and operator handoff](PAPER_PILOT_INTEGRATION_V1.md)

The integrated candidate deliberately includes no development-paper permit consumer or credential-bearing order transport. Permit issuance, expiry, revocation, replay, changed strategy or source, account and regular-session bindings, and final consumption cannot receive an executable verdict until there is such a consumer. The venue's documented first-partial and sibling lifecycle makes dispatch ineligible on this candidate. Truly replayable terminal custody must bind original collector and replay artifacts, admitted prefixes, consent and approvals, acknowledged and pending facts, budgets, consumption, remote and local risk latches, and owner/recovery generations outside the old snapshot. The current managed restore refuses an uncovered replay sidecar or registered replay job. An independent surviving terminal authority is required before restoring writes. The tested software path uses a surviving, stopped source. No `phoenix/oracle-paper-runtime-v1` head or installed terminal-custody evidence was available at this checkpoint.

## Independent verdicts

| Boundary | Verdict at the reviewed pins | Required before advancement |
| --- | --- | --- |
| Source authenticity and usable coverage | **BLOCKED** for genuine data at combined `a459decbfd91145ec54fe17228e62139c411a70a`. **PASS** for the repaired archive quality and observation-only consumer probes. Raw bytes, receipt-clock separation, immutable correction and protection checks passed on the synthetic path. | Pin the installed collector identity and allowed egress, authenticate the feed entitlement and original receipts with the provider or independent archive, and measure clocks and cohort coverage. |
| Paper-execution engineering and authorization | **FAIL** for venue dispatch authorization at combined `a459decbfd91145ec54fe17228e62139c411a70a`. GET-only observation and the repaired fence refusals pass. | A dispatch candidate needs cap-safe native first-partial protection and sibling semantics, current risk/fence state and an actual consumption gate binding code, account, strategy, source, symbols, policy, window, expiry and revocation. These gates are independent of F16. |
| Learning integrity | **PASS** for the exercised receiver refusals and accounting at combined `a459decbfd91145ec54fe17228e62139c411a70a`. **BLOCKED** for genuine paper provenance. | Pin the producer, original broker receipts and independent approval source. Reconcile exact costs, scope and novelty. Keep paper observations distinct from predictive evidence or activation authority. |
| Recovery completeness | **PASS** on the exercised stopped-authority fixture at `9511f148d285688cbd83520fd11d71615fcd4f4c`. **BLOCKED** for installed pilot completeness. | Require a surviving terminal authority or independently authenticated coverage through its final write. Cover source and replay originals, both transfer prefixes, accepted and pending reservations, holds, budgets, permits, revocations, consumptions, risk latches and current fences. Close writes on omissions or unknown coverage. |
| Predictive performance | **BLOCKED** at `9511f148d285688cbd83520fd11d71615fcd4f4c`. The exact locked benchmark is available. | Supply newly admitted untouched market data and the pinned full comparison/search plan. Legacy consumed trials and conditional-null fixtures provide no market performance estimate. |
| Statistical release eligibility | **BLOCKED (F16)** at `9511f148d285688cbd83520fd11d71615fcd4f4c` and all reviewed overlays. The allowlist is empty and held certificates fail admission and consumption. | Independently justify and verify the actual market hypotheses, dependence, meaningful power, prospective multiplicity and complete cost-matched evidence for a newly identified procedure. |

## Verification record

CPython 3.12.14 with the pinned `requirements-verified.txt` at `bac17ee34c6144a2e5b63f741ecb12058f3d000f2ddddff67e7a9c98ad1871b4` and successful `python -m pip check`. All tests use fixtures and disposable state. There were no application skips. The intentionally failing legacy characterization and independent rejection probes are reported separately.

| Checkout | Exact pin or tree | Local tests |
| --- | --- | --- |
| Frozen application baseline | `9511f148d285688cbd83520fd11d71615fcd4f4c` | 463 passed in the published baseline CI |
| Agent 4 application checkpoint | `4f03e312538e478fa5af2af041f974293064c07e` | 466 passed in 74.785 s |
| Early disposable combination |  `27bbd19f85e8762faf5e7d30ae0fa38c9fb491e8` tree. Agent 2 `c1311302a7d58c3b4cf471d199072a03edb7f550`, Agent 1 `4d752cc7b96b9ffd886750dbceb68f40a2247813`, Agent 4 `37c95b7f2af07c2f6a34a7a1746cc1c2e0348f7c` | 74 focused and 494 application passed |
| Agent 2 published combined checkpoint | `8dfcdaaef2922fb872b69d974ea0167476a114af` | 68 focused and 498 application passed. Hosted application, dependency audit and secrets passed. [CI](https://github.com/asadtft789-netizen/pc_ai_trading/actions/runs/46270227808) |
| Later published combination | `bd689e5665b76f888dc2c455e90ed5ed4e068597` | 79 focused and 506 application passed. Independent review passed 13 and failed 2 learning refusal probes. Hosted application, dependency audit and secrets passed. [CI](https://github.com/asadtft789-netizen/pc_ai_trading/actions/runs/46270693849) |
| Published Agent 4 review checkpoint | `7d01f58e457990564853a09fb59558bc56bc515c` | 466 application passed in 74.841 s. |
| Final reviewed combination | `a459decbfd91145ec54fe17228e62139c411a70a` | 95 focused and 507 application passed. All 15 standalone independent checks are in the focused run. [Exact hosted run](https://github.com/asadtft789-netizen/pc_ai_trading/actions/runs/46270976381) |
| Agent 3 paper intake | `4fbe94038b2793c5f5e68e684e3604b64df4482d` | 22 focused passed. Independent eligibility, scope and accounting probes passed. Two independent refusal probes failed as shown above. |

```sh
python -m pip check
python offline_suite.py test_paper_pilot_quotes test_market_data_collector \
  test_execution_adversarial test_order_reconciliation test_recovery_cutover \
  test_transfer_archive test_statistical_recovery test_paper_pilot_recovery_review \
  test_paper_pilot_calibration test_supervisor_activation test_paper_learning test_research_outcomes \
  handoffs.paper_pilot_authority_review handoffs.paper_pilot_source_review \
  handoffs.paper_pilot_writer_review handoffs.paper_pilot_learning_review
python offline_suite.py
```
