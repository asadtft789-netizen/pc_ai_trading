# Phoenix V2.2.2 receipt-aware update

Upgrade only the researcher on Server 2. The new code uses the existing interpreter, dependency environment, resource controls, ledger and approvals. The new endpoint is `paired-xnys-receipt-v1`. Historical registrations and learning receipts keep their original meanings and their deadlines still govern any pending work. F16 is active and all trading is disabled.

## Stage the reviewed source on Server 2

From the trusted Phoenix checkout, set `RELEASE_SHA` to the published full commit. This block stages code without restarting a service.

```bash
(
set -euo pipefail
rev=${RELEASE_SHA:?Reviewed full V2.2.2 commit}
[[ $rev =~ ^[a-f0-9]{40}$ ]]
git fetch origin phoenix/v2-2-2-receipt-aware
test "$(git rev-parse "$rev^{commit}")" = "$rev"
git merge-base --is-ancestor "$rev" FETCH_HEAD
root=/opt/phoenix-v22
app=$root/$rev/app
sudo test ! -L "$root"
if ! sudo test -e "$root"; then
  sudo install -d -o root -g root -m 0755 "$root"
fi
test "$(sudo stat -c '%u:%g:%a' "$root")" = 0:0:755
sudo test ! -e "$root/$rev"
sudo test ! -L "$root/$rev"
sudo install -d -o root -g root -m 0755 "$root/$rev" "$app"
git archive "$rev" | sudo tar -x --no-same-owner --same-permissions -C "$app"
py=$(sudo sed -n 's/^DIST_PYTHON=//p' /etc/phoenix-dist-research/runtime.env)
[[ $py =~ ^/[A-Za-z0-9_./-]+$ ]]
sudo -u phoenix-dist env PYTHON_DOTENV_DISABLED=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 \
  "$py" -IB -c 'import sys; sys.path.insert(0, sys.argv[1]); import research_receipt; assert research_receipt.VERSION == "paired-xnys-receipt-v1"' "$app"
)
```

## Diagnose an original collector snapshot before admission

Use the independently verified collector archive and SQLite pins on an offline verifier with the pinned dependencies. The command verifies the original receipt evidence and reports acquisition-clock delays and scheduled-path readiness. Its preprocessing uses receipt times and the presence of undisputed minute records. Experiment evaluation and learning require separate development admission.

```bash
python -B collector_receipt_diagnostics.py "$COLLECTOR_ARCHIVE" \
  --archive-sha256 "$COLLECTOR_ARCHIVE_SHA256" \
  --sqlite-sha256 "$COLLECTOR_SQLITE_SHA256" --session 2026-12-04
```

For a sealed SQLite file, pass its path with `--sqlite-sha256` and omit the archive option. `late_at_request` counts late minutes whose request already started after the cutoff. `crossed_cutoff_during_request` counts minutes whose requests began earlier and whose receipts arrived at or beyond the cutoff. `receipt_ready_with_complete_path` is a timing and completeness count. Regime, strategy and evidence thresholds are part of the separate admitted benchmark.

## Reproduce the admitted December 4 benchmark

Use a verified, sealed copy of the **admitted Server 2 research ledger** with the original December 4 minute receipts. Use the source hash and current approved development declaration from independent custody. The ledger must have the December 4 development partition admitted. The benchmark checks both pins, reads only that date, runs the regular director against a temporary ledger, and emits aggregate timing, readiness, completed jobs, receipts and resource consumption. The source is opened read-only. Reservations and receipts go into the disposable ledger.

If an approved sealed ledger copy already exists, skip this backup command. An authorized Server 2 operator can otherwise make a candidate copy online without stopping collection and submit it for independent verification. The printed path is private to the researcher.

```bash
(
set -euo pipefail
app=/opt/phoenix-v22/${RELEASE_SHA:?Reviewed full V2.2.2 commit}/app
py=$(sudo sed -n 's/^DIST_PYTHON=//p' /etc/phoenix-dist-research/runtime.env)
scratch=$(sudo -u phoenix-dist mktemp -d /var/tmp/phoenix-receipt-audit.XXXXXXXX)
sudo -u phoenix-dist "$py" -B "$app/sqlite_snapshot.py" backup \
  /srv/phoenix-dist/research/research.sqlite "$scratch/december-04.sqlite"
printf '%s\n' "$scratch/december-04.sqlite"
)
```

Run against that copy only after receiving the independently verified hash. On an isolated verifier use the same staged code and pinned interpreter with the separately approved declaration. The Server 2 command uses the installed memory and CPU limits and acquires the shared worker lock before starting. A busy lock calls for a later attempt. The report contains aggregates and receipt counts.

```bash
(
set -euo pipefail
app=/opt/phoenix-v22/${RELEASE_SHA:?Reviewed full V2.2.2 commit}/app
py=$(sudo sed -n 's/^DIST_PYTHON=//p' /etc/phoenix-dist-research/runtime.env)
approval=$(sudo sed -n 's/^DEVELOPMENT_SHA256=//p' /etc/phoenix-dist-research/runtime.env)
address_limit=$(systemctl show phoenix-dist-research.service -p LimitAS --value)
[[ $address_limit =~ ^[0-9]+$ ]]
sudo systemd-run --quiet --wait --pipe --collect --uid=phoenix-dist --gid=phoenix-dist \
  -p SupplementaryGroups=phoenix-dist-inbox -p ProtectHome=yes -p PrivateNetwork=yes -p NoNewPrivileges=yes \
  -p MemoryHigh=160M -p MemoryMax=256M -p MemorySwapMax=0 -p CPUQuota=35% -p LimitAS="$address_limit" \
  --setenv=PYTHON_DOTENV_DISABLED=1 --setenv=OPENBLAS_NUM_THREADS=1 --setenv=OMP_NUM_THREADS=1 \
  --setenv=MKL_NUM_THREADS=1 --setenv=NUMEXPR_NUM_THREADS=1 \
  /usr/bin/flock --nonblock /srv/phoenix-dist/research/research.sqlite.research.writer.lock \
  "$py" -B "$app/receipt_benchmark.py" \
  "${SEALED_DEC4_LEDGER:?Read-only independently verified ledger copy}" \
  --snapshot-sha256 "${SEALED_DEC4_SHA256:?Independent ledger hash}" \
  --approvals /etc/phoenix-dist-approvals --development-sha256 "$approval" --session 2026-12-04
)
```

For the supplied audit population expect 1,948 retained undisputed minutes, 534 at or after 60 seconds and 1,414 before 60 seconds. Check the reported common and per-symbol longest runs against the same audit definition. Different populations, later receipt additions or a different dispute state cannot establish reproduction of Agent 4's audit. Report 5- and 15-minute scheduled, feature-ready, path-complete and regime-matched decisions separately. The job-level field `eligible_decisions` adds the registered candidate/control feature masks. Treat zero or inadequate samples as inconclusive.

The counts-matched software fixture uses planted acquisition clocks and prices. It produced 54 eligible 5-minute decisions, 17 eligible 15-minute decisions, seven completed jobs and seven committed receipts. In a single-CPU run with 384 MiB address space, that fixture peaked at 88,784 KiB RSS. The ten-session fixture peaked at 112,568 KiB RSS. Verification on the actual per-minute December 4 timestamps requires the independently pinned input above.

## Switch only the Server 2 research unit

Use this block after reviewing the benchmark and the staged code. It accepts the initial V2.2 installation and the V2.2.1 `85-v221-research-code.conf` update. It checks the actual loaded interpreter arguments and effective resource limits before restarting.

```bash
(
set -euo pipefail
rev=${RELEASE_SHA:?Reviewed full V2.2.2 commit}
[[ $rev =~ ^[a-f0-9]{40}$ ]]
app=/opt/phoenix-v22/$rev/app
test -r "$app/research_receipt.py"
unit=phoenix-dist-research.service
fragment=$(systemctl show "$unit" -p FragmentPath --value)
test "$fragment" = "/etc/systemd/system/$unit"
dropins=/etc/systemd/system/$unit.d
source_unit=$fragment
if sudo test -f "$dropins/85-v221-research-code.conf"; then
  source_unit=$dropins/85-v221-research-code.conf
fi
previous=$(systemctl show "$unit" -p WorkingDirectory --value)
[[ $previous =~ ^/opt/phoenix-v22/[a-f0-9]{40}/app$ || $previous == /opt/phoenix-dist ]]
start=$(sudo sed -n '/^ExecStart=./p' "$source_unit")
[[ $start == *" $previous/distributed_research.py run /srv/phoenix-dist/research/research.sqlite "* ]]
[[ $(systemctl show "$unit" -p ExecStart --value) == *" $previous/distributed_research.py run "* ]]
limits=(--property=MemoryHigh,MemoryMax,MemorySwapMax,CPUQuotaPerSecUSec,LimitAS,TasksMax,PrivateNetwork)
before=$(systemctl show "$unit" "${limits[@]}")
sudo install -d -o root -g root -m 0755 "$dropins"
update=$dropins/90-v222-research-code.conf
sudo test ! -e "$update"
sudo test ! -L "$update"
printf '[Service]\nWorkingDirectory=%s\nExecStart=\n%s\n' \
  "$app" "${start/ "$previous"\// "$app"\/}" |
  sudo install -o root -g root -m 0644 /dev/stdin "$update"
sudo systemd-analyze verify "$fragment"
sudo systemctl daemon-reload
test "$before" = "$(systemctl show "$unit" "${limits[@]}")"
[[ $(systemctl show "$unit" -p ExecStart --value) == *" $app/distributed_research.py run "* ]]
sudo systemctl restart "$unit"
systemctl is-active "$unit"
sudo journalctl -u "$unit" -n 16 --no-pager
)
```

To roll back just this code pointer, remove the new override and restart the same worker. Keep newer receipts and the research database.

```bash
sudo rm /etc/systemd/system/phoenix-dist-research.service.d/90-v222-research-code.conf
sudo systemctl daemon-reload
sudo systemctl restart phoenix-dist-research.service
systemctl is-active phoenix-dist-research.service
```

## Causal policy and latency investigation

- The existing collector waits at least 15 seconds after a minute closes. Its bar poll re-arms 60 seconds after the prior response completes. Scheduling delays, retries, quote work before the bar fetch, pagination, source publication delay and recovery polls can therefore push original receipts past the old 60-second feature deadline. The existing final reconciliation starts ten minutes after session close. These are documented mechanisms. Assigning a share of the observed delays to each one requires the original archived request and acquisition clocks.
- V2.2.1 turned every late receipt into a hole before looking for 300 prior bars and a ready SPY anchor. A 28-minute timely run cannot meet that requirement. V2.2.2 finds the latest fully acquired **40 consecutive scheduled minutes** from the same session, with the feature endpoint at least one minute and at most ten minutes before the decision. All five instruments, including SPY, must have original receipts strictly before the decision. Disputes and true gaps still break the relevant lookback. The numerical features use finite completed histories and the SPY label has its own frozen 5/20-minute rules.
- Each lane has a fixed 5- or 15-minute horizon before scoring. The decision grid is aligned to the XNYS session open with non-overlapping targets within each horizon. Both arms need the same actual observations through the target close. Missing target paths are censored, and missing prices are never filled. The original minimum 20 episodes and 10 differing timestamps and episodes apply. Horizon results remain separate descriptive findings with dependent market information and estimated costs. The 100-variant daily budget remains shared with the existing research and replay worker.
