# Phoenix V2.2.1 research-only update

Run this update on **Server 2, phoenix-rescue-v2**. Unpack only the reviewed source and point the existing research unit to it. This reuses the installed interpreter, Python dependencies, resource settings, research ledger, learning memory, receipt spool and approvals. Server 1, the exporter and the fetch service require no commands. The research unit has a short restart. F16 is active, the release allowlist is empty and Alpaca access remains GET-only.

## Update Server 2

Run from a trusted Phoenix checkout. Set `RELEASE_SHA` to the independently reviewed full V2.2.1 commit. The commands accept the existing-host release path and the original `/opt/phoenix-dist` installation. They retain the installed startup arguments, sandbox and resource controls. No dependency or database initialization is involved.

```bash
(
set -euo pipefail
revision=${RELEASE_SHA:?Reviewed full V2.2.1 commit}
[[ $revision =~ ^[a-f0-9]{40}$ ]]
git fetch origin phoenix/v2-2-1-gap-aware
test "$(git rev-parse "$revision^{commit}")" = "$revision"
git merge-base --is-ancestor "$revision" FETCH_HEAD

unit=phoenix-dist-research.service
fragment=$(systemctl show "$unit" --property=FragmentPath --value)
test "$fragment" = "/etc/systemd/system/$unit"
installed_start=$(sed -n '/^ExecStart=/p' "$fragment")
installed_app=$(sed -n 's/^WorkingDirectory=//p' "$fragment")
[[ $installed_app =~ ^/opt/phoenix-v22/[a-f0-9]{40}/app$ || $installed_app == /opt/phoenix-dist ]]
[[ $installed_start == *" $installed_app/distributed_research.py run /srv/phoenix-dist/research/research.sqlite "* ]]
effective_start=$(systemctl show "$unit" --property=ExecStart --value)
[[ $effective_start == *" $installed_app/distributed_research.py run /srv/phoenix-dist/research/research.sqlite "* ]]
limits=(--property=MemoryHigh,MemoryMax,MemorySwapMax,CPUQuotaPerSecUSec,LimitAS,TasksMax,PrivateNetwork)
before=$(systemctl show "$unit" "${limits[@]}")

root=/opt/phoenix-v22
app=$root/$revision/app
sudo test ! -L "$root"
if ! sudo test -e "$root"; then
  sudo install -d -o root -g root -m 0755 "$root"
fi
test "$(sudo stat -c '%u:%g:%a' "$root")" = 0:0:755
sudo test ! -e "$root/$revision"
sudo test ! -L "$root/$revision"
sudo install -d -o root -g root -m 0755 "$root/$revision" "$app"
git archive "$revision" | sudo tar -x --no-same-owner --same-permissions -C "$app"

py=$(sudo sed -n 's/^DIST_PYTHON=//p' /etc/phoenix-dist-research/runtime.env)
[[ $py =~ ^/[A-Za-z0-9_./-]+$ ]]
sudo -u phoenix-dist env PYTHON_DOTENV_DISABLED=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 \
  "$py" -IB -c 'import sys; sys.path.insert(0, sys.argv[1]); import distributed_research, research_gap; assert research_gap.VERSION == "paired-xnys-minute-gap-1"' "$app"

dropins=/etc/systemd/system/$unit.d
update=$dropins/85-v221-research-code.conf
sudo install -d -o root -g root -m 0755 "$dropins"
sudo test ! -e "$update"
sudo test ! -L "$update"
printf '[Service]\nWorkingDirectory=%s\nExecStart=\n%s\n' \
  "$app" "${installed_start/ "$installed_app"\// "$app"\/}" |
  sudo install -o root -g root -m 0644 /dev/stdin "$update"
sudo systemd-analyze verify "$fragment"
sudo systemctl daemon-reload
test "$before" = "$(systemctl show "$unit" "${limits[@]}")"
[[ $(systemctl show "$unit" --property=ExecStart --value) == *" $app/distributed_research.py run "* ]]
sudo systemctl restart "$unit"
systemctl is-active "$unit"
sudo -u phoenix-dist "$py" -B "$app/distributed_research.py" status /srv/phoenix-dist/research/research.sqlite
sudo journalctl -u "$unit" -n 16 --no-pager
)
```

The first new research status shows original minutes observed, expected, late and missing for the required cohort. It can report `no_ready_minute_windows` while history is still too short. An identical input stays `unchanged` after its completed batch. Existing learning receipts stay in the ledger. An unfinished hourly batch retains its original endpoint and expires under the existing job deadline if it can no longer resume. The minute endpoint always has a new experiment identity.

To roll back only the research code, remove the single override and restart the same unit. Keep the newer source, the existing database and all subsequent receipts.

```bash
sudo rm /etc/systemd/system/phoenix-dist-research.service.d/85-v221-research-code.conf
sudo systemctl daemon-reload
sudo systemctl restart phoenix-dist-research.service
systemctl is-active phoenix-dist-research.service
```

## Research semantics

- The service reads original, undisputed minute records already committed by V2.2 intake. The displayed Alpaca bar timestamp is its start. The research index is the actual close one minute later. A barren minute leaves a hole in the exchange calendar. The individual instrument's rolling features restart after the hole. A gap in SPY also restarts regime warm-up. QQQ is collected but lies outside the fixed director cohort of AAPL, MSFT, NVDA, TSLA and SPY.
- A feature input must arrive strictly before the open one minute after its decision bar closes. A paired outcome needs observed rows at the decision cut, at the intervening cut and at the target cut for every trading symbol. Both arms use the same eligible rows. The simulated target is the observed open-to-close change over that later minute, less configured estimated costs. A missing target excludes the pair. No trading position is closed at a synthetic gap boundary.
- The service only reads independently admitted development sessions and builds a panel from at most ten sessions. It uses the existing 300-prior-bar feature warm-up and SPY confirmation on the native minute grid. The 100-variant daily limit, single worker and memory admission rules continue to apply.
- A fixture matching the reported two minute timestamps retained 1,949 of 1,950 required minute records. Seven registered jobs completed and seven learning receipts were written. The strongest measured arm had 19 episodes and stayed inconclusive under the existing minimum of 20. This comparison describes conditional development evidence. Missingness can be informative and observations are dependent. It provides no inference about market advantage or promotion.
