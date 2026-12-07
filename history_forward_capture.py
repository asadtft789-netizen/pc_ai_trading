"""Capture-side HTTPS candles and signed forward inbox packets. Review-only CLI."""
import argparse
from contextlib import closing, contextmanager
from hashlib import sha256
import os
from pathlib import Path
import sqlite3
import subprocess
from tempfile import NamedTemporaryFile, TemporaryDirectory
from urllib import parse as urlparse, request
from urllib.error import URLError

import history_alpha as alpha
import history_archive as archive
import history_forward as forward
import history_owner_research as owner
from history_discovery_inputs import _pin, parse
from history_inputs import SPAN, SYMBOLS, digest, encode

SOURCE = 'binance-spot-klines-forward-v1'
ENDPOINT = 'https://api.binance.com/api/v3/klines'
PURPOSE = 'forward-capture'
APPLICATION_ID = 0x50484331
MAX_RESPONSE = 64 * 1024
MAX_INTERVALS = 36


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class CaptureUnavailable(ValueError):
    """A scoped provider failed to return usable data this tick."""


def _authorized(approval, signature, trust, rights):
    if not isinstance(approval, dict) or set(approval) != {
        'profile', 'purpose', 'registry_id', 'owner', 'decision', 'cohort', 'manifest', 'registered_at', 'checkpoint'
    } or not all(_pin(approval[k]) for k in ('registry_id', 'cohort', 'checkpoint')):
        raise ValueError('expected a signed canonical capture release')
    site = {k: approval[k] for k in ('registry_id', 'owner')}
    owner._authorization(site, trust, approval, signature, PURPOSE, {'cohort', 'manifest', 'registered_at', 'checkpoint'})
    m = approval['manifest']
    if (not isinstance(m, dict) or type(m.get('start')) is not int or type(m.get('stop')) is not int
            or m.get('origin') != 'observed_market' or m.get('source') != SOURCE
            or type(approval['registered_at']) is not int or not 0 <= approval['registered_at'] < m['start']):
        raise ValueError('capture release lacks an eligible source and pre-observation reservation')
    expected = forward.manifest(m['start'], (m['stop']-m['start'])//forward.DAY, SOURCE,
                                sha256(archive._bytes(rights, 1 << 20)).hexdigest(),
                                m.get('receipt_signer'), m.get('receipt_trust_sha256'))
    if m != expected or approval['cohort'] != digest([forward.VERSION, site['registry_id'], m]):
        raise ValueError('source grant, installed evaluator or reserved cohort does not match capture release')
    return m


@contextmanager
def _store(root, cohort):
    path = owner._canonical(root)
    if not path.is_dir() or path.stat().st_mode & 0o077:
        raise ValueError('capture journal requires a private directory')
    journal = owner._canonical(path/'capture.sqlite')
    with closing(sqlite3.connect(journal, timeout=2)) as c:
        c.execute('PRAGMA cache_size=-4096')
        c.execute('PRAGMA foreign_keys=ON')
        with c:
            c.execute('BEGIN IMMEDIATE')
            application_id, = c.execute('PRAGMA application_id').fetchone()
            if application_id != APPLICATION_ID:
                if application_id or c.execute('SELECT 1 FROM sqlite_master').fetchone() is not None:
                    raise ValueError('capture requires its own SQLite journal')
                c.execute(f'PRAGMA application_id={APPLICATION_ID}')
            c.execute('CREATE TABLE IF NOT EXISTS capture_scope(cohort TEXT PRIMARY KEY)')
            bound = c.execute('SELECT cohort FROM capture_scope').fetchall()
            if not bound:
                c.execute('INSERT INTO capture_scope VALUES(?)', (cohort,))
            elif bound != [(cohort,)]:
                raise ValueError('capture journal belongs to another registered cohort')
            c.execute('''CREATE TABLE IF NOT EXISTS raw(id TEXT PRIMARY KEY, symbol TEXT NOT NULL,
                        received INTEGER NOT NULL, url TEXT NOT NULL, payload BLOB NOT NULL)''')
            c.execute('''CREATE TABLE IF NOT EXISTS bars(symbol TEXT NOT NULL, stamp INTEGER NOT NULL,
                        receipt TEXT NOT NULL REFERENCES raw(id), body TEXT NOT NULL, PRIMARY KEY(symbol,stamp,receipt))''')
            c.execute('CREATE TABLE IF NOT EXISTS catalogs(id TEXT PRIMARY KEY, body TEXT NOT NULL)')
            c.execute('CREATE TABLE IF NOT EXISTS packets(name TEXT PRIMARY KEY, deadline INTEGER NOT NULL, body TEXT NOT NULL)')
            keys = {'capture_scope': ('cohort',), 'raw': ('id',), 'bars': ('symbol', 'stamp', 'receipt'),
                    'catalogs': ('id',), 'packets': ('name',)}
            for table, columns in keys.items():
                for verb in ('UPDATE', 'DELETE'):
                    c.execute(f'''CREATE TRIGGER IF NOT EXISTS deny_{verb}_{table} BEFORE {verb} ON {table}
                        BEGIN SELECT RAISE(ABORT,'capture evidence is immutable'); END''')
                clause = ' AND '.join(f'{column}=NEW.{column}' for column in columns)
                c.execute(f'''CREATE TRIGGER IF NOT EXISTS deny_replace_{table} BEFORE INSERT ON {table}
                    WHEN EXISTS(SELECT 1 FROM {table} WHERE {clause})
                    BEGIN SELECT RAISE(IGNORE); END''')
            yield c


def _bar(row, lower, upper, received):
    if (not isinstance(row, list) or len(row) != 12 or type(row[0]) is not int or row[0] % (SPAN*1000)
            or type(row[6]) is not int or row[6] != row[0]+SPAN*1000-1
            or not lower <= row[0]//1000 < upper or row[0]//1000+SPAN > received):
        raise ValueError('provider bar has an invalid close clock or falls outside the authorized request')
    for index in (1, 2, 3, 4, 5, 9):
        if not isinstance(row[index], str) or len(row[index]) > 32:
            raise ValueError('provider bar has an invalid number')
    bar = [row[0]//1000, received, *(float(row[i]) for i in (1,2,3,4,5)), row[8], float(row[9]), 0]
    alpha._bar(bar, bar[0])
    return bar


def _collect(c, approval, signature, trust, rights, symbol):
    # The actual network boundary re-verifies the sealed reservation and rights.
    m = _authorized(approval, signature, trust, rights)
    if c.execute('SELECT cohort FROM capture_scope').fetchall() != [(approval['cohort'],)]:
        raise ValueError('acquisition requires its bound capture journal')
    now = forward._clock()
    closed = min(now//SPAN*SPAN, m['stop'])
    if symbol not in SYMBOLS or now < m['start'] or now > m['stop']+forward.GRACE or closed <= m['start']:
        return 0
    previous = c.execute('SELECT max(received) FROM raw WHERE symbol=?', (symbol,)).fetchone()[0]
    if previous is not None and previous >= closed:
        return 0
    lower = max(m['start'], closed-MAX_INTERVALS*SPAN,
                (previous//SPAN-2)*SPAN if previous is not None else m['start'])
    url = ENDPOINT+'?'+urlparse.urlencode(dict(symbol=symbol, interval='5m', startTime=lower*1000,
                                                endTime=closed*1000-1, limit=MAX_INTERVALS))
    if not m['start'] <= lower < closed <= m['stop']:
        raise ValueError('capture request is outside the reserved forward partition')
    req = request.Request(url, method='GET', headers={'Accept': 'application/json'})
    try:
        with request.build_opener(request.ProxyHandler({}), NoRedirect()).open(req, timeout=5) as response:
            if response.status != 200 or response.geturl() != url:
                raise CaptureUnavailable('provider response differs from the authorized request')
            payload = response.read(MAX_RESPONSE+1)
    except (URLError, OSError) as error:
        raise CaptureUnavailable('authorized provider temporarily unavailable') from error
    received = forward._clock()
    if len(payload) > MAX_RESPONSE or not now <= received <= m['stop']+forward.GRACE:
        raise CaptureUnavailable('provider payload or acquisition clock exceeds the capture grant')
    try:
        rows = parse(payload)
        if not isinstance(rows, list) or len(rows) > MAX_INTERVALS:
            raise ValueError('provider response exceeds the candle cardinality')
        bars = [_bar(item, lower, closed, received) for item in rows]
    except ValueError as error:
        raise CaptureUnavailable('authorized provider returned invalid candle data') from error
    stamps = [bar[0] for bar in bars]
    if sorted(set(stamps)) != stamps:
        raise CaptureUnavailable('provider response contains duplicate or reversed candle clocks')
    identity = digest([symbol, received, url, sha256(payload).hexdigest()])
    c.execute('INSERT OR IGNORE INTO raw VALUES(?,?,?,?,?)', (identity, symbol, received, url, payload))
    c.executemany('INSERT OR IGNORE INTO bars VALUES(?,?,?,?)',
                  ((symbol, bar[0], identity, encode(bar)) for bar in bars))
    return len(bars)


def _slice(c, symbol, clocks, maximum):
    # Any differing observed values invalidate that candle; use its original
    # arrival otherwise. A later identical response never improves timeliness.
    records = dict((stamp, []) for stamp in clocks)
    for stamp, receipt, body, url, payload in c.execute('''SELECT b.stamp,b.receipt,b.body,r.url,r.payload
        FROM bars b JOIN raw r ON r.id=b.receipt WHERE b.symbol=? AND b.stamp>=? AND b.stamp<=? AND r.received<=?
        ORDER BY b.stamp,r.received,b.receipt''', (symbol, clocks[0], clocks[-1], maximum)):
        if stamp in records:
            records[stamp].append((parse(body), receipt, sha256(payload).hexdigest(), url))
    bars, catalog = [], []
    for stamp in clocks:
        values = records[stamp]
        catalog.append([stamp, [[raw_id, raw_sha, url] for _, raw_id, raw_sha, url in values]])
        if not values or len({tuple(bar[2:]) for bar, *_ in values}) != 1:
            bars.append(None)
        else:
            bars.append(values[0][0])
    doc = encode(dict(version='capture-response-catalog-v1', symbol=symbol, as_of=maximum, rows=catalog))
    identity = sha256(doc.encode()).hexdigest()
    c.execute('INSERT OR IGNORE INTO catalogs VALUES(?,?)', (identity, doc))
    return identity, bars


def _publish(outbox, name, data):
    path = owner._canonical(outbox)
    if not path.is_dir() or path.stat().st_mode & 0o077:
        raise ValueError('receipt outbox requires a private directory')
    destination = path/name
    if destination.exists():
        if archive._bytes(destination, MAX_RESPONSE) != data:
            raise ValueError('published receipt conflicts with its original bytes')
        return
    with NamedTemporaryFile(dir=path, prefix='.receipt-') as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
        os.link(stream.name, destination, follow_symlinks=False)
        descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _sign(outbox, key, name, body, trust, principal):
    raw = (encode(body)+'\n').encode('ascii')
    signature = outbox/(name+'.sig')
    if signature.exists():
        archive.verify_with_signers(body, archive._bytes(signature, 8192), principal,
                                    forward.VERSION+'-'+body['purpose'], trust)
        if (outbox/name).exists():
            if archive._bytes(outbox/name, MAX_RESPONSE) != raw:
                raise ValueError('published receipt conflicts with committed capture packet')
            return False
        _publish(outbox, name, raw)
        return True
    with TemporaryDirectory() as temporary:
        packet = Path(temporary)/'packet'
        packet.write_bytes(raw)
        subprocess.run(['/usr/bin/ssh-keygen','-Y','sign','-f',str(key),'-n',forward.VERSION+'-'+body['purpose'],str(packet)],
                       timeout=5, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        signed = packet.with_suffix('.sig').read_bytes()
        archive.verify_with_signers(body, signed, principal, forward.VERSION+'-'+body['purpose'], trust)
        _publish(outbox, name+'.sig', signed)
        _publish(outbox, name, raw)
    return True


def tick(release, signature, trust, rights, journal, outbox, key, receipt_trust):
    m = _authorized(release, signature, trust, rights)
    if sha256(receipt_trust).hexdigest() != m['receipt_trust_sha256']:
        raise ValueError('capture signer allowlist differs from the authorized reservation')
    gathered = 0
    failures = {}
    for symbol in SYMBOLS:
        with _store(journal, release['cohort']) as c:
            try:
                gathered += _collect(c, release, signature, trust, rights, symbol)
            except CaptureUnavailable as error:
                # Persist successful independent source receipts and make provider
                # and payload failures visible. No row is written before validation.
                failures[symbol] = str(error)
    # Community/public accessibility does not confer authorization. The above
    # operations only run from a valid owner release and its exact rights file.
    now = forward._clock()
    upcoming = (now-forward.OFFSET)//alpha.HORIZON*alpha.HORIZON + alpha.HORIZON + forward.OFFSET
    base = dict(profile=forward.VERSION, registry_id=release['registry_id'], cohort=release['cohort'], source=SOURCE)
    with _store(journal, release['cohort']) as c:
        cut = upcoming-forward.LEAD
        if m['start'] <= cut <= now < upcoming and upcoming+alpha.HORIZON <= m['stop']:
            name = f'observe-{upcoming}.json'
            if not c.execute('SELECT 1 FROM packets WHERE name=?', (name,)).fetchone():
                clocks = range(cut-(alpha.WARMUP+1)*SPAN, cut-SPAN, SPAN)
                observe = []
                for symbol in SYMBOLS:
                    identity, warmup = _slice(c, symbol, clocks, cut)
                    observe.append(dict(symbol=symbol, receipt=identity, warmup=warmup))
                c.execute('INSERT INTO packets VALUES(?,?,?)', (name, upcoming-1,
                          encode(dict(base,purpose='observe',entry=upcoming,observations=observe))))
        oldest = max(m['start'], now-alpha.HORIZON-forward.GRACE)
        first = (oldest//alpha.HORIZON)*alpha.HORIZON+forward.OFFSET
        for entry in range(first, min(now-alpha.HORIZON,m['stop']-alpha.HORIZON)+1, alpha.HORIZON):
            if not m['start'] <= entry-forward.LEAD or not (outbox/f'observe-{entry}.json').is_file():
                continue
            deadline = entry+alpha.HORIZON+forward.GRACE
            if now > deadline:
                continue
            for symbol in SYMBOLS:
                name = f'outcome-{entry}-{symbol}.json'
                if c.execute('SELECT 1 FROM packets WHERE name=?', (name,)).fetchone():
                    continue
                identity, target = _slice(c, symbol, range(entry, entry+alpha.HORIZON, SPAN), now)
                if all(bar is not None for bar in target) or now >= deadline-3*SPAN:
                    c.execute('INSERT INTO packets VALUES(?,?,?)', (name, deadline,
                              encode(dict(base,purpose='outcome',entry=entry,symbol=symbol,receipt=identity,target=target))))
        queued = c.execute('SELECT name,deadline,body FROM packets WHERE deadline>=? ORDER BY deadline,name', (now,)).fetchall()
    packets = sum(_sign(outbox, key, name, parse(body), receipt_trust, m['receipt_signer'])
                  for name, deadline, body in queued if forward._clock() <= deadline)
    return dict(state='capture_degraded' if failures else 'capture_checked', captured_rows=gathered,
                published_receipts=packets, failures=failures, authority='research_capture_only')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('release', 'rights', 'journal', 'outbox', 'receipt_key'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        release, signature = forward._signed(args.release)
        result = tick(release, signature, owner._controlled('owner-signers'), args.rights,
                      args.journal, args.outbox, args.receipt_key, owner._controlled('forward-receipt-signers'))
        print(encode(result))
    except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError) as error:
        parser.exit(2, f'Forward capture HOLD: {error}\n')


if __name__ == '__main__':
    main()
