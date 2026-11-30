# Oracle operator report for e0f7da1

Candidate `e0f7da1b1ea2acffe45c960cebb9d059e384572c` on `phoenix/paper-pilot-integration-v1` contains the exact PR #36 contribution. Local verification used CPython 3.12.14 and `requirements-verified.txt` SHA-256 `bac17ee34c6144a2e5b63f741ecb12058f3d000f2ddddff67e7a9c98ad1871b4`. Hosted application, audit and secret checks passed. The authorization permits a qualified, separately fenced experimental profile with software-managed exits. The prior runtime handoff’s native protection refusal still describes the strict profile. [Integration PR](https://github.com/asadtft789-netizen/pc_ai_trading/pull/30) · [Hosted checks](https://github.com/asadtft789-netizen/pc_ai_trading/actions/runs/46396560729) · [Current authorization](../coordination/EXPERIMENTAL_PAPER_AUTHORIZATION_V1.md)

| Gate | Result | Evidence or dependency |
| --- | --- | --- |
| Candidate source and software checks | **PASS** | Exact commit and PR #36 ancestry checked. `python offline_suite.py` passed 526 tests with zero skips locally. The hosted application and independent probes used disposable state. |
| Oracle access, live state and installed configuration | **BLOCKED** | This workspace has neither an authorized SSH identity nor an independently verified Oracle host-key entry. No connection attempted. Current capacity, service identities, loaded revisions and legacy writer ownership remain unobserved. |
| Agent 4 review | **BLOCKED** | The trusted public-key fingerprint and detached approval of this exact revision were unavailable. Earlier pilot review and CI fixture signatures do not authorize this release. |
| Collector entitlement and input provenance | **BLOCKED** | Actual IEX/SIP entitlement, source bytes, coverage, quote freshness and host network separation are unverified. The candidate consumes an independently produced `feature-<SYMBOL>.json` and checks its shape and bindings. An installed independent producer and authenticated handoff for those receipts were absent from the pinned tree and available handoffs. |
| Private archive, Android dashboard and off-host restore | **BLOCKED** | Actual archive integrity and detached pin, Android reachability, and independent encrypted destination and restoration remain unverified. |
| Managed recovery and fence | **BLOCKED** | Surviving-store v3 re-admission passed in software fixtures. The installed six original file identities, forward and rollback schema maps, separate backup evidence and one-step fence advance remain unverified. Isolated replacement restoration has no admission path. |
| First controlled paper session | **HELD** | General authorization is recorded. No qualification or permit was generated, no broker request or order was sent, and ownership, data, account sizing and installed prerequisites remain open. Positions, orders, fees and potential exposure remain unknown. |
| Installed 48-hour interval | **PENDING** | No qualifying observation clock has started. The current `installed_soak.py` explicitly accepts an offline disposable fixture and verifies format 2 backups. The experimental profile requires v3 authority. The experimental run needs a reviewed observer and backup check that cover that boundary. |

## Read-only on the working phone SSH session

Paste this block at the **Oracle** shell prompt of the already verified Termux session. It reads host, systemd and filesystem metadata. Keep process, device and archive output in the private operator record. It avoids command lines, environments, service logs and credential contents. Permission errors or paths absent from this inventory leave those observations unknown.

```bash
(
legacy=/home/ubuntu/pc_ai_trading
archive=/home/ubuntu/phoenix-audit-20261129-113233
printf '\nHost capacity and controllers\n'
date -u +'%FT%TZ'
hostname
awk -F= '$1 == "PRETTY_NAME" || $1 == "VERSION_ID" {print}' /etc/os-release
ps -p 1 -o pid=,comm=
getconf _NPROCESSORS_ONLN
awk '/^(MemTotal|MemAvailable|SwapTotal|SwapFree):/' /proc/meminfo
cat /proc/loadavg
df -hP "$legacy" "$archive"
stat -fc 'cgroup filesystem %T' /sys/fs/cgroup
cat /sys/fs/cgroup/cgroup.controllers

printf '\nRelease pointers and state path metadata\n'
git --no-optional-locks -C "$legacy" rev-parse --verify HEAD
for root in /opt/phoenix/current /opt/phoenix-v2-lab/current; do
  if test -e "$root"; then readlink -f -- "$root"; fi
done
for path in "$legacy" "$archive" /var/lib/phoenix/authorization /var/lib/phoenix/research \
  /var/lib/phoenix/authorization/operational.sqlite /var/lib/phoenix/research/research.sqlite \
  /var/lib/phoenix/research/learning_loop.sqlite /var/lib/phoenix/research/research.sqlite.experience.sqlite \
  /var/lib/phoenix-paper-supervisor/accounts.sqlite /srv/phoenix-market-data/private/collector.sqlite \
  /var/lib/phoenix/recovery/status.json /var/lib/phoenix-paper-supervisor \
  /srv/phoenix-market-data/private /srv/phoenix-market-data/inbox /srv/phoenix-v2-lab \
  /run/netns/phoenix-md-reviewed /etc/phoenix-market-data/approved \
  /etc/phoenix/experimental-paper/permit.json; do
  if test -e "$path"; then stat -c '%A %U:%G %d:%i %n' -- "$path"; fi
done

printf '\nSystemd configuration and measured cgroup controls\n'
for unit in phoenix-supervise.service phoenix-research.service phoenix-dashboard.service \
  phoenix-market-data.service phoenix-v21-lab.service phoenix-v21-lab-dashboard.service \
  phoenix-backup.timer phoenix-monitor.timer; do
  printf '\n%s\n' "$unit"
  systemctl show --no-pager "$unit" -p LoadState -p ActiveState -p SubState -p MainPID \
    -p User -p Group -p SupplementaryGroups -p ControlGroup -p FragmentPath -p DropInPaths \
    -p NeedDaemonReload -p WorkingDirectory -p MemoryCurrent -p MemoryPeak -p MemoryMax \
    -p MemoryHigh -p MemorySwapMax -p CPUQuotaPerSecUSec -p CPUUsageNSec \
    -p TasksCurrent -p TasksMax -p ProtectSystem -p ProtectHome -p NoNewPrivileges \
    -p NetworkNamespacePath -p IPAddressDeny -p IPAddressAllow
  cg=$(systemctl show "$unit" -p ControlGroup --value 2>/dev/null) || continue
  case "$cg" in
    /system.slice/*)
      for metric in cpu.max cpu.stat memory.current memory.peak memory.events memory.swap.max pids.current pids.max; do
        metric_path="/sys/fs/cgroup$cg/$metric"
        if test -r "$metric_path"; then printf '%s\n' "$metric"; cat "$metric_path"; fi
      done ;;
  esac
done

printf '\nLegacy checkout processes and open SQLite file identities\n'
for proc in /proc/[0-9]*; do
  cwd=$(readlink -- "$proc/cwd" 2>/dev/null) || continue
  case "$cwd" in "$legacy"|"$legacy/"*) ;; *) continue ;; esac
  ps -p "${proc##*/}" -o pid=,ppid=,euid=,user=,lstart=,comm= || continue
  readlink -- "$proc/exe" 2>/dev/null
  cat "$proc/cgroup" 2>/dev/null
  for fd in "$proc"/fd/*; do
    target=$(readlink -- "$fd" 2>/dev/null) || continue
    case "${target% (deleted)}" in
      *.sqlite|*.sqlite3|*.db|*.sqlite-*|*.sqlite3-*|*.db-*)
        printf '%s ' "$target"; stat -Lc '%d:%i %A %U:%G' -- "$fd" 2>/dev/null ;;
    esac
  done
done

printf '\nSQLite path metadata only\n'
find -P "$legacy" "$archive" -xdev -maxdepth 3 \
  \( -type d \( -name .git -o -name venv -o -name .venv -o -name skills \) -prune \) -o \
  \( -type f \( -name '*.sqlite' -o -name '*.sqlite3' -o -name '*.db' -o -name '*-wal' -o -name '*-shm' \) \
    -printf '%m %u:%g device=%D inode=%i bytes=%s %p\n' \)
printf '\nDashboard listeners\n'
ss -lnt '( sport = :8787 or sport = :8789 )'
)
```

The checkout hash establishes disk source only. Compare process start times, user and effective executable/working-directory evidence to a trustworthy release-bound startup record before identifying loaded source. Keep unresolved legacy ownership or protection as unknown until independently reconciling broker orders, activities, positions and ownership. An empty SQLite file, stale stored `sync_at` or process liveness cannot establish that a paper account is flat. If a legacy daemon was started outside the checkout or under another UID, correlate its service or process inventory through private operator access using selected fields only. Use privileged stat through the existing operator route to establish permit-file absence if the unprivileged shell cannot traverse its parent.

## Verify the selected detached archive copy

Run from a trusted repository checkout on the **phone**, outside the Oracle shell. Use the existing verified host file or the precise file that the existing working SSH configuration uses. Obtain the exact candidate commit in that checkout first. Select the live SQLite path and the detached archive’s relative filename from the private inventory above. Use the prior independently retained copy digest. Keep the diagnostic archive and output private.

```bash
(
set -euo pipefail
approved=e0f7da1b1ea2acffe45c960cebb9d059e384572c
target=ubuntu@129.151.146.152
known=${PHOENIX_KNOWN_HOSTS:-$HOME/.ssh/known_hosts}
legacy_db=${LEGACY_LIVE_SQLITE:?Set confirmed absolute live SQLite path}
copy_rel=${LEGACY_ARCHIVE_SQLITE:?Set the relative detached archive filename}
copy_pin=${LEGACY_ARCHIVE_SQLITE_SHA256:?Set independently retained SHA-256}
test -r "$known"
test "$(git rev-parse "$approved^{commit}")" = "$approved"
[[ $legacy_db =~ ^/[a-zA-Z0-9_./-]+$ && $copy_rel =~ ^[a-zA-Z0-9_][a-zA-Z0-9_./-]*$ ]]
[[ $copy_rel != *..* && $copy_pin =~ ^[a-f0-9]{64}$ ]]
git show "$approved:phoenix_inspect.py" |
  ssh -T -p 22 -o StrictHostKeyChecking=yes -o UserKnownHostsFile="$known" "$target" \
    python3 -B - --repository /home/ubuntu/pc_ai_trading --database "$legacy_db" \
    --backup /home/ubuntu/phoenix-audit-20261129-113233 --backup-db "$copy_rel=$copy_pin"
)
```

Require `verified_copy` for that detached copy before any diagnostic import. If the pin is unavailable, keep the original and recover the independent pin via its custodian. A live WAL returns metadata-only when needed. Do not move sidecars or use a live database as a detached archive. [Operator installation and archive procedure](../deploy/phoenix/FINAL_RUNTIME_HANDOVER.md#2-inspect-and-verify-the-legacy-archive)

## Subsequent gates

1. **Authenticate the exact review.** Obtain `independent-review.json`, its detached signature and the allowed-signers file through the existing independent review handoff. Compare the allowed-signers public-key fingerprint to the value obtained from Agent 4 through a trusted channel. On a trusted machine use `ssh-keygen -lf "$agent4_public_key" -E sha256` for the original public key and `ssh-keygen -Y verify -f "$allowed_signers" -I phoenix-agent-4 -n phoenix-experimental-paper -s "$review_signature" < "$review_document"` for the detached signature. Confirm the allowlist grants only the authenticated key for that principal and the signed `revision` is the exact candidate. Keep the signer's private key with its owner. [Review artifact contract](../coordination/EXPERIMENTAL_PAPER_AUTHORIZATION_V1.md#authority-artifacts)
2. **Qualify the installation without a permit.** Leave the legacy installation in place. Stage separate immutable source, role identities, credentials and stores only after verifying headroom, quiet co-tenancy and compatibility. The lab staging floor is 400 MiB available host memory and 1 GiB free disk with CPU, memory and pids controllers present. Defer under pressure or degraded legacy supervision. The parallel synthetic lab remains separate. Verify UID, cgroups, service unit and effective drop-in content and hashes, denied credential and database reads or writes across roles, recovery leases, and egress. Compare effective service evidence to the approved release path. Use loopback TCP `8789` for the lab or `8787` for the installed read-only dashboard and verify private access from Android through the already pinned SSH host. Report the endpoint as verified only after actual authentication, a loopback-only listener check, and an Android view of current held data. [Installation and Android tunnel](../deploy/phoenix/FINAL_RUNTIME_HANDOVER.md) · [Installed identity checks](../deploy/phoenix/UBUNTU_ACCEPTANCE.md)
3. **Bind account, sizing and ownership.** Under the isolated supervisor identity, the pinned `python -m paper_pilot --observe-account --symbols AAPL MSFT NVDA TSLA` uses broker GETs for account, inventory and asset checks and acquires its local preflight lock. Use that command only after access and role preparation, with the managed supervisor inactive and no mutation authority. Keep raw account and provider evidence private. Match all account and instrument identifiers, independently reconcile open orders, fills, fees and inventory, and verify the sole-writer maintenance handover. An active, tradable, fractionable asset alone does not establish the required DAY-limit buy and regular-session reduction profile. Verify minimum, quantity and price increments and risk at actual decision time using canonical Decimal sizing. Record the exact refusal if no cap-compliant amount exists. [Account and experimental procedure](../coordination/EXPERIMENTAL_PAPER_AUTHORIZATION_V1.md#operator-sequence)
4. **Qualify the data chain.** Use the installed `phoenix-md` identity with provider-only custody and the reviewed egress policy. Probe only the authorized IEX or SIP entitlement inside the same confined network namespace as the real service, during a regular session at a completed minute. Keep original bytes, provider receipt IDs, clock uncertainty, source generation, late/corrected observations and actual source coverage. Independently corroborate sample originals and verify the sealed copy using the collector's `verify` command and prior trusted digest. Check freshness for the full execution cohort while preserving IEX/SIP scope, spread and missing-data refusals. The collector journal and `supervisor_quote_poll` cover quotes. `experimental_paper_authority.py` consumes shaped features and derives the decision; it does not independently reconstruct flags and ATR from raw observations. Before permit publication, obtain the separately reviewed source-to-feature producer, its installed identity and artifact custody, the pinned evaluator and reproducible inputs, and qualify the actual independently produced receipts and originals. Never issue artifacts from sample or synthetic JSON to satisfy these checks. [Collector evidence and entitlement](MARKET_DATA_COLLECTOR_V1.md)
5. **Prove v3 recovery.** In the reviewed stopped maintenance window with inventory reconciled, seal the six surviving originals, pin original dependencies including experimental witnesses, authenticate both compatibility maps, and run `prepare-surviving`, the supervisor-identity fence advance, and `finish-surviving`. An isolated restore, including a successful off-host download, retains a closed gate. Keep independent terminal pins, a separate authorized encrypted destination and the isolated restore evidence. Keep admitted original authority intact while any partial replacement or external later-coverage route remains unsupported. [V3 archive procedure](../deploy/phoenix/MANAGED_RECOVERY_V3.md#experimental-paper-successor)
6. **Run the recorded bounded session only after the gates pass.** Keep `permit.json` absent through startup and installed checks. Then use the existing authorization and single reviewed permit for the actual account, revision, frozen strategy, approved inputs and source, risk policy, regular session window and the current authority generations. One entry reservation can consume the account trading session. Never issue consecutive permits to bypass it. Privately retain the original order request, acknowledgement, confirmed fills, cancellations, reductions, actual or unknown fees, unresolved exposure and independent learning receipts. Retain observation and authorized draining while exposure or ownership is unresolved. Report abstention with its exact reason. Preserve F16, the empty release allowlist, the $10 allocation, $1 entry and position caps, $0.50 daily loss limit, persistent 10% drawdown halt, paper-only endpoint and approved symbols. [Permit and drain procedure](../coordination/EXPERIMENTAL_PAPER_AUTHORIZATION_V1.md)
7. **Qualify continuous operation after the session gates and observer review.** Pin source and effective configuration, actual approved feed, monitor, recovery and independently verified backup coverage. A qualifying observer must follow the v3 authority and designated archive boundary, actual fresh approved observations and safe, reviewed fault windows. Run under durable host supervision after approval. Report pending until started and running until at least 172,800 continuous measured seconds have qualified. A changed input or invalidating gap restarts the qualification clock. [Existing disposable observer](../installed_soak.py)
