# Historical research sandbox

This service uses the completed V1, V2 and V3 lab directories on Server 2. It runs as `phoenix-history` with a private ledger under `/var/lib/phoenix-history-sandbox`. The systemd service has a private network namespace, a 192 MiB memory ceiling, 25% of one CPU and one worker at a time. The examined archive remains frozen. The original historical importer rejects bars at or after December 14, 2026 UTC. The signed December 14–16 campaign, broker and collector stores are outside the service's authority.


V2.5 failed staging review. The V2.5.1 correction is review-only. [V2.5.1 audit handoff](V251_AUDIT_HANDOFF.md)

The V2.5.1 forward extension supports daily exploratory learning on separately authorized fresh cohorts. Review its source, receipt and checkpoint requirements before authorizing intake. [Forward research operator workflow](FORWARD_RESEARCH.md)

## Termux

Use the existing verified Server 2 SSH host key and operator login. The Termux driver reuses the interpreter in the installed sandbox unit and keeps the `/usr/bin/env` launcher. A fresh installation uses the pinned interpreter under `/opt/phoenix-v22`. The optional `PHOENIX_HISTORY_PYTHON` override takes the absolute path of an existing verified interpreter under `/opt`.

Use the corrected pinned Termux command once the deployment hold is lifted. The bootstrap script and Git archive have separate SHA-256 pins. The previous release at `2cd5cf7cf6876183e0323eca94b3ad22e88fec7f` is withdrawn. A new installation verifies the lab files and custody links and stages the timer paused.

On an existing installation the upgrade waits for any active sandbox job to finish and saves a verified SQLite backup under `/var/lib/phoenix-history-sandbox/backups`. V2.4 appends the operator-reported benchmark and freezes the examined 2025 queue. The sandbox keeps existing requests, predictions, results and lessons. The new launcher is applied through a service drop-in. The installer resumes the timer only if it was active before the upgrade. A paused timer stays paused. Research uses NumPy already in the pinned Python environment.

V2.4 reads any surviving V2.3 forecasts for diagnostics and has a separate prospective registration for event-based research. See [Alpha research](ALPHA_RESEARCH.md) for the benchmark, source approval, packet contract and bounded evaluation.

V2.4.1 stages a separate worker for up to 10,000 registered development hypotheses per campaign. The existing timer drives it only after a reviewed development packet and campaign are registered. See [Alpha discovery](ALPHA_DISCOVERY.md) for its evidence contract and limits.

V2.4.2 keeps historical development on HOLD. Use the owner-supervised profile to recover original exposure records and verify checkpointed backups. The earlier data-source review remains available as a record of the proposal. [Owner workflow](OWNER_RESEARCH_INTEGRITY.md) · [Historical source proposal](HISTORICAL_DEVELOPMENT.md)

## Evidence and scheduling

- Import reads the 24 Binance BTCUSDT and ETHUSDT monthly ZIPs. It checks the original checksums, verified manifest links, twelve-column microsecond records and exact 5-minute clock. It retains every original bar field, monthly JSONL trial occurrence, V2 aggregate rule record, and the V1–V3 reports and plans. Rule arrays preserve integer, finite decimal and string parameters in their original order, including `[3, 0.005, "momentum", 12]`. Original scripts are hashed as provenance and are never executed. V2 references the same January–June data, which the sandbox reads once.
- The reported 210,240 bars and 1,452 evaluations are an operator summary. The first import reports actual retained counts by lab and separates distinct monthly bodies from total retained rows. The planner uses archived gross/net pairs and a same-rule, same-cost comparison of V2 and V3 when all twelve monthly results are available. Those findings rank the cost and temporal-regime questions. A new measured cost failure can produce a half-frequency comparison. A measured temporal reversal or disagreement across regimes can produce a causal trend-gate comparison.
- The original paired evaluation keeps the January–June and July–December 2025 boundary. A signal uses completed past bars and the entry waits one additional full interval. The exact target path must be present within the same chronological partition and UTC month. Unexplained gaps exclude affected paths. Both arms use the same scheduled paths. Base and stress costs are predeclared exploratory scenarios of 20 and 40 basis points round trip. The endpoints require at least 20 differing episodes in each chronological partition and keep the gross and both net comparisons.
- The request, evidence window, dataset fingerprint, comparisons, uncertainty and learning outcomes survive restarts. A queued job resumes with the same identity and has three attempts. The history remains examined and exploratory. Once its evidence-linked tests are exhausted, the timer reports that state and preserves the unresolved need for fresh independent evidence. It does not generate extra variants to fill time.

## V2.3 adaptive opportunity discovery

The sandbox reuses all retained BTCUSDT and ETHUSDT 2025 bars. It hashes the original OHLCV rows and dispute state before admitting the new evaluator. Forecasts use synchronized completed bars, up to 24 hours of contiguous warm-up, price movement, volatility, relative strength, trade counts, volume, and taker-buy share. The 1, 4, 12 and 24 hour targets enter at the open after one full extra five-minute interval. Each horizon has its own UTC lattice. No prices are imputed. A future gap leaves the forecast in memory with an unavailable outcome. A selected signal with an unavailable target blocks a positive candidate result.

Six 42-day walk-forward tests expand the training window. Each fits its own imputation-free scaler and Ridge and logistic coefficients. A separate earlier 28-day calibration window supplies empirical 90% residual intervals and calibrates the probabilities of covering 20 and 40 bps. A full 24-hour target-plus-latency embargo separates training, calibration and test. Nominal coverage is checked against observed coverage and has no guarantee under time dependence.

The loss comparisons use the zero-return and asset-specific training-only history baselines on matched clocks. For ablations, models with added features also face their registered parents. BTC and ETH losses are combined by UTC day, then by calendar week. The exploratory test uses the more conservative of centered circular bootstraps with two-week and four-week blocks, a minimum of 24 usable weeks, and a Bonferroni adjustment for all 96 possible comparisons, including unrun slots. Fixed earlier and recent eight-week diagnostics track loss and coverage deterioration. This procedure is a development diagnostic. F16 remains in force.

The planner uses archived cost and temporal failures to order baseline questions. Observed forecast or cash failures then motivate testing either flow or cross-asset features. Matched ablations measure the contribution of each set. The engine tests their combination only after both single additions reduce loss on matched clocks. The four horizons and four declared feature sets bound the comparison family. One existing worker runs at most four sandbox jobs per day across both the old and new evaluators. Identical requests reuse their IDs. A different model producing the same entry sequence cannot create a second economic candidate.

Only positive expected net return after 40 bps and at least 60% calibrated probability of covering that cost qualify for ranking. Each per-horizon replay takes at most the top ranked asset per entry clock. The existing cash-relative gate applies the 0, 20 and 40 bps cost cases and all original position-sizing, exposure and capital-preservation limits. The report separates calibration, relative forecast improvement, absolute cash performance, drift and duplicate decisions. Each horizon evaluates its own shadow account.

Forecasts and realized labels commit with the lesson and the existing durable job receipt. Each forecast retains its as-of decision, entry and settlement clocks, fold and fitted model identity, probabilities, gross interval, expected net and realized net. An interrupted attempt rolls back all of those rows and reuses its original registration. The read-only report exposes the frozen requests and fold artifacts.

All of 2025 is previously examined, including the out-of-fold slices. Replay uses exchange bar closure times and a delayed-entry assumption. The archive provides no executable fills or observed message-delivery times. Before a validation claim, freeze the candidate, feature and cost rules and decision clocks in a separately approved prospective registration. An independent reviewer must establish the source, untouched partition and supported evaluator before intake. This release consumes only the sealed 2025 sandbox archive. Its report shows `fresh_evidence: not_registered`.

The 210,240-bar synthetic fixture exercises all four horizons. The planner rejected price-only and relative features for the planted hourly effect and retained the flow result as exploratory. Both the hourly control and flow produced 12,024 out-of-fold forecasts, with one disputed target left unavailable in each. The flow model reduced mean squared forecast error from about 13,000 to 3 bps² on the deliberately planted signal. The largest worker peak observed was about 69 MiB RSS in the local fixture. These measurements cover the test fixture. The real Server 2 archive and installed CPU timing were unavailable in development.

## Decision quality and the cash default

The turnover experiment started with $10,000 of simulated capital. At 20 bps round-trip costs, the account ended at $1.51, a net loss of $9,998.49 (−99.9849%). The zero-cost profit was $2,077.80. At 40 bps round-trip costs, the ending balance rounded to $0.00. Phoenix made 8,973 trades compared with 17,801 for the original strategy. The run covered 34,976 historical paths and took 2.519 seconds.

The simulation used the full available capital in each of two equal initial asset allocations. Maximum drawdown was unmeasured and the original job identity was unreported. The corrected operator observation supersedes the earlier transcription. The ledger retains any earlier record and its citations for audit, and the report displays the corrected values as the effective evidence.

The new evaluator resets a $10,000 research account in each chronological half. It processes exits, marks and entries in timestamp order and charges fees on simulated entry and exit notional. The 0, 20 and 40 bps round-trip cases share opportunity clocks. The account targets 4% of equity per entry, caps entry size at 5%, and keeps at least 90% cash at entry. It sizes new entries against a 10% gross exposure limit and skips entries below $1. The gate tests held exposure and drawdown at observed bar opens and closes.

Each half must gain at least 25 bps over cash at base costs and remain profitable at stress costs. The base result also needs 20 completed trades, at least 5 bps net per dollar of entry notional, and positive net after subtracting its best trade. Base and stress require at most 5% peak-to-trough drawdown, at least $9,500 marked equity, and no sizing breach. These fixed research assumptions govern the new endpoint. Paired results remain available for diagnosis and the cash gate independently decides whether the economic hypothesis survived.

After the reported failure, the planner compares abstention with the half-frequency turnover signal and then tests selective entries using a causal trend regime and a trailing 12-bar return of at least 45 bps. It records the result once on the examined panel. Cash remains the default and successful diagnostics require fresh independently registered evidence for validation.

Inspect the read-only report on Server 2 with the deployed release and existing interpreter.

```sh
sudo -u phoenix-history /usr/bin/env "$PINNED_PYTHON" -B "$RELEASE_DIR/history_sandbox.py" report /var/lib/phoenix-history-sandbox/lab.sqlite
```

The report includes hypotheses, archived diagnoses, monthly effects, regime results and coverage. The production admission and F16 gates stay in effect.
