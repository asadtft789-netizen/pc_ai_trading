# Phoenix V2.1 discovery closeout

The integration baseline is `2d827d8ece7b35aff657aa4329bef9d15f4091f6` on Agent 2's `phoenix/v2-experience-engine` proposal. The closeout uses `phoenix/v2-1-discovery-closeout`. Use `git rev-parse HEAD` on the reviewed closeout checkout for the exact candidate revision. The [integrated baseline CI](https://github.com/asadtft789-netizen/pc_ai_trading/actions/runs/46261040213) passed.

| Status | Evidence |
| --- | --- |
| PASS | With 40% target-label coverage and at least 12 usable labels, insufficient fit coverage and insufficient validation coverage each abstain before a reservation. A 60% control admits a variation. |
| PASS | The historical scheduler and actual SPY classifier run a cross-market job in each of the four regimes on separate synthetic tapes. Missing inputs, a receipt after the cut, and a reserved crypto date remain unavailable. A declared peer with entirely missing or late observations produces no reservation. |
| PASS | Equivalent behavior is rejected on the same evidence. Changed receipts, routing scope or a genuinely different window can warrant another trial. A worker restart resumes the original queued job. Another consumer can use the same shared budget, and discovery is refused at the 100-variation UTC daily ceiling. |
| PASS | Bounded execution uses one heavy worker, a 90-second job deadline and up to two attempts. The scheduler limits each regime to 16 trials per sealed panel. The panel allows up to 180 calendar days and six peers. Expressions are limited to depth 6, 24 nodes and 64 bars of required history. These are software limits rather than a host performance measurement. |
| FAIL at the pin, PASS with the closeout | On the baseline, SQLite `INSERT OR REPLACE` changed stored and usable raw volume from 654 to 1 and left the original receipt record at 654. The application writer now enables the existing delete guards for replacement statements. The fix uses a connection setting and preserves on-disk schema and frozen evaluator identities. Direct, unmanaged SQLite writes to operational files remain outside the application boundary. |
| PASS | A disposable reconstruction stages later-received evidence. Covered rows are visible in the observation table before the test proves that the discovery panel excludes consumed and reserved dates. An eligible but late row remains unavailable to its original cut. Adding protection invalidates an earlier seal. |
| BLOCKED | Actual archive inventory, source rights, provider receipts, independent volume and market validation require authorized operator evidence. Synthetic tests establish software behavior. F16 remains active, the release allowlist stays empty, Alpaca stays GET-only and the risk limits retain their existing values. |

## Local reproduction

CPython 3.12.14 matched all 35 dependency pins. The lockfile SHA-256 is `bac17ee34c6144a2e5b63f741ecb12058f3d000f2ddddff67e7a9c98ad1871b4`. Baseline `python offline_suite.py` passed 442 tests. The closeout passed 61 focused tests and the complete suite passed 448 tests in 94.449 seconds with zero skips. The focused results are part of the complete suite count. Run from the reviewed checkout on disposable state.

```bash
python -m pip check
python offline_suite.py test_discovery_closeout test_market_observations \
  test_discovery_scheduler test_feature_discovery test_legacy_archive \
  test_research_jobs test_replay_scheduler test_v21_benchmark
python offline_suite.py
```

## Oracle operator procedure

Use your existing operator login and independently verified SSH host key. Run on the operator's machine after logging in to Oracle, with a reviewed read-only analysis checkout separate from the running installation. The procedure uses the private backup directory and creates a private sibling work directory. It never initializes or migrates a database. Keep all outputs off Git and out of shared logs.

```bash
set -euo pipefail
umask 077
archive=$(realpath -e -- /home/ubuntu/phoenix-audit-20261129-113233)
test -d "$archive"
find "$archive" -type f \( -iname '*.db' -o -iname '*.sqlite' -o -iname '*.sqlite3' \) -print
```

Select the detached SQLite copy containing the legacy `bars` and `strategies` tables using the private backup inventory. The repository does not identify its exact filename. For nonstandard names use the inventory instead of selecting a live database or a journal. Set `LEGACY_COPY_REL` to its relative path, `LEGACY_COPY_PIN` to its independently retained SHA-256 when available, and `REVIEWED_PHOENIX_CHECKOUT`, `REVIEWED_PHOENIX_SHA` and `PINNED_PYTHON` to the reviewed analysis checkout, its full commit and the absolute interpreter path in its pinned environment.

```bash
cd -- "${REVIEWED_PHOENIX_CHECKOUT:?}"
test "$(git rev-parse HEAD)" = "${REVIEWED_PHOENIX_SHA:?}"
test -z "$(git status --porcelain --untracked-files=all)"
test -x "${PINNED_PYTHON:?}"
case "${LEGACY_COPY_REL:?}" in /*) exit 2;; esac
source_copy=$(realpath -e -- "$archive/$LEGACY_COPY_REL")
case "$source_copy" in "$archive"/*) ;; *) exit 2;; esac
test -f "$source_copy"
test ! -s "$source_copy-wal"
test ! -s "$source_copy-journal"
if [[ -n ${LEGACY_COPY_PIN:-} ]]; then
  [[ $LEGACY_COPY_PIN =~ ^[a-f0-9]{64}$ ]]
  printf '%s  %s\n' "$LEGACY_COPY_PIN" "$source_copy" | sha256sum --check --strict -
fi
work=$(mktemp -d "${archive%/*}/phoenix-discovery-recovery.XXXXXXXX")
"$PINNED_PYTHON" -B -m legacy_archive preserve "$source_copy" "$work/original.sqlite" > "$work/preserve.json"
cmp -- "$source_copy" "$work/original.sqlite"
sha256sum -- "$source_copy" "$work/original.sqlite" > "$work/archive.sha256"
chmod 0400 -- "$work/original.sqlite"
"$PINNED_PYTHON" -B -m legacy_archive inspect "$work/original.sqlite" > "$work/inspection.json"
printf 'Private inspection and preservation records are in %s\n' "$work"
```

Compare the private report against the operator's reported inventory of 5,823 bars, 78 strategy records, 12 distinct source and guard combinations, and the original regime assignments. The report distinguishes known guards from missing guards. A matching local hash and byte comparison establish byte preservation. Verify authenticity against the independent archive pin whenever available. If the source has a nonempty journal, stop the byte-preservation command and keep the original archive and sidecars together. Obtain a reviewed self-contained SQLite snapshot before running the inspector. Retain its separate identity as a logical copy.

### Reacquisition and staging

1. Take the exact original `(symbol, original_time)` keys from `inspection.json`. Match each to the authorized source's instrument, venue or feed, complete interval, currency, volume units, corporate-action treatment and aggregation. Leave an ambiguous interval or uncovered key unavailable. Keep the strategy IDs and source bytes in the untouched archive.
2. Use an existing authorized read-only feed or an independently retained provider export under its terms. Request the affected completed intervals and paginate according to the source. Keep original response bytes, provider record IDs or an auditable record locator within the retained response, request attribution, interval, and the actual retrieval or original capture receipt. Use an authenticated original receipt timestamp only when a separately retained receipt attests to that capture. Record a new download at its true arrival time even if it covers an older bar. Keep missing provider publication times as JSON `null`. Do not carry forward a legacy zero or one as measured volume.
3. Store retained response and receipt artifacts in a private directory. Use each response's SHA-256 as its filename and cross-reference it with retained request and arrival evidence. Verify that the recorded volume and OHLC fields appear in that payload, with corresponding units and feed. The tool verifies the file hash and declared chronology. An independent reviewer must establish payload-to-row correspondence, source rights, and original point-in-time availability.
4. Write an input JSON object with `version` equal to `phoenix-reacquisition-input/v1`, `archive_sha256` from `inspection.json`, and `rows`. Each row has exactly `symbol`, `original_time`, `interval_start`, `interval_end`, `feed`, `source_id`, `received_at`, `provider_published_at`, `receipt_sha256`, `open`, `high`, `low`, `close` and `volume`. Use explicit time offsets, the exact legacy time key, and JSON numeric OHLCV. Split independently attributed bundles if they exceed the tool's 16 MiB bound. Preserve each staged artifact and its inputs. Keep later corrections in a separate vintage.

```bash
install -d -m 0700 -- "$work/receipts"
# After retaining authorized receipts at $work/receipts/<SHA-256>
# and preparing $work/reacquisition-v1.json:
"$PINNED_PYTHON" -B -m legacy_archive stage \
  "$work/original.sqlite" "$work/reacquisition-v1.json" "$work/staged-v1.json" \
  --receipts "$work/receipts" > "$work/staged-v1.receipt.json"
sha256sum -- "$work/reacquisition-v1.json" "$work/staged-v1.json" > "$work/vintage-v1.sha256"
```

| Classification | Operator action |
| --- | --- |
| Usable observation | Verify source identity, interval, numeric facts and receipt. Use only in a permitted partition and at a cut whose availability rule the genuine receipt meets. A newly measured zero or one can be valid when the source confirms it. |
| Quarantined observation | Retain the original bytes and keys for corruption, ambiguous legacy binary volume, or conflicting revisions. Keep separately staged reconstructions in their own vintages. |
| Unavailable information | Record the field or interval as unavailable when volume, provenance, correspondence or timing cannot be established. A successful download today cannot establish that the observation was available before a historical cut. |
| Reserved or consumed period | Retain the original market/date authority from the experiment ledger. Preserve registration, exposure, and consumption records through any reviewed lab import. Fresh vintages remain ineligible for development on those dates. Never create a replacement ledger to clear a partition. |

The staging CLI has no import or release step. A later reviewed ingestion must enforce the existing partition ledger and availability rules and preserve the independent original-to-vintage mapping. Sharing the archive, staged values or receipts requires the applicable private evidence channel.
