#!/usr/bin/env bash
# Volatile operator setup for the collector at 2ab813f. No firewall changes.
set -Eeuo pipefail
umask 077

revision=2ab813f99ddf043ddc4723c06eb5a499a0e76f09
ns=phoenix-md-reviewed
ns_file=/run/netns/$ns
state=/run/phoenix-md-isolation
units=/run/systemd/system
collector=phoenix-market-data.service
upstream=phoenix-md-isolated-upstream
bridge=phoenix-md-isolated-bridge
drop_dir=$units/$collector.d
drop=$drop_dir/90-phoenix-md-isolation.conf
release=/opt/phoenix/releases/$revision
owned_units=("$units/$upstream.socket" "$units/$upstream.service" "$units/$bridge.service")

fail() { printf '%s\n' "$*" >&2; exit 1; }
absent() { [[ ! -e $1 && ! -L $1 ]]; }
property() { systemctl show --value -p "$2" "$1"; }
quiescent() {
    case $(property "$collector" ActiveState) in
        inactive|failed) ;;
        *) fail "The collector must already be inactive. SSH, dashboards and supervisors are outside this operation." ;;
    esac
}
namespace_id() { stat -Lc '%d:%i' -- "$ns_file"; }

verify_release() {
    [[ $(readlink -f /opt/phoenix/current) == "$release" ]] || fail "The active release pointer differs from $revision."
    [[ $(cat "$release/revision.env") == "PHOENIX_REVISION=$revision" ]] || fail "The release stamp differs."
    local fragment
    fragment=$(property "$collector" FragmentPath)
    [[ -n $fragment && $(property "$collector" User) == phoenix-md ]] || fail "Stage the reviewed collector unit first."
    cmp -s "$release/deploy/phoenix/collector/$collector" "$fragment" || fail "The staged collector unit differs from the pinned unit."
    [[ $(property "$collector" NetworkNamespacePath) == "$ns_file" ]] || fail "The collector namespace setting differs."
    [[ $(property "$collector" WorkingDirectory) == /opt/phoenix/current ]] || fail "The collector source path differs."
    getent group phoenix-md >/dev/null && id -u phoenix-md >/dev/null || fail "The dedicated collector identity is missing."
}

rollback() {
    [[ -f $state/owner && $(cat "$state/owner") == "$revision" ]] || fail "The managed isolation marker is absent."
    quiescent
    if ! absent "$ns_file"; then
        [[ -f $state/net-id && $(namespace_id) == "$(cat "$state/net-id")" ]] || fail "The namespace identity changed. Nothing will be removed."
    fi
    local unit fragment
    for unit in "$bridge.service" "$upstream.socket" "$upstream.service"; do
        fragment=$(property "$unit" FragmentPath) || return
        [[ -z $fragment || $fragment == "$units/$unit" ]] || fail "Unrelated unit $unit owns the name. Its state will be preserved."
    done
    rm -f -- "$state/ready" || return
    # Stop only this script's helpers. The collector must be inactive already.
    for unit in "$bridge.service" "$upstream.socket" "$upstream.service"; do
        if [[ $(property "$unit" LoadState) == loaded ]]; then systemctl stop "$unit" || return; fi
    done
    if ! absent "$ns_file"; then
        local pids
        pids=$(ip netns pids "$ns") || return
        [[ -z $pids ]] || fail "Another process still holds the namespace. Investigate before rollback."
        ip netns del "$ns" || return
    fi
    rm -f -- "$drop" "${owned_units[@]}" || return
    rmdir -- "$drop_dir" 2>/dev/null || true
    systemctl daemon-reload || return
    rm -rf -- "$state" || return
    printf '%s\n' 'Isolation removed. The collector remains inactive.'
}

write_runtime() {
    cat > "$state/relay.py" <<'PY'
import http.client
import http.server
import os
from pathlib import Path
import re
import selectors
import socket
import socketserver
import ssl
import sys
import time
from urllib.parse import parse_qs, urlencode, urlsplit

ROOT = Path('/run/phoenix-md-isolation')
HOST = 'data.alpaca.markets'
BARS = '/v2/stocks/bars'
QUOTES = '/v2/stocks/quotes/latest'
SYMBOLS = {'AAPL', 'MSFT', 'NVDA', 'TSLA', 'SPY', 'QQQ'}
KEYS = ('APCA-API-KEY-ID', 'APCA-API-SECRET-KEY')
TOKEN = re.compile(r'[A-Za-z0-9_+=/-]{1,512}')
TIMESTAMP = re.compile(r'[0-9TZ:+.\-]{10,40}')
REQUEST_ID = re.compile(r'[A-Za-z0-9_.:\-]{1,128}')
MAX_BYTES = 256 * 1024


def target(raw):
    if len(raw) > 2048 or not raw.startswith('/') or raw.startswith('//'):
        raise ValueError
    uri = urlsplit(raw)
    if uri.scheme or uri.netloc or uri.fragment or uri.path not in (BARS, QUOTES):
        raise ValueError
    query = parse_qs(uri.query, strict_parsing=True, keep_blank_values=True, max_num_fields=9)
    if any(len(values) != 1 for values in query.values()):
        raise ValueError
    values = {name: value[0] for name, value in query.items()}
    symbols = values.get('symbols', '').split(',')
    if len(symbols) != len(set(symbols)) or set(symbols) - SYMBOLS or values.get('feed') not in ('iex', 'sip'):
        raise ValueError
    required = {'symbols', 'feed'}
    allowed = required.copy()
    if uri.path == BARS:
        required |= {'timeframe', 'adjustment', 'sort', 'limit', 'start', 'end'}
        allowed = required | {'page_token'}
        if (any(values.get(key) != value for key, value in (
                ('timeframe', '1Min'), ('adjustment', 'raw'), ('sort', 'asc'), ('limit', '200')))
                or not all(TIMESTAMP.fullmatch(values.get(key, '')) for key in ('start', 'end'))
                or ('page_token' in values and not TOKEN.fullmatch(values['page_token']))):
            raise ValueError
    if not required <= values.keys() <= allowed:
        raise ValueError
    return uri.path + '?' + urlencode(values)


class QuietServer(socketserver.TCPServer):
    def handle_error(self, request, client_address):
        print('isolated collector gateway rejected a failed connection', file=sys.stderr)


class Gateway(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, status, payload=b'', fields=()):
        self.close_connection = True
        self.send_response_only(status)
        self.send_header('Content-Length', str(len(payload)))
        self.send_header('Connection', 'close')
        for key, value in fields:
            self.send_header(key, value)
        self.end_headers()
        if payload:
            self.wfile.write(payload)

    def do_GET(self):
        if self.headers.get_all('Host') not in ([HOST], [HOST + ':443']):
            self.reply(421)
            return
        if (self.headers.get_all('Content-Length', []) not in ([], ['0'])
                or 'Transfer-Encoding' in self.headers or 'Upgrade' in self.headers):
            self.reply(400)
            return
        try:
            path = target(self.requestline.split()[1])
            headers = {'Host': HOST, 'Accept': 'application/json', 'Accept-Encoding': 'identity'}
            keys = [self.headers.get_all(name, []) for name in KEYS]
            if any(keys):
                if not all(len(value) == 1 and TOKEN.fullmatch(value[0]) for value in keys):
                    raise ValueError
                headers.update(zip(KEYS, (value[0] for value in keys)))
        except ValueError:
            self.reply(400)
            return
        connection = http.client.HTTPSConnection(HOST, timeout=3, context=self.server.upstream_tls)
        try:
            connection.request('GET', path, headers=headers)
            with connection.getresponse() as response:
                status = response.status
                if 300 <= status < 400:
                    self.reply(502)
                    return
                fields = [('X-Phoenix-Upstream-Status', str(status))]
                request_id = response.getheader('X-Request-ID', '')
                retry = response.getheader('Retry-After', '')
                if REQUEST_ID.fullmatch(request_id):
                    fields.append(('X-Request-ID', request_id))
                if retry.isascii() and retry.isdecimal() and len(retry) <= 10:
                    fields.append(('Retry-After', retry))
                body = b''
                if status == 200:
                    if response.getheader('Content-Encoding', 'identity').lower() != 'identity':
                        raise ValueError
                    body = response.read(MAX_BYTES + 1)
                    if len(body) > MAX_BYTES or response.length not in (None, 0):
                        raise ValueError
                    fields.append(('Content-Type', 'application/json'))
        except (OSError, http.client.HTTPException, ValueError):
            self.reply(502)
            return
        finally:
            connection.close()
        self.reply(status, body, fields)


class SecureGateway(QuietServer):
    def get_request(self):
        stream, address = self.socket.accept()
        stream.settimeout(4)
        try:
            return self.local_tls.wrap_socket(stream, server_side=True), address
        except OSError:
            stream.close()
            raise


def gateway():
    if os.environ.get('LISTEN_PID') != str(os.getpid()) or os.environ.get('LISTEN_FDS') != '1':
        raise RuntimeError('requires the dedicated UNIX socket')
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(ROOT / 'server.crt', Path(os.environ['CREDENTIALS_DIRECTORY']) / 'server-key')

    def sni(_connection, name, _context):
        if name != HOST:
            return ssl.ALERT_DESCRIPTION_UNRECOGNIZED_NAME
        return None

    context.set_servername_callback(sni)
    with SecureGateway(('127.0.0.1', 0), Gateway, bind_and_activate=False) as server:
        server.socket.close()
        server.socket = socket.socket(fileno=3)
        if server.socket.family != socket.AF_UNIX or server.socket.getsockname() != str(ROOT / 'upstream.sock'):
            raise RuntimeError('unexpected gateway socket')
        server.local_tls = context
        server.upstream_tls = ssl.create_default_context(cafile='/etc/ssl/certs/ca-certificates.crt')
        server.serve_forever()


class Bridge(socketserver.BaseRequestHandler):
    def handle(self):
        with socket.socket(socket.AF_UNIX) as upstream, selectors.DefaultSelector() as active:
            upstream.settimeout(3)
            upstream.connect(str(ROOT / 'upstream.sock'))
            self.request.settimeout(3)
            active.register(self.request, selectors.EVENT_READ, upstream)
            active.register(upstream, selectors.EVENT_READ, self.request)
            deadline = time.monotonic() + 6
            while active.get_map():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return
                for key, _ in active.select(remaining):
                    data = key.fileobj.recv(32768)
                    if data:
                        key.data.sendall(data)
                    else:
                        active.unregister(key.fileobj)
                        key.data.shutdown(socket.SHUT_WR)


if __name__ == '__main__':
    if sys.argv[1:] == ['gateway']:
        gateway()
    elif sys.argv[1:] == ['bridge']:
        with QuietServer(('127.0.0.1', 443), Bridge) as server:
            server.serve_forever()
    else:
        raise SystemExit(64)
PY

    cat > "$state/openssl.cnf" <<'CONF'
[req]
distinguished_name=dn
[dn]
[server]
subjectAltName=DNS:data.alpaca.markets
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature
extendedKeyUsage=serverAuth
CONF
    openssl req -new -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 30 \
        -config "$state/openssl.cnf" -subj '/CN=Phoenix isolated collector trust' \
        -addext 'basicConstraints=critical,CA:TRUE,pathlen:0' -addext 'keyUsage=critical,keyCertSign' \
        -keyout "$state/ca.key" -out "$state/ca.crt" >/dev/null 2>&1
    openssl req -new -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes \
        -config "$state/openssl.cnf" -subj '/CN=data.alpaca.markets' \
        -keyout "$state/server.key" -out "$state/server.csr" >/dev/null 2>&1
    openssl x509 -req -in "$state/server.csr" -CA "$state/ca.crt" -CAkey "$state/ca.key" \
        -set_serial "0x$(openssl rand -hex 16)" -days 30 -extfile "$state/openssl.cnf" \
        -extensions server -out "$state/server.crt" >/dev/null 2>&1
    rm -- "$state/ca.key" "$state/server.csr" "$state/openssl.cnf"
    chmod 0644 "$state/relay.py" "$state/ca.crt" "$state/server.crt"
    mkdir -m 0755 "$state/empty-ca"
    printf '127.0.0.1 localhost data.alpaca.markets\n' > "$state/hosts"
    awk '$1 != "hosts:" {print} END {print "hosts: files"}' /etc/nsswitch.conf > "$state/nsswitch.conf"
    printf 'SSL_CERT_FILE=%s/ca.crt\nSSL_CERT_DIR=%s/empty-ca\n' "$state" "$state" > "$state/trust.env"
    chmod 0644 "$state/hosts" "$state/nsswitch.conf"
}

write_units() {
    cat > "$units/$upstream.socket" <<CONF
[Unit]
Description=Phoenix collector gateway private UNIX socket
[Socket]
ListenStream=$state/upstream.sock
SocketUser=root
SocketGroup=phoenix-md
SocketMode=0660
RemoveOnStop=yes
CONF
    local sandbox='DynamicUser=yes
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateDevices=yes
PrivateTmp=yes
ProtectProc=invisible
ProtectKernelTunables=yes
ProtectControlGroups=yes
RestrictNamespaces=yes
SystemCallArchitectures=native
InaccessiblePaths=-/var/lib/phoenix -/var/lib/phoenix-paper-supervisor -/var/backups/phoenix -/etc/phoenix -/etc/phoenix-market-data -/srv/phoenix-market-data -/srv/phoenix-v2-lab
CPUQuota=15%
MemoryMax=40M
MemorySwapMax=0
TasksMax=4
LimitCORE=0'
    cat > "$units/$upstream.service" <<CONF
[Unit]
Description=Phoenix TLS-validating fixed Alpaca data gateway
[Service]
ExecStart=/usr/bin/python3 -IB $state/relay.py gateway
LoadCredential=server-key:$state/server.key
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6
CapabilityBoundingSet=
$sandbox
CONF
    cat > "$units/$bridge.service" <<CONF
[Unit]
Description=Phoenix namespace loopback to private UNIX gateway
BindsTo=$upstream.socket
After=$upstream.socket
[Service]
Type=exec
ExecStart=/usr/bin/python3 -IB $state/relay.py bridge
NetworkNamespacePath=$ns_file
SupplementaryGroups=phoenix-md
RestrictAddressFamilies=AF_INET AF_UNIX
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
AmbientCapabilities=CAP_NET_BIND_SERVICE
$sandbox
CONF
    mkdir -p -- "$drop_dir"
    cat > "$drop" <<CONF
[Unit]
BindsTo=$bridge.service
After=$bridge.service
ConditionPathExists=$state/ready
[Service]
RestrictAddressFamilies=
RestrictAddressFamilies=AF_INET
RestrictNamespaces=yes
ProtectProc=invisible
LimitCORE=0
BindReadOnlyPaths=$state/hosts:/etc/hosts $state/nsswitch.conf:/etc/nsswitch.conf
EnvironmentFile=$state/trust.env
InaccessiblePaths=$state/upstream.sock
CONF
    chmod 0644 "$drop" "${owned_units[@]}"
}

test_isolation() {
    verify_release
    [[ -f $state/net-id && $(namespace_id) == "$(cat "$state/net-id")" ]] || fail "The registered namespace is missing or changed."
    [[ $(ip -n "$ns" -brief link show | awk '{print $1}') == lo ]] || fail "The collector must have only loopback."
    local family routes
    for family in -4 -6; do
        routes=$(ip -n "$ns" "$family" route show table all) || fail "Unable to inspect namespace routes."
        if [[ -n $routes ]] && awk '$0 !~ / dev lo table local( |$)/ {bad=1} END {exit !bad}' <<< "$routes"; then
            fail "Unexpected nonlocal route."
        fi
    done
    [[ $(stat -Lc '%d:%i' /proc/1/ns/net) != "$(namespace_id)" ]] || fail "The collector shares the host network namespace."
    systemctl is-active --quiet "$bridge.service" || fail "The loopback helper is inactive."
    local pid
    pid=$(property "$bridge.service" MainPID)
    [[ $(stat -Lc '%d:%i' "/proc/$pid/ns/net") == "$(namespace_id)" ]] || fail "The loopback helper is outside the namespace."
    [[ $(property "$collector" RestrictAddressFamilies | xargs) == AF_INET ]] || fail "The collector address-family policy was overridden."
    [[ $(property "$collector" DropInPaths) == *"$drop"* ]] || fail "The collector isolation drop-in is not loaded."
    [[ $(property "$collector" EnvironmentFiles) == *"$state/trust.env"* ]] || fail "The collector TLS trust is not loaded."
    openssl x509 -checkend 86400 -noout -in "$state/server.crt" >/dev/null || fail "Reinstall before the local certificate expires."

    # A transient probe with the service identity, resolver, TLS trust and network policy.
    systemd-run --quiet --wait --pipe --collect --uid=phoenix-md --gid=phoenix-md \
        -p "NetworkNamespacePath=$ns_file" -p RestrictAddressFamilies=AF_INET \
        -p RestrictNamespaces=yes -p NoNewPrivileges=yes -p ProtectSystem=strict -p ProtectHome=yes \
        -p "BindReadOnlyPaths=$state/hosts:/etc/hosts $state/nsswitch.conf:/etc/nsswitch.conf" \
        -p "InaccessiblePaths=$state/upstream.sock" -p "EnvironmentFile=$state/trust.env" \
        -p MemoryMax=40M -p MemorySwapMax=0 -p TasksMax=4 /usr/bin/python3 -IB - <<'PY'
import errno
import http.client
import socket
import ssl
import time

data = 'data.alpaca.markets'
broker = 'paper-api.alpaca.markets'
quote = '/v2/stocks/quotes/latest?symbols=AAPL&feed=iex'
ctx = ssl.create_default_context()


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def request(method, path, headers=None):
    conn = http.client.HTTPSConnection(data, timeout=5, context=ctx)
    try:
        conn.request(method, path, headers=headers or {})
        with conn.getresponse() as response:
            return response.status, response.getheader('X-Phoenix-Upstream-Status')
    finally:
        conn.close()


require({entry[4][0] for entry in socket.getaddrinfo(data, 443, socket.AF_INET)} == {'127.0.0.1'},
        'Approved hostname does not resolve to namespace loopback')
for forbidden in (broker, 'api.alpaca.markets', 'example.com'):
    try:
        socket.getaddrinfo(forbidden, 443, socket.AF_INET)
    except socket.gaierror as error:
        require(error.errno == socket.EAI_NONAME, 'Unexpected DNS failure')
    else:
        raise SystemExit('A forbidden hostname resolved')
for address in ('192.0.2.1', '1.1.1.1'):
    with socket.socket(socket.AF_INET) as stream:
        stream.settimeout(1)
        require(stream.connect_ex((address, 443)) == errno.ENETUNREACH, 'A direct IP route exists')
for family in (socket.AF_UNIX, socket.AF_INET6):
    try:
        with socket.socket(family):
            raise SystemExit('A forbidden socket family was allowed')
    except OSError as error:
        require(error.errno in (errno.EAFNOSUPPORT, errno.EPERM), 'Unexpected socket failure')

for _ in range(12):
    try:
        status, receipt = request('GET', quote)
        break
    except ConnectionRefusedError:
        time.sleep(0.25)
else:
    raise SystemExit('The namespace gateway did not start')
require(status in (401, 403) and receipt == str(status), 'No verified unauthenticated response from the Alpaca data origin')

try:
    with socket.create_connection(('127.0.0.1', 443), timeout=3) as stream:
        with ctx.wrap_socket(stream, server_hostname=broker):
            raise SystemExit('The gateway accepted broker TLS SNI')
except ssl.SSLError:
    pass
for host in (broker, 'api.alpaca.markets', 'example.com'):
    require(request('GET', quote, {'Host': host}) == (421, None), 'A foreign HTTP Host reached upstream')
for path in ('/v2/account', '/v2/orders', 'https://paper-api.alpaca.markets/v2/account'):
    require(request('GET', path, {'Host': data}) == (400, None), 'A forbidden target reached upstream')
for method in ('POST', 'CONNECT'):
    require(request(method, quote) == (501, None), 'A forbidden method reached upstream')
print('PASS: TLS-verified data origin; broker SNI and Host, foreign DNS, direct IP, foreign methods and routes denied.')
PY
    # Prove the actual listener belongs solely to the private netns. An existing
    # host listener on port 443 can continue without affecting this check.
    /usr/bin/python3 -IB - "$pid" <<'PY'
from pathlib import Path
import sys

pid = sys.argv[1]
worker = Path('/proc') / pid
inodes = set()
for fd in (worker / 'fd').iterdir():
    try:
        entry = fd.readlink().as_posix()
    except FileNotFoundError:
        continue
    if entry.startswith('socket:['):
        inodes.add(entry[8:-1])


def listeners(root):
    for name in ('tcp', 'tcp6'):
        path = root / 'net' / name
        if path.exists():
            for line in path.read_text().splitlines()[1:]:
                fields = line.split()
                if fields[3] == '0A':
                    yield fields[1], fields[9]


private = [(address, inode) for address, inode in listeners(worker) if inode in inodes]
if len(private) != 1 or private[0][0] != '0100007F:01BB':
    raise SystemExit('The bridge does not have exactly one IPv4 loopback listener')
if any(inode == private[0][1] for _, inode in listeners(Path('/proc/1'))):
    raise SystemExit('The collector loopback listener is visible in the host network')
print('PASS: collector listener is confined to 127.0.0.1:443 in its own network namespace.')
PY
}

install_isolation() {
    verify_release
    quiescent
    awk '/^MemAvailable:/ {available=$2} END {exit !(available >= 400 * 1024)}' /proc/meminfo || \
        fail 'Keep at least 400 MiB available before testing the collector alongside legacy supervision.'
    local item
    for item in "$state" "$ns_file" "$drop" "${owned_units[@]}"; do
        absent "$item" || fail "Existing isolation path found: $item. Preserve it or use the matching rollback."
    done
    # An existing identically named persistent service must not be shadowed or stopped.
    for item in "$upstream.socket" "$upstream.service" "$bridge.service"; do
        [[ $(property "$item" LoadState) == not-found ]] || fail "An existing unit named $item must be preserved."
    done
    install -d -o root -g root -m 0755 "$state"
    printf '%s\n' "$revision" > "$state/owner"
    trap 'status=$?; trap - EXIT; if (( status )); then printf "%s\n" "Isolation test or install failed. Rolling back the staged components." >&2; ( set -e; rollback ) || printf "%s\n" "Rollback incomplete. Preserve the collector hold and inspect the named runtime files." >&2; fi' EXIT
    write_runtime
    write_units
    ip netns add "$ns"
    namespace_id > "$state/net-id"
    ip -n "$ns" link set dev lo up
    systemctl daemon-reload
    systemctl start "$upstream.socket" "$bridge.service"
    test_isolation
    install -m 0644 /dev/null "$state/ready"
    trap - EXIT
    printf '%s\n' 'Collector isolation is tested for this boot. Verify the separate operational gates before starting the collector.'
}

retest() {
    quiescent
    [[ -f $state/owner && $(cat "$state/owner") == "$revision" ]] || fail "The managed isolation marker is absent."
    rm -f -- "$state/ready"
    test_isolation
    install -m 0644 /dev/null "$state/ready"
}

case ${1:-} in
    --help|-h)
        printf '%s\n' "Usage: sudo $0 {install|test|rollback}" \
            'Ubuntu 24.04, exact staged release and inactive collector required.' \
            'Install is per boot. It starts only the isolated network helpers and tests without credentials.'
        exit 0 ;;
    install|test|rollback) [[ $# == 1 ]] || fail "Usage: $0 {install|test|rollback}" ;;
    *) fail "Usage: $0 {install|test|rollback}" ;;
esac
[[ $EUID == 0 ]] || fail 'Run on the authorized Ubuntu host with sudo.'
[[ $(cat /proc/1/comm) == systemd ]] || fail 'Systemd PID 1 is required.'
# Ubuntu's release file is administrator controlled.
. /etc/os-release
[[ $ID == ubuntu && $VERSION_ID == 24.04 ]] || fail 'Ubuntu 24.04 is required.'
for bin in ip systemctl systemd-run openssl python3 flock; do command -v "$bin" >/dev/null || fail "Missing $bin"; done
exec 9>/run/lock/phoenix-md-isolation.lock
flock -n 9 || fail 'An isolation operation already holds the lock.'
case $1 in
    install) install_isolation ;;
    test) retest ;;
    rollback) rollback ;;
esac
