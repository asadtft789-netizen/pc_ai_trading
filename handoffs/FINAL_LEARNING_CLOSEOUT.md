# Phoenix autonomous learning closeout

This branch starts at integrated commit `2d827d8ece7b35aff657aa4329bef9d15f4091f6`. The production-code change is limited to the read-only research report. Agent 2's scheduler, source admission, independent verifier and durable queue retain their existing contracts. [Agent 2 coordination](https://github.com/asadtft789-netizen/pc_ai_trading/pull/17#issuecomment-7255746374)

## Evidence from the integrated cycle

The actual `main.research_tick` started with frozen synthetic AAPL, SPY and BTC observations. The discovery job evaluated a mathematical gate on a training panel. The scheduler bound the promising expression and threshold to separately frozen, later quotes. The registered experiment compared the gated candidate with cash. The quote simulator's journal was independently regenerated before the receiver committed the evidence, learning effects and receipt together.

| Measured result | One-poll entry delay | Two-poll sensitivity follow-up |
| --- | ---: | ---: |
| Candidate's simulated net USD | -0.0309697625 | +0.006736375 |
| Verified episode and paired receipts | 3 | 3 |
| Source | One frozen synthetic archive | The same archive and frozen arms |

The first verified loss opened a latency investigation. The scheduler changed one assumption for the competing explanation and kept the tape, expression, comparator and cost model fixed. Four invocations in fresh processes registered the follow-up, verified it, delivered it and then went idle. The parent link, open questions and baseline checkpoint survived, and the follow-up received its own identity. Re-delivering the baseline applied zero additional effects. The difference was **+$0.0377061375** on this constructed fixture, with one dependence group across six receipts and zero strategy champions, broker intents or actual fills. This result establishes simulated latency sensitivity on the fixture. Market advantage remains unverified.

A second integrated director run evaluated a changed, overlapping panel. The same claim went from tentative support to contested, kept both evidence citations and selected a competing predicate. Screen yield remained **one** informative window after four more attempts. A forced worker failure retained its execution error. Completed tests with inadequate differing decisions remained inconclusive, while measured underperformance retained an exploratory rejection. A quarantined legacy repetition question motivated the feature study exercised in the legacy regression. The importer and staging contributed no predictive evidence.

The integrated integrity tests reject packet-only delivery, a fabricated winning fill with consistent arithmetic, a rewritten queue proof, a mismatched source pin, bars without usable quotes and source eligibility revoked before delivery. Rejection commits zero learning receipts. The interrupted-producer regression verifies the original experiment ID and budget debit survive the restart.

## Reproduced report defects

- A ledger holding only staged diagnostic questions could not render before its first research tick.
- A verified latency question and its queued follow-up were omitted. Simulated outcomes lacked net amounts, verification references and visible uncertainty.
- A claim with both supporting and challenging measurements could fall out of the six-claim display behind more recent entries. The report prioritizes contested claims among its recent results.
- Generic failure wording obscured the difference between execution failure, expiry, completed inconclusive results and measured rejection. The report uses the stored outcome states and explains common reason codes.

The report is read-only. It presents scoped observations, recent claims, conflicting evidence, uncertainty, execution failures, measured rejections, pending replay and investigation questions. Recent replay counts show both verified experiments and distinct source archives.

## Import the Oracle audit into the diagnostic domain

Use the operator's detached, consistent backup. The reported backup root was `/home/ubuntu/phoenix-audit-20261129-113233`. Identify the exact SQLite filenames in the private inventory and use SHA-256 pins retained independently of the files. Run the following from a reviewed checkout with the pinned Python environment. This assignment made no connection to Oracle.

~~~bash
set -euo pipefail
umask 077
cd "${PHOENIX_CHECKOUT:?absolute path to the reviewed closeout checkout}"
py="${PHOENIX_PYTHON:-python3}"
backup="${PHOENIX_BACKUP_ROOT:-/home/ubuntu/phoenix-audit-20261129-113233}"
legacy="${PHOENIX_LEGACY_DB:?absolute path of the detached hourly-paper-1 backup}"
legacy_pin="${PHOENIX_LEGACY_SHA256:?independently retained SHA-256 of that backup}"
destination="$(mktemp -d "${PHOENIX_DIAGNOSTICS_ROOT:?existing private output directory}/legacy.XXXXXX")"

verify_source() {
    local path="$1" pin="$2" actual suffix
    case "$path" in "$backup"/*) ;; *) return 2 ;; esac
    test -f "$path"
    test "$(realpath -e -- "$path")" = "$path"
    for suffix in -wal -shm -journal; do
        if test -e "$path$suffix" || test -L "$path$suffix"; then return 2; fi
    done
    actual="$(sha256sum -- "$path")"
    test "${actual%% *}" = "$pin"
}

verify_source "$legacy" "$legacy_pin"
learning_options=()
if test -n "${PHOENIX_LEGACY_LEARNING_DB:-}"; then
    learning="${PHOENIX_LEGACY_LEARNING_DB}"
    verify_source "$learning" "${PHOENIX_LEGACY_LEARNING_SHA256:?independently retained learning backup hash}"
    test ! "$learning" -ef "$legacy"
    learning_options=(--learning "$learning")
fi

"$py" -m legacy_research import "$legacy" "$destination/archive.json" "${learning_options[@]}" \
    > "$destination/import-summary.json"
"$py" -m legacy_research report "$destination/archive.json" > "$destination/report.json"
"$py" - "$destination/report.json" "$legacy_pin" <<'PY'
import json
from pathlib import Path
import sys

report = json.loads(Path(sys.argv[1]).read_text())
summary = report["summary"]
expected = dict(candidates=78, retired=78, distinct_source_guard=12, trials=156,
                reflections=156, rules=78, unvalidated_rules=78, champions=0, fills=0)
if any(summary[key] != count for key, count in expected.items()):
    raise SystemExit("Inventory differs from the reported Oracle audit. Keep the private report for review.")
if summary["decisions"] != dict(total=184, assigned=0, unassigned=184):
    raise SystemExit("Decision inventory differs from the reported Oracle audit.")
if report["source_sha256"] != sys.argv[2]:
    raise SystemExit("Importer source hash differs from the pinned copy.")
if report["classification"] != "quarantined_unvalidated_dependent_potentially_corrupted":
    raise SystemExit("Unexpected diagnostic classification.")
sidecar = summary["learning_sidecar"]
if sidecar is not None and sidecar["state"] != "empty":
    raise SystemExit("Learning sidecar differs from the reported Oracle audit.")
print("Legacy audit counts match. Diagnostic archive SHA-256:", report["archive_sha256"])
print("Legacy learning sidecar:", "empty" if sidecar else "unknown (backup omitted)")
PY
~~~

The importer retains candidate definitions, trial metrics, `rules.text` and reflections with row hashes and original timestamps. It refuses overwrite, adjacent SQLite journals and files outside its size bounds. Keep the original backups and `archive.json` private. The aggregate report omits raw text. A missing learning backup leaves its state unknown. If counts differ, keep the detached inputs and aggregate result for review before staging.

Optional staging supplies typed diagnostic questions to a new detached research-role ledger. Choose an eligible scope for future work. This command does not infer a regime from the archive.

~~~bash
scope="${PHOENIX_RESEARCH_SCOPE:?reviewed trend_up, trend_down, range_quiet or vol_expansion}"
ledger="$destination/research.sqlite"
test ! -e "$ledger"
"$py" - "$ledger" <<'PY'
import sys
from paper_store import init

init(sys.argv[1], role="research")
PY
"$py" -m legacy_research stage "$destination/archive.json" "$ledger" --origin historical --scope "$scope"
"$py" -m research_report "$ledger" --origin historical --scope "$scope" > "$destination/research.md"
~~~

Use `--origin retained_replay` for independently verified quote simulations when an approved catalog exists. Use `synthetic` for fixtures. Keep the older hourly observations and source scripts outside the quote catalog and operational databases. The old archive cannot supply actual fills or point-in-time bid and ask paths.

## Reproduce locally

~~~sh
python offline_suite.py test_final_learning test_replay_scheduler test_adaptive_research \
  test_legacy_research test_v21_replay_admission test_legacy_archive test_discovery_scheduler \
  test_research_jobs handoffs.v2_learning_independent
python offline_suite.py
~~~

Application changes are pinned at `2fe0a26d7d8c043b7b81c14889e45c5125c2b7d5`. The first regression run against the integrated base reproduced one failure and two errors. The corrected head passed 59 focused checks in 29.850 s and all 445 application tests in 112.427 s, without skips. CPython 3.12.14 matched all 35 dependency pins and `pip check` passed. Both Bash runbook blocks ran as written against a disposable snapshot matching the audit counts. They preserved both source digests and generated the diagnostic-only research report. The closeout pull request records the CI run for the published head.

## External blockers

The independently pinned private Oracle backup still awaits operator import and count verification. Genuine retained-market replay requires source rights, original-vintage two-sided quotes with actual observation and receipt times, eligible development dependencies and independent source approval. Market advantage and causality are unresolved. Independent statistical calibration, installed Ubuntu lifecycle and genuine elapsed soak, private device access and off-host restore are separate gates. F16 is held, the release allowlist is empty and Alpaca remains GET-only under the existing risk controls.
