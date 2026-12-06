# Historical development data for Server 2

V2.4.2 keeps the historical intake and execution commands below on HOLD. The proposed 2024 Binance calendar has been rejected because it overlaps the recovered Bitcoin holdout. The source proposal and original review contract remain available for reference. [Current calendar decision](DEVELOPMENT_CALENDAR.md) · [Owner workflow](OWNER_RESEARCH_INTEGRITY.md)

This pathway fills the full 338-day development calendar from already settled observations. It keeps the 56-day fit, 84-day screen, 196-day assessment, one-day embargoes, existing cash gate and fixed assessment family. Historical assessments remain exploratory. The V2.4 prospective engine and registered studies remain separate.

## Source decision

| Archive | Coverage and provenance | Rights decision |
|---|---|---|
| Binance Vision Spot five-minute BTCUSDT and ETHUSDT klines | Proposed window is 1 January through 3 December 2024 UTC. All 28 exact provider ZIP URLs and their publisher checksum sidecars responded. Their compressed sizes total 9,894,618 bytes. The schema includes OHLC, volume, trades and taker-buy volume. The calendar has 97,344 expected slots per asset. Actual row coverage and checksum agreement require the reviewed download and normalization. | The published Vision terms v1.0 permit specified noncommercial uses, including purely personal non-production historical backtesting. Commercial use requires a separate written Binance license. The repository's MIT reference must not be used as a market-data grant. An independent rights reviewer must confirm the project's eligibility, regional terms, retention, and any attribution or sharing obligations, or verify a separate written grant. |
| Kraken official OHLCVT archive | Kraken documents five-minute rows, downloadable manifests and checksums, and gaps in intervals without trades. The full archive spans many pairs and dates, including outside this proposed window. | The selected path has no Kraken ingest adapter. Review the terms applying to the operator and obtain relevant data rights before considering Kraken. Kraken's EEA terms direct other uses of its content to its market data licensing contact. |
| Coin Metrics Community data | Community historical rates and metrics are a useful cross-check. The official candle documentation distinguishes licensed market data from the restricted community offering. Full paired five-minute historical candle coverage for this window was not verified. | The published community data license is noncommercial. Obtain both the data entitlement and documented coverage before considering it for this family. |

Sources for the primary archive are the [Binance Vision dataset terms v1.0](https://github.com/binance/binance-public-data/blob/d571690eb66760763b0bd6e27e8cd35603c7e244/TERMS_AND_CONDITIONS.md), the [publisher's archive and schema](https://github.com/binance/binance-public-data/blob/d571690eb66760763b0bd6e27e8cd35603c7e244/README.md) and the [CC BY-NC-SA 4.0 legal code](https://creativecommons.org/licenses/by-nc-sa/4.0/legalcode.en). The terms snapshot SHA-256 is `99c4921dbe023cd68c1a447775707d621453cc78aec6ac0bfe2e6c06a5114ee0`.

Other sources are the [Kraken OHLCVT archive](https://support.kraken.com/articles/360047124832-downloadable-historical-ohlcvt-open-high-low-close-volume-trades-data), [Kraken EEA terms](https://assets-cms.kraken.com/files/51n36hrp/facade/e7cb2e6758f56b3eaa044d4b0b8097f2d1252a63.pdf) and the [Coin Metrics archive license](https://github.com/coinmetrics/data/blob/master/README.md).

Only metadata and checksum sidecars were checked for the proposed 2024 files. No archive contents, actual gap counts, independent permission or Server 2 enrollment are represented by that check. [28-object provider metadata inventory](HISTORICAL_2024_INVENTORY.json)

## Timing and bar-only families

Published candle times show venue intervals. They do not show when a historical client could first retrieve a bar. The packet and run report explicitly carry `exchange_close_proxy_one_completed_bar_delay_v1` and unavailable historical receipt clocks. For a decision at time D, the most recent completed warm-up bar ends at D minus five minutes. The simulated entry is at D plus five minutes. This delayed close proxy does not establish observed latency, point-in-time archive vintage, top-of-book spreads, market depth or executable fills. The custody catalog records the actual archive download time separately.

The registered family is `spot_bar_only_v1`. It includes market events, volume, volatility and synchronized BTC/ETH signals. It registers no book spread, depth, imbalance or liquidity control hypotheses. Missing bars reduce feature or target availability. They are never filled. Venue OHLC marks drive the existing simulated cost and cash checks. A missing selected target blocks a positive assessment.

Each approved interval is checked against the frozen 2025 year, the December 14–16 campaign, the independent protected list and the canonical live prospective registry. The historical registry also rejects overlapping historical registrations. Archive requests tile approved dates exactly, using full months and edge days. Future review of any holdout should exclude these registered development intervals.

## Server 2 staging workflow

Run with the pinned release, the sandbox's installed interpreter and a private sandbox-owned working directory. The existing sandbox state is `/var/lib/phoenix-history-sandbox`. The separate historical database is `$STATE/alpha-historical.sqlite`; the frozen ledger is `$STATE/lab.sqlite`. Use the operator's actual V2.4 prospective registry for `$PROSPECTIVE_REGISTRY`. If no studies exist, provision the approved empty registry using V2.4's own `history_alpha.store(path, create=True)`. Do not substitute a copied or empty file for an existing protected registry.

The administrator installs independently verified reviewer public keys in the root-owned, non-writable `/etc/phoenix-history-review/allowed_signers` file. Its parent directories must also be root controlled. In standard OpenSSH allowed-signers format, authorize the rights-review principal for `phoenix-historical-acquire-v1` and the receipt-review principal for `phoenix-historical-ingest-v1`. The engine checks both detached signatures. Private signing keys stay with their respective reviewers.

### 1. Review rights and exact protected scope

Save the official terms snapshot, the independently reviewed rights evidence, and the complete protected calendar as private local files. `protected.json` contains objects with integer UTC Unix timestamps `start`, `stop` (exclusive), and a nonempty `ref`. The reviewer decides whether the use qualifies as `personal_noncommercial_nonproduction` or is covered by a `written_data_grant`. The rights-evidence file must support that decision. An unsigned plan does not authorize downloads.

```sh
"$PINNED_PYTHON" -B "$RELEASE_DIR/history_archive.py" draft \
  2024-01-01 "$PROSPECTIVE_REGISTRY" protected.json "$RIGHTS_REVIEWER" \
  "$APPROVED_RIGHTS_BASIS" rights-evidence "$TERMS_SNAPSHOT" > plan.json
```

The rights reviewer checks the exact canonical file and signs it on their own system.

```sh
ssh-keygen -Y sign -f "$RIGHTS_REVIEWER_KEY" -n phoenix-historical-acquire-v1 plan.json
```

### 2. Acquire and normalize

Keep the signed plan and rights evidence with the originals. Run the acquisition on the authorized Server 2 network only after the independent rights decision. It fetches serially from fixed HTTPS URLs, refuses redirects, checks the current terms against the signed plan, and checks every ZIP against its publisher sidecar. Stop on a provider access or rate limit failure and have the reviewer or operator resolve it through normal provider channels. A failed run does not publish a partial custody directory.

For the examples below, run from the sandbox-owned working directory. The capped offline helper runs normalization and ingestion with the same CPU and memory ceilings as the sandbox. Network access is required only for acquisition.

```sh
"$PINNED_PYTHON" -B "$RELEASE_DIR/history_archive.py" acquire \
  plan.json plan.json.sig rights-evidence custody
capped_archive() {
  sudo systemd-run --quiet --wait --pipe --collect --uid=phoenix-history \
    --working-directory="$PWD" -p CPUQuota=25% -p MemoryHigh=128M -p MemoryMax=192M \
    -p MemorySwapMax=0 -p TasksMax=8 -p TimeoutStartSec=300 -p NoNewPrivileges=yes \
    -p PrivateNetwork=yes -p PrivateTmp=yes -p ProtectHome=yes -p ProtectSystem=strict \
    -p "ReadWritePaths=$STATE" \
    -p 'InaccessiblePaths=-/srv -/etc/phoenix -/var/lib/phoenix -/var/lib/phoenix-future' \
    /usr/bin/env "$PINNED_PYTHON" -B "$@"
}
capped_archive "$RELEASE_DIR/history_archive.py" normalize \
  plan.json plan.json.sig custody normalized "$RECEIPT_REVIEWER" "$STATE/lab.sqlite"
```

The output is `normalized/bars.jsonl` plus `normalized/review.json`, with the exact source catalog, time policy and counts for each symbol and partition. Normalization takes the existing sandbox worker lock. If the worker is busy, retry that step after it is free. Compare every original checksum and record the acquisition and normalization procedure. Review actual missing intervals and coverage, the independently maintained protected list, and the packet hash. The receipt reviewer signs the canonical final file only after those checks.

```sh
ssh-keygen -Y sign -f "$RECEIPT_REVIEWER_KEY" -n phoenix-historical-ingest-v1 normalized/review.json
```

### 3. Register, ingest and start

Run these as the sandbox account. Registration verifies both signatures again. Ingestion rehashes the packet, checks its archive identifiers and observed coverage, and holds the existing sandbox worker lock. The timer processes at most one research unit at a time, with historical work following an idle V2.4.1 development worker. A paused timer stays paused. Use the existing 25% CPU quota, 128 MiB memory high watermark, 192 MiB hard ceiling and 300-second per-invocation cap when running a manual worker. Keep copies of the two signed reviews, originals, normalized packet and SQLite registry in the sandbox backup procedure.

```sh
REGISTRY="$STATE/alpha-historical.sqlite"
"$PINNED_PYTHON" -B "$RELEASE_DIR/history_archive_campaign.py" register \
  "$REGISTRY" normalized/review.json plan.json.sig normalized/review.json.sig
capped_archive "$RELEASE_DIR/history_archive_campaign.py" ingest \
  "$REGISTRY" "$REGISTERED_DATASET_ID" normalized/bars.jsonl "$STATE/lab.sqlite"
"$PINNED_PYTHON" -B "$RELEASE_DIR/history_archive_campaign.py" start \
  "$REGISTRY" "$REGISTERED_DATASET_ID" --hypotheses 10000 --family 32
```

Use the dataset ID returned by registration. Preserve the resulting campaign ID for `history_archive_campaign.py report REGISTRY CAMPAIGN`. These operations reuse the historical worker lock, protect the later development assessment shortlist and leave expired or rejected registrations durable. The existing prospective campaign, December campaign, F16 and trading restrictions remain in place.
