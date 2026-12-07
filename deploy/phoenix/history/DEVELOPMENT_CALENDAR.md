# Development calendar decision

The proposed Binance BTCUSDT and ETHUSDT calendar of **January 1 through December 3, 2024 UTC is rejected**. It intersects the BTC_USD holdout beginning June 11, 2024. The current guard checks the whole development calendar against known exposures across instruments. A different quote currency, venue, or label does not remove that overlap. The same rule also rejects the January 2023 start because the recovered report contains earlier VIX and ETF holdouts.

The operator supplied `v1_3_4_zero_baseline_robustness.csv`, SHA-256 `a886262218e4b315e8e9905997050b172fc324789ceb2674349114a35b577a71`. The 100 evaluations give 28 distinct ranges for 18 instruments. All are retained with evaluation counts and the source hash. The report’s final test dates are included in the exclusions. The original market and date reservations, training spans, and complete partition consumption still require authoritative records for the 44-instrument campaign. From July 1, 2019 UTC onward, the VIX ranges already trigger the whole-calendar guard. The copied exposure metadata contains no model scores.

## Candidate calendars and rights

The recovered 44-instrument inventory also rules out the 2018–2019 candidates below. The rows remain as proposal history. The historical HOLD remains in force. [Forward research operator workflow](FORWARD_RESEARCH.md)

| Source | Proposed UTC calendar | Operational status |
|---|---|---|
| Binance Vision spot BTCUSDT/ETHUSDT five-minute files | **July 1, 2018 to June 4, 2019**, end exclusive | Rejected. Overlaps the recovered instrument inventory. The 28 archive URLs and checksum sidecars returned HTTP 200 in the original metadata-only check. |
| Binance Vision spot BTCUSDT/ETHUSDT five-minute files | **January 1 to December 5, 2018**, end exclusive | Rejected. Overlaps the recovered instrument inventory. The 30 archive URLs and checksum sidecars returned HTTP 200 in the original metadata-only check. |
| Kraken historical BTC/USD and ETH/USD trades or OHLCVT | **July 1, 2018 to June 4, 2019**, end exclusive | Rejected. A different provider leaves the same calendar overlap. |
| Newly collected, separately licensed BTCUSDT and ETHUSDT bars | **January 1, 2027 or a later preregistered date** | Forward-only development cohorts. Reserve their dates before sampling and verify owner-approved source rights and receipt signatures. They support exploratory learning as settlements arrive. |
| Newly collected, separately licensed spot bars and order book | **January 1, 2027 or a later preregistered date** | Separate V2.4 prospective protocol. Reserve exact calendar and source identities before sampling, confirm disjointness from all canonically registered partitions, and retain receipts with actual arrival timestamps. Obtain the required source and independent approvals before collection and assessment. This leaves the historical owner-profile HOLD in force. |

Binance Vision terms include a limited pathway for personal non-commercial, non-production algorithmic backtesting. The operator must verify the license covers the actual owner, purpose, jurisdiction, storage and use of outputs. Commercial use requires a written license. Preserve the exact terms snapshot and original rights evidence. Archive dates, provider checksums and HTTP status do not prove when bars first reached a collector. Archived bars are suitable only for exploratory use under the existing close-time proxy with delayed entry. [Binance Vision terms](https://github.com/binance/binance-public-data/blob/master/TERMS_AND_CONDITIONS.md) · [Binance file format](https://github.com/binance/binance-public-data)

Kraken publishes its OHLCVT and trade archives separately. Its standard content terms describe a limited permission. Confirm the relevant grant before use. Coinbase’s ordinary market-data terms expressly restrict development and validation of AI or automated models without prior written consent. Its public candles are therefore excluded from the recommended route. [Kraken OHLCVT](https://support.kraken.com/articles/360047124832-downloadable-historical-ohlcvt-open-high-low-close-volume-trades-data) · [Kraken archive trades](https://support.kraken.com/articles/360047543791-downloadable-historical-market-data-time-and-sales-) · [Kraken terms](https://www.kraken.com/legal/global-terms) · [Coinbase market-data terms](https://www.coinbase.com/legal/market_data)

## Run the calendar checks before acquisition

With the pinned release and installed interpreter, run these commands against the original private CSV. They read metadata only and require no server registry credentials. `REJECTED` means there is a known conflict or the candidate is outside the historical profile’s settled bounds. `HOLD` means the screen grants no authority, including when it found zero conflicts. The CSV flag verifies the exact file bytes and the pinned date projection. The release can still make the same negative calendar decisions from that projection when the raw report is stored off-host.

```sh
owner_program="$RELEASE_DIR/history_owner_research.py"
report=/path/to/private/v1_3_4_zero_baseline_robustness.csv
/usr/bin/env "$PINNED_PYTHON" -B "$owner_program" inventory --holdout-report "$report" > inventory.json
/usr/bin/env "$PINNED_PYTHON" -B "$owner_program" screen-calendar 2024-01-01 --holdout-report "$report"
/usr/bin/env "$PINNED_PYTHON" -B "$owner_program" screen-calendar 2018-07-01 --holdout-report "$report"
```

To rerun with recovered authoritative SQLite exports, pass their paths before `--holdout-report`. Record the inventory with the existing owner-signed `record-exposure` command and the same inputs when the canonical registry is provisioned. A candidate that passes the offline rejection screen still needs the original registered sessions, training spans, consumed holdouts and reserved partitions reconciled, the canonical prospective registry checked, and the outstanding PR #48 audit closed. For an eligible candidate, the owner then signs the specific rights and acquisition calendar. After lawful acquisition, the owner reviews original hashes, bar coverage and the exact receipt, then signs a separate request tied to the campaign. Existing immutable evidence, research memory, budget and worker limits apply. [Owner workflow](OWNER_RESEARCH_INTEGRITY.md) · [Separate prospective protocol](ALPHA_RESEARCH.md)
