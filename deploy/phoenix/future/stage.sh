#!/usr/bin/env bash
# Stage only the new V2.2.3 identities, units, and empty stores.
set -euo pipefail
umask 022
[[ $# == 3 && $EUID == 0 ]] || exit 2
role=$1
app=$2
py=$3
die() { printf '%s\n' "$*" >&2; exit 1; }
vacant() { [[ ! -e $1 && ! -L $1 ]] || die "Existing path preserved: $1"; }
directory() {
    local mode=$1 user=$2 group=$3 path=$4
    if [[ -e $path || -L $path ]]; then
        [[ -d $path && ! -L $path && $(stat -c '%a:%U:%G' "$path") == "$mode:$user:$group" ]] || die "Unexpected directory ownership or permissions: $path"
    else
        install -d -o "$user" -g "$group" -m "$mode" "$path"
    fi
}
account() {
    local user=$1 group=$2 home=$3 shell=$4
    if getent passwd "$user" >/dev/null; then
        [[ $(id -gn "$user") == "$group" && $(getent passwd "$user" | cut -d: -f6-7) == "$home:$shell" ]] || die "Unexpected service account: $user"
    else
        useradd --system --gid "$group" --home-dir "$home" --shell "$shell" --no-create-home "$user"
    fi
}
[[ $app =~ ^/opt/phoenix-v22/[0-9a-f]{40}/app$ && $py =~ ^/opt/[A-Za-z0-9/._-]+/venv/bin/python$ ]] || die 'Use pinned /opt source and an existing /opt venv.'
actual_python=$(realpath -e "$py")
[[ $app == "$(realpath -e "$app")" && $(stat -c '%u' "$actual_python") == 0 &&
   ( $actual_python == /opt/* || $actual_python == /usr/bin/python3.12 ) ]] || die 'Use root-controlled installed paths.'
[[ $(cat /proc/1/comm) == systemd && $(stat -fc %T /sys/fs/cgroup) == cgroup2fs ]] || die 'Systemd and cgroup v2 are required.'
for controller in cpu memory pids; do grep -qw "$controller" /sys/fs/cgroup/cgroup.controllers || die "Missing $controller controller"; done
awk '/^MemAvailable:/ {n=$2} END{exit !(n>=384*1024)}' /proc/meminfo || die 'Wait for at least 384 MiB available before initialization.'
. /etc/os-release
config=/etc/phoenix-future
source_root=/srv/phoenix-future-source
rescue_root=/srv/phoenix-future
transfer_home=/var/lib/phoenix-future-fetch
units=/etc/systemd/system
exec 9>/run/lock/phoenix-future-stage.lock
flock -n 9 || die 'Future staging already active.'
if [[ -d $config/authority ]]; then
    [[ -z $(find "$config/authority" -maxdepth 1 -name '[0-9]*.json' -print -quit) ]] || die 'Preserve the existing signed authority; this installer is pre-admission only.'
fi
if [[ $role == source ]]; then
    [[ $(hostname -s) == vcn-trading && $ID == ubuntu && $VERSION_ID == 24.04 ]] || die 'Expected vcn-trading Ubuntu 24.04.'
    systemctl is-active --quiet phoenix-market-data.service
    original=$(systemctl show -p MainPID --value phoenix-market-data.service)
    [[ $original =~ ^[1-9][0-9]*$ ]] || die 'Original collector PID unavailable.'
    groups=(phoenix-future-md phoenix-future-read phoenix-future-authority)
    names=(phoenix-future-collector.service phoenix-future-export.service phoenix-future-export.timer)
elif [[ $role == rescue ]]; then
    [[ $(hostname -s) == phoenix-rescue-v2 && $ID == ol && $VERSION_ID == 9.8 ]] || die 'Expected phoenix-rescue-v2 Oracle Linux 9.8.'
    [[ $actual_python == /opt/* ]] || die 'Reuse the existing root-controlled UV runtime on the rescue host.'
    groups=(phoenix-future-research phoenix-future-fetch phoenix-future-inbox phoenix-future-authority)
    names=(phoenix-future-research.service phoenix-future-fetch.service phoenix-future-fetch.timer)
else
    die 'Specify source or rescue.'
fi
for name in "${names[@]}"; do
    load=$(systemctl show -p LoadState --value "$name" 2>/dev/null || true)
    if [[ $load == not-found ]]; then
        vacant "$units/$name"
        continue
    fi
    [[ $load == loaded ]] || die "Cannot establish unit state: $name"
    [[ $(systemctl show -p ActiveState --value "$name") == inactive ]] || die "Future unit is active or failed: $name"
    case $(systemctl is-enabled "$name" 2>/dev/null || true) in ''|not-found|disabled|static) ;; *) die "Future unit is enabled or customized: $name" ;; esac
    fragment=$(systemctl show -p FragmentPath --value "$name")
    [[ -z $fragment || ( $fragment == "$units/$name" && -f $fragment && ! -L $fragment && $(stat -c '%u' "$fragment") == 0 ) ]] || die "Unexpected unit origin: $name"
    [[ -z $(systemctl show -p DropInPaths --value "$name") ]] || die "Existing override needs review: $name"
    if [[ -n $fragment && $name != *.timer ]]; then
        grep -Fq '/srv/phoenix-future' "$fragment" || die "Unrecognized existing future unit: $name"
    elif [[ -n $fragment ]]; then
        cmp -s "$fragment" "$app/deploy/phoenix/future/$name" || die "Existing timer needs review: $name"
    fi
done
printf '%s  %s\n' bac17ee34c6144a2e5b63f741ecb12058f3d000f2ddddff67e7a9c98ad1871b4 "$app/requirements-verified.txt" | sha256sum -c -
"$py" -IB - "$app/requirements-verified.txt" <<'PY'
from importlib.metadata import version
from pathlib import Path
import sys
assert sys.version_info[:2] == (3, 12)
for line in Path(sys.argv[1]).read_text().splitlines():
    package, expected = line.split('==')
    if version(package) != expected:
        raise SystemExit(f'Existing environment does not match {package}')
PY

for group in "${groups[@]}"; do getent group "$group" >/dev/null || groupadd --system "$group"; done
directory 755 root root "$config"
directory 2750 root phoenix-future-authority "$config/authority"
scratch=$(mktemp -d /var/tmp/phoenix-future-stage.XXXXXXXX)
[[ $(stat -c '%u:%a' "$scratch") == 0:700 ]] || die 'Root-private staging storage unavailable.'
trap 'rm -rf -- "$scratch"' EXIT

if [[ $role == source ]]; then
    account phoenix-future-md phoenix-future-md /nonexistent /sbin/nologin
    account phoenix-future-reader phoenix-future-read /var/lib/phoenix-future-reader /bin/sh
    directory 755 root root "$source_root"
    directory 755 root root /var/lib/phoenix-future-reader
    directory 755 root root /var/lib/phoenix-future-reader/.ssh
    directory 700 phoenix-future-md phoenix-future-md "$source_root/private"
    directory 750 phoenix-future-md phoenix-future-md "$source_root/identity"
    directory 750 phoenix-future-md phoenix-future-read "$source_root/outbox"
    init_unit=phoenix-future-md
    init_path="$source_root/private $source_root/identity"
    init_entry=future_collector.py
    state="$source_root/private/collector.sqlite"
    init_cpu=30%
    init_memory=192M
else
    account phoenix-future-research phoenix-future-research /nonexistent /sbin/nologin
    account phoenix-future-fetch phoenix-future-fetch "$transfer_home" /sbin/nologin
    directory 755 root root "$rescue_root"
    directory 700 phoenix-future-research phoenix-future-research "$rescue_root/research"
    directory 700 phoenix-future-research phoenix-future-research "$rescue_root/research/reports"
    directory 750 phoenix-future-fetch phoenix-future-inbox "$rescue_root/inbox"
    directory 700 phoenix-future-fetch phoenix-future-fetch "$transfer_home"
    private="$transfer_home/transfer"
    public="$private.pub"
    if [[ ! -e $private && ! -L $private ]]; then
        vacant "$public"
        /usr/bin/ssh-keygen -q -t ed25519 -N '' -f "$scratch/transfer"
        install -o phoenix-future-fetch -g phoenix-future-fetch -m 0600 "$scratch/transfer" "$private"
    fi
    [[ -f $private && ! -L $private && $(stat -c '%a:%U:%G' "$private") == 600:phoenix-future-fetch:phoenix-future-fetch ]] || die 'Unexpected private key metadata; preserve it.'
    /usr/bin/ssh-keygen -y -P '' -f "$private" > "$scratch/derived.pub"
    if [[ ! -e $public && ! -L $public ]]; then
        install -o phoenix-future-fetch -g phoenix-future-fetch -m 0644 "$scratch/derived.pub" "$public"
    fi
    [[ -f $public && ! -L $public && $(stat -c '%a:%U:%G' "$public") == 644:phoenix-future-fetch:phoenix-future-fetch ]] || die 'Unexpected public key metadata; preserve it.'
    [[ $(awk '{print $1,$2}' "$public") == "$(awk '{print $1,$2}' "$scratch/derived.pub")" ]] || die 'Existing transfer keypair differs; preserve it.'
    init_unit=phoenix-future-research
    init_path=$rescue_root/research
    init_entry=future_research.py
    state="$rescue_root/research/research.sqlite"
    init_cpu=35%
    init_memory=256M
fi

# Empty initialization has neither network access nor a signed authority decision.
if [[ ! -e $state && ! -L $state ]]; then
  systemd-run --quiet --wait --pipe --collect --uid="$init_unit" --gid="$init_unit" \
    -p "WorkingDirectory=$app" -p "ReadWritePaths=$init_path" -p ProtectHome=yes -p ProtectSystem=strict \
    -p PrivateNetwork=yes -p RestrictAddressFamilies=AF_UNIX -p NoNewPrivileges=yes -p UMask=0077 \
    -p "MemoryMax=$init_memory" -p MemorySwapMax=0 -p "CPUQuota=$init_cpu" -p LimitAS=943718400 -p TasksMax=12 \
    --setenv=PYTHON_DOTENV_DISABLED=1 --setenv=OPENBLAS_NUM_THREADS=1 --setenv=OMP_NUM_THREADS=1 \
    --setenv=MKL_NUM_THREADS=1 --setenv=NUMEXPR_NUM_THREADS=1 "$py" -B "$app/$init_entry" init
else
  # Resume an earlier compliant stage without reopening a writer or changing generation.
  "$py" -IB - "$app" "$state" "$role" "$init_unit" <<'PY'
from contextlib import closing
import json
from pathlib import Path
import pwd
import sqlite3
import sys

app, filename, role, identity = sys.argv[1:]
sys.path.insert(0, app)
from experiment_store import needed
from future_research import BOOTSTRAP

path = Path(filename)
assert path.resolve() == path and path.is_file() and path.stat().st_uid == pwd.getpwnam(identity).pw_uid
assert not any(Path(str(path) + side).exists() for side in ('-wal', '-shm', '-journal'))
with closing(sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True)) as c:
    if role == 'source':
        binding = json.loads(c.execute("SELECT body FROM journal_state WHERE key='binding'").fetchone()[0])
        published = json.loads((path.parent.parent / 'identity/collector-identity.json').read_bytes())
        assert binding == published and binding['source'] == 'alpaca-iex-raw-v1'
        assert not c.execute('SELECT 1 FROM receipts LIMIT 1').fetchone()
        print(json.dumps({'generation': binding['generation'], 'state': 'existing_empty_generation'}))
    else:
        assert needed(c, BOOTSTRAP, 'purpose') == {'scope':'future-research-only','historical_import':False}
        assert c.execute('SELECT count(*) FROM experiment_records').fetchone() == (1,)
        print('Existing empty research ledger preserved.')
PY
fi

for name in "${names[@]}"; do
    sed -e "s|@APP@|$app|g" -e "s|@PYTHON@|$py|g" "$app/deploy/phoenix/future/$name" > "$scratch/$name"
    install -o root -g root -m 0644 "$scratch/$name" "$units/$name"
done
systemd-analyze verify "${names[@]/#/$units/}"
systemctl daemon-reload
for name in "${names[@]}"; do
    [[ $(systemctl show -p ActiveState --value "$name") == inactive ]] || die "Unexpected activity: $name"
done
if [[ $role == source ]]; then
    systemctl is-active --quiet phoenix-market-data.service
    [[ $(systemctl show -p MainPID --value phoenix-market-data.service) == "$original" ]] || die 'Original collector PID changed during staging.'
else
    ssh-keygen -lf "$transfer_home/transfer.pub" -E sha256
fi
printf '%s\n' 'Future-only staging complete. Authority is empty and units are inactive.'
