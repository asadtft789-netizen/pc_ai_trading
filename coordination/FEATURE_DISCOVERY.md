# V2 exploratory feature discovery

Agent 1 owns the V2 expression evaluator, the point-in-time development panel, and the discovery worker. Agents 2 and 3 can review this interface before using the output. V2 artifacts have their own version and remain exploratory. The existing forecast, campaign, and activation paths continue to use their frozen definitions.

- `feature_expression.Expression.from_dict` validates a versioned mathematical expression. Its canonical definition, identity, units and history requirements can be serialized independently of scores.
- `feature_discovery_panel.freeze_panel` reads the existing observation and protection ledger. It freezes approved instruments, schedules, receipt cutoffs, input facts and split boundaries before search. The feature evaluator consumes completed observations, with explicit clocks and missingness.
- `feature_discovery.advance_search` uses the existing development job ledger, worker fence and shared daily budget. Each new variation takes one slot.
- `feature_discovery.export_feature` exposes the frozen expression, threshold rule, provenance, readiness and reproducible values. Agents 2 and 3 should treat the version and source digest as part of the definition. Agent 4 can compare an independent replay against the exports. A V2 artifact carries no routing or order authority.

## Expression and input semantics

The `phoenix-math-feature-v1` definition has an `expression` tree and a `version`. Leaves are typed OHLCV inputs from `self` or an approved peer and bounded scalar literals. Operators are `add`, `difference`, `multiply`, `ratio`, `lag`, `mean`, `volatility`, `slope`, `correlation` and `standardize`. Rolling volatility is the population standard deviation. Slope is the least-squares slope per scheduled target observation. Standardization includes the current completed observation. Lag and windows count scheduled target slots. The canonical definition sorts commutative operands and includes the complete tree. Metadata gives dimensional exponents in USD per instrument unit, traded units and scheduled observations. Additive operands must have the same dimensions. The evaluator caps depth at six, total nodes at 24, each lag/window at 32 and cumulative lookback at 64 observations.

`freeze_panel(path, target, peers, first, last, as_of)` reads an initialized research database. Dates are inclusive and the capture is bounded to 180 calendar days and six peers. The eligible targets are AAPL, MSFT, NVDA, TSLA, BTC/USD and ETH/USD. SPY is an additional research anchor. The panel uses full XNYS hours and UTC-hourly crypto windows. A peer joins at the latest **scheduled** peer completion at or before the target cut, less than one hour old and received by the target cut plus 120 seconds. A missing scheduled peer stays missing. The panel excludes short closing bars and quarantined or unverifiable records. It retains original event and receipt time, feed, content hash and OHLCV. Every computed value reports the latest receipt time of its dependencies. A receipt predating completion is invalid.

The freeze reads only eligible scheduled cuts. It excludes reserved, consumed and registered prospective dates per source market and records the admitted historical exposure in the same transaction. A crypto bar at midnight checks both date partitions. Protected target gaps reset history. An excluded peer slot remains unavailable, including in a downstream rolling window. The stored panel freezes the schedule, cuts, input vintage, protection set and four chronological development blocks. Newly protected dates invalidate that panel before evaluation or export.

## Running the experiment

Use the pinned Python environment and an initialized, disposable or appropriately authorized research SQLite database. This example uses an offset-aware snapshot cutoff and an existing panel identity.

```sh
python -m feature_discovery --db RESEARCH.sqlite freeze AAPL 2025-01-06 2025-04-04 2025-04-05T12:00:00Z --peer BTC/USD --peer SPY
python -m feature_discovery --db RESEARCH.sqlite search PANEL_ID --limit 5
python -m feature_discovery --db RESEARCH.sqlite export PROMISING_JOB_ID
```

Repeated search calls resume the same frozen panel and evaluator. The requested limit is at most 25 advances per call, with a total of 100 per panel and evaluator. Exploratory families cover cross-market spreads, momentum, dispersion, intrabar shape and interactions. The engine starts with all five families and continues periodic breadth search. It mutates promising prior candidates and combines evaluated parents. Each attempt, including structurally invalid or duplicate proposals, uses the existing shared daily development budget. A restart resumes the same frozen request through the existing job fence. The CLI uses existing memory and disk admission. Agent 3 can pass its existing admission object when calling the API. Scheduling in the research daemon remains an explicit integration step.

The label is the next completed target bar return within the same session, or within the same UTC crypto day. Three expanding development folds use one session of embargo per fold. The evaluator rejects arithmetic errors, inadequate coverage, constant outputs, affine duplicates and repeated threshold decisions. Direction is fitted on the earlier fold. Admission to the promising list requires a mean signed Pearson correlation of at least 0.15, at least 0.05 in each fold and a consistent direction. The exported threshold is the upper median of usable development values. This is an adaptive screen over development data. It has no independent calibration, multiple-testing guarantee, cost model or performance claim.

## Artifact delivery

`export_feature(path, job_id)` reproduces one accounted, promising job. The `phoenix-feature-export-v1` artifact includes the feature definition and identity, unit/history metadata, panel and evaluator digests, target, cutoff, frozen threshold and labeled origin. Each value row contains UTC period end in seconds, availability in nanoseconds and an exact hexadecimal Float64 value. Unavailable or invalid data has null value and an explicit status. The definition, panel, values and threshold are frozen for downstream replay. `feature_discovery_panel.read_panel` retrieves the input artifact with its original rows for reviewers with research read access. Byte-exact replay depends on the pinned runtime and evaluator source.

Agent 2 should leave discovery artifacts outside supervisor authority. Agent 3 can consume the definition through an explicitly versioned exploratory interface and schedule bounded calls under the existing budget. Agent 4 can independently replay serialized definitions against the retained panel. The export establishes reproducibility of this software screen. Market source authenticity, coverage and predictive benefit still require independent evidence.
