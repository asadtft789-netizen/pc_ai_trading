#!/usr/bin/env bash
# Run only on a disposable CI Linux runner. Creates fixture users and files only.
set -euo pipefail
[[ $EUID == 0 && ${1:-} == --disposable ]] || exit 77
units=$(dirname "$(realpath "$0")")
work=$(mktemp -d)
child=
trap 'if [[ -n "$child" ]]; then kill "$child" 2>/dev/null || true; wait "$child" 2>/dev/null || true; fi; rm -rf -- "$work"' EXIT
chmod 0755 "$work"
systemd-sysusers "$units/phoenix.conf"
bash "$units/private-layout.sh" "$work"
state="$work/var/lib/phoenix"
supervisor="$state/authorization/operational.sqlite"
research="$state/research/research.sqlite"
routing="$state/telemetry/routing/status.json"
credentials="$work/etc/phoenix/supervisor.env"
install -m 0600 /dev/null "$credentials"
runuser -u phoenix-supervisor -- python3 - "$supervisor" "$routing" <<'PY' &
from pathlib import Path
import os, sqlite3, sys, time
os.umask(0o077)
database = Path(sys.argv[1])
with sqlite3.connect(database) as connection:
    assert connection.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
    connection.execute("CREATE TABLE evidence(id INTEGER PRIMARY KEY)")
    connection.execute("INSERT INTO evidence VALUES (1)")
    connection.commit()
    projection = Path(sys.argv[2])
    projection.write_text("{}")
    projection.chmod(0o640)
    for _ in range(300):
        if database.with_name("stop").exists():
            break
        time.sleep(.1)
PY
child=$!
for _ in {1..60}; do
    [[ -f "$routing" && -e "$supervisor-wal" && -e "$supervisor-shm" ]] && break
    sleep .1
done
[[ -e "$supervisor-wal" && -e "$supervisor-shm" ]]
runuser -u phoenix-research -- python3 - "$research" <<'PY'
import os, sqlite3, sys
os.umask(0o077)
with sqlite3.connect(sys.argv[1]) as connection:
    assert connection.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
    connection.execute("CREATE TABLE research_fixture(id INTEGER PRIMARY KEY)")
    connection.execute("INSERT INTO research_fixture VALUES (1)")
PY
for role in phoenix-research phoenix-dashboard; do
    for path in "$state" "${supervisor%/*}" "$supervisor" "$supervisor-wal" "$supervisor-shm" \
        "$state/telemetry" "${routing%/*}" "$routing" "${credentials%/*}" "$credentials" "$state/recovery/lock"; do
        if runuser -u "$role" -- test -w "$path"; then
            echo "$role can write protected path $path" >&2
            exit 1
        fi
    done
    runuser -u "$role" -- test ! -r "$credentials"
    runuser -u "$role" -- test ! -r "$supervisor"
done
runuser -u phoenix-dashboard -- test -r "$routing"
runuser -u phoenix-supervisor -- test ! -w "${research%/*}"
touch "${supervisor%/*}/stop"
wait "$child"
child=
echo 'Private-layout fixture passed with the configured service identities and live SQLite sidecars.'
