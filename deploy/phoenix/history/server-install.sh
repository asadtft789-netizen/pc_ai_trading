#!/usr/bin/env bash
set -euo pipefail
umask 077
[[ $EUID == 0 && $# == 2 ]]
app=$1
py=$2
[[ $app =~ ^/opt/phoenix-history-sandbox/[a-f0-9]{40}$ ]]
user=phoenix-history
state=/var/lib/phoenix-history-sandbox
ledger=$state/lab.sqlite
unit_root=/etc/systemd/system
name=phoenix-history-sandbox
service=$unit_root/$name.service
timer=$unit_root/$name.timer
dropins=$service.d
override=$dropins/90-history-sandbox-release.conf

for path in "$service" "$timer" "$dropins" "$override" "$state" "$ledger"; do
    [[ ! -L $path ]]
done
if [[ $py == auto ]]; then
    if [[ -f $service ]]; then
        installed=$(systemctl show "$name.service" -p ExecStart --value)
        interpreter_pattern='argv\[\]=(/usr/bin/env[[:space:]]+)?(/opt/[A-Za-z0-9_./-]+)[[:space:]]+'
        if [[ ! $installed =~ $interpreter_pattern ]]; then
            printf '%s\n' 'The installed Python could not be identified. Set PHOENIX_HISTORY_PYTHON to its verified absolute path.' >&2
            exit 2
        fi
        py=${BASH_REMATCH[2]}
    else
        py=/opt/phoenix-v22/9cd9d8a9dc365f7b93a99988b654c6c97e2f8503/venv/bin/python
    fi
fi
[[ $py =~ ^/opt/[A-Za-z0-9_./-]+$ && -x $py ]]
/usr/bin/env "$py" -IB -c 'import importlib.util,sqlite3,sys; assert sys.version_info >= (3, 12) and importlib.util.find_spec("numpy")'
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
    import_dir=$scratch/import
    install -d -o "$operator" -m 0700 "$import_dir"
    chmod 0711 "$scratch"
    systemd-run --quiet --wait --pipe --collect --uid="$operator" \
      -p NoNewPrivileges=yes -p PrivateNetwork=yes -p RestrictAddressFamilies=AF_UNIX \
      -p ProtectHome=yes -p ProtectSystem=strict -p "ReadWritePaths=$import_dir" \
      -p 'InaccessiblePaths=-/srv -/etc/phoenix -/var/lib/phoenix -/var/lib/phoenix-future' \
      -p MemoryHigh=128M -p MemoryMax=192M -p MemorySwapMax=0 -p CPUQuota=35% -p TimeoutStartSec=600 \
      --setenv=PYTHONNOUSERSITE=1 --setenv=PYTHON_DOTENV_DISABLED=1 /usr/bin/env "$py" -B "$app/history_sandbox.py" \
      init "$import_dir/import.sqlite" > "$scratch/import.json"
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
    install -o "$user" -g "$user" -m 0600 "$import_dir/import.sqlite" "$state/.lab-staged.sqlite"
    mv -T --no-clobber -- "$state/.lab-staged.sqlite" "$ledger"
    preexisting=0
else
    runuser -u "$user" -- /usr/bin/env "$py" -B "$app/history_sandbox.py" status "$ledger"
    preexisting=1
fi

sed -e "s|@PYTHON@|$py|g" -e "s|@APP@|$app|g" "$app/$name.service" > "$scratch/$name.service"
cp "$app/$name.timer" "$scratch/$name.timer"
systemd-analyze verify "$scratch/$name.service" "$scratch/$name.timer"

timer_active=0
if [[ -f $timer ]] && systemctl is-active --quiet "$name.timer"; then
    timer_active=1
    systemctl stop "$name.timer"
fi
if [[ -f $service ]]; then
    # Drain an already queued sandbox invocation before copying or correcting the ledger.
    for ((elapsed=0; elapsed < 305; elapsed++)); do
        active=$(systemctl show "$name.service" -p ActiveState --value)
        [[ $active == inactive || $active == failed ]] && break
        sleep 1
    done
    [[ $active == inactive || $active == failed ]]
fi
if [[ $preexisting == 1 ]]; then
    backups=$state/backups
    [[ ! -L $backups ]]
    if [[ ! -e $backups ]]; then
        install -d -o "$user" -g "$user" -m 0700 "$backups"
    fi
    test "$(stat -c '%U:%G:%a' "$backups")" = "$user:$user:700"
    backup=$backups/pre-${app##*/}.sqlite
    if [[ ! -e $backup && ! -L $backup ]]; then
        runuser -u "$user" -- /usr/bin/env "$py" -B "$app/history_sandbox.py" \
            backup "$ledger" --destination "$backup"
    else
        runuser -u "$user" -- /usr/bin/env "$py" -B "$app/history_sandbox.py" status "$backup" >/dev/null
    fi
fi
runuser -u "$user" -- /usr/bin/env "$py" -B "$app/history_sandbox.py" correct-turnover "$ledger"
runuser -u "$user" -- /usr/bin/env "$py" -B "$app/history_sandbox.py" record-v23-benchmark "$ledger"

if [[ -f $service ]]; then
    install -d -o root -g root -m 0755 "$dropins"
    if [[ -f $override ]]; then
        cp -p "$override" "$scratch/previous.conf"
    fi
    printf '[Service]\nExecStart=\n%s\n' "$(sed -n '/^ExecStart=/p' "$scratch/$name.service")" \
        > "$scratch/release.conf"
    install -o root -g root -m 0644 "$scratch/release.conf" "$override"
else
    install -o root -g root -m 0644 "$scratch/$name.service" "$service"
    touch "$scratch/created-service"
fi
if [[ ! -f $timer ]]; then
    install -o root -g root -m 0644 "$scratch/$name.timer" "$timer"
    touch "$scratch/created-timer"
fi
if ! systemd-analyze verify "$service" "$timer" || ! systemctl daemon-reload ||
    ! loaded=$(systemctl show "$name.service" -p ExecStart --value) ||
    [[ $loaded != *"argv[]=/usr/bin/env $py -B $app/history_sandbox.py tick $ledger "* ]]; then
    if [[ -f $scratch/created-service ]]; then
        rm -- "$service"
    elif [[ -f $scratch/previous.conf ]]; then
        install -o root -g root -m 0644 "$scratch/previous.conf" "$override"
    else
        rm -- "$override"
    fi
    if [[ -f $scratch/created-timer ]]; then
        rm -- "$timer"
    fi
    systemctl daemon-reload
    printf '%s\n' 'The sandbox launcher did not verify. Previous unit files were restored and the timer stays paused.' >&2
    exit 2
fi
runuser -u "$user" -- /usr/bin/env "$py" -B "$app/history_sandbox.py" status "$ledger"
if [[ $timer_active == 1 ]]; then
    systemctl start "$name.timer"
else
    printf '%s\n' 'The corrected release is staged. The sandbox timer remains paused.'
fi
