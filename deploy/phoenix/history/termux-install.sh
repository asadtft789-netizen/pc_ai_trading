#!/usr/bin/env bash
# Download a pinned release on Termux, then stage only the separate Server 2 sandbox.
set -euo pipefail
umask 077
[[ $# == 2 && $1 =~ ^[a-f0-9]{40}$ && $2 =~ ^[a-f0-9]{64}$ ]]
revision=$1
pin=$2
host=51.170.86.71
known=${PHOENIX_KNOWN_HOSTS:-$HOME/.ssh/known_hosts}
py=${PHOENIX_HISTORY_PYTHON:-auto}
[[ $py == auto || $py =~ ^/opt/[A-Za-z0-9_./-]+$ ]]
ssh-keygen -F "$host" -f "$known" >/dev/null
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
curl --proto '=https' --proto-redir '=https' --tlsv1.2 --fail --silent --show-error --location \
    "https://codeload.github.com/asadtft789-netizen/pc_ai_trading/tar.gz/$revision" -o "$work/release.tar.gz"
printf '%s  %s\n' "$pin" "$work/release.tar.gz" | sha256sum -c -

remote=$(cat <<'REMOTE'
set -euo pipefail
umask 022
rev=$1; pin=$2; py=$3
[[ $rev =~ ^[a-f0-9]{40}$ && $pin =~ ^[a-f0-9]{64}$ ]]
[[ $py == auto || ( $py =~ ^/opt/[A-Za-z0-9_./-]+$ && -x $py ) ]]
exec 9>/run/lock/phoenix-history-install.lock
flock -n 9
root=/opt/phoenix-history-sandbox
if [[ ! -e $root && ! -L $root ]]; then
    install -d -o root -g root -m 0755 "$root"
fi
[[ ! -L $root && $(stat -c '%u:%g:%a' "$root") == 0:0:755 ]]
app=$root/$rev
work=$(mktemp -d "$root/.release.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
cat > "$work/release.tar.gz"
printf '%s  %s\n' "$pin" "$work/release.tar.gz" | sha256sum -c -
mkdir "$work/tree" "$work/stage"
tar -xzf "$work/release.tar.gz" --strip-components=1 --no-same-owner --no-same-permissions -C "$work/tree"
install -m 0644 "$work/tree"/history_{sandbox,inputs,evaluation,quality,features,forecast,opportunity,diagnosis,alpha,discovery,discovery_inputs,discovery_search,archive,archive_campaign,owner_integrity,owner_recovery,owner_research,owner_baselines,owner_risk,owner_verdict,forward,forward_batch,forward_capture,forward_receipts,forward_witness}.py "$work/stage/"
install -m 0644 "$work/tree"/deploy/phoenix/history/{server-install.sh,phoenix-history-sandbox.service,phoenix-history-sandbox.timer,phoenix-history-forward.service,phoenix-history-forward.timer,phoenix-history-forward.path} \
    "$work/stage/"
printf '%s\n' "$pin" > "$work/stage/archive.sha256"
expected=("$work/stage/"*)
if [[ ! -e $app && ! -L $app ]]; then
    mv -T "$work/stage" "$app"
else
    [[ ! -L $app && -d $app && $(stat -c '%u:%g:%a' "$app") == 0:0:755 ]]
    shopt -s dotglob nullglob
    observed=("$app/"*)
    if [[ ${#observed[@]} != ${#expected[@]} ]]; then
        printf '%s\n' 'Existing release has a different file inventory. Installer was not run.' >&2
        exit 2
    fi
    for reference in "${expected[@]}"; do
        installed=$app/${reference##*/}
        if [[ -L $installed || ! -f $installed || $(stat -c '%u:%g:%a:%h' "$installed") != 0:0:644:1 ]] ||
            ! cmp -s -- "$reference" "$installed"; then
            printf 'Existing release file failed verification %s\n' "${installed##*/}" >&2
            exit 2
        fi
    done
fi
bash "$app/server-install.sh" "$app" "$py"
REMOTE
)
printf -v command '%q ' sudo -n /bin/bash -c "$remote" phoenix-history-install "$revision" "$pin" "$py"
ssh -T -p 22 -o StrictHostKeyChecking=yes -o UserKnownHostsFile="$known" -o GlobalKnownHostsFile=/dev/null \
    -o UpdateHostKeys=no -o ConnectTimeout=10 "opc@$host" "$command" < "$work/release.tar.gz"
