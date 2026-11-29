# Agent 3 · Autonomous research handover

Branch `phoenix/autonomous-intelligence` targets `phoenix/professional-autonomous-v1`. This branch includes the dependency from Agent 4's PR #1 at `5abd2b7`, with shared research entry points reconciled. PR #2 remains a separate infrastructure review.

## Hourly research

`main.research_tick` calls the director after ingestion and operational evidence collection. The director masks reserved dates through Agent 4's `historical_validation.development_windows`, then rebuilds features and the SPY regime from the allowed training history. The configured equity cohort must be comparable. Missing symbols, gaps, insufficient differing decisions and unavailable features can produce inconclusive results.

The director retrieves evidence by origin and regime, ranks five proposal lanes, and commits a development request through Agent 4's append-only `experiment_store` before evaluation. Its queue manages deadlines, worker ownership and retry state. Completion adds an exploratory result and evidence-linked lesson through an independent receipt. The director can then freeze a delay or ablation; attributed paper questions can select a counterfactual on the recorded strategy and guard. Three unsuccessful comparisons in a lane on unchanged inputs open a coverage question and suspend further attempts on that input.

Each claim links to sources, supporting outcomes, counterexamples, uncertainty and retest conditions. Paper wins and losses describe gross outcomes. The source ledger has gaps in fees, exit reasons and holding paths. Historical results and synthetic fixtures retain distinct evidence origins. Bounded lane adjustments reward informative results on distinct dataset identities, including rejections. Fixed synthetic challenges and an integrity exam gate these adjustments. Rolling historical inputs can overlap and are statistically dependent.

## Workers, providers and authority

The shared daily admission limit is 100 reserved development variants. The director reserves up to seven slots in a 90-second batch and targets a 70/30 proposal split across batches. It uses one heavy evaluation worker per operational database, one retry for transient failures, and local deterministic proposals or validated mock responses. Remote usage is zero. Pending jobs can resume within deadline when the matching frozen input is available. The queue expires stale jobs and unrecoverable reservations, retains their events, and idempotently consumes results after restart.

Agent 4 retains campaign registration, holdout consumption, statistical adjudication and certification. `research_nominations.freeze_nominations` can freeze up to four unique supported historical screens per external campaign reference for review. The F16 release hold remains active and the released protocol list is empty. This work grants no order or activation authority. Quote-level marked portfolio equivalence and a qualifying registered historical data panel remain external dependencies for formal evidence.

## Verification

The targeted run passed 89 tests in 9.720 seconds on Linux CPython 3.12.14 with `requirements-verified.txt` installed.

```sh
python offline_suite.py test_research_director test_research_lab test_research_jobs test_research_memory test_research_experience test_research_proposal test_research_spec test_experiment_validation test_market_observations test_research_admission test_learning_runtime
```

Synthetic checks follow observation, retrieved evidence, hypothesis, candidate, registry entry, measured comparison, lesson and next experiment. They exercise opposite outcomes, parent-policy ablation, repeated failures, exact replay after interruption, absent data, a protected holdout and provider outages. The laboratory uses next-observed-open price proxies. Market performance remains unverified. No Oracle deployment or broker order was performed.

## Research resilience · 2026-11-29

Continuation `phoenix/research-resilience-v1` is based on shared integration commit `20eead77cda83cafe5f3101dd32756bd97896b13` from PR #6. The original implementation is `19a5a2737c66cc2ed619a021cd8cbe373fa59db3` in PR #4. The resilience implementation and regressions are at `eb3116159974f24fa741da6f69412766e5e082a0`.

**Reproduction.** Before the patch, filtering the reserved November 25, 2025 XNYS session between observed November 24 and 26 sessions correctly removed its rows, then the laboratory returned `incomplete_market_calendar`. The calendar validator expected that protected session to remain in the panel.

**Calendar contract.** New historical requests use `paired-intraday-development-2`. The registration freezes the original window bounds, protected session labels and the observation receipt cutoff. The director masks reserved and consumed dates before recomputing features and the SPY regime. The evaluator rechecks the ledger's protection declaration and requires every expected interval for the configured cohort in the permitted runs. A permitted gap beside an excluded day still fails. Warm-up restarts across exclusions. Partial outer sessions stay outside scoring. The cutoff rejects observations that arrived after the frozen snapshot. Historical backfill already available at that snapshot remains eligible for this exploratory comparison. The replay still uses the explicitly labeled next-open proxy, and old v1 registrations retain their calendar semantics.

**Recovery and checkpoints.** `closed_campaigns`, `experience` and `director` each have a persistent `meta["research_consumer/<name>"]` record. Known transient failures expose `retry_pending` or `retry_wait`, a redacted reason, and bounded backoff from 60 to 1,800 seconds. There is at most one attempt per due tick. A failure preserves the last completed timestamp. Campaign decisions and their certificates commit together per campaign. Previously closed campaigns are skipped on restart. Experience commits a bounded batch of evidence, questions and receipts together. The director commits a terminal job independently, then commits each drain's results, lessons, receipts and watermark together. An interrupted drain reuses the job result. Outstanding jobs still obey their original deadlines. Known director authority or experiment identity failures set a durable queue hold and propagate. Shared database errors other than contention propagate.

**Agent 2 startup hook.** Preserve PR #5's role-specific environment checks and private state selection in `main.main`. The existing call to `main.research_tick(path, settings, ingest, mutator, admission, ...)` receives the resolved research path. This patch only wraps the post-ingestion callbacks. If the store split delegates campaign expiry to a different authority, inject the authorized expiry callback at that call site. Keep the other two callbacks and the retry metadata on research-owned state. The hook needs no supervisor DB handle. The coordination note is on [PR #5](https://github.com/asadtft789-netizen/pc_ai_trading/pull/5#issuecomment-7251285425).

**Verification.** CPython 3.12.14 on Linux with all 35 pinned packages checked against `requirements-verified.txt` and a passing `pip check`. The focused resilience and experiment validation run passed 32 tests. The completed branch passed 227 application tests with `python offline_suite.py`. Fault injection covered pre-write consumer failures, rollback after certificate and experience receipt writes, interruption after a director result commit, repeated bounded retry, and fatal authority and integrity failures. F16 remains active, the released protocol list remains empty, and the actual Alpaca gateway remains read-only. The tests use deterministic fixtures and provide software evidence.

## Final research integration · 2026-11-29

The final branch starts from the recorded coordination head `d80563be79834f9972912bbff4b5338b6be0fefd`. Its source parent is `798549f26c802aa17de91921f517598260241be3`, tree `de225b6a1dafbd21546603ba2d047f4defb001bc`. Dependencies include PR #11 at `9749558f40aaa40bf9ffe3e9267bd59f97a1d94c`, the common transfer API at `a6c5640724509e0aa1fffcbf501bb171c24bccec`, and Agent 1's PR #13 at `039eadbda69aa7abbe297ec6505f6848134a9ed6`. The application head verified below is `aed2f75f2925d889f0f9a6fa105c7de42ef5873d`.

| Scope | Status | Evidence and commit |
|---|---|---|
| Consumer contention | PASS | On the reviewed input, a real second connection holding `BEGIN IMMEDIATE` caused a second `SQLITE_BUSY` while writing retry state. `df0e526ca592c6fbb523709d46e3a1727c150d1e` reports transient shared-store unavailability at the failed stage with `status_persisted=false`. It leaves earlier receipts untouched and retries at the normal tick boundary. The existing durable 60–1,800 second backoff applies when the failure state actually commits. SQLite integrity failures and authority errors propagate. |
| Actual sidecar writer admission | PASS in disposable tests | The reviewed input successfully initialized learning after an inode replacement with the same binding and receipt cursor, omitting a newer retained lesson. A direct journal note also bypassed the exclusive recovery lock. `4d2d5f84be2676f9180bad51ab0a34f5090d9621` checks the recovery lease against the actual journal before SQLite opens, pins the file and lease epoch for a handle, and rechecks at transaction entry and commit. Ledger initialization, CampaignLedger, and standalone quote capture use the guard. Tests cover an exclusive real lease, inode replacement, changed generation, mid-transaction rollback, and unguarded quote writers. |
| Protected calendars and campaign handoff | PASS | The protected-calendar v2 behavior from PR #8 remains under regression coverage. `1c0411af2b736e5aa0416326cc42073d9a7a7bb9` freezes the supported Agent 1 evaluator with the shortlist. The integrated cycle runs from a deterministic observation through a registered result and lesson to a follow-up and a prospective enrollment proposal. Unsupported evaluators fail before enrollment. Existing legacy shortlist records remain readable in SQLite. They require a fresh reference for new enrollment. |
| Transfer intake and research learning | PASS for the receiver and test publisher | `65a27d476c4553b3fdd618cae25ea0958820ad1e` uses Agent 2's real authenticated transfer receiver and private research transaction. Verified source facts, research evidence and inbox acknowledgment commit together before publication. The sidecar receives idempotent notes with independent immutable receipts. The regression covers confirmed fake-supervisor partial execution, flat wins and losses, exact Decimal fees, a signed correction, cancellation and abstention fixtures, restart, a verified SQLite restore, generation reissue and lost acknowledgments. |
| Read-only projection | PASS | `72abf04dc944197e3c41973805b92d55f06cc52e` and `aed2f75f2925d889f0f9a6fa105c7de42ef5873d` supply independent consumer statuses, learning coverage and committed outcome receipt counts. Old research-attempt projections clear all learning details together. |
| Installed producer, transfer provisioning and release | BLOCKED | Agent 2's published shared contract lists fill and fee transport. Its installed outcome outbox producer was not part of the reviewed head. Cancellation, abstention and superseding confirmed-fee packets here are receiver-side signed fixtures. Agent 5's installed key delivery, ACLs, transfer-aware terminal cutover and live service drill still require joint verification. F16 remains active and the released protocol list is empty. The actual Alpaca adapter remains GET-only. |

### Integration hooks

- **Agent 2** retains role startup, private state selection and publisher authority. Pass the trusted research subscription as `main.research_tick(..., outcome_intake=callable)`. The callable takes only the resolved research DB path. It can invoke `research_outcomes.drain_outcomes(path, channel, packets, publish_ack, origin=...)` on the provisioned ordered channel. It never receives the authorization DB path. Origin is configured by the trusted subscription and pinned to the source, destination and account in the research ledger. The receiver derives a gross result only from confirmed, attributed fills that close the lot. Fees and signed corrections remain immutable events. See [Agent 2 coordination](https://github.com/asadtft789-netizen/pc_ai_trading/pull/12#issuecomment-7251812579).
- **Agent 5** can use `research_status.report(read_connection, live=None)`. The existing format-1 envelope keeps its revision, attempt and freshness checks. The report adds `research_format`, `research_health`, `consumer_status`, `tick_status`, `research_scopes` and `outcome_receipts` counts. A live busy observation is explicitly ephemeral. Recovery must preserve the intake, transfer and sidecar mirror experiment records together with the sidecar journal. The guard uses PR #11's admitted device/inode and current lease. See [sidecar coordination](https://github.com/asadtft789-netizen/pc_ai_trading/pull/11#issuecomment-7251743939).
- **Agents 1 and 4** retain evaluator and statistical authority. `learning_compatibility.py` pins the exact predecessor and admission-only successor source identities for the legacy and quote learning engines. Unknown source identities retain their existing behavior. The admission changes leave prospective rules and executing statistics untouched. The Agent 1 dependency supplies separately versioned prospective compatibility and numerical replay. See [Agent 1 coordination](https://github.com/asadtft789-netizen/pc_ai_trading/pull/7#issuecomment-7251744240) and [Agent 4's baseline review](https://github.com/asadtft789-netizen/pc_ai_trading/blob/493086e2e2e69470b107d4608211556819c20dd5/handoffs/FINAL_STATISTICAL_REVIEW.md).

### Verification

The recorded baseline passed 296 application tests. The final application head passed 319 out of 319 in 36.254 seconds with `python offline_suite.py` on Linux CPython 3.12.14. All 35 versions in `requirements-verified.txt` matched, and `pip check` passed. The final focused command was `python offline_suite.py test_posted_view test_research_outcomes test_research_contention test_research_campaign_handoff test_learning_admission` and passed 16 tests. A first transfer fixture failed because it changed the original event timestamp on reissue and passed an order object to the fake fill interface. A later fixture exposed the exact scientific-notation Decimal string used for a confirmed price. The final path preserves the original timestamp and accepts bounded exact decimal text. The suite uses synthetic data and mock providers. No Oracle operation, deployment, credential exposure, broker order or release action occurred.

## V2 adaptive research intelligence · 2026-11-29

This branch starts from `f3de74df13a4bb22f9c2ace0c81e5f6543eda9fd`. It retains Agent 1's expression engine and standalone discovery worker from `74be8cc56a8654b882d213edf6573174fbe98504` and Agent 2's experimental episode producer from `a7bdff0dc09fe5a948eb225d15fcb1597ff5148d`. The verified application head is `98ff2792b75e56db689dee96959644883d4c5d6a`.

### Experiment selection and memory

The research tick enables `phoenix-adaptive-planner/v2`. Five logical lanes consider cold screens, a precise refinement of a prior eligible policy, opposing predicates and mathematical feature gates. The planner records why it chose a study, including its question and evidence sources, anticipated uncertainty reduction, novelty, overlap, previous failures, observed worker time and measured information yield. The existing lane and exploration schedule is still charged through the existing reservation method. Discovery evaluates inside the same heavy worker and charges the same UTC 100-variant budget. The daemon does not invoke a separate Agent 1 search batch for these requests. There are no paid provider calls.

Requests freeze the precise predicate change and an unchanged comparator before evaluation. The exploratory paired endpoint has its own version. The original next-open V1/V2 and frozen campaign meanings retain their existing endpoint definitions. Mathematical gate experiments remain exploratory and outside prospective nomination. The adapter uses Agent 1's expression language, content identity, units, bounded history and deterministic evaluator. It binds the evaluator source, requires original historical receipts by the scheduling deadline, preserves protected boundaries, and leaves later information unavailable. These automatic gates use same-instrument OHLCV. Agent 1's separate frozen-panel engine supports peer features.

An immutable hypothesis stores its claim, scope, source identity, uncertainty and falsification conditions. Relationships connect observations, strategies, mathematical features, experiments, questions and evidence. Measured disagreements create explicit conflict links, and follow-up comparisons can put competing hypotheses on the same events. Operational failures, missing data and no meaningful difference leave uncertainty visible. The planner gives an informative rejection credit and excludes overlapping observations from independent information counts. These counts and heuristic priorities carry no statistical or causal interpretation.

### Attributed episode intake

`adaptive_episodes.pull_replay` reads a separate replay database through Agent 2's public manifest and evidence readers. It verifies the experiment, origin, immutable row identities, hashes, contiguous sequence and matched episode references, then commits research effects and receipts together. A repeated page is a no-op. An altered, missing or differently scoped stream fails closed. The caller supplies a fixed research scope for the tape. The producer manifest establishes synthetic or retained-development origin. A completed simulated loss, an unfilled attempt, an intentional abstention and missing decision evidence retain different classifications. A measured advantage of an entering arm over an abstaining arm raises a missed-opportunity question using the pair. It yields no extra win. This intake is an explicit offline command against retained experimental data.

### Offline examples

Use `requirements-verified.txt` and disposable SQLite databases. Run the complete synthetic demonstration with the actual director, Agent 1 expression evaluator and Agent 2 episode feed.

```sh
python offline_suite.py test_adaptive_research
python -m adaptive_episodes RESEARCH.sqlite REPLAY.sqlite EXPERIMENT_SHA --origin synthetic --scope trend_up
python -m research_report RESEARCH.sqlite --origin synthetic --scope trend_up
```

The uptake example uses the ID returned by `experience_replay.run_replay`. Repeat the command to process the next page of up to 100 rows. The report shows claims and uncertainty, evidence references, attributed decisions, unsuccessful tests, pending work and unresolved questions. It lists independent information yield, overlap, inconclusive attempts and the latest daily frozen-fixture examination. The examination uses isolated synthetic data and does not supply production lessons.

The synthetic director selected an expression comparing volume against its prior rolling mean. The registered gate comparison supported its scoped hypothesis on that fixture, and the next study compared its opposite gate. On a disjoint panel Phoenix replaced an initial screen with a one-clause refinement citing the earlier evidence. In a separate actual V2 replay, attributed cost and fill receipts produced the exact simulated loss `-0.0309697625` USD. A paired positive-entry fixture produced a missed-opportunity question and one win. Market profitability, external data quality, installed resource usage and causal attribution remain unverified. F16 stays held, the statistical protocol allowlist stays empty and Alpaca remains GET-only.

### Verification

The pinned base passed 343 application tests in 46.423 seconds. At the verified V2 application head all **376 tests** passed in 58.906 seconds with `python offline_suite.py` on Linux CPython 3.12.14. The focused adaptive suite passed nine tests. The integrated producer delivery suite also exercised Agent 2's restart, missing evidence, stale-receipt, partial fill and cancellation regressions. Pip dependency checks passed against the existing locked environment.

## V2.1 legacy research diagnostics · 2026-11-29

Base `525f9cfb7e2efec5c9cc8faffb88c4d97c4ffeeb`, branch `phoenix/v2-1-learning`. The old archive counts came from the operator audit. The private Oracle archive was not accessed from this workspace.

### Operator runbook

Use a consistent, standalone SQLite backup of the old `hourly-paper-1` database. If available, obtain a separate consistent backup of the old learning file. Use a private working directory, outside the running service and Git checkout. The importer opens snapshots read-only and rejects adjacent WAL, SHM and journal files. A private archive contains raw strategy, rule and reflection text. Restrict distribution to the aggregate report.

```sh
python -m legacy_research import /private/hourly-paper-backup.sqlite /private/legacy-diagnostics.json \
  --learning /private/legacy-learning-backup.sqlite
python -m legacy_research report /private/legacy-diagnostics.json
```

Omit `--learning` when that backup is unavailable. Its state remains unknown. An empty supplied sidecar is distinguished from an omitted, nonempty or unrecognized one. The archive includes the full snapshot SHA-256, original row timestamps and separate hashes for candidate definitions, trial metrics, rules and reflections. The accepted rule column is `rules.text`. The importer counts decisions and fills without copying their records. It caps each source at 64 MiB, imports at most 20,000 rows per selected table and caps the output at 32 MiB. Output is private and published atomically. An identical retry at the same path succeeds. A different archive needs its own new path.

Optional staging adds only typed diagnostic questions to an existing, explicitly research-role database under its writer admission. Use a detached research ledger for this procedure. The importer itself does not open a research database.

```sh
python -m legacy_research stage /private/legacy-diagnostics.json /private/research.sqlite \
  --origin historical --scope trend_up
python -m research_report /private/research.sqlite --origin historical --scope trend_up
```

The research report is available after the first committed research tick. A staged scope describes where to investigate next. The raw history stays in the diagnostic archive classified as unvalidated, dependent and potentially corrupted. No rule, strategy, lesson, spend or release receipt is produced by import or staging. Run the historical stage only with independently approved development data and use `--origin synthetic` for fixtures.

### Diagnostics and learning

The report distinguishes fewer than 20 recorded trades, explicitly unavailable inputs, repeated source/guard/regime/cut/phase cells, measured negative metrics, mixed signs in a repeated cell, other run failures, and a gap in decision attribution or durable learning. Categories can overlap. Zero recorded fills and an empty sidecar establish what the snapshot contains. They cannot identify the root cause of inactivity. Legacy positive or negative metrics carry no performance weight.

The adaptive director can use each typed question to rank a matching registered study. It keeps at most one question per finding available for a scope and excludes panels overlapping a previous registration for that finding. Older opposing results can still select a competing hypothesis on a disjoint panel after they leave the recent planner view. Reported conclusions remain tentative, contested or unresolved. The existing five proposal lanes, exploration allocation, heavy worker and daily variant budget apply.

The historical-shaped synthetic fixture reproduced 78 retired candidates with 12 distinct source/guard pairs, 156 trials, 156 reflections, 78 unvalidated rules, and 184 unassigned decisions with zero fills and an empty learning file. A quarantined repetition question led the director to register a numerical feature gate on synthetic data. Its exploratory receipt cited fresh evidence and then led to a matched opposite-gate comparison. The experiment used no champion or broker fills. A separate actual Agent 2 replay with an unavailable feature generated an entry-attribution question with zero fills and no simulated win or loss.

### Agent 2 integration

For a newly scheduled synthetic quote replay, call `adaptive_episodes.pull_replay(research, replay_store, experiment_id, origin, scope, expected_archive=archive_id)`. A retained development replay also supplies `approval=ReplayApproval(...)` from an independent catalog. Agent 4's verifier checks the declared point-in-time tape and calendar, regenerates results under the existing heavy-worker fence, and rechecks partition eligibility in the learning transaction. An occupied fence leaves the caller free to retry without changing the receipt. A scheduled stream commits its archive pin with its effects and cursor, and raw fixture packets cannot enter it. Existing synthetic deliveries retain their entry point. Older unpinned retained receipts remain in the ledger and cannot be extended under a new approval. Agent 2 owns producer scheduling and the V2 endpoint. Agent 4's verifier and its three regressions are carried byte-for-byte from `03f07fd373555837b290d2638fed21fdbd550979`. [Agent 2 coordination](https://github.com/asadtft789-netizen/pc_ai_trading/pull/17#issuecomment-7255404172) · [Independent admission review](https://github.com/asadtft789-netizen/pc_ai_trading/pull/23)

F16 remains held. The release list stays empty and the actual Alpaca gateway remains GET-only.
