# Phoenix V2 experience interface

Base `f3de74df13a4bb22f9c2ace0c81e5f6543eda9fd`. Owner work can branch from this pinned integration base or from the V2 coordination commit. Publish a draft or an exact SHA with the changed files, interface revision, fixture provenance and measured acceptance results. Agent 2 owns the replay, experimental execution, store and final V2 integration. Agent 1 owns feature definitions and their source lineage. Agent 3 owns proposed declarative strategies and downstream learning receipts.

## Endpoint and inputs

`experience_replay.run_replay(path, tape, arms, assumptions, *, through=None)` is the offline Python endpoint `phoenix-experience-replay/v2`. `through` is the optional inclusive zero-based checkpoint. The identity binds the full retained tape, arm definitions, canonical risk policy, assumptions, and executing source. Identical inputs resume the same run. A changed input creates a distinct experiment. Use a separate disposable SQLite path. V1 next-open development and frozen marked campaigns retain their existing interfaces and identities. V2 uses development-only observations or explicitly synthetic fixtures and writes no release, broker, supervisor or legacy learning state.

- `ReplayTape(origin, archive, feature_schema, symbols, ticks)` binds the source archive and schema identities. Origins are `synthetic` and `retained_development`. Use an archive accepted for development and retain its source bytes, original receipts and partition approval outside the replay store. Protected, held-out or prospective campaign data must stay outside this endpoint.
- `ReplayTick(at, session_open, session_close, quotes=(), features=(), cut=None)` is one strictly chronological poll. Quotes are retained `(portfolio_events.Quote, portfolio_lineage.SourceStamp)` pairs. Source timestamps must be timezone aware, with observation no later than receipt and receipt no later than the carrying poll. Explicit empty polls preserve missingness. `cut`, when present, schedules one completed signal opportunity per symbol. A frame does not acquire observations from later polls.
- `FeatureSample(symbol, start, end, atr, values, stamp)` carries named tuples of Boolean, Decimal or unavailable values. The stamp binds the completed cut and actual availability. Agent 1 maps approved retained observations and registered features into this envelope. Missing or unfamiliar values remain unavailable. The envelope can carry newly registered names while the current evaluator only consumes features declared in its strategy interface.
- `Arm(name, strategy)` uses a canonical Agent 3 `research_spec.StrategySpec.to_dict()` or `None` for the cash comparator. No generated Python, broker callback or mutable account is exposed to a candidate. New evaluator formats require an explicit interface revision and fixture demonstrating identical interpretation and availability. Research can distinguish missing evidence, a valid flat signal, and an entry veto.
- `ReplayAssumptions` binds deterministic simulated latency, fill fraction, cancellation race window, unknown acknowledgment, slippage, fees and path sampling limits. Apply canonical Decimal accounting, fractional quantity, risk and protection. An acknowledged intent or an assumed transport response is not a broker fill. Keep real Alpaca GET-only, F16 active and the release allowlist empty.

## Output and Agent 3 delivery

`read_evidence(path, experiment_id, *, after=0, limit=100)` yields ordered rows with a 1-based local sequence, immutable evidence ID and body. `episode/v2` carries the common opportunity ID, strategy and arm, cut and decision-time observations, decision and alternatives, execution lifecycle, path with explicit unknowns, excursions, costs, drawdown and outcome. `paired/v2` binds episodes to the same opportunity and shared inputs. It reports descriptive policy contrasts on this simulated tape. It cannot establish real causal effects, true broker execution, or statistical promotion. Overlapping episodes and matched arms are dependent.

Consumers commit their effects, the immutable evidence ID and local checkpoint in one private transaction. A repeated delivery of an identical ID is a no-op. The same ID with altered content or a missing source sequence must be rejected. A cursor is a delivery aid. Source evidence remains immutable and durable even when a reader uses an older cursor. Skip or record an explicit inconclusive effect for incomplete episodes rather than imputing outcomes. Agent 3 can develop against versioned contract fixtures without loading the replay store.

## Acceptance

Verify point-in-time receipts, unready/cash/blocked states, known and missing paths, spread and fees, delay, partials and cancel races, unresolved acknowledgment, stale quotes and cross-session exposures. A repeated run, a restarted run and a fresh run with the same inputs must preserve IDs, accounting and source sequence. Paired arms share market, timing and cost assumptions. Report measured fixture outcomes and unknowns separately from runtime, market, or statistical evidence.

## Integrated usage

Use `run_replay` with an archived poll grid and a frozen arm list. `session_ticks(observations, open, close, decision_polls)` adapts retained quote and completed-feature receipts. Preserve explicit empty polls. `resume_replay(path, experiment_id, through=...)` reconstructs the exact retained tape on the pinned source and numerical runtime. It verifies every existing result before appending later polls. `read_manifest` resolves common inputs for independent review. The evidence reader returns `sequence`, `id`, `experiment_id`, `body_hash` and `body`. An evidence cursor beyond its retained stream fails closed.

For an Agent 1 export, build an arm with `experience_discovery.discovery_arm(research_path, job_id, name, schema)`. Join the unchanged expression to a later approved panel using `discovery_ticks(research_path, later_panel_id, arm, ticks, quality=...)`. The bridge binds the actual job settlement and exact Float64 threshold. It rejects earlier starts and the training panel. Discovered observations carry their own receipts, with submicrosecond receipts rounded forward. A late derived value does not defer or rewrite another arm's decision. The direct `feature_key(binding)` fixture adapter supports pinned Decimal threshold rules. Plain declarative Agent 3 candidates use `Arm(name, StrategySpec.to_dict())`.

Agent 3 receives actual producer packets with `python -m adaptive_episodes RESEARCH.sqlite REPLAY.sqlite EXPERIMENT_SHA --origin synthetic --scope trend_up`. The research transaction rederives episode cash from attributed fills and checks paired decisions and differences. It rejects unsupported claims and conflicting delivery. An archive is one descriptive dependence group even across simulated cost variants. This requires a trusted local source path and an authorized development archive. A packet digest verifies byte consistency and the arithmetic audit verifies attribution. Market source authenticity and completeness require separate evidence. Automatic replay scheduling and external market qualification remain open.

## Simulation assumptions

Order events advance on the poll grid. The delay and cancel settings refer to polls. Entry acknowledgments can stay unknown until a simulated lookup. Unknown entries retain their reservation, and this model books no hidden fills before lookup. During an acknowledged cancellation window a new qualifying quote can fill the reserved remainder. Once protection or a halt triggers, the model suppresses new entry fills and independently works confirmed owned quantity. Fill capacity is a deterministic fraction of the original order per new eligible quote, floored to the canonical step. There is no depth, queue, hidden venue activity, or estimated fill probability.

Buys pay the ask and sells take the bid, with optional adverse basis points rounded against the arm to the declared synthetic price step. A delayed buy still respects the reserved limit. The policy applies the fixed fee once to the first fill and the turnover fee to each partial. The signed excursion fractions use observed bids relative to the first entry fill, or the decision-time bid for context. Missing, stale and unsampled intervals stay unknown. A sell can remain unresolved at tape end. The arms start with the same $10, see one common chronological tape and use the same canonical limits, sampling and costs.

## Reproduction

```sh
python offline_suite.py test_experience_replay test_feature_discovery test_adaptive_research \
  test_discovery_validation test_discovery_claims handoffs.v2_experience_independent \
  handoffs.v2_feature_independent handoffs.v2_learning_independent
python offline_suite.py
PYTHONPATH=. python handoffs/v2_learning_independent.py --characterize
```

The seven-poll partial-cancel fixture produced one buy and two protective sell fills, an observed net of -$0.0309697625, $0.0204947625 in estimated fees and $0.000925 simulated slippage. Observed adverse/favorable excursions were -6.1% and +2.1% relative to the fill reference, with one unknown bid sample. The identical cash arm finished at $10. The independently authored stop fixture reproduced -$0.0639695 and left equity unknown during its missing poll. The actual discovery-to-replay fixture found a receipt at cut plus eight seconds. A decision four seconds after the cut abstained, while the decision at nine seconds used the feature. See [statistical validation](../handoffs/V2_DISCOVERY_VALIDATION.md) and the [test record](../TEST_RESULTS.md).

## Reviewed V2 inputs

| Owner | Published input | Integration evidence |
| --- | --- | --- |
| Agent 1 | PR #18 at `74be8cc56a8654b882d213edf6573174fbe98504` | Exact ancestry, point-in-time expression on a separate panel, exact threshold and receipt timing. |
| Agent 3 | PR #20 at `d281b5a7ea0a5d29d09dbddab2e33121ac2d43c1` | Exact ancestry with Agent 1 and early Agent 2 dependencies retained, actual replay intake and idempotent durable receipts. |
| Agent 4 | PR #19 at `b13c2c850140bb373caf2e43c198be85b5a4657e` | Exact ancestry and independent feature, execution and learning checks. First-admission probes for altered episode net, paired delta and causal claim now reject atomically. |
| Agent 5 | PR #21 at `c53161ff029ddce488e0d28ae918fc792581fce9` | Exact ancestry, separate portable research session and archive. The merged callback retains adaptive planning and reuses reserved proposals after interruption. |

Alpaca stays GET-only. F16 remains active and `RELEASED_PROTOCOLS` remains empty. Independent market replay, calibrated execution assumptions and statistical release remain held.

The [portable research runbook](../deploy/phoenix/PORTABLE_RESEARCH.md) starts a confined synthetic research callback, archives its stores and serves a local read-only projection. It is a separate lab workflow from the retained quote replay endpoint. It earns no installed qualification or 48-hour soak evidence.

## V2.1 scheduled delivery

For newly scheduled deliveries, freeze the producer experiment ID, provenance, research scope and approved retained archive identity. Pass all four to the existing verified reader, including the archive pin on every retry.

```python
pull_replay(research_path, replay_path, experiment_id, origin, scope,
            expected_archive=approved_archive_id, approval=retained_approval)
```

For synthetic inputs omit `approval` and pass the schedule's archive identity on every delivery. For `retained_development`, supply Agent 4's `ReplayApproval` from the independently retained catalog. In that case the approval pins the archive and the optional explicit archive pin must agree. The CLI uses `--expected-archive` and `--approval /private/replay-approval.json`. Use the approved entry point after releasing the producer's heavy-worker fence. Verification acquires the same research fence and reports a busy worker without committing a receipt.

Research commits the pin, evidence, learning effects and receipts together. For retained inputs it verifies regenerated evidence and rechecks development partition eligibility inside the learning transaction. It refuses raw-row delivery to a pinned stream and refuses retroactive pinning of an existing unpinned stream. Market-source authenticity still depends on independent archive approval. Legacy diagnostic imports never supply episode evidence.
