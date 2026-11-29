# V2.1 discovery and legacy archive

Agent 1 owns the offline archive inspector, reconstruction intake and cross-market discovery scheduling adapter. Agent 3 retains ownership of the main research tick and adaptive strategy planner. Agent 4 retains statistical validation, independent replay and F16.

The archive utility operates on an operator-supplied SQLite snapshot. It preserves exact archive bytes and identifies original bar keys and strategy IDs. Reacquisition accepts attributed provider records into a separately versioned artifact. Missing original receipt, feed and volume facts remain missing. The tool makes no data request and writes no operational database.

The research hook will call the existing mathematical expression evaluator under the existing worker fence and candidate budget. V2.1 will persist separate regime-scoped development receipts and abstain when there is too little point-in-time evidence for the anchor, cross-market peers or target. Existing registered strategies and frozen portfolio and feature evaluators preserve their original source.

## Legacy archive procedure

Use a sealed, private SQLite snapshot. A file with a nonempty WAL or rollback journal is rejected. An operator can use the existing verified SQLite backup command to create a self-contained file before this inspection. Keep the capture and its original source locally under the applicable retention rules.

```sh
python -m legacy_archive preserve LEGACY_SNAPSHOT.sqlite ORIGINAL_BYTES.sqlite
python -m legacy_archive inspect ORIGINAL_BYTES.sqlite > PRIVATE_INSPECTION.json
python -m legacy_archive stage ORIGINAL_BYTES.sqlite NEW_VINTAGE.json STAGED_VINTAGE.json --receipts PRIVATE_RECEIPTS
```

The first command copies exact bytes into a new file. Inspection records the input SHA-256 and original symbol and time keys. Values of zero or one with unverifiable provenance are reported as legacy binary-volume issues. Genuine original binary volumes are counted without being automatically treated as corrupt. Existing quarantine is visible in the report. Strategies retain their original IDs. Exact duplicate source and known guard pairs are grouped separately from equivalence under the existing bounded Boolean truth table. Missing guard authority remains unknown. The scope distribution uses the original assignments.

Submit a new JSON bundle with version `phoenix-reacquisition-input/v1`, the original `archive_sha256`, and `rows`. Each row carries the exact legacy `symbol` and `original_time`, attributable `interval_start` and `interval_end`, `feed`, `source_id`, `receipt_sha256`, actual acquisition `received_at`, and numeric `open`, `high`, `low`, `close` and `volume`. The separate `provider_published_at` is null when the provider does not attest it. All supplied clocks need explicit offsets. The inspector retains the exact old key even if its offset is unknown. Staging cannot establish correspondence for a naive or ambiguous legacy clock. Such rows require separate operator review.

The operator obtains provider records under independently authorized terms and retains each original response or acquisition receipt as a file named by its SHA-256 in `PRIVATE_RECEIPTS`. Review provider identity, interval correspondence, original volume, receipt timestamp and source rights before staging. The tool checks the receipt file's digest, the bundle's archive identity and actual input chronology. It writes a separate content-addressed reconstruction report with a new version per row. It leaves the source, earlier vintages and operational stores untouched. A later download's receipt is later evidence. Historical point-in-time replay still requires independent evidence of what was originally available. Backdated synthetic receipts and retroactive replacement are outside this process.

## Research scheduling and deduplication

The historical research tick calls `discovery_scheduler.discovery_tick` as an independent consumer after the existing director. It uses one prior completed training week boundary, a bounded stored observation window and a single configured equity target. The target rotates weekly among the configured eligible equities represented in training. SPY supplies the existing regime method on complete, point-in-time full-hour cuts. BTC/USD supplies the cross-market feature input. Fit and validation labels are scoped to the decision cut's regime. Other regimes can supply causal feature warm-up history. Both target and peer readiness are required in the applicable folds. Unknown routing or inadequate common evidence causes abstention without reservation.

The consumer uses one durable UTC hourly slot across the four ready regimes, with the least-tested regime selected first. Each study is separately keyed by scope, panel, evaluator and regime-label vector. The maximum is 16 attempts per scope per frozen panel. Every attempt, including rejected or duplicate expressions, uses the existing research budget and single worker. The original V2 engine and CLI keep their implementation identity. The portable synthetic daemon invocation retains its existing archive surface.

The adaptive director suppresses the same ordered paired behavior only when source rows, receipts, routing, regime, window, endpoint and risk context match. The scoped cross-market engine reuses symbolic, affine and threshold-decision deduplication on its own evidence. Changing the window, regime or execution assumptions allows another test. A failed hypothesis remains in the ledger. The new exploratory batch fingerprint captures the dedup change. Earlier registered experiments retain their old definitions and results for replay at their pinned code.

Agent 4 can resolve a scoped job with its immutable registration, original panel, executable engine digest, scope and full regime-label digest encoded in the batch. The result is a descriptive development screen. Per-regime comparisons require independently verified inputs and appropriate treatment of dependence and repeated looks before market conclusions.
