#!/usr/bin/env bash
# Parse units against disposable executable stubs. Never start a service.
set -euo pipefail
units=$(realpath "$(dirname "$0")")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
for input in "$units"/*.service "$units"/*.timer "$units"/lab/*.service "$units"/lab/*.timer \
    "$units"/collector/*.service "$units"/distributed/*.service "$units"/distributed/*.timer \
    "$units"/history/*.service "$units"/history/*.timer; do
    sed -E 's#^ExecStart=(/opt/phoenix(-v2-lab)?/current/venv/bin/python|@PYTHON@) .*#ExecStart=/usr/bin/true#' \
        "$input" > "$work/${input##*/}"
done
systemd-analyze verify "$work"/*.service "$work"/*.timer
