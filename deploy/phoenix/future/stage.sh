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
vacant "$config"
if [[ $role == source ]]; then
    [[ $(hostname -s) == vcn-trading && $ID == ubuntu && $VERSION_ID == 24.04 ]] || die 'Expected vcn-trading Ubuntu 24.04.'
    systemctl is-active --quiet phoenix-market-data.service
    original=$(systemctl show -p MainPID --value phoenix-market-data.service)
    [[ $original =~ ^[1-9][0-9]*$ ]] || die 'Original collector PID unavailable.'
    accounts=(phoenix-future-md phoenix-future-reader)
    groups=(phoenix-future-md phoenix-future-read phoenix-future-authority)
    names=(phoenix-future-collector.service phoenix-future-export.service phoenix-future-export.timer)
    vacant "$source_root"
    vacant /var/lib/phoenix-future-reader
elif [[ $role == rescue ]]; then
    [[ $(hostname -s) == phoenix-rescue-v2 && $ID == ol && $VERSION_ID == 9.8 ]] || die 'Expected phoenix-rescue-v2 Oracle Linux 9.8.'
    [[ $actual_python == /opt/* ]] || die 'Reuse the existing root-controlled UV runtime on the rescue host.'
    accounts=(phoenix-future-research phoenix-future-fetch)
    groups=(phoenix-future-research phoenix-future-fetch phoenix-future-inbox phoenix-future-authority)
    names=(phoenix-future-research.service phoenix-future-fetch.service phoenix-future-fetch.timer)
    vacant "$rescue_root"
    vacant "$transfer_home"
else
    die 'Specify source or rescue.'
fi
for name in "${names[@]}"; do
    vacant "$units/$name"
    [[ $(systemctl show -p LoadState --value "$name") == not-found ]] || die "Existing unit preserved: $name"
done
for user in "${accounts[@]}"; do if getent passwd "$user" >/dev/null; then die "Existing account preserved: $user"; fi; done
for group in "${groups[@]}"; do if getent group "$group" >/dev/null; then die "Existing group preserved: $group"; fi; done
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

for group in "${groups[@]}"; do groupadd --system "$group"; done
install -d -o root -g root -m 0755 "$config"
install -d -o root -g phoenix-future-authority -m 2750 "$config/authority"
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT

if [[ $role == source ]]; then
    useradd --system --gid phoenix-future-md --home-dir /nonexistent --shell /sbin/nologin --no-create-home phoenix-future-md
    useradd --system --gid phoenix-future-read --home-dir /var/lib/phoenix-future-reader --shell /bin/sh --no-create-home phoenix-future-reader
    install -d -o root -g root -m 0755 "$source_root" /var/lib/phoenix-future-reader /var/lib/phoenix-future-reader/.ssh
    install -d -o phoenix-future-md -g phoenix-future-md -m 0700 "$source_root/private"
    install -d -o phoenix-future-md -g phoenix-future-md -m 0750 "$source_root/identity"
    install -d -o phoenix-future-md -g phoenix-future-read -m 0750 "$source_root/outbox"
    init_unit=phoenix-future-md
    init_path="$source_root/private $source_root/identity"
    init_entry=future_collector.py
    init_cpu=30%
    init_memory=192M
else
    useradd --system --gid phoenix-future-research --home-dir /nonexistent --shell /sbin/nologin --no-create-home phoenix-future-research
    useradd --system --gid phoenix-future-fetch --home-dir "$transfer_home" --shell /sbin/nologin --no-create-home phoenix-future-fetch
    install -d -o root -g root -m 0755 "$rescue_root"
    install -d -o phoenix-future-research -g phoenix-future-research -m 0700 "$rescue_root/research" "$rescue_root/research/reports"
    install -d -o phoenix-future-fetch -g phoenix-future-inbox -m 0750 "$rescue_root/inbox"
    install -d -o phoenix-future-fetch -g phoenix-future-fetch -m 0700 "$transfer_home"
    runuser -u phoenix-future-fetch -- ssh-keygen -q -t ed25519 -N '' -f "$transfer_home/transfer"
    init_unit=phoenix-future-research
    init_path=$rescue_root/research
    init_entry=future_research.py
    init_cpu=35%
    init_memory=256M
fi

# Empty initialization has neither network access nor a signed authority decision.
systemd-run --quiet --wait --pipe --collect --uid="$init_unit" --gid="$init_unit" \
    -p "WorkingDirectory=$app" -p "ReadWritePaths=$init_path" -p ProtectHome=yes -p ProtectSystem=strict \
    -p PrivateNetwork=yes -p RestrictAddressFamilies=AF_UNIX -p NoNewPrivileges=yes -p UMask=0077 \
    -p "MemoryMax=$init_memory" -p MemorySwapMax=0 -p "CPUQuota=$init_cpu" -p LimitAS=943718400 -p TasksMax=12 \
    --setenv=PYTHON_DOTENV_DISABLED=1 --setenv=OPENBLAS_NUM_THREADS=1 --setenv=OMP_NUM_THREADS=1 \
    --setenv=MKL_NUM_THREADS=1 --setenv=NUMEXPR_NUM_THREADS=1 "$py" -B "$app/$init_entry" init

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
