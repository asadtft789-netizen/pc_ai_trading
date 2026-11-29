"""Consume Agent 4 evidence in the fenced supervisor ledger."""
from datetime import timedelta
import json
import re
import sqlite3

from market_time import equity_sessions
from paper_order_policy import instant
from paper_store import db, get, now, put


def _certificate(path, cert_id, routing, checked):
    try:
        from campaign_evidence import verify_eligibility
        from campaign_registry import REGIMES
        from experiment_store import needed
        import statistical_release

        if not re.fullmatch(r'[0-9a-f]{64}', cert_id):
            return None
        with db(path) as c:
            cert = needed(c, 'certificate', cert_id)
        target = cert['routing']['target']
        parent = routing['scopes'].get(target) or routing['global']
        expected = dict(routing, scopes=routing['scopes'].copy(), target=target)
        scopes = REGIMES - {'unknown'}
        if (cert['type'] != 'EvidenceCertificate/v1' or cert['scope'] != 'equity'
                or cert['evidence_class'] != 'prospective_shadow'
                or cert['status'] != 'eligible' or cert['reasons']
                or target not in {'global'} | scopes or set(routing['scopes']) != scopes
                or not re.fullmatch(r'[0-9a-f]{64}', cert['candidate'])
                or type(cert['endpoint']) is not int
                or not statistical_release.released(cert['protocol'])
                or not 0 <= checked.timestamp() - cert['endpoint'] <= cert['protocol']['verification_seconds']
                or not verify_eligibility(path, cert_id, candidate=cert['candidate'],
                                          routing=expected, parent=parent)):
            return None
        return cert
    except (ImportError, sqlite3.Error, ValueError, KeyError, TypeError, OverflowError):
        return None


def advance(executor, cert_id):
    """First call schedules. A boundary call revalidates and consumes atomically."""
    with executor._writer_operation(), db(executor.path, True) as c:
        if not executor._simulated_writer or not executor._fence_current(c):
            return 'blocked'
        if get(c, 'activation_consumed_' + cert_id):
            return 'consumed'
        routing = json.loads(get(c, 'supervisor_routing', '{}'))
        checked = instant(now())
        pending = json.loads(get(c, 'pending_activation', 'null'))
        if pending and checked.timestamp() >= pending['boundary'] + 30:
            put(c, 'pending_activation', 'null')
            return 'expired'
        cert = _certificate(executor.path, cert_id, routing, checked)
        if cert is None:
            if pending and pending['certificate'] == cert_id:
                put(c, 'pending_activation', 'null')
            return 'blocked'
        if pending is None:
            sessions = equity_sessions(checked.date(), checked.date() + timedelta(days=8))
            boundary = next((s.opened for s in sessions if s.opened > checked.timestamp()), None)
            if boundary is None:
                return 'blocked'
            put(c, 'pending_activation', json.dumps({'certificate': cert_id, 'routing': routing,
                                                     'boundary': boundary}))
            return 'scheduled'
        if pending['certificate'] != cert_id or pending['routing'] != routing:
            return 'blocked'
        offset = checked.timestamp() - pending['boundary']
        if offset < 0:
            return 'scheduled'
        target = cert['routing']['target']
        if target == 'global':
            routing['global'] = cert['candidate']
        else:
            routing['scopes'][target] = cert['candidate']
        routing['generation'] += 1
        put(c, 'supervisor_routing', json.dumps(routing, sort_keys=True))
        put(c, 'activation_consumed_' + cert_id, now())
        put(c, 'pending_activation', 'null')
        return 'activated'
