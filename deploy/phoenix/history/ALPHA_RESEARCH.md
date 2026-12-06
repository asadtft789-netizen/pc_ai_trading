# Phoenix V2.4 alpha research

The operator reported 16 combinations, 66,144 forecasts, zero zero-return RMSE wins, zero models profitable in both periods, and zero economic gate passes. The run took 87.312 seconds and peaked at 98.18 MiB. The temporary benchmark database was discarded. The sandbox retains those numbers under a content-addressed operator record. It leaves the benchmark's per-forecast facts and committed-learning status unavailable.

## Diagnose before proposing another model

The aggregate evidence establishes a forecast-loss failure and a separate economic failure. It cannot establish which forecasts were over-dispersed, whether probabilities were calibrated, what the ranking was worth, or whether effects changed with market conditions.

`history_sandbox.py diagnose-alpha LAB.sqlite` is read-only. Where the installed sandbox has separate committed V2.3 predictions, the report identifies their job and fitted model. It compares forecast and zero-return RMSE with the fold's historical baseline, and decomposes excess MSE into forecast energy and forecast/outcome alignment. It reports the descriptive zero-origin shrinkage slope, empirical interval coverage, cost-cover Brier scores and reliability at 20 and 40 bps. On decision clocks with both outcomes, it compares the higher rank with the lower rank and with cash. Fixed period, asset, causal market trend, volatility, taker flow and selection splits show conditional support and effect sizes. A split remains an examined-data diagnostic. No metric refits a model or changes the scheduler.

The upgraded sandbox freezes its existing 2025 queue, including pending work. Requests, previous results, source hashes and predictions remain in the ledger. The 2025 observations do not enter the fresh study.

## Freeze the prospective study before collection

This is a separate research protocol. Its first eligible start is 1 January 2027 UTC, after the December campaign. Choose a **future** midnight UTC start and arrange separate approval of the original Binance-compatible BTCUSDT/ETHUSDT spot bar feed and synchronized book feed. There is currently no approved production source or registered market packet for this study.

The manifest freezes the exact evaluator digest, the two source identities, reviewer reference, 56-day fitting partition, one-day embargo, and 196-day prospective test. The fixed horizon is four hours and the exact entry clock waits one full five-minute interval after the decision. The chronological midpoint divides the independent cash-gate phases. The separate registry refuses overlap and requires registration before the fitting interval begins. Save the manifest and independent approvals with the prospective collection records.

The only planned additions are taker-buy pressure on elevated trade activity and timely top-of-book imbalance. Each conditional forecast uses a fixed shrinkage rule toward its matched control. The tests compare flow with the price-only forecast on the same flow events, then compare book information with the price-and-flow forecast on the same book events. Both paired MSE and 40-bps Brier improvement are required. The four primary comparisons share one Bonferroni family and use the conservative result across two centered moving-block lengths. Each comparison needs at least 24 supported calendar weeks. The report also shows cost probability calibration and absolute RMSE versus zero. The existing cash gate applies in each chronological half, including both 20 and 40 bps costs, position sizing, minimum support, drawdown and the capital floor.

Use the sandbox's installed interpreter and exact approved release. The operator runs these commands only after the independent approval for each step.

```sh
"$PINNED_PYTHON" -B "$RELEASE_DIR/history_alpha.py" draft \
  "$FUTURE_START_UTC_SECONDS" "$APPROVED_BAR_SOURCE" "$APPROVED_BOOK_SOURCE" "$REVIEW_REFERENCE" > alpha-draft.json

# Write the reviewed manifest object from alpha-draft.json into alpha-reviewed-manifest.json.
"$PINNED_PYTHON" -B "$RELEASE_DIR/history_alpha.py" register \
  "$ALPHA_REGISTRY" alpha-reviewed-manifest.json "$INDEPENDENT_MANIFEST_SHA"
```

The `review_digest` field hashes the canonical JSON manifest object. An independently issued SHA must identify that exact manifest. The hash binds bytes and parameters. Reviewer identity, source ownership and custody are verified out of band. Keep the registry separate from `lab.sqlite` and campaign state. For example, use an operator-approved private directory under `/var/lib/phoenix-history-sandbox/alpha`. Preserve the SQLite registry together with the reviewer approvals, raw receipt archive and normalized packet through backups.

## Packet and one-time assessment

Provide one ASCII or UTF-8 JSONL packet covering both registered phases. Sort lines by integer decision Unix time and symbol. Every row has the same keys.

| Field | Value |
|---|---|
| `decision`, `symbol` | Exact UTC cutoff and `BTCUSDT` or `ETHUSDT`. Entry is cutoff + 300 seconds and falls on the four-hour UTC lattice. |
| `bar_source`, `book_source` | Exact reviewed source IDs from the registration. |
| `bar_receipt`, `book_receipt` | Lowercase SHA-256 of the retained original or its independently verified bundle. Use null for the book receipt only when the quote is absent. |
| `warmup` | 24 slots ending at the bar that opened 600 seconds before the decision. The final bar may arrive during the following five-minute grace interval. |
| `quote` | `[venue_event_at, received_at, bid, ask, bid_size, ask_size]` or null. Both clocks must be at or before the decision cutoff and the event must be no more than 300 seconds old for eligibility. |
| `target` | 48 slots beginning at entry. A missing slot stays null. Open and close marks define the shadow replay. |

Every non-null bar is `[bar_open, received_at, open, high, low, close, volume, trades, taker_buy_volume, revision_flag]`. Use revision flag zero for independently confirmed uncontested observations, and null slots for missing or disputed bars. Never include observations from before or beyond the registered partition. Any reused warm-up bar must agree with the earlier original target record. The verifier retains originals and independently checks each normalized row, actual acquisition time, disputed observations and absent slots before issuing the final packet pin. Neither the venue bar close alone nor an operator-created hash demonstrates timely arrival.

After the full prospective window and its final one-day settlement allowance, the approved packet can be evaluated with the canonical historical worker lock. Run in the sandbox account under the same 192 MiB memory ceiling and 25% CPU quota. The following transient unit is for a separately authorized evaluation. It need not change the existing timer.

```sh
sudo systemd-run --quiet --wait --pipe --collect --uid=phoenix-history \
  -p MemoryHigh=128M -p MemoryMax=192M -p MemorySwapMax=0 -p CPUQuota=25% \
  -p TasksMax=8 -p TimeoutStartSec=300 -p NoNewPrivileges=yes -p PrivateNetwork=yes \
  -p ProtectSystem=strict -p ProtectHome=yes \
  -p 'ReadWritePaths=/var/lib/phoenix-history-sandbox' \
  -p 'InaccessiblePaths=-/srv -/etc/phoenix -/var/lib/phoenix -/var/lib/phoenix-future' \
  /usr/bin/env "$PINNED_PYTHON" -B "$RELEASE_DIR/history_alpha.py" evaluate \
  "$ALPHA_REGISTRY" "$STUDY_ID" "$REVIEWED_PACKET" "$INDEPENDENT_PACKET_SHA" \
  /var/lib/phoenix-history-sandbox/lab.sqlite
```

The study durably consumes the independent packet pin before scoring. A retry must use the same manifest and pin. Three attempts are available. A terminal result is immutable and an identical request returns it. The result retains matched forecasts, realized returns, cost-cover probabilities, the cash-gate result and a follow-up question keyed to the findings. Another attempt at the same question needs genuinely disjoint data and another prospective registration.

The event-study outcome is always research evidence. It cannot change F16, create a certificate, release a protocol, or authorize an order. The December campaign, supervisor and broker stores are outside the evaluator.

## Software verification

The prospective software fixture used 2,348 matched synthetic test outcomes. Flow reduced forecast RMSE but failed the unchanged cash gate. The deliberately planted book input reduced RMSE further and passed the synthetic cash gate. The measured evaluator peak was about 79 MiB RSS in the local worker. These checks exercise the estimator, selection and persistence paths. Real forecast calibration, new-source availability and market edge remain unmeasured.
