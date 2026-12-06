# Historical research sandbox

This service uses the completed V1, V2 and V3 lab directories on Server 2. It runs as `phoenix-history` with a private ledger under `/var/lib/phoenix-history-sandbox`. The systemd service has a private network namespace, a 192 MiB memory ceiling, 25% of one CPU and one worker at a time. Its timer can finish at most four uniquely registered diagnostics per day. The signed December 14–16 campaign, broker and collector stores are outside its authority. The importer rejects bars at or after December 14, 2026 UTC.

## Termux

Use the existing verified Server 2 SSH host key and operator login. The Termux driver defaults to the already pinned Server 2 interpreter under `/opt/phoenix-v22`. Its optional `PHOENIX_HISTORY_PYTHON` override takes the absolute path of another existing verified interpreter under `/opt`. It stages a hash-pinned release, reads the three lab folders locally on Server 2, and starts only `phoenix-history-sandbox.timer`. Existing sandbox memory survives repeating the same deployment.

Run the published, pinned Termux command from the handoff. The bootstrap script and full Git archive have separate SHA-256 pins. On a new installation the importer verifies the files and their custody links. On an existing installation the upgrade uses the existing sandbox database and service name. The next tick appends the reported turnover result and resumes any previously registered jobs under their original evaluator version.

## Evidence and scheduling

- Import reads the 24 Binance BTCUSDT and ETHUSDT monthly ZIPs. It checks the original checksums, verified manifest links, twelve-column microsecond records and exact 5-minute clock. It retains every original bar field, monthly JSONL trial occurrence, V2 aggregate rule record, and the V1–V3 reports and plans. Original scripts are hashed as provenance and are never executed. V2 references the same January–June data, which the sandbox reads once.
- The reported 210,240 bars and 1,452 evaluations are an operator summary. The first import reports actual retained counts by lab and separates distinct monthly bodies from total retained rows. The planner uses archived gross/net pairs and a same-rule, same-cost comparison of V2 and V3 when all twelve monthly results are available. Those findings rank the cost and temporal-regime questions. A new measured cost failure can produce a half-frequency comparison. A measured temporal reversal or disagreement across regimes can produce a causal trend-gate comparison.
- An evaluation keeps the original January–June and July–December 2025 boundary. A signal uses completed past bars and the entry waits one additional full interval. The exact target path must be present within the same chronological partition and UTC month. Unexplained gaps exclude affected paths. Both arms use the same scheduled paths. Base and stress costs are predeclared exploratory scenarios of 20 and 40 basis points round trip. The endpoints require at least 20 differing episodes in each chronological partition and keep the gross and both net comparisons.
- The request, evidence window, dataset fingerprint, comparisons, uncertainty and learning outcomes survive restarts. A queued job resumes with the same identity and has three attempts. The history remains examined and exploratory. Once its evidence-linked tests are exhausted, the timer reports that state and preserves the unresolved need for fresh independent evidence. It does not generate extra variants to fill time.

## Decision quality and the cash default

The reported turnover experiment is an immutable operator observation. It records $10,000 simulated capital, +20.78% gross, and $1.51 net at 20 bps round trip. Drawdown, sizing, stress performance, trade count and the original job identity were unreported. Existing registrations and results remain available with their original contents.

The new evaluator resets a $10,000 research account in each chronological half. It processes exits, marks and entries in timestamp order and charges fees on simulated entry and exit notional. The 0, 20 and 40 bps round-trip cases share opportunity clocks. The account targets 4% of equity per entry, caps entry size at 5%, and keeps at least 90% cash at entry. It sizes new entries against a 10% gross exposure limit and skips entries below $1. The gate tests held exposure and drawdown at observed bar opens and closes.

Each half must gain at least 25 bps over cash at base costs and remain profitable at stress costs. The base result also needs 20 completed trades, at least 5 bps net per dollar of entry notional, and positive net after subtracting its best trade. Base and stress require at most 5% peak-to-trough drawdown, at least $9,500 marked equity, and no sizing breach. These fixed research assumptions govern the new endpoint. Paired results remain available for diagnosis and the cash gate independently decides whether the economic hypothesis survived.

After the reported failure, the planner compares abstention with the half-frequency turnover signal and then tests selective entries using a causal trend regime and a trailing 12-bar return of at least 45 bps. It records the result once on the examined panel. Cash remains the default and successful diagnostics require fresh independently registered evidence for validation.

Inspect the read-only report on Server 2 with the deployed release and existing interpreter:

```sh
sudo -u phoenix-history "$PINNED_PYTHON" -B "$RELEASE_DIR/history_sandbox.py" report /var/lib/phoenix-history-sandbox/lab.sqlite
```

The report includes hypotheses, archived diagnoses, monthly effects, regime results and coverage. The production admission and F16 gates stay in effect.
