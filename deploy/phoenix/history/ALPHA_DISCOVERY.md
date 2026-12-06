# Phoenix V2.4.1 development alpha discovery

V2.4.1 has its own development registry, `alpha-discovery.sqlite`, and a separate worker in `history_discovery.py`. The frozen 2025 ledger supplies the worker lock and freeze check. V2.4's `history_alpha.py` prospective study, registered windows and evaluator identity remain separate. Discovery produces research evidence with no authority to release a protocol, validate a strategy or place an order. Keep F16 active.

## Reviewed development dataset

Register one independently reviewed packet before importing it. The proposed development window starts on a UTC midnight in 2027 or later. It has 56 days of fitting, a one-day embargo, 84 days of screening, a one-day embargo and 196 days of development assessment. All periods use causal four-hour BTCUSDT/ETHUSDT decisions. The assessment window is part of development. Keep independently protected and prospective data outside all three periods.

The packet follows the [V2.4 JSONL episode format](ALPHA_RESEARCH.md#packet-and-one-time-assessment). Its rights holder or authorized reviewer checks the original receipts, source rights, acquisition clocks and protected calendar independently. Supply the review below and its independently issued SHA-256 of canonical JSON. Canonical JSON uses sorted keys, compact separators and ASCII encoding. Keep the rights grants, original receipts, reviewed receipt catalog and SHA confirmations with the packet. The engine checks the reviewed identities and byte pins. It does not authenticate a reviewer or independently recover originals from a venue.

| Review key | Required value |
|---|---|
| `version`, `scope` | `alpha-development-dataset-v1`, `development_only`. |
| `start` | Unix seconds at UTC midnight. Derive the final stop from the fixed periods above. |
| `packet_sha256` | SHA-256 of the exact JSONL bytes. |
| `bar_source`, `book_source` | Distinct reviewed source IDs matching all episode records. |
| `rights` | An object keyed by the two source IDs. Each entry contains `grant_sha256`, `allow: ["development","retain"]`, `from` and `through`. The grant must cover the entire packet calendar. |
| `provenance` | `reviewer`, `receipt_catalog_sha256`, `acquisition_clocks: "verified"`, and `origin: "market_reviewed"` or `"synthetic"`. A market packet must be settled. |
| `protected_partitions` | Reviewed protected intervals. Each object has `start`, `stop` and `ref`. An independently verified empty list is valid when there are no additional intervals. |
| `validation_registry` | Absolute canonical path to the actual V2.4 registry as maintained by its operator, with no symlink. |

The worker checks the reviewed exclusions and the current prospective registry before packet admission and before work. It opens the prospective calendar read-only and uses a rollback-journal read lock while working. If no prospective studies exist, the reviewer can provision an empty registry using V2.4's own `history_alpha.store(path, create=True)` in the chosen private directory. Protect the registry path and directory against unreviewed replacement. Discovery binds its file identity and fails closed on replacement or overlap. Back up both registries and keep the independent calendar synchronized. Future V2.4 approvals must exclude already consumed development intervals.

Using the pinned interpreter and installed release, register, import and start a campaign. Use the canonical discovery path beside `lab.sqlite` for timer service.

```sh
"$PINNED_PYTHON" -B "$RELEASE_DIR/history_discovery.py" register \
  "$DEV_REGISTRY" review.json "$INDEPENDENT_REVIEW_SHA"
"$PINNED_PYTHON" -B "$RELEASE_DIR/history_discovery.py" ingest \
  "$DEV_REGISTRY" "$DATASET_ID" development.jsonl
"$PINNED_PYTHON" -B "$RELEASE_DIR/history_discovery.py" start \
  "$DEV_REGISTRY" "$DATASET_ID" --hypotheses 10000 --family 32
```

Registration and import are idempotent. The importer verifies and hashes the same stream, rejects contradictory repeated bars and rolls back the entire import on incomplete evidence or a pin mismatch. It keeps one campaign per dataset. Failed or exhausted campaigns stay in the ledger. A different budget or overlapping dataset cannot reset that search.

## Autonomous search and stopping

Broad hypotheses cover market momentum and breakouts, traded volume and taker participation, realized volatility, synchronized BTC/ETH effects and timely order-book liquidity. Thresholds come from the fitting partition. Cheap screens evaluate both chronological halves of the screening partition and record sparse, weak, unstable, cost-eroded, duplicate and successful hypotheses by mechanism. Positive rules can generate threshold refinements and confirmations from up to three distinct mechanisms. The engine can relax sparse signals or try a liquidity control where costs erased a signal. It ranks stable, absolute after-cost results with support weighting before reserving expensive work. Hypothesis identities use sorted conditions. A matching fit-and-screen behavior is registered as an alias and cannot receive a second assessment.

Each registered hypothesis consumes one of at most 10,000 durable slots. A background tick screens at most 128 or assesses one finalist. The historical timer drives the separate worker only after the reviewed registry and a campaign exist. It shares `lab.worker.lock` with V2.4 work and inherits the existing 25% CPU quota, 128 MiB memory high watermark and 192 MiB ceiling. A paused timer stays paused on upgrade. Each reserved batch and assessment gets at most three attempts. When promising branches run out, four consecutive batches add no surviving signal, or the budget is spent, the worker freezes at most the preregistered assessment family. With no viable hypotheses it stops before assessment.

The worker seals the full finalist list before reading assessment rows. The family has at most 32 predeclared slots and the Bonferroni divisor includes slots left unused. Late outcomes cannot generate or reorder hypotheses. The primary comparison uses a fixed 4% allocation per selected decision against cash at 40 bps, grouped by UTC day. It uses the conservative result from the existing two- and four-week block comparisons. Days with fewer than ten settled decisions are excluded from this statistic. The engine also requires positive performance over the zero forecast and the unchanged absolute cash gate, including sizing, drawdown, and the 20/40-bps cases in both chronological halves. Missing selected outcomes leave the result inconclusive. Equivalent assessment decisions receive no second evidence award. These comparisons are development diagnostics under dependence and do not clear F16.

The registry keeps immutable proposals, scores, mechanism failure counts derivable from those scores, assessment attempts, forecasts with timing and receipt identities, observed outcomes and stop reasons. Read the summary with `history_discovery.py report "$DEV_REGISTRY" "$CAMPAIGN_ID"`. The release binds the evaluator bytes to each campaign. Retain the pinned release to reproduce or finish its campaign.

The upgrade stages the new modules with the installed dependencies. No real dataset is supplied or authorized by the release. It leaves the December campaign, existing risk settings, and trading restrictions in place.

## Synthetic acceptance

The null fixture stopped at 36 registered hypotheses and spent zero assessment slots. The planted fixture used all 10,000 distinct slots, assessed five frozen finalists, and retained 11,740 prediction rows. The local scale harness peaked at about 101 MiB RSS. Tests also cover interrupted screen recovery, the 10,001st-slot refusal, immutable records, and rejection of overlaps or a replaced protected registry. These are software checks. Real alpha and Oracle performance remain unmeasured.
