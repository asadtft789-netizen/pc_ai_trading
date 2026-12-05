#!/usr/bin/env bash
# Stage the pinned distribution on either existing host. No worker or timer starts here.
set -euo pipefail
umask 022

revision=9cd9d8a9dc365f7b93a99988b654c6c97e2f8503
source_sha=4573429ae70a645f097ec32ad575f611b63da0a4d3fc607aba1b54b2c77d10a2
requirements_sha=bac17ee34c6144a2e5b63f741ecb12058f3d000f2ddddff67e7a9c98ad1871b4
base=/opt/phoenix-v22/$revision
app=$base/app
unit_dir=/etc/systemd/system
mode=${1:-}
fail() { printf '%s\n' "$*" >&2; exit 1; }
absent() { [[ ! -e $1 && ! -L $1 ]]; }
hash() { printf '%s  %s\n' "$1" "$2" | sha256sum --check --status; }
show() { systemctl show "$1" --value -p "$2"; }
download() {
    curl --proto '=https' --proto-redir '=https' --tlsv1.2 -fsSL --max-time 180 -o "$2" "$1"
}

[[ $# == 1 && ( $mode == source || $mode == rescue ) ]] || fail "Usage: sudo $0 {source|rescue}"
[[ $EUID == 0 ]] || fail 'Run through the authorized sudo session.'
[[ $(cat /proc/1/comm) == systemd ]] || fail 'Systemd must be PID 1.'
. /etc/os-release
case $mode in
    source)
        [[ $(hostname -s) == vcn-trading && $ID == ubuntu && $VERSION_ID == 24.04 ]] || fail 'Expected vcn-trading on Ubuntu 24.04.'
        target_units=(phoenix-dist-export.service phoenix-dist-export.timer)
        state_paths=(/srv/phoenix-dist-export /var/lib/phoenix-export-reader /etc/phoenix-dist-export)
        groups=(phoenix-dist-read)
        users=(phoenix-export-reader)
        systemctl is-active --quiet phoenix-market-data.service || fail 'Existing collector is inactive.'
        [[ $(show phoenix-market-data.service User) == phoenix-md ]] || fail 'Unexpected collector identity.'
        original_pid=$(show phoenix-market-data.service MainPID)
        [[ $original_pid =~ ^[1-9][0-9]*$ ]] || fail 'Collector PID is unavailable.'
        /usr/bin/python3 -IB -c 'import sqlite3; assert hasattr(sqlite3.Connection, "setlimit")'
        ;;
    rescue)
        [[ $(hostname -s) == phoenix-rescue-v2 && $ID == ol && $VERSION_ID == 9.8 ]] || fail 'Expected phoenix-rescue-v2 on Oracle Linux 9.8.'
        [[ $(uname -m) == x86_64 ]] || fail 'This package pins the verified x86_64 UV CPython 3.12.16 build. Review an architecture-specific build before staging.'
        target_units=(phoenix-dist-fetch.service phoenix-dist-fetch.timer phoenix-dist-research.service)
        state_paths=(/srv/phoenix-dist /etc/phoenix-dist-approvals /etc/phoenix-dist-transfer /etc/phoenix-dist-research /var/lib/phoenix-dist-fetch)
        groups=(phoenix-dist-inbox phoenix-dist-fetch phoenix-dist)
        users=(phoenix-dist-fetch phoenix-dist)
        [[ $(stat -fc %T /sys/fs/cgroup) == cgroup2fs ]] || fail 'Expected cgroup v2.'
        for controller in cpu memory pids; do grep -qw "$controller" /sys/fs/cgroup/cgroup.controllers || fail "Missing cgroup controller: $controller"; done
        awk '/^MemAvailable:/ {mem=$2} END {exit !(mem >= 384*1024)}' /proc/meminfo || fail 'Wait for at least 384 MiB available before staging.'
        ;;
esac

exec 9>/run/lock/phoenix-v22-stage.lock
flock -n 9 || fail 'Another V2.2 staging operation is active.'
for parent in /opt /opt/phoenix-v22; do
    if ! absent "$parent"; then
        [[ -d $parent && ! -L $parent && $(stat -c '%u' "$parent") == 0 ]] || fail "Expected a root-controlled directory: $parent"
        permissions=$(stat -c '%a' "$parent")
        (( (8#$permissions & 022) == 0 )) || fail "Unsafe write permissions: $parent"
    fi
done
for path in "$base" "${state_paths[@]}"; do
    absent "$path" || fail "Existing path preserved: $path. Review a prior partial installation before retrying."
done
for unit in "${target_units[@]}"; do
    [[ $(show "$unit" LoadState) == not-found ]] && absent "$unit_dir/$unit" && absent "$unit_dir/$unit.d" || \
        fail "Existing unit or override preserved: $unit"
done
for account in "${users[@]}"; do
    if getent passwd "$account" >/dev/null; then fail "Existing service user preserved: $account"; fi
done
for group in "${groups[@]}"; do
    if getent group "$group" >/dev/null; then fail "Existing service group preserved: $group"; fi
done
for tool in curl sha256sum tar find runuser systemd-analyze; do command -v "$tool" >/dev/null || fail "Missing tool: $tool"; done
available=$(df -Pk /opt | awk 'END {print $4}')
[[ $available =~ ^[0-9]+$ && $available -ge 2097152 ]] || fail 'Keep at least 2 GiB free under /opt before staging.'

scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
source_url=https://codeload.github.com/asadtft789-netizen/pc_ai_trading/tar.gz/$revision
download "$source_url" "$scratch/phoenix.tgz"
hash "$source_sha" "$scratch/phoenix.tgz" || fail 'Pinned source archive digest mismatch.'
install -d -o root -g root -m 0755 /opt/phoenix-v22
mkdir -m 0755 "$base" "$app"
tar -xzf "$scratch/phoenix.tgz" --strip-components=1 --no-same-owner --no-same-permissions -C "$app"
hash "$requirements_sha" "$app/requirements-verified.txt" || fail 'Pinned dependency manifest digest mismatch.'

if [[ $mode == source ]]; then
    groupadd --system phoenix-dist-read
    useradd --system --no-create-home --gid phoenix-dist-read --home-dir /var/lib/phoenix-export-reader --shell /bin/sh phoenix-export-reader
    install -d -o root -g root -m 0755 /srv/phoenix-dist-export /var/lib/phoenix-export-reader
    install -d -o root -g root -m 0755 /var/lib/phoenix-export-reader/.ssh /etc/phoenix-dist-export
    install -d -o phoenix-md -g phoenix-dist-read -m 0750 /srv/phoenix-dist-export/outbox
else
    uv_name=uv-x86_64-unknown-linux-gnu
    download "https://github.com/astral-sh/uv/releases/download/0.13.9/$uv_name.tar.gz" "$scratch/uv.tgz"
    hash a7fbaff2b9a271d85c1bdb540941090fd1ce011797b4abeb48e4dcd39c2471d5 "$scratch/uv.tgz" || fail 'Pinned UV archive digest mismatch.'
    tar -xzf "$scratch/uv.tgz" --no-same-owner -C "$scratch" "$uv_name/uv"
    install -d -o root -g root -m 0755 "$base/bin" "$base/python"
    install -o root -g root -m 0755 "$scratch/$uv_name/uv" "$base/bin/uv"
    uv() {
        env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME=/root LC_ALL=C.UTF-8 \
            UV_PYTHON_INSTALL_DIR="$base/python" UV_CACHE_DIR="$scratch/cache" \
            UV_CONCURRENT_DOWNLOADS=2 UV_CONCURRENT_INSTALLS=1 \
            "$base/bin/uv" --no-config --no-progress "$@"
    }
    uv python install --no-bin 3.12.16
    python=$(uv python find --managed-python --no-python-downloads 3.12.16)
    [[ $(readlink -f -- "$python") == "$base/python/"* ]] || fail 'The interpreter is outside the root-controlled runtime.'
    uv venv --python "$python" --no-python-downloads "$base/venv"
    py=$base/venv/bin/python
    uv pip install --python "$py" --no-deps --only-binary=:all: -r "$app/requirements-verified.txt"
    uv pip check --python "$py"
    "$py" -IB - "$app/requirements-verified.txt" <<'PY'
from importlib.metadata import version
from pathlib import Path
import sys
assert sys.version_info[:3] == (3, 12, 16)
for line in Path(sys.argv[1]).read_text().splitlines():
    name, expected = line.split('==')
    if version(name) != expected:
        raise SystemExit(f'{name} differs from the verified requirements')
PY
    groupadd --system phoenix-dist-inbox
    useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /sbin/nologin phoenix-dist
    useradd --system --user-group --no-create-home --home-dir /var/lib/phoenix-dist-fetch --shell /sbin/nologin phoenix-dist-fetch
    install -d -o root -g root -m 0755 /srv/phoenix-dist
    install -d -o phoenix-dist-fetch -g phoenix-dist-inbox -m 0750 /srv/phoenix-dist/inbox
    install -d -o phoenix-dist -g phoenix-dist -m 0700 /srv/phoenix-dist/research /srv/phoenix-dist/research/reports
    install -d -o root -g phoenix-dist-inbox -m 0750 /etc/phoenix-dist-approvals
    install -d -o root -g phoenix-dist-fetch -m 0750 /etc/phoenix-dist-transfer
    install -d -o root -g phoenix-dist -m 0750 /etc/phoenix-dist-research
    install -d -o phoenix-dist-fetch -g phoenix-dist-fetch -m 0700 /var/lib/phoenix-dist-fetch
    runuser -u phoenix-dist-fetch -- ssh-keygen -q -t ed25519 -N '' -f /var/lib/phoenix-dist-fetch/transfer
    printf 'DIST_PYTHON=%s\n' "$py" > "$scratch/python.env"
    install -o root -g phoenix-dist-fetch -m 0640 "$scratch/python.env" /etc/phoenix-dist-transfer/python.env
    chmod -R go-w "$base"
    # Run the import under actual service constraints, without opening a database or enabling intake.
    systemd-run --quiet --wait --pipe --collect --uid=phoenix-dist --gid=phoenix-dist \
        -p "WorkingDirectory=$app" -p SupplementaryGroups=phoenix-dist-inbox \
        -p ProtectHome=yes -p ProtectSystem=strict -p PrivateNetwork=yes -p RestrictAddressFamilies=AF_UNIX \
        -p NoNewPrivileges=yes -p MemoryHigh=160M -p MemoryMax=256M -p MemorySwapMax=0 -p CPUQuota=35% \
        -p LimitAS=943718400 -p TasksMax=12 --setenv=OPENBLAS_NUM_THREADS=1 --setenv=OMP_NUM_THREADS=1 \
        --setenv=MKL_NUM_THREADS=1 --setenv=NUMEXPR_NUM_THREADS=1 --setenv=PYTHON_DOTENV_DISABLED=1 \
        "$py" -B - <<'PY'
from pathlib import Path
import os
import resource
import sys
import distributed_research
import pandas

assert sys.version_info[:3] == (3, 12, 16)
assert not os.access('/home/opc/.local/bin/python3.12', os.X_OK)
assert resource.getrlimit(resource.RLIMIT_AS) == (943718400, 943718400)
cgroup = Path('/sys/fs/cgroup') / next(line[3:].lstrip('/') for line in Path('/proc/self/cgroup').read_text().splitlines() if line.startswith('0::'))
assert (cgroup / 'memory.max').read_text().strip() == '268435456'
assert (cgroup / 'memory.swap.max').read_text().strip() == '0'
quota, period = map(int, (cgroup / 'cpu.max').read_text().split())
assert quota * 100 == period * 35
print('PASS: Python and research import under ProtectHome, 900 MiB address space, 256 MiB RAM, and 35% CPU.')
PY
fi

for unit in "${target_units[@]}"; do
    sed "s|/opt/phoenix-dist|$app|g" "$app/deploy/phoenix/distributed/$unit" > "$scratch/$unit"
    install -o root -g root -m 0644 "$scratch/$unit" "$unit_dir/$unit"
done
add_override() {
    local unit=$1
    install -d -o root -g root -m 0755 "$unit_dir/$unit.d"
    install -o root -g root -m 0644 /dev/stdin "$unit_dir/$unit.d/60-v22-existing-host.conf"
}
if [[ $mode == source ]]; then
    add_override phoenix-dist-export.service <<'CONF'
[Unit]
ConditionPathExists=/etc/phoenix-dist-export/source.env
CONF
else
    add_override phoenix-dist-fetch.service <<'CONF'
[Unit]
ConditionPathExists=/etc/phoenix-dist-transfer/ssh_config
[Service]
SupplementaryGroups=phoenix-dist-fetch
CONF
    add_override phoenix-dist-research.service <<'CONF'
[Unit]
ConditionPathExists=/etc/phoenix-dist-approvals/development.json
ConditionPathExists=/etc/phoenix-dist-research/runtime.env
[Service]
LimitAS=943718400
CONF
fi
systemd-analyze verify "${target_units[@]/#/$unit_dir/}"
systemctl daemon-reload
for unit in "${target_units[@]}"; do
    [[ $(show "$unit" ActiveState) == inactive ]] || fail "Unexpected activity in staged unit: $unit"
done
if [[ $mode == source ]]; then
    systemctl is-active --quiet phoenix-market-data.service
    [[ $(show phoenix-market-data.service MainPID) == "$original_pid" ]] || fail 'The original collector PID changed during staging; investigate before proceeding.'
else
    [[ $(show phoenix-dist-research.service LimitAS) == 943718400 ]] || fail 'The 900 MiB effective limit was not loaded.'
    ssh-keygen -lf /var/lib/phoenix-dist-fetch/transfer.pub -E sha256
fi
printf '%s\n' "$revision" > "$base/staged-$mode"
printf '%s\n' 'V2.2 staged. Services and timers remain inactive pending the separate transfer and data gates.'
