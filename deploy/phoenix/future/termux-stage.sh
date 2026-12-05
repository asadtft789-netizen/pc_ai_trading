#!/usr/bin/env bash
# Run from Termux. Complete the empty staging and forced-command probe for both hosts.
set -euo pipefail
umask 077
[[ $# == 2 && $1 =~ ^[0-9a-f]{40}$ && $2 =~ ^[0-9a-f]{64}$ ]] || {
    printf '%s\n' 'Usage: bash termux-stage.sh APPROVED_REVISION APPROVED_ARCHIVE_SHA256' >&2; exit 2;
}
revision=$1
pin=$2
known=${PHOENIX_KNOWN_HOSTS:-$HOME/.ssh/known_hosts}
egress=${VERIFIED_RESCUE_EGRESS_IP:-}
if [[ -z $egress ]]; then
    read -r -p 'Verified rescue outbound IP seen by Server 1 (public IP only): ' egress
fi
[[ $egress =~ ^[0-9A-Fa-f:.]+$ && -r $known ]] || exit 2
source_host=ubuntu@129.151.146.152
rescue_host=opc@51.170.86.71
source_python=/opt/phoenix/current/venv/bin/python
rescue_python=/opt/phoenix-v22/9cd9d8a9dc365f7b93a99988b654c6c97e2f8503/venv/bin/python
app=/opt/phoenix-v22/$revision/app
ssh_opts=(-T -p 22 -o StrictHostKeyChecking=yes -o UserKnownHostsFile="$known" -o GlobalKnownHostsFile=/dev/null
          -o UpdateHostKeys=no -o ConnectTimeout=10)
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
# Use only already verified host keys; no discovery, passwords, or new trust on first use.
ssh-keygen -F 51.170.86.71 -f "$known" >/dev/null
ssh-keygen -F 129.151.146.152 -f "$known" | sed '/^#/d' > "$work/source.known"
test -s "$work/source.known"
ssh "${ssh_opts[@]}" "$source_host" 'sudo -n true'
ssh "${ssh_opts[@]}" "$rescue_host" 'sudo -n true'
curl --proto '=https' --proto-redir '=https' --tlsv1.2 -fsSL \
    "https://codeload.github.com/asadtft789-netizen/pc_ai_trading/tar.gz/$revision" -o "$work/release.tar.gz"
printf '%s  %s\n' "$pin" "$work/release.tar.gz" | sha256sum -c -

remote=$(cat <<'BASH'
set -euo pipefail
umask 022
role=$1; rev=$2; pin=$3; py=$4
[[ $rev =~ ^[0-9a-f]{40}$ && $pin =~ ^[0-9a-f]{64}$ ]]
test -x "$py"
base=/opt/phoenix-v22/$rev
exec 8>/run/lock/phoenix-v223-archive.lock
flock -n 8
work=$(mktemp -d /var/tmp/phoenix-v223-archive.XXXXXXXX)
stage=
trap 'rm -rf -- "$work"; if [[ -n $stage ]]; then rm -rf -- "$stage"; fi' EXIT
cat > "$work/release.tar.gz"
printf '%s  %s\n' "$pin" "$work/release.tar.gz" | sha256sum -c -
if [[ ! -e /opt/phoenix-v22 && ! -L /opt/phoenix-v22 ]]; then
    install -d -o root -g root -m 0755 /opt/phoenix-v22
fi
[[ ! -L /opt/phoenix-v22 && $(stat -c '%u:%g:%a' /opt/phoenix-v22) == 0:0:755 ]]
if [[ -e $base || -L $base ]]; then
    [[ -d $base && ! -L $base && $(stat -c '%u:%g:%a' "$base") == 0:0:755 &&
       -f $base/archive.sha256 && ! -L $base/archive.sha256 && $(cat "$base/archive.sha256") == "$pin" ]] || {
        printf '%s\n' 'Existing release preserved. Archive identity needs review.' >&2; exit 1;
    }
else
    stage=$(mktemp -d /opt/phoenix-v22/.future-stage.XXXXXXXX)
    mkdir -m 0755 "$stage/app"
    tar -xzf "$work/release.tar.gz" --strip-components=1 --no-same-owner --no-same-permissions -C "$stage/app"
    printf '%s\n' "$pin" > "$stage/archive.sha256"
    chmod 0755 "$stage"
    mv -T -- "$stage" "$base"
    stage=
fi
bash "$base/app/deploy/phoenix/future/stage.sh" "$role" "$base/app" "$py"
BASH
)

stage_host() {
    local host=$1 role=$2 py=$3 command
    printf -v command '%q ' sudo -n /bin/bash -c "$remote" phoenix-stage "$role" "$revision" "$pin" "$py"
    ssh "${ssh_opts[@]}" "$host" "$command" < "$work/release.tar.gz"
}

printf '%s\n' 'Task 1 of 2. Stage both empty installations.'
stage_host "$rescue_host" rescue "$rescue_python"
stage_host "$source_host" source "$source_python"

printf '%s\n' 'Task 2 of 2. Install restricted public authentication and probe from the rescue sandbox.'
ssh "${ssh_opts[@]}" "$rescue_host" 'sudo -n cat /var/lib/phoenix-future-fetch/transfer.pub' > "$work/transfer.pub"
ssh-keygen -lf "$work/transfer.pub" -E sha256
printf -v command '%q ' sudo -n /bin/bash "$app/deploy/phoenix/future/stage-ssh.sh" source "$app" "$source_python" "$egress"
ssh "${ssh_opts[@]}" "$source_host" "$command" < "$work/transfer.pub"
printf -v command '%q ' sudo -n /bin/bash "$app/deploy/phoenix/future/stage-ssh.sh" rescue "$app" "$rescue_python"
ssh "${ssh_opts[@]}" "$rescue_host" "$command" < "$work/source.known"
printf '%s\n' 'Pre-admission staging and restricted authentication complete. Future services remain inactive.'
