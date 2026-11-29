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
