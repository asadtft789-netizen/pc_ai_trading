#!/usr/bin/env bash
# Publish only signed research envelopes through an operator-configured SSH alias.
set -euo pipefail
[[ $# == 2 && $1 = /* && -d $1 && $2 =~ ^[A-Za-z0-9][A-Za-z0-9_.-]*$ ]]
outbox=$1
alias=$2
remote="$alias:/var/lib/phoenix-history-sandbox/forward-inbox/"
ssh_cmd='ssh -T -o BatchMode=yes -o StrictHostKeyChecking=yes -o UpdateHostKeys=no -o ClearAllForwardings=yes -o ConnectTimeout=5'
rsync -rt --ignore-existing --chmod=F600 -e "$ssh_cmd" --include='/*.json.sig' --exclude='*' "$outbox/" "$remote"
rsync -rt --ignore-existing --chmod=F600 -e "$ssh_cmd" --include='/*.json' --exclude='*' "$outbox/" "$remote"
