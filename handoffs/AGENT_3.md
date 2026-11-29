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
