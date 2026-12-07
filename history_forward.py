"""Owner-authorized, forward-only exploratory research with durable forecasts."""
import argparse
from collections import Counter
from contextlib import closing, contextmanager
from hashlib import sha256
from itertools import combinations
from math import sqrt
from pathlib import Path
import sqlite3
import time

import history_alpha as alpha
import history_archive as archive
import history_archive_campaign as frontier
import history_discovery as discovery
import history_discovery_inputs as inputs
import history_discovery_search as search
import history_forecast as statistics
import history_owner_integrity as integrity
import history_owner_research as owner
import history_owner_risk as risk
from history_features import DAY, np
from history_inputs import SPAN, SYMBOLS, digest, encode
from history_quality import BPS, SCENARIOS, amount, render

VERSION = 'forward-development-v1'
APP_ID = 0x50484631
OFFSET = 2 * SPAN
LEAD = 3 * SPAN
GRACE = DAY
MAX_COHORT_DAYS = 31
TRAINING_ROWS = 504
WITNESS_CAPACITY = 250_000  # A forecast uses two commits, and its two labels use up to two more.
METADATA_SHA = owner.recovery.INVENTORY_METADATA_SHA256
SCHEMA = {
    'cohorts': 'id TEXT PRIMARY KEY, start INTEGER NOT NULL, stop INTEGER NOT NULL, body TEXT NOT NULL',
    'hypotheses': '''id TEXT PRIMARY KEY, slot INTEGER UNIQUE NOT NULL CHECK(slot BETWEEN 1 AND 10000),
        terms TEXT NOT NULL UNIQUE, reason TEXT NOT NULL''',
    'forecasts': '''entry INTEGER PRIMARY KEY, cohort TEXT NOT NULL REFERENCES cohorts(id),
        hypothesis TEXT REFERENCES hypotheses(id), submitted INTEGER NOT NULL, body TEXT NOT NULL''',
    'seals': 'entry INTEGER PRIMARY KEY REFERENCES forecasts(entry), observed INTEGER NOT NULL, checkpoint TEXT NOT NULL',
    'outcomes': '''entry INTEGER REFERENCES seals(entry), symbol TEXT, observed INTEGER NOT NULL,
        gross REAL, body TEXT NOT NULL, PRIMARY KEY(entry,symbol)''',
}


def _project(c, *, check=False):
    return integrity.project_tables(c, set(SCHEMA), APP_ID, check=check)


def _path():
    return owner.STATE / 'forward-v1.sqlite'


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
                    keys = ('entry', 'symbol') if table == 'outcomes' else ('entry',) if table in ('forecasts', 'seals') else ('id',)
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
                c.execute(f'PRAGMA application_id={APP_ID}')
        elif app_id != APP_ID:
            raise integrity.Hold('expected the separate forward research registry')
        yield c


def _witness(site, original):
    directory = owner._canonical(original.journal / VERSION)
    if directory.stat().st_dev != original.journal.stat().st_dev:
        raise integrity.Hold('forward journal escaped the independently retained mount')
    return integrity.Witness(original.directory, digest([site['registry_id'], VERSION]), original.key,
                             retained=directory, project=_project, capacity=WITNESS_CAPACITY)


def provision(site, original):
    with owner._locks(original):
        witness = _witness(site, original)
        if _path().exists() or witness.head() is not None:
            raise integrity.Hold('forward state already exists; compare the independently retained head')
        with _store(create=True) as c:
            witness.genesis(_project(c, check=True))
    return {'state': 'awaiting_owner_cohort', 'authority': 'none'}


def _implementation():
    root = Path(__file__).resolve().parent
    return digest([sha256((root / name).read_bytes()).hexdigest() for name in (
        'history_forward.py', 'history_owner_risk.py', 'history_discovery_search.py',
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
                evidence='exploratory_only', recovered_calendar_sha256=METADATA_SHA, implementation=_implementation())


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
        yield


def _check_owner_calendar(site, original, m):
    if not owner.REGISTRY.exists():
        return
    import history_discovery as engine
    with engine.store(owner.REGISTRY, read_only=True) as c:
        owner._bound(c, site)
        original.verify(integrity.projection(c))
        owner._no_overlap(c, m)


def _recover(witness, c, operation, identifier, now):
    pending = witness.recover_committed(c)
    if pending is not None:
        if (pending['operation'], pending['identity']) != (operation, identifier):
            raise integrity.Hold('retry the exact prepared forward input first')
        prior = pending.get('context', {}).get('clock')
        if type(prior) is not int or prior > now:
            raise integrity.Hold('prepared forward clock is invalid')
        return prior
    recent, = c.execute('''SELECT max(clock) FROM (SELECT max(submitted) AS clock FROM forecasts
        UNION ALL SELECT max(observed) FROM seals UNION ALL SELECT max(observed) FROM outcomes)''').fetchone()
    if recent is not None and recent > now:
        raise integrity.Hold('forward clock moved backward')
    return now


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
        now = _recover(witness, c, 'forward_register', identity, _clock())
        existing = c.execute('SELECT body FROM cohorts WHERE id=?', (identity,)).fetchone()
        if existing:
            with _calendar(site, identity, m):
                return identity
        _check_owner_calendar(site, original, m)
        with _calendar(site, identity, m, reserve_at=now):
            pass
        # A crash can leave the reservation spent. Only the exact signed manifest can resume it.
        with _calendar(site, identity, m):
            witness.atomic_research(c, 'forward_register', identity, lambda: c.execute(
                'INSERT INTO cohorts VALUES(?,?,?,?)', (identity, m['start'], m['stop'], encode(approval))),
                context={'clock': now})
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
        raise integrity.Hold('forward receipt envelope differs from the approved contract')
    trust = owner._controlled('forward-receipt-signers')
    if sha256(trust).hexdigest() != m['receipt_trust_sha256']:
        raise integrity.Hold('forward receipt signing authority differs from the registered source')
    archive.verify_with_signers(doc, signature, m['receipt_signer'], VERSION + '-' + purpose, trust)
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
        ORDER BY f.entry DESC,o.symbol LIMIT ?""", (cut, m['source'], m['origin'], TRAINING_ROWS)).fetchall()


def _hypothesis(c, m, entry):
    previous = c.execute("""SELECT r.id,r.terms FROM hypotheses r WHERE EXISTS(
        SELECT 1 FROM forecasts f JOIN cohorts h ON h.id=f.cohort WHERE f.hypothesis=r.id AND
        json_extract(h.body,'$.document.manifest.source')=? AND json_extract(h.body,'$.document.manifest.origin')=?)
        ORDER BY r.slot DESC""", (m['source'], m['origin'])).fetchall()
    # Only typed settled outcomes can influence this search. Assessment data is in a different registry.
    scores = dict(c.execute("""SELECT hypothesis,sum(gross-40*(1+gross/20000))/(count(*)+24.0) FROM
        (SELECT f.hypothesis,o.gross
        FROM outcomes o JOIN forecasts f ON o.entry=f.entry JOIN cohorts h ON h.id=f.cohort
        WHERE o.observed<=? AND o.gross IS NOT NULL AND f.hypothesis IS NOT NULL
        AND o.symbol=json_extract(f.body,'$.shadow_symbol') AND json_extract(h.body,'$.document.manifest.source')=?
        AND json_extract(h.body,'$.document.manifest.origin')=? ORDER BY o.entry DESC LIMIT ?) GROUP BY hypothesis""",
                            (entry - LEAD, m['source'], m['origin'], TRAINING_ROWS)))
    total, = c.execute('SELECT count(*) FROM hypotheses').fetchone()
    explore = not previous or (entry // alpha.HORIZON) % 4 == 0
    if explore:
        seen = {tuple(map(tuple, inputs.parse(raw))) for _, raw in previous}
        leaders = [dict(id=key, terms=tuple(map(tuple, inputs.parse(raw)))) for key, raw in previous[:24]
                   if scores.get(key, 0) > 0]
        options = frontier._plans(seen, leaders, [], 1)
        if not options:
            roots = ((name, side, q) for name in frontier.NAMES for side in ('high', 'low') for q in search.Q)
            pair = next((tuple(sorted((left, right))) for left, right in combinations(roots, 2)
                         if inputs.MECHANISMS[left[0]] != inputs.MECHANISMS[right[0]]
                         and tuple(sorted((left, right))) not in seen), None)
            if pair:
                options = [(pair, 'bar_pair_exploration', None)]
        if options:
            terms, reason, _ = options[0]
            key = digest([VERSION, terms])
            if c.execute('SELECT 1 FROM hypotheses WHERE id=?', (key,)).fetchone():
                return key, terms, None
            if total < discovery.MAX_HYPOTHESES:
                return key, terms, (total + 1, reason)
    if previous:
        rank = sorted(previous, key=lambda item: (-scores.get(item[0], .5), item[0]))
        chosen = rank[(entry // alpha.HORIZON) % min(4,len(rank))]
        return chosen[0], inputs.parse(chosen[1]), None
    return None, (), None


def _position(c, m, identity, entry, symbol, now):
    # Reconstruct the named shadow account using only already retained outcome clocks.
    rows = []
    for past, submitted, sym, observed, gross in c.execute("""SELECT f.entry,f.submitted,
        json_extract(f.body,'$.shadow_symbol'),o.observed,json_extract(o.body,'$.gross_bps')
        FROM forecasts f JOIN seals s ON f.entry=s.entry JOIN cohorts h ON h.id=f.cohort
        LEFT JOIN outcomes o ON o.entry=f.entry AND o.symbol=json_extract(f.body,'$.shadow_symbol')
        WHERE f.hypothesis=? AND f.entry<? AND json_extract(f.body,'$.shadow_symbol') IS NOT NULL
        AND json_extract(h.body,'$.document.manifest.source')=? AND json_extract(h.body,'$.document.manifest.origin')=?
        ORDER BY f.entry""", (identity, entry, m['source'], m['origin'])):
        deadline = past + alpha.HORIZON + GRACE
        available = observed if gross is not None else min(observed if observed is not None else deadline, deadline)
        rows.append((submitted, sym, past, available, gross))
    rows.append((now, symbol, entry, entry+alpha.HORIZON, None))
    stop = max(row[3] for row in rows) + 1
    _, receipts = risk.replay(rows, set(range(len(rows))), stop)
    receipt = receipts[now, symbol]
    return {key: receipt[key] for key in ('pre_decision', 'shadow_count_before_decision', 'common_eligible',
                                         'adaptive_taken', 'adaptive_fraction', 'adaptive_notional_usd', 'reason')
            if key in receipt}


def _calculate(c, m, entry, current, now):
    fit = _own_rows(c, m, entry-LEAD)
    key, terms, new = _hypothesis(c, m, entry)
    forecasts = {symbol: dict(gross_bps=0., probability_20=None, probability_40=None, condition=False)
                 for symbol in SYMBOLS}
    if len(fit) >= search.MIN_SCREEN and key:
        fitting = search.Panel(np.asarray([r[0] for r in fit]), tuple(r[1] for r in fit),
                               np.asarray([r[2] for r in fit]), np.asarray([inputs.parse(r[3]) for r in fit], dtype=float))
        future = search.Panel(np.asarray([now]*len(SYMBOLS)), tuple(SYMBOLS), np.full(len(SYMBOLS), np.nan),
                              np.asarray([current[symbol] for symbol in SYMBOLS], dtype=float))
        thresholds = search.thresholds(fitting)
        trained = search.select(terms, fitting, thresholds)
        for index, signal in enumerate(search.select(terms, future, thresholds)):
            if signal and int(trained.sum()) >= search.MIN_SCREEN:
                gross, p20, p40 = search._fit_signal(fitting, trained)
                forecasts[SYMBOLS[index]] = dict(gross_bps=gross, probability_20=p20, probability_40=p40, condition=True)
    candidates = [s for s, q in forecasts.items() if q['condition'] and q['probability_40'] >= .60
                  and statistics.net(q['gross_bps'], 40) > 0]
    shadow = max(candidates, key=lambda s: forecasts[s]['gross_bps'], default=None)
    position = _position(c, m, key, entry, shadow, now) if shadow else None
    return key, new, dict(terms=terms, training_rows=len(fit), features=current, predictions=forecasts,
                          shadow_symbol=shadow, simulation=position, verdict='exploratory_only',
                          validation='requires_separate_independent_study')


def predict(site, signers, original, doc, sig):
    if not isinstance(doc, dict) or not {'entry', 'cohort'} <= doc.keys():
        raise integrity.Hold('missing forward observation identity')
    entry, cohort = doc['entry'], doc['cohort']
    with owner._locks(original), _store() as c:
        witness = _witness(site, original)
        m = _cohort(c, cohort)
        auth = _receipt_authority(site, m, doc, sig, 'observe', {'cohort', 'source', 'entry', 'observations'})
        _entry(entry, m)
        if doc['source'] != m['source']:
            raise integrity.Hold('observation source differs from its approved cohort')
        wall = _clock()
        existing = c.execute('SELECT body FROM forecasts WHERE entry=?', (entry,)).fetchone()
        # An already prepared seal has authority only if it records the actual pre-entry verification of a prior head.
        _, pending = witness.head(inspect_prepared=True)
        sealing = existing is not None and pending and pending['operation'] == 'forward_seal'
        operation = 'forward_seal' if sealing else 'forward_forecast'
        identity = digest(doc)
        original_time = _recover(witness, c, operation, identity, wall)
        _check_owner_calendar(site, original, m)
        with _calendar(site, cohort, m):
            if existing:
                if inputs.parse(existing[0])['receipt']['document'] != doc:
                    raise integrity.Hold('conflicting observations for the same entry')
            else:
                if not entry - LEAD <= original_time < entry:
                    raise integrity.Hold('forecast intake is outside the pre-entry window')
                features = _features(doc['observations'], entry, m)
                for symbol, raw in c.execute('SELECT symbol,body FROM outcomes WHERE entry=?', (entry-alpha.HORIZON,)):
                    previous = inputs.parse(raw).get('receipt')
                    if previous and previous['document']['source'] == m['source']:
                        observed = next(row['warmup'] for row in doc['observations'] if row['symbol'] == symbol)
                        if not _consistent(observed, previous['document']['target']):
                            raise integrity.Hold('forward warm-up conflicts with a retained source observation')
                key, new, report = _calculate(c, m, entry, features, original_time)
                def save():
                    if new:
                        c.execute('INSERT INTO hypotheses VALUES(?,?,?,?)', (key, new[0], encode(report['terms']), new[1]))
                    c.execute('INSERT INTO forecasts VALUES(?,?,?,?,?)', (entry, cohort, key, original_time,
                                                                        encode(dict(report, receipt=auth))))
                witness.atomic_research(c, operation, identity, save, context={'clock': original_time, 'entry': entry})
            seal = c.execute('SELECT observed FROM seals WHERE entry=?', (entry,)).fetchone()
            if seal:
                return dict(entry=entry, state='forecast_already_sealed', witnessed_at=seal[0])
            proven_at = original_time if sealing else _clock()
            if proven_at >= entry or proven_at < original_time:
                return dict(entry=entry, state='unsealed_deadline_missed', authority='none')
            head = digest(witness.head(inspect_prepared=True)[0])
            witness.atomic_research(c, 'forward_seal', identity, lambda: c.execute('INSERT INTO seals VALUES(?,?,?)',
                                      (entry, proven_at, head)), context={'clock': proven_at, 'entry': entry})
            return dict(entry=entry, state='forecast_sealed', witnessed_at=proven_at, authority='none')


def settle(site, signers, original, doc, sig):
    if not isinstance(doc, dict) or not {'entry', 'symbol', 'cohort'} <= doc.keys():
        raise integrity.Hold('missing forward outcome identity')
    entry, symbol, cohort = doc['entry'], doc['symbol'], doc['cohort']
    with owner._locks(original), _store() as c:
        witness = _witness(site, original)
        m = _cohort(c, cohort)
        auth = _receipt_authority(site, m, doc, sig, 'outcome', {'cohort', 'source', 'entry', 'symbol', 'receipt', 'target'})
        _entry(entry, m)
        if doc['source'] != m['source'] or symbol not in SYMBOLS or not inputs._pin(doc['receipt']):
            raise integrity.Hold('outcome source or receipt differs from the registered contract')
        identity = digest(doc)
        now = _recover(witness, c, 'forward_outcome', identity, _clock())
        _check_owner_calendar(site, original, m)
        with _calendar(site, cohort, m):
            row = c.execute('''SELECT f.body,s.observed FROM forecasts f JOIN seals s USING(entry)
                WHERE f.entry=? AND f.cohort=?''', (entry, cohort)).fetchone()
            if row is None or row[1] >= entry or now < entry + alpha.HORIZON:
                raise integrity.Hold('outcome requires a witnessed prior forecast and a settled horizon')
            existing = c.execute('SELECT body FROM outcomes WHERE entry=? AND symbol=?', (entry, symbol)).fetchone()
            if existing:
                if inputs.parse(existing[0]).get('receipt', {}).get('document') != doc:
                    raise integrity.Hold('conflicting forward settlement')
                return dict(entry=entry, symbol=symbol, state='outcome_already_recorded')
            target = doc['target']
            if not isinstance(target, list) or len(target) != alpha.HORIZON // SPAN:
                raise integrity.Hold('outcome requires the full declared price path including explicit gaps')
            for i, bar in enumerate(target):
                if bar is not None:
                    alpha._bar(bar, entry + i * SPAN)
                    if bar[1] > now:
                        raise integrity.Hold('outcome came from the future')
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
            forecast = inputs.parse(row[0])
            position = forecast['simulation'] if forecast['shadow_symbol'] == symbol else None
            pnl = None
            if gross is not None and position and position['adaptive_taken']:
                pnl = {str(cost): render(amount(position['adaptive_notional_usd'][str(cost)]) *
                                         risk._net(gross, cost) / BPS) for cost in SCENARIOS}
            report = dict(receipt=auth, state='settled' if complete else 'unresolved', simulated_pnl_usd=pnl,
                          gross_bps=None if gross is None else render(gross),
                          prediction_error_bps=None if gross is None else render(gross-amount(forecast['predictions'][symbol]['gross_bps'])),
                          reason=reason, authority='none')
            witness.atomic_research(c, 'forward_outcome', identity, lambda: c.execute(
                'INSERT INTO outcomes VALUES(?,?,?,?,?)', (entry, symbol, now, None if gross is None else float(gross), encode(report))),
                context={'clock': now, 'entry': entry, 'symbol': symbol})
            return dict(entry=entry, symbol=symbol, state=report['state'], authority='none')


def _expire(site, original, entry, symbol):
    with owner._locks(original), _store() as c:
        witness = _witness(site, original)
        row = c.execute('SELECT cohort FROM forecasts JOIN seals USING(entry) WHERE entry=?', (entry,)).fetchone()
        if row is None or symbol not in SYMBOLS:
            raise integrity.Hold('no sealed forward opportunity to expire')
        cohort, = row
        m = _cohort(c, cohort)
        _check_owner_calendar(site, original, m)
        identity = digest([cohort, entry, symbol, 'missing'])
        now = _recover(witness, c, 'forward_gap', identity, _clock())
        with _calendar(site, cohort, m):
            if c.execute('SELECT 1 FROM outcomes WHERE entry=? AND symbol=?', (entry, symbol)).fetchone():
                return dict(entry=entry, symbol=symbol, state='outcome_already_recorded')
            if now <= entry + alpha.HORIZON + GRACE:
                raise integrity.Hold('settlement window is still open')
            body = encode(dict(state='unresolved', reason='approved_outcome_not_admitted_by_deadline', authority='none'))
            witness.atomic_research(c, 'forward_gap', identity, lambda: c.execute(
                'INSERT INTO outcomes VALUES(?,?,?,?,?)', (entry, symbol, now, None, body)),
                context={'clock': now, 'entry': entry, 'symbol': symbol})
        return dict(entry=entry, symbol=symbol, state='unresolved', authority='none')


def report(site, original):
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
                WHERE o.gross IS NOT NULL) GROUP BY 1,2 ORDER BY 1,2""")]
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
        return dict(state='exploratory_only', authority='none', checkpoint=digest(head),
                    ceiling=discovery.MAX_HYPOTHESES, counts=counts, outcomes=dict(disposition),
                    accuracy=accuracy, evidence=evidence, recent=latest)


def verify_restore(site, original, candidate, retained_head):
    with owner._locks(original), _store(read_only=True, candidate=candidate) as c, c:
        c.execute('BEGIN')
        head = _witness(site, original).verify(_project(c, check=True))
        if not inputs._pin(retained_head) or digest(head) != retained_head:
            raise integrity.Hold('forward restore differs from the independently retained latest head')
        return dict(state='verified_forward_snapshot', checkpoint=digest(head), authority='none')


def _signed(path):
    return archive.read(path), archive._bytes(path.with_suffix(path.suffix + '.sig'), 8192)


def tick(site, signers, original):
    now = _clock()
    inbox = owner._canonical(owner.STATE/'forward-inbox')
    with owner._locks(original), _store() as c:
        interrupted = _witness(site, original).recover_committed(c)
    if interrupted:
        fields = interrupted.get('context', {})
        stamp, symbol = fields.get('entry'), fields.get('symbol')
        operation = interrupted['operation']
        if operation in ('forward_forecast', 'forward_seal'):
            return predict(site, signers, original, *_signed(inbox/f'observe-{stamp}.json'))
        if operation == 'forward_outcome':
            return settle(site, signers, original, *_signed(inbox/f'outcome-{stamp}-{symbol}.json'))
        if operation == 'forward_gap':
            return _expire(site, original, stamp, symbol)
        raise integrity.Hold('retry the exact owner-approved cohort registration')
    entry = (now // alpha.HORIZON) * alpha.HORIZON + OFFSET
    observation = inbox/f'observe-{entry}.json'
    if entry-LEAD <= now < entry and observation.is_file():
        with _store(read_only=True) as c:
            done = c.execute('SELECT 1 FROM seals WHERE entry=?', (entry,)).fetchone()
        if not done:
            return predict(site, signers, original, *_signed(observation))
    with _store(read_only=True) as c:
        pending = c.execute('''SELECT f.entry FROM forecasts f JOIN seals s USING(entry)
            WHERE f.entry<=? AND (SELECT count(*) FROM outcomes o WHERE o.entry=f.entry) < ?
            ORDER BY f.entry LIMIT 32''', (now-alpha.HORIZON, len(SYMBOLS))).fetchall()
        for stamp, in pending:
            for symbol in SYMBOLS:
                outcome = inbox/f'outcome-{stamp}-{symbol}.json'
                if not c.execute('SELECT 1 FROM outcomes WHERE entry=? AND symbol=?', (stamp, symbol)).fetchone():
                    if outcome.is_file() or now > stamp + alpha.HORIZON + GRACE:
                        break
            else:
                continue
            break
        else:
            return dict(state='awaiting_approved_receipts', authority='none')
    if now <= stamp + alpha.HORIZON + GRACE and outcome.is_file():
        return settle(site, signers, original, *_signed(outcome))
    return _expire(site, original, stamp, symbol)


def timer_status():
    if not _path().exists():
        return dict(state='HOLD', reason='forward research has not been provisioned')
    try:
        return tick(*owner._site())
    except (OSError, ValueError, sqlite3.Error, owner.subprocess.TimeoutExpired) as error:
        return dict(state='HOLD', reason=str(error), authority='none')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    for name in ('provision', 'tick', 'report'):
        commands.add_parser(name)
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
    for name in ('register', 'predict', 'settle'):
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
            elif args.action == 'report':
                result = report(site, witness)
            elif args.action == 'verify-restore':
                result = verify_restore(site, witness, args.candidate, args.retained_head)
            else:
                command = dict(register=register, predict=predict, settle=settle)[args.action]
                extra = (args.rights,) if args.action == 'register' else ()
                result = command(site, signers, witness, *_signed(args.document), *extra)
        print(encode(result))
    except (OSError, ValueError, sqlite3.Error, owner.subprocess.TimeoutExpired) as error:
        parser.exit(2, f'Forward research HOLD: {error}\n')


if __name__ == '__main__':
    main()
