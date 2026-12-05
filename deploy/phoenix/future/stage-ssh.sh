#!/usr/bin/env bash
# Install pre-admission transfer authentication through existing SSH custody.
set -euo pipefail
umask 077
[[ $EUID == 0 && $# -ge 3 ]] || exit 2
role=$1
app=$2
py=$3
cfg=/etc/phoenix-future
die() { printf '%s\n' "$*" >&2; exit 1; }
[[ $app =~ ^/opt/phoenix-v22/[0-9a-f]{40}/app$ && $py =~ ^/opt/[A-Za-z0-9/._-]+/venv/bin/python$ ]] || die 'Use the staged code and installed Python.'
[[ $(stat -c '%a:%u' "$cfg") == 755:0 && ! -L $cfg ]] || die 'Stage the dedicated roles first.'
exec 9>/run/lock/phoenix-future-stage.lock
flock -n 9 || die 'Future staging already active.'
[[ -z $(find "$cfg/authority" -maxdepth 1 -name '[0-9]*.json' -print -quit) ]] || die 'Preserve signed authority. This is pre-admission staging.'
scratch=$(mktemp -d /var/tmp/phoenix-future-ssh.XXXXXXXX)
trap 'rm -rf -- "$scratch"' EXIT
preserve_or_install() {
    local owner=$1 group=$2 mode=$3 source=$4 dest=$5
    if [[ -e $dest || -L $dest ]]; then
        [[ -f $dest && ! -L $dest && $(stat -c '%U:%G:%a' "$dest") == "$owner:$group:$mode" ]] || die "Unrecognized permissions: $dest"
        cmp -s "$source" "$dest" || die "Existing authentication differs: $dest"
    else
        install -o "$owner" -g "$group" -m "$mode" "$source" "$dest"
    fi
}
case $role in
source)
    [[ $# == 4 && $(hostname -s) == vcn-trading ]] || die 'Expected the source server and a verified rescue egress IP.'
    original=$(systemctl show -p MainPID --value phoenix-market-data.service)
    [[ $original =~ ^[1-9][0-9]*$ ]] || die 'Original collector is unavailable.'
    egress=$4
    /usr/bin/python3 -IB -c 'import ipaddress,sys; assert "%" not in sys.argv[1]; ipaddress.ip_address(sys.argv[1])' "$egress"
    head -c 4097 > "$scratch/public"
    [[ $(wc -l < "$scratch/public") -eq 1 && $(wc -c < "$scratch/public") -le 4096 ]]
    read -r keytype key _ < "$scratch/public"
    [[ $keytype == ssh-ed25519 && $key =~ ^[A-Za-z0-9+/=]+$ ]]
    /usr/bin/ssh-keygen -lf "$scratch/public" -E sha256
    printf 'restrict,from="%s",command="/usr/bin/env -u PYTHONPATH -u PYTHONHOME %s -B %s/future_transfer.py serve" %s %s\n' \
      "$egress" "$py" "$app" "$keytype" "$key" > "$scratch/authorized_keys"
    dest=/var/lib/phoenix-future-reader/.ssh/authorized_keys
    if [[ -f $dest && ! -L $dest ]] && ! cmp -s "$scratch/authorized_keys" "$dest"; then
        # A prior pre-admission staging can pin an older release of the same forced reader.
        actual=$(cat "$dest")
        expected=$(cat "$scratch/authorized_keys")
        normalize() { sed -E 's@/opt/phoenix-v22/[a-f0-9]{40}/app/future_transfer\.py@/opt/phoenix-v22/<release>/app/future_transfer.py@g'; }
        [[ $(stat -c '%U:%G:%a' "$dest") == root:root:644 &&
           $(printf '%s' "$actual" | normalize) == "$(printf '%s' "$expected" | normalize)" ]] || die "Existing authentication differs: $dest"
        install -o root -g root -m 0644 "$scratch/authorized_keys" "$dest"
    else
        preserve_or_install root root 644 "$scratch/authorized_keys" "$dest"
    fi
    runuser -u phoenix-future-reader -- test ! -x /srv/phoenix-future-source/private
    runuser -u phoenix-future-reader -- test ! -w /srv/phoenix-future-source/outbox
    [[ $(systemctl show -p MainPID --value phoenix-market-data.service) == "$original" ]]
    ;;
rescue)
    [[ $# == 3 && $(hostname -s) == phoenix-rescue-v2 ]] || die 'Expected the rescue server.'
    head -c 16385 > "$scratch/known_hosts"
    [[ $(wc -c < "$scratch/known_hosts") -le 16384 ]]
    /usr/bin/ssh-keygen -F 129.151.146.152 -f "$scratch/known_hosts" >/dev/null
    preserve_or_install root phoenix-future-fetch 640 "$scratch/known_hosts" "$cfg/known_hosts"
    cat > "$scratch/ssh_config" <<'CONF'
Host phoenix-collector-export
  HostName 129.151.146.152
  Port 22
  User phoenix-future-reader
  IdentityFile /var/lib/phoenix-future-fetch/transfer
  IdentitiesOnly yes
  IdentityAgent none
  UserKnownHostsFile /etc/phoenix-future/known_hosts
  GlobalKnownHostsFile /dev/null
  StrictHostKeyChecking yes
  BatchMode yes
  PasswordAuthentication no
  KbdInteractiveAuthentication no
  RequestTTY no
  ClearAllForwardings yes
  ConnectTimeout 8
CONF
    preserve_or_install root phoenix-future-fetch 640 "$scratch/ssh_config" "$cfg/ssh_config"
    printf 'FETCH_UID=%s\n' "$(id -u phoenix-future-fetch)" > "$scratch/research.env"
    preserve_or_install root root 644 "$scratch/research.env" "$cfg/research.env"
    systemd-run --quiet --wait --pipe --collect --uid=phoenix-future-fetch --gid=phoenix-future-inbox \
      -p "WorkingDirectory=$app" -p 'UnsetEnvironment=PYTHONHOME PYTHONPATH SSH_AUTH_SOCK' \
      -p SupplementaryGroups=phoenix-future-fetch -p ProtectHome=yes -p ProtectSystem=strict \
      -p PrivateDevices=yes -p PrivateTmp=yes -p NoNewPrivileges=yes -p RestrictAddressFamilies='AF_UNIX AF_INET AF_INET6' \
      -p CPUQuota=15% -p MemoryMax=64M -p MemorySwapMax=0 -p TasksMax=5 \
      "$py" -B "$app/future_transfer.py" probe-ssh
    ;;
*) die 'Use source or rescue.' ;;
esac
