#!/usr/bin/env bash
# Canonical paths for the supervisor, research and root-controlled recovery boundary.
set -euo pipefail
prefix=${1:-}
install -d -o root -g root -m 0755 "$prefix/var/lib/phoenix"
install -d -o phoenix-supervisor -g phoenix-supervisor -m 0700 \
    "$prefix/var/lib/phoenix/authorization" "$prefix/var/lib/phoenix-paper-supervisor"
install -d -o phoenix-research -g phoenix-research -m 0700 "$prefix/var/lib/phoenix/research"
install -d -o root -g root -m 0755 "$prefix/var/lib/phoenix/recovery"
if [[ ! -e "$prefix/var/lib/phoenix/recovery/lock" ]]; then
    install -o root -g root -m 0644 /dev/null "$prefix/var/lib/phoenix/recovery/lock"
fi
install -d -o root -g phoenix-state -m 2750 "$prefix/var/lib/phoenix/telemetry"
install -d -o phoenix-supervisor -g phoenix-state -m 2750 \
    "$prefix/var/lib/phoenix/telemetry/routing" "$prefix/var/lib/phoenix/telemetry/dashboard"
install -d -o phoenix-research -g phoenix-state -m 2750 "$prefix/var/lib/phoenix/telemetry/research"
install -d -o root -g phoenix-state -m 2750 "$prefix/var/lib/phoenix/telemetry/backup"
install -d -o phoenix-monitor -g phoenix-state -m 2750 "$prefix/var/lib/phoenix/telemetry/monitor"
install -d -o root -g root -m 0700 "$prefix/var/backups/phoenix" "$prefix/etc/phoenix"
install -d -o root -g phoenix-transfer -m 2750 "$prefix/var/lib/phoenix/transfer"
install -d -o phoenix-research -g phoenix-transfer -m 2750 \
    "$prefix/var/lib/phoenix/transfer/decisions" "$prefix/var/lib/phoenix/transfer/execution-acks"
install -d -o phoenix-supervisor -g phoenix-transfer -m 2750 \
    "$prefix/var/lib/phoenix/transfer/execution-facts" "$prefix/var/lib/phoenix/transfer/decision-acks"
install -d -o root -g root -m 0700 "$prefix/etc/phoenix/transfer"
