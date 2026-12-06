#!/usr/bin/env bash
set -euo pipefail
umask 077
[[ $EUID == 0 && $# == 2 ]]
app=$1
py=$2
[[ $app =~ ^/opt/phoenix-history-sandbox/[a-f0-9]{40}$ && $py =~ ^/opt/[A-Za-z0-9_./-]+$ ]]
test -x "$py"
"$py" -IB -c 'import sqlite3,sys; assert sys.version_info >= (3, 12)'
user=phoenix-history
state=/var/lib/phoenix-history-sandbox
ledger=$state/lab.sqlite
unit_root=/etc/systemd/system
name=phoenix-history-sandbox
for path in "$unit_root/$name.service" "$unit_root/$name.timer" "$state" "$ledger"; do
    [[ ! -L $path ]]
done
if ! id "$user" >/dev/null 2>&1; then
    useradd --system --user-group --no-create-home --shell /sbin/nologin "$user"
fi
if [[ ! -e $state ]]; then
    install -d -o "$user" -g "$user" -m 0700 "$state"
fi
test "$(stat -c '%U:%G:%a' "$state")" = "$user:$user:700"
scratch=$(mktemp -d /var/tmp/phoenix-history-stage.XXXXXXXX)
trap 'rm -rf -- "$scratch"' EXIT
if [[ ! -e $ledger ]]; then
    operator=${SUDO_USER:?Run through the existing Server 2 operator account}
    [[ $operator != root ]]
    chown "$operator" "$scratch"
    systemd-run --quiet --wait --pipe --collect --uid="$operator" \
      -p NoNewPrivileges=yes -p PrivateNetwork=yes -p RestrictAddressFamilies=AF_UNIX \
      -p ProtectHome=yes -p ProtectSystem=strict -p "ReadWritePaths=$scratch" \
      -p 'InaccessiblePaths=-/srv -/etc/phoenix -/var/lib/phoenix -/var/lib/phoenix-future' \
      -p MemoryHigh=128M -p MemoryMax=192M -p MemorySwapMax=0 -p CPUQuota=35% -p TimeoutStartSec=600 \
      --setenv=PYTHONNOUSERSITE=1 --setenv=PYTHON_DOTENV_DISABLED=1 "$py" -B "$app/history_sandbox.py" \
      init "$scratch/import.sqlite" > "$scratch/import.json"
    if ! "$py" -IB -c '
import json,sys
with open(sys.argv[1]) as source: result = json.load(source)
print(json.dumps(dict(state=result["state"], history=result["history"], imported_prior=result["imported_prior"],
                      unparsed=[i for i in result["inputs"] if i["state"] != "imported"]), sort_keys=True))
raise SystemExit(result["state"] != "ready")
' "$scratch/import.json"; then
        printf '%s\n' 'The exports need usable bars from an earlier and a later month. The timer stays inactive.' >&2
        exit 2
    fi
    install -o "$user" -g "$user" -m 0600 "$scratch/import.sqlite" "$state/.lab-staged.sqlite"
    mv -T --no-clobber -- "$state/.lab-staged.sqlite" "$ledger"
else
    runuser -u "$user" -- "$py" -B "$app/history_sandbox.py" status "$ledger"
fi

sed -e "s|@PYTHON@|$py|g" -e "s|@APP@|$app|g" "$app/$name.service" > "$scratch/$name.service"
cp "$app/$name.timer" "$scratch/$name.timer"
systemd-analyze verify "$scratch/$name.service" "$scratch/$name.timer"
install -o root -g root -m 0644 "$scratch/$name.service" "$scratch/$name.timer" "$unit_root/"
systemctl daemon-reload
systemctl enable --now "$name.timer"
systemctl start "$name.service"
systemctl list-timers "$name.timer" --no-pager
runuser -u "$user" -- "$py" -B "$app/history_sandbox.py" status "$ledger"
