"""Owner-authorized, forward-only exploratory research with durable forecasts."""
import argparse
from collections import Counter
from contextlib import closing, contextmanager
from hashlib import sha256
from math import isfinite, sqrt
from pathlib import Path
import sqlite3
import time

import history_alpha as alpha
import history_archive as archive
import history_discovery as discovery
import history_discovery_inputs as inputs
import history_forward_batch as batch
import history_forward_receipts as receipts
from history_forward_witness import FreshWitness, binding, projection
import history_owner_integrity as integrity
import history_owner_research as owner
import history_owner_risk as risk
from history_features import DAY
from history_inputs import SPAN, SYMBOLS, digest, encode
from history_quality import BPS, SCENARIOS, amount, render

VERSION = 'forward-development-v1'
APP_ID = 0x50484633
OFFSET = 2 * SPAN
LEAD = 3 * SPAN
GRACE = DAY
MAX_COHORT_DAYS = 31
WITNESS_CAPACITY = 250_000  # A forecast uses two commits, and its two labels use up to two more.
METADATA_SHA = owner.recovery.INVENTORY_METADATA_SHA256
SCHEMA = {
    'cohorts': 'id TEXT PRIMARY KEY, start INTEGER NOT NULL, stop INTEGER NOT NULL, body TEXT NOT NULL',
    'hypotheses': '''id TEXT PRIMARY KEY, slot INTEGER UNIQUE NOT NULL CHECK(slot BETWEEN 1 AND 10000),
        terms TEXT NOT NULL UNIQUE, reason TEXT NOT NULL''',
    'forecasts': '''entry INTEGER PRIMARY KEY, cohort TEXT NOT NULL REFERENCES cohorts(id),
        hypothesis TEXT REFERENCES hypotheses(id), submitted INTEGER NOT NULL, body TEXT NOT NULL''',
    'seals': 'entry INTEGER PRIMARY KEY REFERENCES forecasts(entry), observed INTEGER NOT NULL, checkpoint TEXT NOT NULL',
    'misses': 'entry INTEGER PRIMARY KEY, cohort TEXT NOT NULL REFERENCES cohorts(id), observed INTEGER NOT NULL, reason TEXT NOT NULL',
    'outcomes': '''entry INTEGER REFERENCES seals(entry), symbol TEXT, observed INTEGER NOT NULL,
        gross REAL, body TEXT NOT NULL, PRIMARY KEY(entry,symbol)''',
}


def _project(c, *, check=False):
    return projection(c, set(SCHEMA), APP_ID, check=check)


def _path():
    return owner.STATE / 'forward-v3.sqlite'


def _clock():
    return int(time.time())


@contextmanager
def _store(*, create=False, read_only=False, candidate=None):
    path = owner._canonical(candidate if candidate is not None else _path())
    mode = 'rwc' if create else 'ro' if read_only else 'rw'
    with closing(sqlite3.connect(path.as_uri() + '?mode=' + mode, uri=True, timeout=5)) as c:
        c.execute('PRAGMA trusted_schema=OFF')
        c.execute('PRAGMA foreign_keys=ON')
        c.execute('PRAGMA cache_size=-4096')
        c.execute('PRAGMA temp_store=FILE')
        app_id = c.execute('PRAGMA application_id').fetchone()[0]
        if create and not app_id and not c.execute('SELECT 1 FROM sqlite_master').fetchone():
            with c:
                c.execute('BEGIN IMMEDIATE')
                for table, fields in SCHEMA.items():
                    c.execute(f'CREATE TABLE {table}({fields})')
                    keys = ('entry', 'symbol') if table == 'outcomes' else ('entry',) if table in ('forecasts', 'seals', 'misses') else ('id',)
                    key_match = ' AND '.join(f'{col}=NEW.{col}' for col in keys)
                    nulls = ' OR '.join(f'NEW.{col} IS NULL' for col in keys)
                    alternate = ' OR slot=NEW.slot OR terms=NEW.terms' if table == 'hypotheses' else ''
                    c.execute(f"""CREATE TRIGGER no_replace_{table} BEFORE INSERT ON {table}
                        WHEN {nulls} OR EXISTS(SELECT 1 FROM {table} WHERE ({key_match}){alternate})
                        BEGIN SELECT RAISE(ABORT,'conflicting forward evidence'); END""")
                    for action in ('UPDATE', 'DELETE'):
                        c.execute(f"""CREATE TRIGGER no_{action.lower()}_{table} BEFORE {action} ON {table}
                            BEGIN SELECT RAISE(ABORT,'immutable forward evidence'); END""")
                c.execute('CREATE INDEX forward_forecasts_by_hypothesis ON forecasts(hypothesis,entry)')
                c.execute('CREATE INDEX forward_processing_day ON forecasts(submitted)')
                c.execute('CREATE INDEX forward_cohort_calendar ON cohorts(start,stop)')
                c.execute('CREATE INDEX forward_acquired_labels ON outcomes(observed,entry)')
                c.execute(f'PRAGMA application_id={APP_ID}')
        elif app_id != APP_ID:
            raise integrity.Hold('expected the separate forward research registry')
        yield c


def _witness(site, original):
    directory = owner._canonical(original.journal / VERSION)
    freshness = owner._canonical(original.directory / VERSION)
    if (directory.stat().st_dev != original.journal.stat().st_dev or
            freshness.stat().st_dev != original.directory.stat().st_dev):
        raise integrity.Hold('forward checkpoint custody escaped its separate mounts')
    return FreshWitness(original,digest([site['registry_id'],VERSION,'v3']),directory,freshness,
                        _path(),_project,WITNESS_CAPACITY)


def provision(site, original):
    with owner._locks(original):
        witness = _witness(site, original)
        if (_path().exists() or (owner.STATE/'forward-v1.sqlite').exists() or witness.path.exists()
                or any(witness.journal.iterdir())):
            raise integrity.Hold('existing forward evidence requires explicit review and restore verification')
        with _store(create=True) as c:
            witness.genesis(_project(c, check=True))
    return {'state': 'awaiting_owner_cohort', 'authority': 'none'}


def _implementation():
    root = Path(__file__).resolve().parent
    return digest([sha256((root / name).read_bytes()).hexdigest() for name in (
        'history_forward.py', 'history_forward_batch.py', 'history_forward_capture.py',
        'history_forward_witness.py', 'history_forward_receipts.py',
        'history_owner_risk.py', 'history_discovery_search.py',
        'history_discovery_inputs.py', 'history_archive_campaign.py', 'history_alpha.py',
        'history_features.py', 'history_forecast.py', 'history_inputs.py', 'history_quality.py')])


def manifest(start, days, source, rights_sha, receipt_signer, receipt_trust_sha, origin='observed_market'):
    if (type(start) is not int or not inputs.EARLIEST <= start < 4_000_000_000 or start % DAY
            or type(days) is not int or not 1 <= days <= MAX_COHORT_DAYS or not inputs._name(source)
            or not inputs._pin(rights_sha) or not inputs._name(receipt_signer) or not inputs._pin(receipt_trust_sha)
            or origin not in ('observed_market', 'synthetic')):
        raise integrity.Hold('invalid forward cohort calendar, source or rights pin')
    return dict(version=VERSION, start=start, stop=start + days * DAY, source=source, rights_sha256=rights_sha,
                research_use=['simulate', 'retain', 'reuse_for_forward_training'], origin=origin,
                receipt_signer=receipt_signer, receipt_trust_sha256=receipt_trust_sha,
                evidence='exploratory_only', evaluator=batch.VERSION, recovered_calendar_sha256=METADATA_SHA, implementation=_implementation())


def _calendar_binding(site):
    path = owner._canonical(site['prospective_registry'])
    stat = path.stat()
    if [stat.st_dev, stat.st_ino] != site['prospective_identity']:
        raise integrity.Hold('canonical prospective registry identity changed')
    return path


def _calendar_marker(identity, m):
    return encode(dict(kind=VERSION, cohort=identity, start=m['start'], stop=m['stop']))


@contextmanager
def _calendar(site, identity, m, *, reserve_at=None):
    # Same table and write lock as the unchanged independent prospective register.
    # The typed marker reserves dates and cannot validate as a prospective manifest.
    path = _calendar_binding(site)
    with alpha.store(path) as calendar, calendar:
        calendar.execute('BEGIN IMMEDIATE' if reserve_at is not None else 'BEGIN')
        if calendar.execute('PRAGMA journal_mode').fetchone()[0] not in ('delete', 'truncate', 'persist'):
            raise integrity.Hold('protected calendar must use rollback journaling')
        stored = calendar.execute('SELECT start,stop,body,registered FROM registrations WHERE id=?', (identity,)).fetchone()
        expected = m['start'], m['stop'], _calendar_marker(identity, m)
        if stored is not None and (stored[:3] != expected or stored[3] >= m['start']):
            raise integrity.Hold('forward calendar reservation changed')
        if calendar.execute('SELECT 1 FROM registrations WHERE id<>? AND start<? AND stop>?',
                            (identity, m['stop'], m['start'])).fetchone():
            raise integrity.Hold('forward window overlaps a protected calendar reservation')
        if stored is None:
            if reserve_at is None or reserve_at >= m['start']:
                raise integrity.Hold('a forward calendar must be reserved before observations')
            calendar.execute('INSERT INTO registrations VALUES(?,?,?,?,?)',
                             (identity, m['start'], m['stop'], reserve_at, expected[2]))
        _calendar_binding(site)
        yield stored[3] if stored is not None else reserve_at


def _check_owner_calendar(site, original, m):
    if not owner.REGISTRY.exists():
        return
    import history_discovery as engine
    with engine.store(owner.REGISTRY, read_only=True) as c:
        owner._bound(c, site)
        original.verify(integrity.projection(c))
        owner._no_overlap(c, m)


def register(site, signers, original, doc, sig, rights):
    approval = owner._authorization(site, signers, doc, sig, 'forward-register', {'manifest'})
    m = doc['manifest']
    if not isinstance(m, dict) or type(m.get('start')) is not int or type(m.get('stop')) is not int:
        raise integrity.Hold('invalid forward manifest')
    span = m['stop'] - m['start']
    expected = manifest(m['start'], span // DAY, m.get('source'), m.get('rights_sha256'),
                        m.get('receipt_signer'), m.get('receipt_trust_sha256'), m.get('origin'))
    if m != expected or sha256(archive._bytes(rights, 1 << 20)).hexdigest() != m['rights_sha256']:
        raise integrity.Hold('forward grant bytes or reviewed manifest differ')
    if sha256(owner._controlled('forward-receipt-signers')).hexdigest() != m['receipt_trust_sha256']:
        raise integrity.Hold('forward cohort does not pin the installed receipt trust')
    identity = digest([VERSION, site['registry_id'], m])
    with owner._locks(original), _store() as c:
        witness = _witness(site, original)
        now = _clock()
        witness.recover(c, now)
        existing = c.execute('SELECT body FROM cohorts WHERE id=?', (identity,)).fetchone()
        if existing:
            with _calendar(site, identity, m):
                return identity
        _check_owner_calendar(site, original, m)
        with _calendar(site, identity, m, reserve_at=now):
            pass
        # A crash can leave the reservation spent. Only the exact signed manifest can resume it.
        with _calendar(site, identity, m):
            witness.atomic(c, 'forward_register', identity, lambda: c.execute(
                'INSERT INTO cohorts VALUES(?,?,?,?)', (identity, m['start'], m['stop'], encode(approval))),
                now)
    return identity


def _cohort(c, identity):
    row = c.execute('SELECT body FROM cohorts WHERE id=?', (identity,)).fetchone()
    if not row:
        raise integrity.Hold('no owner-approved forward cohort')
    m = inputs.parse(row[0])['document']['manifest']
    if m['implementation'] != _implementation():
        raise integrity.Hold('forward cohort is frozen to a different evaluator')
    return m


def _entry(value, m):
    if (type(value) is not int or value % alpha.HORIZON != OFFSET
            or not m['start'] <= value - LEAD < value + alpha.HORIZON <= m['stop']):
        raise integrity.Hold('decision and settlement must be inside the approved forward cohort')


def _receipt_authority(site, m, doc, signature, purpose, fields):
    expected = dict(profile=VERSION, registry_id=site['registry_id'], purpose=purpose)
    if (not isinstance(doc, dict) or set(doc) != set(expected) | fields
            or any(doc[key] != value for key, value in expected.items())):
        raise receipts.Rejected('forward receipt envelope differs from the approved contract')
    trust = owner._controlled('forward-receipt-signers')
    if sha256(trust).hexdigest() != m['receipt_trust_sha256']:
        raise integrity.Hold('forward receipt signing authority differs from the registered source')
    try:
        archive.verify_with_signers(doc, signature, m['receipt_signer'], VERSION + '-' + purpose, trust)
    except ValueError as error:
        raise receipts.Rejected(str(error)) from error
    return dict(document=doc, signature=signature.decode('ascii'), signed_by=m['receipt_signer'],
                approval='owner_delegated_source_receipt')


def _features(observations, entry, m):
    if not isinstance(observations, list) or len(observations) != len(SYMBOLS):
        raise integrity.Hold('provide exactly two original BTC/ETH warm-up receipts')
    cutoff = entry - LEAD
    batch = []
    for symbol, raw in zip(SYMBOLS, observations, strict=True):
        if (not isinstance(raw, dict) or set(raw) != {'symbol', 'receipt', 'warmup'} or raw['symbol'] != symbol
                or not inputs._pin(raw['receipt']) or not isinstance(raw['warmup'], list)
                or len(raw['warmup']) != alpha.WARMUP):
            raise integrity.Hold('malformed forward warm-up receipt')
        timely = True
        for index, bar in enumerate(raw['warmup']):
            stamp = cutoff - (alpha.WARMUP + 1 - index) * SPAN
            if bar is not None:
                if stamp < m['start']:
                    raise integrity.Hold('forward features may not consume pre-cohort bars')
                alpha._bar(bar, stamp)
            timely &= bar is not None and bar[1] <= cutoff
        event = alpha.Episode(symbol, cutoff, entry, entry + alpha.HORIZON, 0 if timely else None, None, None,
                              (), None, raw['receipt'], None)
        batch.append((event, inputs._features(raw, event)))
    return {row[2]: inputs.parse(row[6]) for row in inputs._observations(batch, {'forward': (m['start'], m['stop']+1)})}


def _consistent(warmup, target):
    previous = {bar[0]: bar for bar in target if bar is not None}
    return all(bar is None or bar[0] not in previous or previous[bar[0]] == bar for bar in warmup)


def _own_rows(c, m, cut):
    return c.execute("""SELECT f.entry,o.symbol,o.gross,json_extract(f.body,'$.features."' || o.symbol || '"')
        FROM outcomes o JOIN forecasts f ON f.entry=o.entry JOIN cohorts h ON h.id=f.cohort
        WHERE o.gross IS NOT NULL AND o.observed<=? AND
        json_extract(h.body,'$.document.manifest.source')=? AND json_extract(h.body,'$.document.manifest.origin')=?
        ORDER BY f.entry DESC,o.symbol LIMIT ?""", (cut, m['source'], m['origin'], batch.TRAINING_ROWS)).fetchall()


def _replay_position(rows, symbol, entry, now):
    rows.append((now, symbol, entry, entry+alpha.HORIZON, None))
    stop = max(row[3] for row in rows) + 1
    _, receipts = risk.replay(rows, set(range(len(rows))), stop)
    receipt = receipts[now, symbol]
    return {key: receipt[key] for key in ('pre_decision', 'shadow_count_before_decision', 'common_eligible',
                                         'adaptive_taken', 'adaptive_fraction', 'adaptive_notional_usd', 'reason')
            if key in receipt}


def _batch_positions(c, m, requests, entry, now):
    if not requests:
        return {}
    histories = {key: [] for key in requests}
    for key, past, submitted, symbol, observed, gross in c.execute("""WITH requested AS (
        SELECT value FROM json_each(?)), choices AS (
            SELECT f.entry,f.cohort,f.submitted,r.key AS hypothesis,json_extract(r.value,'$.shadow_symbol') AS symbol
            FROM forecasts f JOIN json_each(f.body,'$.candidates') r WHERE r.key IN (SELECT value FROM requested)
            UNION ALL
            SELECT f.entry,f.cohort,f.submitted,f.hypothesis,json_extract(f.body,'$.shadow_symbol')
            FROM forecasts f WHERE f.hypothesis IN (SELECT value FROM requested))
        SELECT d.hypothesis,d.entry,d.submitted,d.symbol,o.observed,json_extract(o.body,'$.gross_bps')
        FROM choices d JOIN seals s USING(entry) JOIN cohorts h ON h.id=d.cohort
        LEFT JOIN outcomes o ON o.entry=d.entry AND o.symbol=d.symbol
        WHERE d.entry<? AND d.symbol IS NOT NULL
        AND json_extract(h.body,'$.document.manifest.source')=? AND json_extract(h.body,'$.document.manifest.origin')=?
        ORDER BY d.entry""", (encode(list(requests)), entry, m['source'], m['origin'])):
        deadline = past + alpha.HORIZON + GRACE
        available = observed if gross is not None else min(observed if observed is not None else deadline, deadline)
        histories[key].append((submitted, symbol, past, available, gross))
    return {key: _replay_position(histories[key], symbol, entry, now) for key, symbol in requests.items()}


def _prediction_clock(processed, entry, *, daily=False):
    now = _clock()
    if now < processed:
        raise integrity.Hold('trusted forward processing clock moved backwards')
    if now >= entry:
        raise receipts.Retry('prediction window closed before verification')
    if daily and now//DAY != processed//DAY:
        raise receipts.Retry('trusted processing date rolled over; replan before spending the new day')


@contextmanager
def _active(site, original, active=None):
    if active is not None:
        yield active
        return
    with owner._locks(original), _store() as c:
        witness = _witness(site, original)
        witness.recover(c, _clock())
        yield c, witness


def predict(site, signers, original, doc, sig, *, active=None):
    if not isinstance(doc, dict) or type(doc.get('entry')) is not int or not inputs._pin(doc.get('cohort')):
        raise receipts.Rejected('missing forward observation identity')
    entry, cohort = doc['entry'], doc['cohort']
    with _active(site, original, active) as (c, witness):
        head = witness.verified[1]
        m = _cohort(c, cohort)
        auth = _receipt_authority(site, m, doc, sig, 'observe', {'cohort', 'source', 'entry', 'observations'})
        _entry(entry, m)
        if doc['source'] != m['source']:
            raise receipts.Rejected('observation source differs from its approved cohort')
        identity = digest(doc)
        _check_owner_calendar(site, original, m)
        with _calendar(site, cohort, m):
            existing = c.execute('SELECT body FROM forecasts WHERE entry=?',(entry,)).fetchone()
            if existing and inputs.parse(existing[0])['receipt']['document'] != doc:
                raise receipts.Rejected('conflicting observations for the same entry')
            seal = c.execute('SELECT observed FROM seals WHERE entry=?',(entry,)).fetchone()
            if seal:
                return dict(entry=entry,state='forecast_already_sealed',witnessed_at=seal[0])
            processed = _clock()
            if processed >= entry:
                return dict(entry=entry,state='unsealed_deadline_missed',authority='none')
            if processed < entry-LEAD:
                raise receipts.Retry('prediction window is not open')
            if existing is None:
                try:
                    features = _features(doc['observations'],entry,m)
                except ValueError as error:
                    raise receipts.Rejected(str(error)) from error
                for symbol, raw in c.execute('SELECT symbol,body FROM outcomes WHERE entry=?',(entry-alpha.HORIZON,)):
                    previous = inputs.parse(raw).get('receipt')
                    if previous and previous['document']['source'] == m['source']:
                        observed = next(row['warmup'] for row in doc['observations'] if row['symbol'] == symbol)
                        if not _consistent(observed,previous['document']['target']):
                            raise receipts.Rejected('forward warm-up conflicts with a retained source observation')
                rows = _own_rows(c,m,entry-LEAD)
                new, record = batch.calculate(c,m,entry,features,processed,entry-LEAD,rows,
                    lambda requests: _batch_positions(c,m,requests,entry,processed))
                def save():
                    c.executemany('INSERT INTO hypotheses VALUES(?,?,?,?)',new)
                    c.execute('INSERT INTO forecasts VALUES(?,?,?,?,?)',(entry,cohort,None,processed,
                                                                      encode(dict(record,receipt=auth))))
                _prediction_clock(processed,entry,daily=True)
                head = witness.atomic(c,'forward_forecast',identity,save,processed,
                    before_commit=lambda: _prediction_clock(processed,entry,daily=True))
            else:
                record = inputs.parse(existing[0])
            # Read the completed independently retained forecast head before taking
            # the verification timestamp. An abandoned seal never reuses its clock.
            if witness.head() != head:
                raise integrity.Hold('forward forecast head changed before verification')
            proven_at = _clock()
            if proven_at >= entry:
                return dict(entry=entry,state='unsealed_deadline_missed',authority='none')
            if proven_at < processed:
                raise integrity.Hold('trusted forward verification clock moved backwards')
            witness.atomic(c,'forward_seal',identity,lambda: c.execute('INSERT INTO seals VALUES(?,?,?)',
                           (entry,proven_at,digest(head))),proven_at,
                           before_commit=lambda: _prediction_clock(proven_at,entry))
            return dict(entry=entry,state='forecast_sealed',witnessed_at=proven_at,authority='none',
                        new_hypotheses=len(record.get('screens',[])),sealed_candidates=len(record.get('candidates',{})))

def settle(site, signers, original, doc, sig, *, active=None):
    if (not isinstance(doc,dict) or type(doc.get('entry')) is not int or not inputs._pin(doc.get('cohort'))
            or doc.get('symbol') not in SYMBOLS):
        raise receipts.Rejected('missing forward outcome identity')
    entry, symbol, cohort = doc['entry'], doc['symbol'], doc['cohort']
    with _active(site, original, active) as (c, witness):
        m = _cohort(c, cohort)
        auth = _receipt_authority(site, m, doc, sig, 'outcome', {'cohort', 'source', 'entry', 'symbol', 'receipt', 'target'})
        _entry(entry, m)
        if doc['source'] != m['source'] or symbol not in SYMBOLS or not inputs._pin(doc['receipt']):
            raise receipts.Rejected('outcome source or receipt differs from the registered contract')
        identity = digest(doc)
        now = _clock()
        _check_owner_calendar(site, original, m)
        with _calendar(site, cohort, m):
            row = c.execute('''SELECT f.body,s.observed FROM forecasts f JOIN seals s USING(entry)
                WHERE f.entry=? AND f.cohort=?''', (entry, cohort)).fetchone()
            if row is None or row[1] >= entry or now < entry + alpha.HORIZON:
                raise integrity.Hold('outcome requires a witnessed prior forecast and a settled horizon')
            existing = c.execute('SELECT body FROM outcomes WHERE entry=? AND symbol=?', (entry, symbol)).fetchone()
            if existing:
                if inputs.parse(existing[0]).get('receipt', {}).get('document') != doc:
                    raise receipts.Rejected('conflicting forward settlement')
                return dict(entry=entry, symbol=symbol, state='outcome_already_recorded')
            target = doc['target']
            if not isinstance(target, list) or len(target) != alpha.HORIZON // SPAN:
                raise receipts.Rejected('outcome requires the full declared price path including explicit gaps')
            for i, bar in enumerate(target):
                if bar is not None:
                    try:
                        alpha._bar(bar,entry+i*SPAN)
                    except ValueError as error:
                        raise receipts.Rejected(str(error)) from error
                    if bar[1]>now:
                        raise receipts.Rejected('outcome came from the future')
            deadline = entry + alpha.HORIZON + GRACE
            complete = now <= deadline and all(bar is not None and bar[1] <= deadline for bar in target)
            reason = None if complete else 'late_or_missing_target_observation'
            next_row = c.execute('SELECT body FROM forecasts WHERE entry=? AND cohort=?',
                                 (entry + alpha.HORIZON, cohort)).fetchone()
            if next_row:
                observations = inputs.parse(next_row[0])['receipt']['document']['observations']
                if not _consistent(next(row['warmup'] for row in observations if row['symbol'] == symbol), target):
                    complete, reason = False, 'conflicting_source_observation'
            gross = BPS * (amount(target[-1][5]) / amount(target[0][2]) - 1) if complete else None
            if gross is not None and not isfinite(float(gross)):
                raise receipts.Rejected('source prices produce an unrepresentable outcome')
            forecast = inputs.parse(row[0])
            position = forecast.get('simulation') if forecast.get('shadow_symbol') == symbol else None
            pnl = None
            if gross is not None and position and position['adaptive_taken']:
                pnl = {str(cost): render(amount(position['adaptive_notional_usd'][str(cost)]) *
                                         risk._net(gross, cost) / BPS) for cost in SCENARIOS}
            prediction = forecast.get('predictions', {}).get(symbol)
            report = dict(receipt=auth, state='settled' if complete else 'unresolved', simulated_pnl_usd=pnl,
                          gross_bps=None if gross is None else render(gross),
                          prediction_error_bps=None if gross is None or prediction is None else render(gross-amount(prediction['gross_bps'])),
                          candidate_results=batch.settle(forecast, symbol, gross),
                          reason=reason, authority='none')
            witness.atomic(c, 'forward_outcome', identity, lambda: c.execute(
                'INSERT INTO outcomes VALUES(?,?,?,?,?)', (entry, symbol, now, None if gross is None else float(gross), encode(report))),
                now)
            return dict(entry=entry, symbol=symbol, state=report['state'], authority='none')


def _expire(site, original, entry, symbol, *, active=None):
    with _active(site, original, active) as (c, witness):
        row = c.execute('SELECT cohort,body FROM forecasts JOIN seals USING(entry) WHERE entry=?', (entry,)).fetchone()
        if row is None or symbol not in SYMBOLS:
            raise integrity.Hold('no sealed forward opportunity to expire')
        cohort, forecast = row
        m = _cohort(c, cohort)
        _check_owner_calendar(site, original, m)
        identity = digest([cohort, entry, symbol, 'missing'])
        now = _clock()
        with _calendar(site, cohort, m):
            if c.execute('SELECT 1 FROM outcomes WHERE entry=? AND symbol=?', (entry, symbol)).fetchone():
                return dict(entry=entry, symbol=symbol, state='outcome_already_recorded')
            if now <= entry + alpha.HORIZON + GRACE:
                raise integrity.Hold('settlement window is still open')
            body = encode(dict(state='unresolved', reason='approved_outcome_not_admitted_by_deadline', authority='none',
                               candidate_results=batch.settle(inputs.parse(forecast), symbol, None)))
            witness.atomic(c, 'forward_gap', identity, lambda: c.execute(
                'INSERT INTO outcomes VALUES(?,?,?,?,?)', (entry, symbol, now, None, body)),
                now)
        return dict(entry=entry, symbol=symbol, state='unresolved', authority='none')


def report(site, original, candidate=None):
    with owner._locks(original), _store(read_only=True) as c:
        witness = _witness(site, original)
        head = witness.verify(_project(c, check=True))
        counts = {table: c.execute(f'SELECT count(*) FROM {table}').fetchone()[0] for table in SCHEMA}
        disposition = Counter(row[0] for row in c.execute(
            """SELECT CASE WHEN gross IS NULL THEN 'unresolved' ELSE 'settled' END FROM outcomes"""))
        latest = [dict(entry=entry, witnessed_at=observed, origin=origin, source=source, **inputs.parse(raw))
                  for entry, observed, origin, source, raw in c.execute("""SELECT f.entry,s.observed,
                    json_extract(h.body,'$.document.manifest.origin'),json_extract(h.body,'$.document.manifest.source'),
                    json_remove(f.body,'$.receipt','$.features') FROM forecasts f LEFT JOIN seals s USING(entry)
                    JOIN cohorts h ON h.id=f.cohort ORDER BY f.entry DESC LIMIT 8""")]
        accuracy = [dict(origin=origin, source=source, settled_labels=count, forecast_rmse_bps=sqrt(error),
                         zero_forecast_rmse_bps=sqrt(zero)) for origin, source, count, error, zero in c.execute("""
            SELECT origin,source,count(*),avg(error*error),avg(gross*gross) FROM (
                SELECT json_extract(h.body,'$.document.manifest.origin') AS origin,
                    json_extract(h.body,'$.document.manifest.source') AS source, gross,
                    CAST(json_extract(o.body,'$.prediction_error_bps') AS REAL) AS error
                FROM outcomes o JOIN forecasts f ON f.entry=o.entry JOIN cohorts h ON h.id=f.cohort
                WHERE o.gross IS NOT NULL AND json_type(f.body,'$.predictions')='object') GROUP BY 1,2 ORDER BY 1,2""")]
        groups = {}
        for origin, source, raw in c.execute("""SELECT json_extract(h.body,'$.document.manifest.origin'),
            json_extract(h.body,'$.document.manifest.source'),json_extract(o.body,'$.simulated_pnl_usd')
            FROM outcomes o JOIN forecasts f ON f.entry=o.entry JOIN cohorts h ON h.id=f.cohort"""):
            if raw is not None:
                pnl, decisions = groups.setdefault((origin, source), ({str(cost): amount(0) for cost in SCENARIOS}, Counter()))
                result = inputs.parse(raw)
                for cost in pnl:
                    pnl[cost] += amount(result[cost])
                stressed = amount(result['40'])
                decisions['positive' if stressed > 0 else 'negative' if stressed < 0 else 'flat'] += 1
        evidence = [dict(origin=origin, source=source, sum_independent_shadow_pnl_usd={cost: render(value) for cost, value in pnl.items()},
                         observed_simulated_positions=dict(decisions)) for (origin, source), (pnl, decisions) in sorted(groups.items())]
        missed = [dict(entry=e, observed=t, reason=r) for e,t,r in c.execute(
            'SELECT entry,observed,reason FROM misses ORDER BY entry DESC LIMIT 8')]
        return dict(state='exploratory_only', authority='none', checkpoint=digest(head), missed_opportunities=missed,
                    ceiling=discovery.MAX_HYPOTHESES, counts=counts, outcomes=dict(disposition),
                    accuracy=accuracy, evidence=evidence, recent=latest, batch=batch.summary(c, candidate))


def verify_restore(site, original, candidate, retained_head):
    with owner._locks(original), _store(read_only=True,candidate=candidate) as c, c:
        c.execute('BEGIN')
        anchor,head = _witness(site,original).snapshot(c,retained_head)
        return dict(state='verified_forward_snapshot',checkpoint=digest(head),freshness=digest(anchor),
                    file_identity=binding(candidate),authority='none')


def resume_restored(site, signers, original, doc, sig):
    owner._authorization(site,signers,doc,sig,'forward-resume-restored',{'freshness','file_identity'})
    with owner._locks(original), _store() as c:
        c.execute('PRAGMA locking_mode=EXCLUSIVE')
        with c:
            c.execute('BEGIN EXCLUSIVE')
            head = _witness(site,original).admit(c,doc['freshness'],doc['file_identity'],_clock())
    return dict(state='forward_restore_admitted',checkpoint=digest(head),authority='none')

def capture_release(site, original, identity):
    """Export the exact proof the owner may authorize at the capture site."""
    with owner._locks(original), _store(read_only=True) as c:
        head = _witness(site, original).verify(_project(c, check=True))
        m = _cohort(c, identity)
        _check_owner_calendar(site, original, m)
        if m['origin'] != 'observed_market' or _clock() >= m['start']:
            raise integrity.Hold('capture release requires a live-source reservation before observations')
        with _calendar(site, identity, m) as reserved_at:
            return dict(profile=owner.PROFILE, purpose='forward-capture', registry_id=site['registry_id'],
                        owner=site['owner'], decision='authorize', cohort=identity, manifest=m,
                        registered_at=reserved_at, checkpoint=digest(head))


def _signed(path):
    return archive.read(path), archive._bytes(path.with_suffix(path.suffix + '.sig'), 8192)


def _receipt_index(inbox):
    index = {}
    for path in inbox.iterdir():
        match = receipts.PACKET.fullmatch(path.name)
        if match:
            index.setdefault(match[1], []).append(path)
    return index


def _work_receipt(paths, entry, cohort, purpose, symbol, rejected, handler):
    for path in sorted(paths)[:8]:
        try:
            doc, sig = receipts.read(path)
            if (doc.get('entry'), doc.get('cohort'), doc.get('purpose'), doc.get('symbol')) != (entry, cohort, purpose, symbol):
                raise receipts.Rejected('atomic receipt does not belong to the expected forward opportunity')
            return handler(doc, sig)
        except FileNotFoundError:
            continue
        except receipts.Rejected as error:
            rejected.append(receipts.quarantine(path, error))
    return None


def _missed(c, witness, index, now):
    due = c.execute("""WITH RECURSIVE windows(cohort,entry,stop) AS (
        SELECT id,start+?,stop FROM cohorts WHERE start+?<=? AND start+?+?<=stop
        UNION ALL SELECT cohort,entry+?,stop FROM windows WHERE entry+?<=? AND entry+?+?<=stop)
        SELECT w.cohort,w.entry,f.entry FROM windows w
        LEFT JOIN forecasts f ON f.entry=w.entry LEFT JOIN seals s ON s.entry=w.entry
        LEFT JOIN misses m ON m.entry=w.entry
        WHERE s.entry IS NULL AND m.entry IS NULL ORDER BY w.entry LIMIT 32""",
        (alpha.HORIZON+OFFSET,alpha.HORIZON+OFFSET,now,alpha.HORIZON+OFFSET,alpha.HORIZON,
         alpha.HORIZON,alpha.HORIZON,now,alpha.HORIZON,alpha.HORIZON)).fetchall()
    if due:
        rows = [(entry, cohort, now, 'verification_not_completed_before_entry' if forecast is not None else
                 'receipt_not_admitted_before_entry' if index.get(f'observe-{entry}') else
                 'observation_missing_before_entry') for cohort, entry, forecast in due]
        witness.atomic(c, 'forward_missed', digest(rows), lambda: c.executemany('INSERT INTO misses VALUES(?,?,?,?)', rows), now)
    return len(due)


def tick(site, signers, original):
    inbox = owner._canonical(owner.STATE/'forward-inbox')
    index = _receipt_index(inbox)
    processed, rejected = [], []
    retry = None
    with _active(site, original) as active:
        c, witness = active
        now = _clock()
        # The 15-minute window opens five minutes before the four-hour UTC lattice.
        entry = ((now-OFFSET)//alpha.HORIZON+1)*alpha.HORIZON+OFFSET
        cohort = c.execute('SELECT id FROM cohorts WHERE start<=? AND stop>=?',
                           (entry-LEAD, entry+alpha.HORIZON)).fetchone()
        if (cohort and entry-LEAD<=now<entry and not c.execute('SELECT 1 FROM seals WHERE entry=?', (entry,)).fetchone()):
            try:
                result = _work_receipt(index.get(f'observe-{entry}', ()), entry, cohort[0], 'observe', None, rejected,
                    lambda doc, sig: predict(site, signers, original, doc, sig, active=active))
                if result:
                    processed.append(result)
            except receipts.Retry as error:
                # A prepared transaction can be abandoned after a deadline or UTC rollover.
                witness.recover(c, _clock())
                retry = str(error)
        due = c.execute('''SELECT f.entry,f.cohort FROM forecasts f JOIN seals s USING(entry)
            WHERE f.entry<=? AND (SELECT count(*) FROM outcomes o WHERE o.entry=f.entry)<?
            ORDER BY f.entry LIMIT 32''', (_clock()-alpha.HORIZON, len(SYMBOLS))).fetchall()
        for stamp, cohort_id in due:
            for symbol in SYMBOLS:
                if len(processed)>=8 or c.execute('SELECT 1 FROM outcomes WHERE entry=? AND symbol=?', (stamp, symbol)).fetchone():
                    continue
                if _clock()>stamp+alpha.HORIZON+GRACE:
                    processed.append(_expire(site, original, stamp, symbol, active=active))
                    continue
                result = _work_receipt(index.get(f'outcome-{stamp}-{symbol}', ()), stamp, cohort_id, 'outcome', symbol, rejected,
                    lambda doc, sig: settle(site, signers, original, doc, sig, active=active))
                if result:
                    processed.append(result)
        missed = _missed(c, witness, index, _clock())
    head = processed[0] if processed else dict(state='retry_pending' if retry else
        'missed_opportunities' if missed else 'awaiting_approved_receipts', authority='none')
    return dict(head, processed=processed, quarantined=rejected, missed=missed, retry=retry)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    for name in ('provision', 'tick', 'audit-witness'):
        commands.add_parser(name)
    summary = commands.add_parser('report')
    summary.add_argument('--candidate')
    capture = commands.add_parser('capture-release')
    capture.add_argument('cohort')
    restore = commands.add_parser('verify-restore')
    restore.add_argument('candidate', type=Path)
    restore.add_argument('retained_head')
    draft = commands.add_parser('draft')
    draft.add_argument('start', type=int)
    draft.add_argument('days', type=int)
    draft.add_argument('source')
    draft.add_argument('rights_sha')
    draft.add_argument('receipt_signer')
    draft.add_argument('receipt_trust_sha')
    for name in ('register', 'predict', 'settle', 'resume-restored'):
        action = commands.add_parser(name)
        action.add_argument('document', type=Path)
        if name == 'register':
            action.add_argument('rights', type=Path)
    args = parser.parse_args()
    try:
        if args.action == 'draft':
            result = manifest(args.start, args.days, args.source, args.rights_sha,
                              args.receipt_signer, args.receipt_trust_sha)
        else:
            site, signers, witness = owner._site()
            if args.action == 'provision':
                result = provision(site, witness)
            elif args.action == 'tick':
                result = tick(site, signers, witness)
            elif args.action == 'audit-witness':
                with owner._locks(witness):
                    result = dict(checkpoint=_witness(site,witness).audit(), authority='none')
            elif args.action == 'report':
                result = report(site, witness, args.candidate)
            elif args.action == 'capture-release':
                result = capture_release(site, witness, args.cohort)
            elif args.action == 'verify-restore':
                result = verify_restore(site, witness, args.candidate, args.retained_head)
            else:
                command = {'register': register, 'predict': predict, 'settle': settle, 'resume-restored': resume_restored}[args.action]
                extra = (args.rights,) if args.action == 'register' else ()
                result = command(site, signers, witness, *_signed(args.document), *extra)
        print(encode(result))
    except (OSError, ValueError, sqlite3.Error, owner.subprocess.TimeoutExpired) as error:
        parser.exit(2, f'Forward research HOLD: {error}\n')


if __name__ == '__main__':
    main()
