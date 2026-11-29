# V2.1 autonomous replay and learning

The 396-test fallback is `525f9cfb7e2efec5c9cc8faffb88c4d97c4ffeeb` from [PR #17](https://github.com/asadtft789-netizen/pc_ai_trading/pull/17). V2.1 keeps the original replay producer `phoenix-experience-replay/v2`, the canonical Decimal engine, V1 comparison endpoints and frozen evidence.

## Approved inputs

Configure the research role with `PHOENIX_REPLAY_CATALOG` and `PHOENIX_REPLAY_CATALOG_SHA256`. The authority provisioning the pin must be independent of the replay producer and generated strategies. Keep the catalog, its pin and original source files outside the writable research directory. Adopt only independently reviewed source manifests. The scheduler makes no data or broker requests.

The exact SHA-256 of the catalog bytes identifies a JSON document with `version: "phoenix-replay-catalog/v1"` and an ordered `entries` list. Each entry contains these fields.

| Field | Meaning |
| --- | --- |
| `archive` | SHA-256 of the independently retained source manifest. Preserve the original source receipt bytes and mapping to the normalized tape. |
| `kind` | `retained_quote_receipts` for independently verified quote receipts, or `synthetic_quotes` for an explicitly fabricated development fixture. |
| `tape` | SHA-256 of the canonical `ReplayTape` JSON file bytes. Save as `<tape>.json` beside the catalog. Use `replay_catalog.approval_bytes(canonical_tape(tape))` to serialize typed observations. |
| `scope` | Fixed research scope `trend_up`, `trend_down`, `range_quiet` or `vol_expansion`. |
| `dependencies` | Complete `[market, YYYY-MM-DD]` list for quote, label, feature and peer sessions. Every date used from a real source must carry an existing development partition and have no consumption or prospective registration. Crypto midnight dependencies cover both dates. |
| `training_panel` and `later_panel` | Two distinct Agent 1 panel IDs, or both null to use the fixed cold-start predicate. The later panel must follow the training cutoff. |
| `assumptions` | The full canonical `ReplayAssumptions`, with Decimal values encoded as strings. Fees, capacity and delay are simulation assumptions. |

The retained path requires actual two-sided point-in-time quote observations, genuine source event and receipt clocks, XNYS boundaries and development approval. Keep missing quotes as explicit empty polls. The legacy Oracle hourly bars supply no verified quote path or executed trade for this workflow. The legacy tools preserve or quarantine that archive and stage typed questions. None of those paths create replay tape, synthetic receipts or paper outcomes from its bars.

## Schedule and verify

The normal research callback runs one replay action per tick when configured. An offline operator can exercise the same scheduler without running ingestion.

```sh
python -m replay_scheduler RESEARCH.sqlite --catalog CATALOG.json --pin "$TRUSTED_CATALOG_SHA256"
```

The scheduler uses the research ledger's existing worker lock, memory and disk admission, daily budget, 90-second job deadline and at most two attempts. A catalog has at most eight entries, each with at most 1,200 polls and 24 decision cuts. It registers one baseline per approved archive and at most one latency investigation if a verified result warrants it. Discovery is capped at eight proposals per configured training panel for this loop. The replay SQLite file is a separate sibling of the research database. A restarted worker reconstructs the same experiment and appends only missing checkpoints. Keep the prior pinned catalog and its source snapshots available until its pending work has settled.

After registration, the evaluator uses the separately retained approved tape and frozen plan. It runs the existing simulator, independently rebuilds checkpoints in a disposable database and compares the exact ordered journal with the independent review implementation. The pre-learning boundary repeats that comparison and audits fill arithmetic. It checks source approval and protections in the transaction that commits each evidence page, learning effects, and receipts. An internally consistent alternative journal still fails when it differs from the approved reconstruction. A forged terminal queue result cannot replace the independently rebuilt proof. Unverified packet calls and previously unpinned streams have no learning path.

Evidence uses `historical` for existing proxy results, `synthetic` for fixtures, `retained_replay` for approved quote simulation and `paper` for actual confirmed paper outcomes. These remain separate research contexts. A single source archive supplies one dependence group for repeated scenarios. Questions and latency retests are descriptive.

Use the [independent operator audit](../handoffs/V2_1_VALIDATION.md) for a previously retained replay. It has read-only research access. The scheduler is the only V2.1 path that writes replay learning receipts.

## Reviewed V2.1 inputs

| Area | Pinned input |
| --- | --- |
| Legacy archive and cross-market discovery | PR #22 at `896ca374e2f81276c5c49a83f6ca1758274d2770` |
| Independent verification, benchmark and diagnostics | PR #23 at `4c11f6f6ab972066486d020969bf457b176ac408` |
| Adaptive learning and legacy quarantine | PR #24 at `d24586e2cf8d101adfa254684bb858eee94722d6` |
| Portable runtime and separate operator qualification | PR #25 at `b2dded690ed9488dc5f5e376c9289c5390eade1e` |

The [parallel runtime runbook](../deploy/phoenix/V2_1_RUNTIME.md) keeps the disposable lab separate from the installed authority path. Synthetic fixture measurements and static unit validation supply no credit toward installed or elapsed qualification.

## Reproduction and gates

```sh
python offline_suite.py test_replay_scheduler test_discovery_scheduler test_legacy_archive \
  test_legacy_research test_v21_benchmark test_v21_replay_admission \
  handoffs.v21_discovery_scheduler_review handoffs.v2_learning_independent
python offline_suite.py
```

The actual synthetic callback discovered an expression on the approved training panel, evaluated it using later receipts, wrote three verified evidence receipts and recorded a simulated loss of $0.0309697625. The cold-start fixture independently produced six receipts across two distinct experiments and one persisted latency question with zero champion strategies and zero order intents. The independently exercised sparse target case had 40% coverage. It now abstains before charging a variant.

Remaining gates include independently authorized original-vintage quote coverage, substantiation of feature clocks and source rights, independent statistical calibration, and installed qualification. No genuine quote tape from the Oracle archive was available. F16, the empty release allowlist, the GET-only gateway and the existing risk caps remain in force.
