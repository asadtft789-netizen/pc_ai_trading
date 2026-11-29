"""Trusted artifact admission and routing in one fenced supervisor ledger."""
from datetime import timedelta
import json
import os
import re
import sqlite3
import stat
from pathlib import Path

from campaign_evidence import verify_eligibility
from campaign_registry import REGIMES
from experiment_store import append, needed, read
from evidence_provision import validate
from learning_loop import digest
from market_time import equity_sessions
from paper_store import db, get, put, reuse_read_snapshot
import statistical_release


def _sha(value):
    return isinstance(value, str) and re.fullmatch(r'[0-9a-f]{64}', value) is not None


def _certificate(path, c, cert_id, routing, checked):
    cert = needed(c, 'certificate', cert_id)
    target = cert['routing']['target']
    scopes = REGIMES - {'unknown'}
    if (set(routing) != {'generation', 'global', 'scopes'}
            or type(routing['generation']) is not int or routing['generation'] < 0
            or set(routing['scopes']) != scopes
            or any(v is not None and not _sha(v) for v in [routing['global'], *routing['scopes'].values()])
            or target not in {'global'} | scopes):
        raise ValueError('invalid supervisor routing')
    parent = routing['scopes'].get(target) or routing['global'] or digest(None)
    if (cert['type'] != 'EvidenceCertificate/v1' or cert['scope'] != 'equity'
            or cert['evidence_class'] != 'prospective_shadow'
            or cert['status'] != 'eligible' or cert['reasons']
            or not _sha(cert['candidate']) or type(cert['endpoint']) is not int
            or not statistical_release.released(cert['protocol'])
            or not 0 <= checked.timestamp() - cert['endpoint'] <= cert['protocol']['verification_seconds']):
        raise ValueError('ineligible certificate')
    with reuse_read_snapshot(path, c):
        if not verify_eligibility(path, cert_id, candidate=cert['candidate'],
                                  routing=dict(routing, target=target), parent=parent):
            raise ValueError('ineligible certificate')
    campaign = needed(c, 'campaign', cert['campaign'])
    verification = needed(c, 'verification', cert['campaign'])
    if (campaign['scope'] != cert['scope'] or campaign['calendar'][-1][2] != cert['endpoint']
            or cert['candidate'] not in campaign['candidates']
            or digest(verification) != cert['verification']
            or any(verification[field]['passed'] is not True for field in ('data_quality', 'assumptions', 'safety'))):
        raise ValueError('unbound verification artifacts')
    return cert


def _approved_bundle(path, cert_id):
    """Only the service identity or trusted provisioner can install artifacts."""
    directory = Path(path).resolve().parent / 'approved-evidence'
    if os.name != 'posix':
        raise ValueError('evidence admission requires private POSIX storage')
    # Directory fd pins the approved namespace. Do not follow file aliases or
    # open arbitrary paths, devices, or pipes provided by the proposal producer.
    root = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(root)
        if info.st_uid not in (0, os.geteuid()) or info.st_mode & 0o077:
            raise ValueError('untrusted approval directory')
        fd = os.open(cert_id + '.json', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root)
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid not in (0, os.geteuid())
                    or info.st_mode & 0o077 or info.st_nlink != 1):
                raise ValueError('untrusted approval artifact')
            payload = stream.read(1_048_577)
            if len(payload) > 1_048_576:
                raise ValueError('approval artifact too large')
            return json.loads(payload)
    finally:
        os.close(root)


def _routing(c):
    return json.loads(get(c, 'supervisor_routing', json.dumps({
        'generation': 0, 'global': None, 'scopes': dict.fromkeys(sorted(REGIMES - {'unknown'})),
    })))


def _recovery(c):
    return int(os.environ.get('PHOENIX_RECOVERY_GENERATION', get(c, 'recovery_generation', '0')))


def authority(c):
    return {'account': get(c, 'writer_account_hash'), 'ledger': get(c, 'writer_ledger_identity'),
            'writer_generation': int(get(c, 'writer_generation')), 'recovery_generation': _recovery(c)}


def admit(executor, cert_id):
    """Import only an independently provisioned bundle. The request is a digest."""
    if not _sha(cert_id):
        return 'blocked'
    # The caller is already offline opted-in. Bind admission to the same
    # lifetime fence and transaction used for routing.
    with executor._writer_operation(), db(executor.path, True) as c:
        if not executor._simulated_writer or not executor._fence_current(c):
            return 'blocked'
        if get(c, 'activation_consumed_' + cert_id):
            return 'consumed'
        bundle = _approved_bundle(executor.path, cert_id)
        receipt = validate(bundle, executor.evidence_trust, executor.policy,
                           authority=authority(c), checked=int(executor.clock().timestamp()))
        cert = bundle['certificate']
        campaign = cert['campaign']
        if not _sha(campaign) or digest(cert) != cert_id:
            raise ValueError('invalid approved certificate identity')
        append(c, 'certificate', cert_id, cert)
        for kind in ('campaign', 'decision', 'verification'):
            append(c, kind, campaign, bundle[kind])
        _certificate(executor.path, c, cert_id, _routing(c), executor.clock())
        append(c, 'supervisor_approved_bundle', cert_id, bundle)
        append(c, 'supervisor_admission', cert_id, receipt)
        return 'admitted'


def advance(executor, cert_id):
    """Schedule or update routing in the same snapshot as evidence verification."""
    if not _sha(cert_id):
        return 'blocked'
    with executor._writer_operation(), db(executor.path, True) as c:
        if not executor._simulated_writer or not executor._fence_current(c):
            return 'blocked'
        if get(c, 'activation_consumed_' + cert_id):
            return 'consumed'
        approval = read(c, 'supervisor_admission', cert_id)
        if approval is None:
            return 'blocked'
        routing = _routing(c)
        checked = executor.clock()
        pending = json.loads(get(c, 'pending_activation', 'null'))
        if pending and (pending.get('writer_generation') != get(c, 'writer_generation')
                        or pending.get('recovery_generation') != _recovery(c)
                        or pending['routing'] != routing):
            put(c, 'pending_activation', 'null')
            return 'stale'
        if pending and checked.timestamp() >= pending['boundary'] + 30:
            put(c, 'pending_activation', 'null')
            return 'expired'
        try:
            cert = _certificate(executor.path, c, cert_id, routing, checked)
            bundle = needed(c, 'supervisor_approved_bundle', cert_id)
            if (validate(bundle, executor.evidence_trust, executor.policy,
                         authority=authority(c), checked=int(executor.clock().timestamp())) != approval
                    or any(bundle[k] != needed(c, k, cert_id if k == 'certificate' else cert['campaign'])
                           for k in ('certificate', 'campaign', 'decision', 'verification'))):
                raise ValueError('approval no longer matches the ledger')
        except (ValueError, KeyError, TypeError, IndexError, OverflowError, sqlite3.Error):
            if pending and pending['certificate'] == cert_id:
                put(c, 'pending_activation', 'null')
            return 'blocked'
        if pending is None:
            sessions = equity_sessions(checked.date(), checked.date() + timedelta(days=8))
            boundary = next((s.opened for s in sessions if s.opened > checked.timestamp()), None)
            if boundary is None:
                return 'blocked'
            put(c, 'pending_activation', json.dumps({'certificate': cert_id, 'routing': routing,
                'boundary': boundary, 'writer_generation': get(c, 'writer_generation'),
                'recovery_generation': _recovery(c)}))
            return 'scheduled'
        if pending['certificate'] != cert_id:
            return 'blocked'
        if checked.timestamp() < pending['boundary']:
            return 'scheduled'
        final_time = executor.clock().timestamp()
        if (not executor._fence_current(c) or not statistical_release.released(cert['protocol'])
                or not 0 <= final_time - pending['boundary'] < 30
                or not 0 <= final_time - cert['endpoint'] <= cert['protocol']['verification_seconds']
                or any(final_time > item['body']['expires_at']
                       for item in approval['proof']['body']['statements'].values())):
            return 'blocked'
        target = cert['routing']['target']
        strategy_id = digest(bundle['campaign']['candidates'][cert['candidate']]['spec'])
        if target == 'global':
            routing['global'] = strategy_id
        else:
            routing['scopes'][target] = strategy_id
        routing['generation'] += 1
        put(c, 'supervisor_routing', json.dumps(routing, sort_keys=True))
        put(c, 'active_certificate_' + target, cert_id)
        put(c, 'activation_consumed_' + cert_id, executor._now())
        append(c, 'supervisor_activation', cert_id, {
            'routing': routing, 'strategy': strategy_id, 'at': executor._now(), 'writer_generation': get(c, 'writer_generation'),
            'protocol': digest(cert['protocol']), 'recovery_generation': _recovery(c),
        })
        put(c, 'pending_activation', 'null')
        return 'activated'
