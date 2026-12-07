"""Owner-supervised historical research. Production authority fails closed."""
import argparse
from collections import Counter, defaultdict
from contextlib import contextmanager
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import time

import history_archive as archive
import history_archive_campaign as legacy
import history_discovery as engine
import history_discovery_inputs as inputs
import history_owner_integrity as integrity
import history_owner_recovery as recovery
from history_inputs import SYMBOLS, digest, encode

PROFILE = integrity.PROFILE
STATE = Path('/var/lib/phoenix-history-sandbox')
CONTROL = Path('/etc/phoenix-history-owner')
REGISTRY = STATE / 'alpha-owner-v242.sqlite'
LAB = STATE / 'lab.sqlite'
WITNESS_MOUNT = STATE / 'external-checkpoints'
RETAINED_MOUNT = STATE / 'independent-checkpoints'
DB_NAME = REGISTRY.name
NAMESPACE = PROFILE
# This release cannot clear the hold until the actual PR #48 audit is supplied and resolved.
AUDIT_CLOSEOUT = None


def _controlled(name, limit=256 * 1024):
    for directory in (CONTROL, *CONTROL.parents):
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise integrity.Hold('owner authority directory is not root controlled')
    path = CONTROL / name
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022 or info.st_nlink != 1:
            raise integrity.Hold('owner authority input is not protected')
        raw = handle.read(limit + 1)
    if not raw or len(raw) > limit:
        raise integrity.Hold('invalid owner authority input size')
    return raw


def _canonical(value):
    path = Path(value)
    if not path.is_absolute() or path.resolve() != path:
        raise integrity.Hold('owner profile requires a canonical absolute path')
    return path


def _site():
    raw = _controlled('site.json')
    body = inputs.parse(raw)
    fields = {'profile', 'registry_id', 'owner', 'prospective_registry', 'prospective_identity',
              'witness_directory', 'retained_checkpoint_directory', 'retained_checkpoint_identity',
              'witness_key_sha256'}
    if (not isinstance(body, dict) or set(body) != fields or body['profile'] != PROFILE
            or not inputs._pin(body['registry_id']) or not inputs._name(body['owner'])
            or not isinstance(body['prospective_identity'], list) or len(body['prospective_identity']) != 2
            or any(type(value) is not int or value < 0 for value in body['prospective_identity'])):
        raise integrity.Hold('invalid canonical owner site profile')
    signers = _controlled('owner-signers')
    signature = _controlled('site.json.sig', 8192)
    archive.verify_with_signers(body, signature, body['owner'], NAMESPACE + '-site', signers)
    _canonical(STATE)
    _canonical(body['prospective_registry'])
    directory = _canonical(body['witness_directory'])
    if directory != WITNESS_MOUNT or directory.stat().st_dev == STATE.stat().st_dev:
        raise integrity.Hold('checkpoint witness must use separately mounted retained storage')
    retained = _canonical(body['retained_checkpoint_directory'])
    retained_stat = retained.stat()
    if (retained != RETAINED_MOUNT or not retained.is_mount()
            or retained_stat.st_dev in {directory.stat().st_dev, STATE.stat().st_dev}
            or body['retained_checkpoint_identity'] != [retained_stat.st_dev, retained_stat.st_ino]):
        raise integrity.Hold('independent latest checkpoint journal requires its own retained mount')
    key = _controlled('checkpoint.key', 32)
    if len(key) != 32 or sha256(key).hexdigest() != body['witness_key_sha256']:
        raise integrity.Hold('external checkpoint key differs from the owner site profile')
    return body, signers, integrity.Witness(directory, body['registry_id'], key, retained=retained)


def _authorization(site, signers, document, signature, purpose, fields):
    expected = {'profile', 'purpose', 'registry_id', 'owner', 'decision', *fields}
    if (not isinstance(document, dict) or set(document) != expected
            or any(document[key] != value for key, value in dict(profile=PROFILE, purpose=purpose,
                   registry_id=site['registry_id'], owner=site['owner'], decision='authorize').items())):
        raise integrity.Hold('owner authorization does not cover this action and canonical registry')
    trust = archive.verify_with_signers(document, signature, site['owner'], NAMESPACE + '-' + purpose, signers)
    return dict(document=document, signed_by=site['owner'], signature=signature.decode('ascii'),
                signer_store_sha256=trust, approval='owner_authorized')


@contextmanager
def _locks(witness):
    from history_sandbox import diagnosis, storage

    with storage(LAB) as connection:
        if diagnosis.benchmark(connection) is None:
            raise integrity.Hold('examined 2025 archive must remain frozen')
    paths = (LAB.with_suffix('.worker.lock'), witness.journal / '.lock')
    descriptors = []
    try:
        for path in paths:
            fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
            descriptors.append(fd)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    except BlockingIOError as error:
        raise integrity.Hold('owner research worker or witness is busy') from error
    finally:
        for fd in reversed(descriptors):
            os.close(fd)


def _bound(connection, site):
    if connection.execute("SELECT registry FROM owner_registry WHERE id='site'").fetchone() != (site['registry_id'],):
        raise integrity.Hold('research file is not the canonical owner registry')


def _custody(identity):
    if not inputs._pin(identity):
        raise integrity.Hold('invalid canonical acquisition identity')
    work = _canonical(STATE / 'owner-custody' / identity)
    for child in ('source', 'normalized', 'normalized/bars.jsonl', 'normalized/review.json'):
        _canonical(work / child)
    return work


def _mark_exposure(connection, start, stop, role, source):
    connection.executemany('INSERT INTO exposures VALUES(?,?,?,?,?)',
                           ((symbol, start, stop, role, source) for symbol in SYMBOLS))


def provision(site, witness):
    with _locks(witness):
        legacy_checkpoint = (witness.journal != witness.directory and
                             any(integrity.RECORD.fullmatch(path.name) for path in witness.directory.iterdir()))
        if REGISTRY.exists() or REGISTRY.is_symlink() or witness.head() is not None or legacy_checkpoint:
            raise integrity.Hold('canonical registry or external witness already exists; verify restore instead')
        with engine.store(REGISTRY, create=True) as connection:
            integrity.install(connection, site['registry_id'])
            state = integrity.projection(connection, check=True)
            witness.genesis(state)
    return dict(state='HOLD', profile=PROFILE, registry=site['registry_id'])


def verify_restore(site, witness, candidate, retained_head):
    """Read-only inspection. Never replaces the canonical database."""
    with _locks(witness), engine.store(candidate, read_only=True) as connection:
        connection.execute('BEGIN')
        _bound(connection, site)
        authenticated = witness.verify(integrity.projection(connection, check=True))
        if not inputs._pin(retained_head) or digest(authenticated) != retained_head:
            raise integrity.Hold('restore differs from the latest independently retained checkpoint pin')
        return dict(state='verified_research_snapshot', registry=site['registry_id'],
                    authenticated_sequence=authenticated['sequence'], checkpoint=digest(authenticated))


def _recovery_receipts(connection):
    return {identity: json.loads(body) for identity, body in connection.execute('SELECT id,body FROM legacy_recovery ORDER BY id')}


def _release_blockers(connection, site, signers):
    blockers = []
    if AUDIT_CLOSEOUT is None:
        blockers.append('Agent 4 PR #48 audit is unavailable for complete counterexample closeout')
    inventories = _recovery_receipts(connection)
    complete = {key for key, body in inventories.items() if body['coverage'] == 'reconstructed_pending_owner_seal'}
    if not complete:
        blockers.append('original 44-instrument exposure, consumed holdouts and protected partition coverage is unknown')
    if blockers:
        return blockers
    try:
        release = inputs.parse(_controlled('release.json'))
        _authorization(site, signers, release, _controlled('release.json.sig', 8192), 'clear-hold',
                       {'inventory', 'audit_closeout'})
        if release['inventory'] not in complete or release['audit_closeout'] != AUDIT_CLOSEOUT:
            blockers.append('owner release does not bind reconciled coverage and the tested audit closeout')
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        blockers.append(f'owner release authorization unavailable: {error}')
    return blockers


def _open_release(connection, site, signers):
    blockers = _release_blockers(connection, site, signers)
    if blockers:
        raise integrity.Hold('; '.join(blockers))


def _plan(site, plan, connection=None):
    archive.validate_plan(plan)
    if plan['validation_registry'] != site['prospective_registry'] or plan['rights_reviewer'] != site['owner']:
        raise integrity.Hold('acquisition differs from the canonical prospective registry or sole owner')
    if connection is not None:
        roles = ','.join('?' for _ in recovery.LEGACY_EXPOSURE_ROLES)
        if connection.execute(f'SELECT 1 FROM exposures WHERE start<? AND stop>? AND role IN ({roles}) LIMIT 1',
                              (plan['stop'], plan['start'], *recovery.LEGACY_EXPOSURE_ROLES)).fetchone():
            raise integrity.Hold('candidate calendar overlaps canonical original research exposure')


def _protection(site, plan, registered=None):
    identity = tuple(site['prospective_identity'])
    if registered is not None and registered != identity:
        raise integrity.Hold('campaign differs from the owner-pinned prospective registry identity')
    return inputs.protection(plan, plan['stop'], identity)


def _no_overlap(connection, plan):
    for table in ('exposures', 'acquisitions'):
        if connection.execute(f'SELECT 1 FROM {table} WHERE start<? AND stop>? LIMIT 1',
                              (plan['stop'], plan['start'])).fetchone():
            raise integrity.Hold('candidate calendar overlaps a canonical exposure or acquisition reservation')


def _normalize(site, signers, witness, identity):
    with _locks(witness), engine.store(REGISTRY, read_only=True) as connection:
        _bound(connection, site)
        witness.verify(integrity.projection(connection))
        _open_release(connection, site, signers)
        receipt = _acquisition(connection, identity)
        plan = receipt['document']['plan']
        _plan(site, plan, connection)
        with _protection(site, plan) as binding:
            work = _custody(identity)
            destination = work / 'normalized'
            review = (archive.read(destination / 'review.json') if destination.exists() else
                      archive.normalize_authorized(plan, work / 'source', destination, site['owner'], binding=binding))
            if review['plan'] != plan or review['receipt_reviewer'] != site['owner']:
                raise integrity.Hold('canonical normalized material differs from its reserved acquisition')
        return dict(state='awaiting_owner_receipt_authorization', acquisition=identity,
                    packet=review['packet_sha256'], coverage=review['coverage'])


def _acquisition(connection, identity):
    if not inputs._pin(identity):
        raise integrity.Hold('invalid canonical acquisition identity')
    row = connection.execute('SELECT body FROM acquisitions WHERE id=?', (identity,)).fetchone()
    if not row:
        raise integrity.Hold('acquisition was not reserved in the canonical registry')
    receipt = json.loads(row[0])
    if digest(receipt['document']) != identity:
        raise integrity.Hold('acquisition authorization identity changed')
    return receipt


def acquire(site, signers, witness, document, signature, rights):
    receipt = _authorization(site, signers, document, signature, 'acquire', {'plan'})
    plan = document['plan']
    _plan(site, plan)
    if sha256(archive._bytes(rights, 1 << 20)).hexdigest() != plan['rights_evidence_sha256']:
        raise integrity.Hold('rights evidence differs from the owner authorization')
    identity = digest(document)
    work = _custody(identity)
    with _locks(witness), engine.store(REGISTRY) as connection:
        _bound(connection, site)
        _open_release(connection, site, signers)
        _plan(site, plan, connection)
        existing = connection.execute('SELECT body FROM acquisitions WHERE id=?', (identity,)).fetchone()
        with _protection(site, plan):
            witness.recover_committed(connection)
            if existing is None:
                _no_overlap(connection, plan)
                def reserve():
                    connection.execute('INSERT INTO acquisitions VALUES(?,?,?,?)',
                                       (identity, plan['start'], plan['stop'], encode(receipt)))
                    _mark_exposure(connection, plan['start'], plan['stop'], 'authorized_acquisition_spent', identity)

                witness.atomic_research(connection, 'acquisition_reserved_before_network', identity, reserve)
            else:
                witness.verify(integrity.projection(connection))
                if json.loads(existing[0])['document'] != document:
                    raise integrity.Hold('conflicting acquisition authorization')
            work.mkdir(parents=True, mode=0o700, exist_ok=True)
    if not (work / 'source').exists():
        archive.download_authorized(plan, rights, work / 'source', acquisition=identity)
    return dict(state='owner_authorized_archive_retained', acquisition=identity)


@contextmanager
def download_admission(plan, destination, acquisition):
    """Reload canonical authority at the provider boundary, including direct callers."""
    if not inputs._pin(acquisition):
        raise integrity.Hold('historical acquisition is on HOLD without a canonical exposure reservation')
    site, signers, witness = _site()
    with _locks(witness), engine.store(REGISTRY, read_only=True) as connection:
        _bound(connection, site)
        _open_release(connection, site, signers)
        witness.verify(integrity.projection(connection))
        receipt = _acquisition(connection, acquisition)
        document = receipt['document']
        _authorization(site, signers, document, receipt['signature'].encode('ascii'), 'acquire', {'plan'})
        if document['plan'] != plan or destination != _custody(acquisition) / 'source':
            raise integrity.Hold('download differs from the canonical acquisition and custody')
        _plan(site, plan, connection)
        spans = connection.execute('''SELECT instrument,start,stop FROM exposures
            WHERE role='authorized_acquisition_spent' AND source=?''', (acquisition,)).fetchall()
        if set(spans) != {(symbol, plan['start'], plan['stop']) for symbol in SYMBOLS}:
            raise integrity.Hold('download requires an authenticated exposure reservation')
        with _protection(site, plan) as binding:
            yield binding


def _receipt(site, signers, witness, document, signature):
    owner = _authorization(site, signers, document, signature, 'register', {'acquisition', 'review', 'budget', 'family'})
    review = document['review']
    if (not isinstance(review, dict) or set(review) != archive.REVIEW_FIELDS
            or review['version'] != archive.REVIEW or review['family'] != archive.FAMILY or review['clock'] != archive.CLOCK
            or review['receipt_reviewer'] != site['owner'] or not inputs._pin(review['packet_sha256'])):
        raise integrity.Hold('owner receipt does not describe the historical bar-only normalization')
    budget, family = document['budget'], document['family']
    if (type(budget) is not int or type(family) is not int
            or not 1 <= budget <= engine.MAX_HYPOTHESES or not 1 <= family <= engine.MAX_FINALISTS):
        raise integrity.Hold('owner receipt must bind the exact development budgets')
    with _locks(witness), engine.store(REGISTRY) as connection:
        _bound(connection, site)
        _open_release(connection, site, signers)
        witness.recover_committed(connection)
        receipt = _acquisition(connection, document['acquisition'])
        plan = receipt['document']['plan']
        _plan(site, plan, connection)
        if review['plan'] != plan:
            raise integrity.Hold('receipt and reserved acquisition differ')
        archive._catalog(review['catalog'], plan)
        packet = _custody(document['acquisition']) / 'normalized' / 'bars.jsonl'
        normalized_review = archive.read(packet.with_name('review.json'))
        if normalized_review != review:
            raise integrity.Hold('owner receipt differs from canonical normalized material')
        with _protection(site, plan) as binding:
            body = dict(profile=PROFILE, review=review, provenance=dict(origin='owner_supervised', clock=archive.CLOCK))
            dataset = digest(body)
            previous = connection.execute('SELECT dataset,authorization FROM receipts WHERE acquisition=?',
                                          (document['acquisition'],)).fetchone()
            if previous:
                witness.verify(integrity.projection(connection))
                if previous[0] != dataset or json.loads(previous[1])['document'] != document:
                    raise integrity.Hold('conflicting owner receipt for the same acquisition')
                return dict(dataset=dataset, state='already_registered')
            snapshot = integrity.runtime()
            runtime_id = digest(snapshot)
            campaign = digest([PROFILE, dataset, budget, family, runtime_id])
            learning = _learning_for(connection, plan['start'])

            def register_packet():
                connection.execute(archive.BAR_TABLE)
                connection.executemany('INSERT INTO bars VALUES(?,?,?,?,?,?,?,?,?,?)', legacy._bars(packet, review))
                if archive.coverage(connection, plan) != review['coverage']:
                    raise integrity.Hold('normalized coverage differs from the owner authorization')
                connection.execute('INSERT INTO datasets VALUES(?,?,?,?,?,?)',
                                   (dataset, plan['start'], plan['stop'], encode(body), *binding))
                for phase, (start, stop) in inputs.calendar(plan['start']).items():
                    role = 'development_assessment_reserved' if phase == 'assessment' else f'development_{phase}'
                    _mark_exposure(connection, start, stop, role, dataset)
                connection.executemany('INSERT INTO observations VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                                       ((dataset, *row) for row in legacy._observations(connection, plan)))
                settled = dict(connection.execute('''SELECT phase,count(actual) FROM observations
                    WHERE dataset=? GROUP BY phase''', (dataset,)))
                if set(settled) != {'fit', 'screen', 'assessment'} or min(settled.values()) < 48:
                    raise integrity.Hold('owner packet lacks settled observations across the fixed splits')
                connection.execute('INSERT INTO imports VALUES(?,?)', (dataset, encode(settled)))
                connection.execute('INSERT INTO receipts VALUES(?,?,?,?)',
                                   (dataset, document['acquisition'], review['packet_sha256'], encode(owner)))
                if not connection.execute('SELECT 1 FROM runtime_receipts WHERE id=?', (runtime_id,)).fetchone():
                    connection.execute('INSERT INTO runtime_receipts VALUES(?,?)', (runtime_id, encode(snapshot)))
                connection.execute('INSERT INTO campaigns VALUES(?,?,?,?,?)',
                                   (campaign, dataset, budget, family, runtime_id))
                connection.execute('INSERT INTO campaign_context VALUES(?,?,?)',
                                   (campaign, runtime_id, encode(learning)))
                return dict(dataset=dataset, campaign=campaign, settled=settled, state='owner_authorized_research')

            return witness.atomic_research(connection, 'authenticated_receipt_and_campaign', campaign, register_packet)


def _learning_for(connection, first):
    if connection.execute('''SELECT 1 FROM stops JOIN campaigns ON campaigns.id=stops.campaign
        JOIN datasets ON datasets.id=campaigns.dataset WHERE datasets.stop<=? AND NOT EXISTS
        (SELECT 1 FROM learning WHERE learning.campaign=campaigns.id) LIMIT 1''', (first,)).fetchone():
        raise integrity.Hold('terminal learning must be reconciled before planning the next campaign')
    previous = []
    combined = defaultdict(Counter)
    direction = defaultdict(list)
    for campaign, raw in connection.execute('SELECT campaign,body FROM learning WHERE stop<=? ORDER BY stop,campaign',
                                            (first,)):
        body = json.loads(raw)
        if body['scope'] != 'fit_and_screen_only':
            raise integrity.Hold('cross-campaign memory includes an unsafe scope')
        previous.append(campaign)
        for name, counts in body['mechanisms'].items():
            combined[name].update(counts)
            promoted = counts.get('screen_pass', 0) + counts.get('predictive_support', 0)
            weak = sum(counts.get(status, 0) for status in
                       ('weak', 'unstable', 'cost_erosion', 'predictive_weakness', 'sparse', 'risk_deterioration'))
            # A large search contributes at most one vote per mechanism and cohort.
            direction[name].append((promoted - weak) / (promoted + weak + 12))

    order = sorted({inputs.MECHANISMS[name] for name in legacy.NAMES},
                   key=lambda key: (-sum(direction[key]) / (len(direction[key]) + 2), key))
    return dict(scope='fit_and_screen_only', prior_campaigns=previous, priority=order,
                mechanisms={name: dict(counts) for name, counts in sorted(combined.items())})


def _seal_learning(connection, campaign, dataset, screen_stop, stop, *, analyze=True):
    import history_discovery_search as search
    import history_owner_risk as risk
    from history_features import np
    from history_owner_baselines import choices, priors

    outcomes = defaultdict(Counter)
    for terms, status in connection.execute('''SELECT h.terms,s.status FROM hypotheses h JOIN screens s ON s.hypothesis=h.id
        WHERE h.campaign=? AND s.alias_of IS NULL''', (campaign,)):
        for tag in {inputs.MECHANISMS[term[0]] for term in json.loads(terms)}:
            outcomes[tag][status] += 1
    leaders = engine._rank(connection, campaign, 'screen_pass', limit=32) if analyze else []
    if leaders:
        fit, screen = (search.panel(connection, dataset, phase) for phase in ('fit', 'screen'))
        cutoff, unconditional = search.thresholds(fit), priors(fit)
        screen_rows = connection.execute('''SELECT decision,symbol,entry,settled,actual FROM observations
            WHERE dataset=? AND phase='screen' ORDER BY decision,symbol''', (dataset,)).fetchall()
    interventions = {}
    # Assessment rows and experiment results are deliberately outside this projection.
    for row in leaders:
        active = search.select(row['terms'], screen, cutoff)
        mask = active & np.isfinite(screen.actual)
        if mask.any():
            predicted, _, stress_probability = search._fit_signal(fit, search.select(row['terms'], fit, cutoff))
            actual = screen.actual[mask]
            control = np.asarray([unconditional[symbol]['gross'] for symbol, keep in zip(screen.symbols, mask, strict=True) if keep])
            improves = bool(((actual - predicted)**2).mean() < ((actual - control)**2).mean())
            eligible = set(choices(active, screen, predicted, stress_probability).values())
            overlay, _ = risk.replay(screen_rows, eligible, screen_stop)
            interventions[row['id']] = overlay
            transitions = {event['transition'] for event in overlay['events']}
            for tag in {inputs.MECHANISMS[term[0]] for term in row['terms']}:
                outcomes[tag]['predictive_support' if improves else 'predictive_weakness'] += 1
                if transitions & {'pause', 'hold_settled_capital'}:
                    outcomes[tag]['risk_deterioration'] += 1
                if 'hold_missing_settlement' in transitions:
                    outcomes[tag]['risk_data_gap'] += 1
                if 'resume' in transitions:
                    outcomes[tag]['risk_recovery_observed'] += 1
    reason, = connection.execute('SELECT reason FROM stops WHERE campaign=?', (campaign,)).fetchone()
    finalists = engine._count(connection, 'SELECT count(*) FROM finalists WHERE campaign=?', (campaign,))
    attempts = engine._count(connection, 'SELECT count(*) FROM screen_attempts WHERE campaign=?', (campaign,))
    connection.execute('INSERT INTO learning VALUES(?,?,?)',
                       (campaign, stop, encode(dict(scope='fit_and_screen_only',
                        mechanisms={key: dict(value) for key, value in outcomes.items()},
                        screen_risk=interventions,
                        terminal=dict(reason=reason, finalists=finalists, screen_attempts=attempts,
                                      recovered_from_existing_stop=not analyze)))))


def _assess(connection, witness, campaign, dataset, splits, family, resume):
    import history_discovery_search as search
    import history_owner_baselines as benchmarks

    waiting = connection.execute('''SELECT f.hypothesis,h.terms FROM finalists f JOIN hypotheses h ON h.id=f.hypothesis
        WHERE f.campaign=? AND NOT EXISTS (SELECT 1 FROM experiments WHERE hypothesis=f.hypothesis)
        ORDER BY f.slot LIMIT 1''', (campaign,)).fetchone()
    if waiting is None:
        def finish_campaign():
            failures = engine._count(connection, "SELECT count(*) FROM experiments WHERE campaign=? AND status='attempt_limit'", (campaign,))
            reason = 'assessment_attempt_limit' if failures else 'frozen_assessment_complete'
            connection.execute('INSERT INTO stops VALUES(?,?)', (campaign, reason))
            if not connection.execute('SELECT 1 FROM learning WHERE campaign=?', (campaign,)).fetchone():
                _seal_learning(connection, campaign, dataset, splits['screen'][1], splits['assessment'][1])
            return reason
        return witness.atomic_research(connection, 'campaign_terminal_learning', campaign, finish_campaign)
    identity, terms = waiting
    attempts = engine._count(connection, 'SELECT count(*) FROM assessment_attempts WHERE hypothesis=?', (identity,))
    if attempts >= engine.MAX_ATTEMPTS and resume != 'adaptive_assessment_finalize':
        def exhaust_attempts():
            body = dict(status='attempt_limit', authority='none')
            connection.execute('INSERT INTO experiments VALUES(?,?,?,?,?)',
                               (identity, campaign, body['status'], None, encode(body)))
        witness.atomic_research(connection, 'adaptive_assessment_exhausted', campaign, exhaust_attempts)
        return 'assessment_attempt_limit'

    def reserve_attempt():
        connection.execute('INSERT INTO assessment_attempts VALUES(?,?)', (identity, attempts + 1))
        if not connection.execute("SELECT 1 FROM exposures WHERE role='development_assessment_consumed' AND source=?",
                                  (campaign,)).fetchone():
            _mark_exposure(connection, *splits['assessment'], 'development_assessment_consumed', campaign)

    # Charge the attempt and reserve the assessment before reading any outcome.
    if resume != 'adaptive_assessment_finalize':
        witness.atomic_research(connection, 'adaptive_assessment_reserve', campaign, reserve_attempt)
    fit, later = (search.panel(connection, dataset, phase) for phase in ('fit', 'assessment'))
    body, predictions, comparisons = benchmarks.assess(connection, dataset, json.loads(terms), fit, later,
                                                        search.thresholds(fit), splits['assessment'], family)
    signature = body['decision_signature']
    duplicate = connection.execute('SELECT hypothesis FROM experiments WHERE campaign=? AND signature=?',
                                  (campaign, signature)).fetchone()
    if duplicate:
        body.update(status='duplicate_decisions', duplicate_of=duplicate[0])
    def commit_evidence():
        connection.execute('INSERT INTO experiments VALUES(?,?,?,?,?)',
                           (identity, campaign, body['status'], signature, encode(body)))
        connection.executemany('INSERT INTO predictions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                               ((identity, *row) for row in predictions))
        connection.executemany('INSERT INTO comparisons VALUES(?,?,?,?)',
                               ((identity, clock, symbol, encode(value)) for clock, symbol, value in comparisons))
    witness.atomic_research(connection, 'adaptive_assessment_finalize', campaign, commit_evidence)
    return 'finalist_assessed'


def work(site, signers, witness):
    with _locks(witness), engine.store(REGISTRY) as connection:
        _bound(connection, site)
        _open_release(connection, site, signers)
        pending = witness.recover_committed(connection)
        job = connection.execute('''SELECT id,dataset,hypothesis_limit,family,implementation,stops.reason FROM campaigns
            LEFT JOIN stops ON stops.campaign=campaigns.id
            WHERE (? IS NULL OR id=?) AND (stops.reason IS NULL OR NOT EXISTS
                (SELECT 1 FROM learning WHERE learning.campaign=campaigns.id)) ORDER BY stops.reason IS NULL,campaigns.rowid LIMIT 1''',
                                 (None, None) if pending is None else (pending['identity'], pending['identity'])).fetchone()
        if not job:
            if pending is not None:
                raise integrity.Hold('prepared campaign no longer has an authorized replay route')
            return dict(state='idle')
        campaign, dataset, limit, family, runtime_id, stopped = job
        if not stopped and digest(integrity.runtime()) != runtime_id:
            raise integrity.Hold('runtime differs from the owner-authorized evaluator or dependency set')
        body, _, binding = engine._dataset(connection, dataset)
        plan = body['review']['plan']
        _plan(site, plan, connection)
        context, = connection.execute('SELECT body FROM campaign_context WHERE campaign=?', (campaign,)).fetchone()
        splits = inputs.calendar(plan['start'])
        resume = pending['operation'] if pending else None

        def seal(*, analyze=True):
            _seal_learning(connection, campaign, dataset, splits['screen'][1], plan['stop'], analyze=analyze)

        def plan_screen():
            batch = legacy._reserve(connection, campaign, limit, family, json.loads(context)['priority'], prepared=True)
            if connection.execute('SELECT 1 FROM stops WHERE campaign=?', (campaign,)).fetchone():
                seal()
            return batch

        def screen():
            waiting = connection.execute('''SELECT batch FROM hypotheses h WHERE campaign=? AND NOT EXISTS
                (SELECT 1 FROM screens WHERE hypothesis=h.id) ORDER BY slot LIMIT 1''', (campaign,)).fetchone()
            batch = (waiting[0] if waiting else
                     witness.atomic_research(connection, 'campaign_plan', campaign, plan_screen))
            if batch is None:
                return 'assessment_slate_frozen'
            attempts = engine._count(connection, 'SELECT count(*) FROM screen_attempts WHERE campaign=? AND batch=?',
                                     (campaign, batch))

            def stop_screen():
                connection.execute('INSERT INTO stops VALUES(?,?)', (campaign, 'screen_attempt_limit'))
                seal()

            if resume != 'campaign_screen_commit':
                if attempts >= engine.MAX_ATTEMPTS:
                    witness.atomic_research(connection, 'campaign_terminal_learning', campaign, stop_screen)
                    return 'screen_attempt_limit'
                witness.atomic_research(connection, 'campaign_screen_reserve', campaign, lambda: connection.execute(
                    'INSERT INTO screen_attempts VALUES(?,?,?)', (campaign, batch, attempts + 1)))
            return witness.atomic_research(connection, 'campaign_screen_commit', campaign, lambda: engine._score_screen(
                connection, campaign, dataset, batch, sum(splits['screen']) // 2))

        with _protection(site, plan, binding):
            if stopped:
                witness.atomic_research(connection, 'campaign_terminal_learning', campaign, lambda: seal(analyze=False))
                state = 'terminal_learning_recovered'
            elif connection.execute('SELECT 1 FROM slates WHERE campaign=?', (campaign,)).fetchone():
                state = _assess(connection, witness, campaign, dataset, splits, family, resume)
            else:
                state = screen()
        return dict(state=state, campaign=campaign, profile=PROFILE)


def _record_recovery(site, signers, witness, document, signature, sources, *, holdout_report=None):
    authority = _authorization(site, signers, document, signature, 'record-exposure', {'inventory'})
    inventory = recovery.recover(sources, holdout_report=holdout_report)
    identity = digest(inventory)
    if document['inventory'] != identity:
        raise integrity.Hold('owner authorization does not match the independently re-read original records')
    with _locks(witness), engine.store(REGISTRY) as connection:
        _bound(connection, site)
        known = _recovery_receipts(connection)
        if identity in known:
            witness.verify(integrity.projection(connection))
            return dict(state='HOLD', inventory=identity, coverage=inventory['coverage'], unknown=inventory['unknown'])
        previous = {(kind, record): pin for body in known.values() for kind, record, pin in body['records']}
        if any(previous.get((kind, record), pin) != pin for kind, record, pin in inventory['records']):
            raise integrity.Hold('original records conflict with canonical exposure recovery')
        witness.recover_committed(connection)
        witness.atomic_research(connection, 'original_exposure_recovery', identity,
                                lambda: recovery.register(connection, inventory, authority))
    return dict(state='HOLD', inventory=identity, coverage=inventory['coverage'], unknown=inventory['unknown'])


def timer_status():
    try:
        return work(*_site())
    except (OSError, ValueError, sqlite3.Error, subprocess.TimeoutExpired) as error:
        return dict(state='HOLD', profile=PROFILE, reason=str(error))


def status():
    try:
        site, signers, witness = _site()
        with _locks(witness), engine.store(REGISTRY, read_only=True) as connection:
            _bound(connection, site)
            head = witness.verify(integrity.projection(connection, check=True))
            blockers = _release_blockers(connection, site, signers)
            return dict(profile=PROFILE, state='HOLD' if blockers else 'ready', blockers=blockers,
                        checkpoint=digest(head), sequence=head['sequence'], recovered=_recovery_receipts(connection))
    except (OSError, ValueError, sqlite3.Error, subprocess.TimeoutExpired) as error:
        return dict(profile=PROFILE, state='HOLD', blockers=[str(error),
                    'original research coverage and PR #48 audit require verified closeout'])


def screen_calendar(first, sources, holdout_report):
    """An offline rejection screen. A non-overlap never authorizes data access."""
    from datetime import datetime, timezone

    start = archive._day(first)
    windows = inputs.calendar(start)
    stop = windows['assessment'][1]
    inventory = recovery.recover(sources, holdout_report=holdout_report)

    def iso(value):
        return datetime.fromtimestamp(value, timezone.utc).date().isoformat()

    conflicts = [dict(instrument=symbol, start=iso(left), stop_exclusive=iso(right), role=role, source=source)
                 for symbol, left, right, role, source in inventory['exposures'] if left < stop and start < right]
    frozen = [dict(start=iso(left), stop_exclusive=iso(right), role='frozen_release_partition')
              for left, right in archive.EXCLUDED if left < stop and start < right]
    if recovery.inventory_overlap(start, stop):
        frozen.append(dict(role='recovered_original_inventory_overlap', **recovery.recovered_inventory()))
    outside = start < archive._day('2018-01-01') or stop > inputs.EARLIEST or stop + archive.DAY > time.time()
    return dict(state='REJECTED' if conflicts or frozen or outside else 'HOLD', start=first, stop_exclusive=iso(stop),
                phases={phase: [iso(left), iso(right)] for phase, (left, right) in windows.items()},
                conflicts=conflicts + frozen, outside_settled_archive_bounds=outside,
                original_coverage=inventory['coverage'], unknown=inventory['unknown'], authority='none')


def report(site, witness, campaign):
    from history_owner_baselines import CONTROLS

    with _locks(witness), engine.store(REGISTRY, read_only=True) as connection:
        _bound(connection, site)
        head = witness.verify(integrity.projection(connection, check=True))
        row = connection.execute('''SELECT campaign_context.body,runtime_receipts.body FROM campaign_context
            JOIN runtime_receipts ON runtime_receipts.id=campaign_context.runtime WHERE campaign=?''',
                                 (campaign,)).fetchone()
        if row is None:
            raise integrity.Hold('unregistered canonical owner research campaign')
        results = engine.report(REGISTRY, campaign)
        terminal = connection.execute('SELECT body FROM learning WHERE campaign=?', (campaign,)).fetchone()
        family = results['preregistered_family'] * len(CONTROLS)
        return dict(results, profile=PROFILE, checkpoint=digest(head), approval='owner_authorized',
                    per_test_limit=results['family_alpha'] / family, comparison_family=family,
                    planning_context=json.loads(row[0]), runtime=json.loads(row[1]),
                    terminal_learning=json.loads(terminal[0]) if terminal else None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    for action in ('status', 'provision', 'tick'):
        commands.add_parser(action)
    inventory = commands.add_parser('inventory')
    inventory.add_argument('sources', type=Path, nargs='*')
    inventory.add_argument('--holdout-report', type=Path)
    calendar = commands.add_parser('screen-calendar')
    calendar.add_argument('start')
    calendar.add_argument('sources', type=Path, nargs='*')
    calendar.add_argument('--holdout-report', type=Path)
    restore = commands.add_parser('verify-restore')
    restore.add_argument('candidate', type=Path)
    restore.add_argument('retained_head')
    normalized = commands.add_parser('normalize')
    normalized.add_argument('acquisition')
    reporting = commands.add_parser('report')
    reporting.add_argument('campaign')
    for action in ('acquire', 'register', 'record-exposure'):
        command = commands.add_parser(action)
        command.add_argument('authorization', type=Path)
        command.add_argument('signature', type=Path)
        if action == 'acquire':
            command.add_argument('rights', type=Path)
        elif action == 'record-exposure':
            command.add_argument('sources', type=Path, nargs='*')
            command.add_argument('--holdout-report', type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if args.action == 'status':
            result = status()
        elif args.action == 'inventory':
            result = recovery.recover(args.sources, holdout_report=args.holdout_report)
        elif args.action == 'screen-calendar':
            result = screen_calendar(args.start, args.sources, args.holdout_report)
        else:
            site, signers, witness = _site()
            if args.action == 'provision':
                result = provision(site, witness)
            elif args.action == 'verify-restore':
                result = verify_restore(site, witness, args.candidate, args.retained_head)
            elif args.action == 'normalize':
                result = _normalize(site, signers, witness, args.acquisition)
            elif args.action == 'tick':
                result = work(site, signers, witness)
            elif args.action == 'report':
                result = report(site, witness, args.campaign)
            else:
                document, signature = archive.read(args.authorization), archive._bytes(args.signature, 8192)
                if args.action == 'acquire':
                    result = acquire(site, signers, witness, document, signature, args.rights)
                elif args.action == 'register':
                    result = _receipt(site, signers, witness, document, signature)
                else:
                    result = _record_recovery(site, signers, witness, document, signature, args.sources,
                                              holdout_report=args.holdout_report)
    except (OSError, ValueError, sqlite3.Error, subprocess.TimeoutExpired) as error:
        parser.exit(2, f'Owner research HOLD: {error}\n')
    print(encode(result))


if __name__ == '__main__':
    main()
