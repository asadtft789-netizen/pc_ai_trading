"""Trusted provisioner adapter for Agent 4's verifier and the private supervisor."""
from dataclasses import dataclass, field
import hmac
import os
from pathlib import Path
import tempfile

from campaign_strategy import evaluator
from execution_transfer import authenticate, canonical, policy_id, require, sha
from learning_loop import digest
from paper_store import db
from portfolio_lineage import _artifacts
from statistical_evidence import AuthenticatedStatement, verify_for_provisioning

MAX_BUNDLE = 1_048_576
ROLES = ('producer', 'verifier', 'approval')
FIELDS = ('certificate', 'campaign', 'decision', 'verification')


@dataclass(frozen=True)
class Principal:
    name: str
    issuer: str
    key: bytes = field(repr=False)


@dataclass(frozen=True)
class EvidenceTrust:
    producer: Principal
    verifier: Principal
    approval: Principal

    def key(self, role):
        parties = [getattr(self, key) for key in ROLES]
        require(all(party.name and sha(party.issuer) and len(party.key) >= 32 for party in parties)
                and len({party.name for party in parties}) == len({party.issuer for party in parties})
                    == len({party.key for party in parties}) == 3, 'independent evidence principals required')
        return getattr(self, role).key


def supported_strategy(spec, identity):
    require(sha(identity) and digest(spec) == identity, 'unsupported strategy identity')
    return evaluator(spec)


def _authorized_statements(trust, statements):
    require(isinstance(trust, EvidenceTrust) and set(statements) == set(ROLES),
            'complete evidence trust and statements required')
    verified = {}

    def resolve(role, issuer, subject):
        signed = statements[role]
        party = getattr(trust, role)
        body = signed['body']
        require(set(body) == {'role', 'issuer', 'subject', 'issued_at', 'expires_at'}
                and (body['role'], body['issuer'], body['subject']) == (role, issuer, subject)
                and party.issuer == issuer and sha(signed['mac'])
                and hmac.compare_digest(signed['mac'], authenticate(
                    trust.key(role), 'phoenix-evidence-statement/v1', body)),
                'untrusted evidence statement')
        verified[role] = signed
        return AuthenticatedStatement(party.name, **body)

    return resolve, verified


def prepare(source, cert_id, *, resolve, load_dataset, trust, statements, authority, checked, policy):
    """Run the actual statistical checker against the registry and trusted archive."""
    authenticate_statement, verified = _authorized_statements(trust, statements)
    with db(source) as c:
        bundle = verify_for_provisioning(
            c, cert_id, resolve=resolve, load_dataset=load_dataset,
            authenticate=authenticate_statement, approval_issuer=trust.approval.issuer,
            authority=authority, checked=checked)
    campaign = bundle['campaign']
    common = campaign['common']
    for kind, expected in _artifacts(policy, common['universe'], common['delay_quotes'],
                                     common['gap_atr']).items():
        require(resolve(kind, common[kind]) == expected, 'registered policy differs from this supervisor')
    spec = campaign['candidates'][bundle['certificate']['candidate']]['spec']
    supported_strategy(spec, digest(spec))
    proof = {'bundle': digest(bundle), 'certificate': cert_id, 'authority': authority,
             'policy': policy_id(policy), 'checked': checked, 'statements': verified}
    return {**bundle, 'approval': {'body': proof,
             'mac': authenticate(trust.key('approval'), 'phoenix-provisioned-evidence/v1', proof)}}


def validate(bundle, trust, policy, *, authority, checked):
    """Authenticate the verified closure again at supervisor admission and activation."""
    require(isinstance(trust, EvidenceTrust) and set(bundle) == {*FIELDS, 'approval'},
            'unsupported evidence bundle')
    approval = bundle['approval']
    proof = approval['body']
    require(sha(approval['mac']) and hmac.compare_digest(approval['mac'], authenticate(
                trust.key('approval'), 'phoenix-provisioned-evidence/v1', proof))
            and proof['bundle'] == digest({k: bundle[k] for k in FIELDS})
            and proof['certificate'] == digest(bundle['certificate'])
            and proof['authority'] == authority and proof['policy'] == policy_id(policy)
            and type(proof['checked']) is int and proof['checked'] <= checked,
            'untrusted, altered or stale provisioned evidence')
    validate_statement, verified = _authorized_statements(trust, proof['statements'])
    endpoint = bundle['certificate']['endpoint']
    for role in ROLES:
        signed = proof['statements'][role]['body']
        att = validate_statement(role, signed['issuer'], signed['subject'])
        require(endpoint <= att.issued_at <= proof['checked'] <= checked <= att.expires_at,
                'expired evidence attestation')
    subject = verified['producer']['body']['subject']
    require(subject == verified['verifier']['body']['subject']
            and verified['approval']['body']['subject'] == digest(['phoenix-evidence-admission-v1', subject, authority])
            and trust.producer.issuer == bundle['campaign']['common']['producer']
            and trust.verifier.issuer == bundle['campaign']['common']['verifier'],
            'unbound evidence principals')
    return {'bundle': digest(bundle), 'campaign': bundle['certificate']['campaign'],
            'authority': authority, 'closure': subject, 'proof': approval}


def provision(directory, source, cert_id, **inputs):
    """Provision only fully verified bytes from the trusted archive."""
    bundle = prepare(source, cert_id, **inputs)
    directory = Path(directory)
    info = directory.lstat()
    if directory.is_symlink() or not directory.is_dir() or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError('provisioning requires the private approval directory')
    target = directory / (cert_id + '.json')
    data = canonical(bundle)
    require(len(data) <= MAX_BUNDLE, 'approval exceeds size limit')
    fd, name = tempfile.mkstemp(prefix='.approval-', dir=directory)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(name, target)
        except FileExistsError:
            require(not target.is_symlink() and target.read_bytes() == data, 'conflicting provisioned evidence')
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        os.unlink(name)
    return target
