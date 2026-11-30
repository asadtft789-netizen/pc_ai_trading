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
transfer="$state/transfer"
runuser -u phoenix-research -- sh -c 'umask 027; printf "{}" > "$1/fixture.json"' sh "$transfer/decisions"
runuser -u phoenix-supervisor -- test -r "$transfer/decisions/fixture.json"
runuser -u phoenix-supervisor -- test ! -w "$transfer/decisions/fixture.json"
runuser -u phoenix-supervisor -- test ! -w "$transfer/decisions"
runuser -u phoenix-research -- test ! -w "$transfer/execution-facts"
runuser -u phoenix-dashboard -- test ! -x "$transfer"
runuser -u phoenix-research -- test ! -r "$work/etc/phoenix/transfer"
runuser -u phoenix-supervisor -- test ! -w "${research%/*}"
printf '%s\n' '{"state":"ready","attempt":"fixture","generation":2}' > "$state/recovery/status.json"
chmod 0644 "$state/recovery/status.json"
for role in phoenix-supervisor phoenix-research phoenix-dashboard; do
    runuser -u "$role" -- test -r "$state/recovery/status.json"
    runuser -u "$role" -- test ! -w "$state/recovery/status.json"
done
runuser -u phoenix-research -- python3 - "$state/recovery" <<'PYTHON'
import fcntl, os, sys
from pathlib import Path
control = Path(sys.argv[1])
holder = os.open(control / "lock", os.O_RDONLY)
fcntl.flock(holder, fcntl.LOCK_SH)
os.set_inheritable(holder, True)
code = """
import fcntl, json, os, sys
from pathlib import Path
root = Path(sys.argv[1])
hold = os.fstat(int(sys.argv[2]))
lock = (root / 'lock').stat()
assert (hold.st_dev, hold.st_ino) == (lock.st_dev, lock.st_ino)
assert json.loads((root / 'status.json').read_text())['generation'] == 2
with (root / 'lock').open('rb') as probe:
    try:
        fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        pass
    else:
        raise AssertionError('worker exec lost the recovery lease')
"""
os.execv(sys.executable, [sys.executable, "-c", code, str(control), str(holder)])
PYTHON
systemd-sysusers "$units/collector/phoenix-market-data.conf"
collector="$work/collector"
install -d -o root -g root -m 0755 "$collector"
install -d -o phoenix-md -g phoenix-md -m 0700 "$collector/private"
install -d -o phoenix-md -g phoenix-md-read -m 2750 "$collector/inbox"
runuser -u phoenix-md -- sh -c 'umask 027; printf "{}" > "$1/fixture.json"' sh "$collector/inbox"
install -m 0400 -o phoenix-md -g phoenix-md /dev/null "$collector/private/credentials.json"
runuser -u phoenix-research -g phoenix-research -G phoenix-md-read -- test -r "$collector/inbox/fixture.json"
runuser -u phoenix-research -g phoenix-research -G phoenix-md-read -- test ! -w "$collector/inbox"
runuser -u phoenix-research -g phoenix-research -G phoenix-md-read -- test ! -w "$collector/inbox/fixture.json"
runuser -u phoenix-research -g phoenix-research -G phoenix-md-read -- test ! -r "$collector/private/credentials.json"
runuser -u phoenix-dashboard -- test ! -x "$collector/inbox"
runuser -u phoenix-md -- test ! -r "$credentials"
runuser -u phoenix-md -- test ! -w "${supervisor%/*}"
experimental="$work/experimental-paper"
install -d -o root -g phoenix-supervisor -m 0750 "$experimental"
install -o root -g phoenix-supervisor -m 0640 /dev/null "$experimental/permit.json"
runuser -u phoenix-supervisor -- test -r "$experimental/permit.json"
runuser -u phoenix-supervisor -- test ! -w "$experimental"
runuser -u phoenix-supervisor -- test ! -w "$experimental/permit.json"
runuser -u phoenix-research -- test ! -r "$experimental/permit.json"
runuser -u phoenix-md -- test ! -r "$experimental/permit.json"
touch "${supervisor%/*}/stop"
wait "$child"
child=
echo 'Private-layout fixture passed with the configured service identities and live SQLite sidecars.'
