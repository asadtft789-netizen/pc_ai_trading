# Phoenix V2.1 independent validation

Review 29 November 2026. Base `525f9cfb7e2efec5c9cc8faffb88c4d97c4ffeeb`, integrated PR #17. F16 remains active. The release allowlist is empty, Alpaca is GET-only, and the consumed windows are outside all new evaluation inputs.

## Evidence intake

The repaired PR #17 first-admission checks reject altered net cash, an altered paired delta and an unsupported causal claim. The focused characterization command returned three PASS results on the pinned base. The next probe altered both the exit fill and the paired delta so that the independent Decimal arithmetic agreed on a fictitious +$0.046975 gain. Both rows passed the original content-hash read and the accounting audit. The approved V2.1 reader rejected them against the regenerated checkpoints and evidence, with no learning effects. The genuine fixture closes at -$0.0639695. The independent tests also reject a changed source manifest, a rebased experiment ID under the original approval and assignments to another valid regime or an unknown scope. Valid deliveries resume from their committed sequence. A newly consumed dependency closes intake before reading the source.

For a retained market replay, provide a separate operator-controlled JSON approval, version `phoenix-retained-replay-approval/1`, with `experiment` (the pinned manifest ID), `archive` (the approved original source content ID), `tape` (the canonical serialized replay input digest), `scope` (the independently assigned research regime) and `dependencies` (every label, quote, feature and cross-market source session as `[scope, YYYY-MM-DD]`). Use the admitted research ledger with those dates explicitly approved for development. Bind the approval from a trusted source inventory held independently of the replay database. Hashes and replay check identity and consistency, while the approval process establishes source provenance and scope. A self-approved archive supplies no independent market evidence.

```sh
python -m adaptive_episodes RESEARCH.sqlite REPLAY.sqlite EXPERIMENT_SHA \
  --origin retained_development --scope trend_up --approval APPROVAL.json
```

The retained reader checks calendars and protections, replays the full retained tape in a disposable database using the pinned engine and compares the exact completed source checkpoints and evidence. It commits only the next verified page, rechecking protections and binding the approval in the same research transaction. Finish the source replay before intake. The existing replay limits still bound the work. Retained reads pin the approval's archive on every page and acquire the existing heavy-worker fence. Scheduled callers may also pass `expected_archive`; it must agree with the approval. Release the producer's fence before invoking learning intake. Local synthetic fixtures remain a separate origin, with arithmetic and identity checks. Reuse of an archive provides dependent descriptive observations even after a valid replay.

## Oracle screen

The supplied Oracle summary reports **78 evaluated windows, all below 20 trades**, averaging **6.32 completed trades**, with **16** at most and **zero positive PnL**. All 78 failed adequacy and all failed the positive-PnL condition. This identifies a sparse and unprofitable observed screen. A shortfall against the 20-trade floor does not quantify power against a specific alternative, establish the absence of predictive signal, establish why PnL was nonpositive, or make the 78 potentially overlapping evaluations independent.

The integrated legacy code requires at least 20 trades, positive PnL, acceptable drawdown and a clean simulator result. A separate adaptive endpoint requires at least 20 completed episodes, 10 differing event timestamps and 10 differing episodes. The current ingestion default uses 60 calendar days for training and 14 for evaluation. The legacy evaluator gates on the configured universe, feature readiness, observed regime, guard and full-hour intervals before simulator constraints. Warm-up resets after gaps, thin regime exposure, sparse signals, unavailable quotes, position overlap and execution can each reduce closed-trade counts. These are concrete checkpoints in the reviewed source. Attribution to any one checkpoint on Oracle requires the actual deployed revision and per-window records.

Use a sanitized SQLite snapshot containing the original `trials` metrics, or a detached diagnostic export of exactly those evaluations. The report reads existing `validation` and `development_validation` metrics only, reports counts by recorded phase and leaves malformed outcomes outside the valid summary. It never reads the consumed price observations, evaluates a strategy or creates a learning or evidence row. Request UTC window boundaries and overlap, model and source hashes, per-interval coverage and receipt times, readiness/regime masks, attempted and opened trades, completed trade timestamps and cost assumptions to locate the bottleneck. The Oracle snapshot and source logs were unavailable to this review.

```sh
python -m oracle_screening SANITIZED_SCREENING.sqlite
```

## Operator benchmark on newly approved data

Run offline with `requirements-verified.txt` and a research ledger whose existing partition records include all declared source sessions. Require independent original-vintage prices, event and receipt clocks, feature-generation receipts and an independently archived immutable manifest. Reconcile the previously consumed dates before admission. The command preflights these partitions before opening the outcome file. It registers the full search and records its report immutably. Changing the inputs, trial family or thresholds creates a new study record and accounts for overlapping earlier work. It does not search for a winner or replace the registered F16 procedure.

```sh
python -m development_benchmark --ledger RESEARCH.sqlite \
  --plan PLAN.json --rows SESSION_RECEIPTS.jsonl --out NEW_REPORT.json
```

The plan contains exactly these fields.

| Field | Format |
| --- | --- |
| `version` | `phoenix-operator-development-benchmark/1` |
| `first`, `last` | Inclusive XNYS dates. Preserve all scheduled sessions, including gaps. |
| `dependencies` | Complete array of `[scope, YYYY-MM-DD]` pairs. Include the target sessions, label and lookback sessions, and every peer market's source dates. |
| `provenance` | `instrument`, `archive`, `inputs`, `feature_contract`, `rule_contract`. All except instrument are pinned SHA-256 identities. `inputs` is the canonical `learning_loop.digest` of the ordered normalized row bodies without `day` keys. |
| `rows_sha256` | SHA-256 of the exact JSONL file bytes from the independently verified extractor. |
| `models` | The full array of `Model` specifications. Declare name, kind (`ridge`, `logistic`, `stump`), feature names, supported penalty, proposal provenance and optional parent. Include simple, generated and ablation versions where budget permits. |
| `design` | A `Design` object. The default is 80 fit, 32 calibration, 2 embargo at each boundary, three 40-session tests and 20 minimum matched sessions. Optional fields use the protocol defaults. Declare cost stresses including zero. |
| `feature_search` | Full upstream trial receipts with immutable ID, disposition, cutoff `evidence_through` and optional parent IDs. All must predate the first fit boundary. |
| `generated_columns` | Map from generated column name to `{artifact, expression, trial}` SHA-256 identities. `trial` names an evaluated feature receipt. Link any model using generated inputs to one of its upstream evaluated trials. |

For the Agent 1 path, retain each full search batch including failures and duplicates, the exact feature expression and original point-in-time receipts, and its committed selection time. Use a subsequent approved development panel and evaluate the frozen expression without refitting or reselecting. Normalize each daily feature by the last eligible declared event and its original receipt known by the cutoff, or leave it missing. Independently reconcile the generated receipt values to the retained expression and input observations before pinning the file. The command checks normalized data and pins. This operator boundary relies on the independent extractor and the approved source inventory for source authenticity and completeness.

Each JSONL line contains `day`, `features`, `rule`, `regime`, `opening`, `closing` and `label_available`. Each ready feature, rule or regime contains `value`, `event`, `available` and its exact `dependencies`. Clocks are UTC epoch seconds. Decision time is one second before the regular open. Rule votes are 0 or 1 and regime labels are -1, 0 or 1. Omit a missing feature or encode it as null. For a missing label set all three target fields to null. Include unavailable rows on their original dates. Report buy-at-open/sell-at-close costs as a proxy. The economic diagnostic requires 20 matched completed model longs without certifying aggregate skill, dependence, or trade effects.

The report presents scheduled, scored, abstaining, unknown and matched economic counts. It compares daily matched forecast loss against neutral, history, previous-session and typed rule predictions. It reports matched modeled returns at the most adverse declared cost plus the study's full cost grid. Calendar-block averages at lengths 3, 5 and 10, per-window summaries and leave-one-window-out sensitivity describe variability. A missing observation leaves its original hole; incomplete blocks and trailing dates are counted. These values are descriptive and supply no confidence interval or effective sample size. The report carries every registered model and all upstream attempts, prior overlapping study counts, matched comparison counts, no selected winner, and no estimate of the real false-discovery rate. The existing V2 noise fixture shows why this distinction matters. Three purely noisy trials beat all their baselines by chance.

## Owner integration

- **Cross-market scheduler at `896ca374e2f81276c5c49a83f6ca1758274d2770`.** The historical daemon hook calls the actual scheduler, repeats one durable slot with a single charge, and leaves the synthetic path isolated. Missing timely BTC/USD inputs cause abstention with no charge. New peer consumption invalidates the sealed panel. An independent sparse-target probe retains just two of five scheduled labels per ordinary session. The scheduler reserved one slot and the evaluator then rejected it as insufficient. The precheck computes coverage only over observable labels, while the evaluator uses scheduled labels. The owner needs to use the scheduled per-fold denominator before reservation and preserve the existing 60% requirement. The characterization exits 1 on the current head. The regression script accepts an independently declared regime in order to isolate this precheck from the regime classifier.
- **Replay scheduling boundary.** The actual Agent 2 replay produced a partial checkpoint and inherited its ID after restart. The approved reader refused the partial source, refused intake while the real shared worker fence was held, then committed exactly three receipts and zero on repeat. Approval and protection checks apply at receipt commit. End-to-end automatic scheduling requires the Agent 2 continuation. No scheduler executable was available on the reviewed base or the published owner heads at this check. An approval-aware scheduler must finish the sealed tape, release the producer fence and call the reader with the pinned archive and approval.
- **Legacy diagnostic importer at `d24586e2cf8d101adfa254684bb858eee94722d6`.** Independent checks passed using an original-format SQLite fixture with contradictory outcomes, malformed repeated JSON keys, a fabricated high PnL and an unsupported 99% claim. The importer left source bytes intact, created only typed diagnostic questions, deduplicated replay, and refused the supervisor store. Predictive lesson counts, observed study yield and report claims stayed empty. A diagnostic ID failed certificate lookup. An overlapping calendar could not reuse the staged question as new information. The detached archive hash verifies integrity. Archive origin and the accuracy of its diagnostic counts still rely on the source and the independent database copy. Only fresh verified development experiments can generate measured evidence.

## Verification commands

CPython 3.12.14, the existing pinned environment and disposable SQLite. The base passed 396 tests in 53.625 seconds with no skips. The eleven V2.1 focused tests passed, including the operator CLI on a synthetic receipt fixture. The development benchmark has no eligible real-market input in this review.

```sh
python -m pip check
PYTHONPATH=. python handoffs/v2_learning_independent.py --characterize
python offline_suite.py test_v21_replay_admission test_v21_benchmark
python offline_suite.py

# Point PYTHONPATH at Agent 1's disposable checkout at the pinned SHA.
PYTHONPATH=../v21-agent1:. python handoffs/v21_discovery_scheduler_review.py -v
PYTHONPATH=../v21-agent1:. python handoffs/v21_discovery_scheduler_review.py --characterize
PYTHONPATH=../v21-agent3-latest:. python handoffs/v21_legacy_diagnostics_review.py -v
```

A first direct invocation of the historical probe needed the repository on `PYTHONPATH`. Two early daemon fixture attempts missed the scope: the supplied clock did not cover the completed training-week boundary, and the stubbed regime marked sessions before the first SPY receipt as ready. The corrected test uses an eligible clock and masks those dates. The standalone sparse-coverage characterization deliberately remains a failing check while the scheduler still spends the slot.
