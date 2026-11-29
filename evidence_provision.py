"""Validate and provision independently authenticated campaign evidence."""
from dataclasses import dataclass, field
import hmac
import json
import math
import os
from pathlib import Path
import tempfile

from campaign_registry import replay_inputs
from campaign_statistics import CAMPAIGN_ALPHA
from execution_transfer import authenticate, canonical, require, sha
from learning_loop import digest
from portfolio_lineage import _artifacts
from portfolio_events import ExecutionPolicy
from strategy_worker import FEATURES, compile_strategy

MAX_BUNDLE = 1_048_576
WRITERS = ('producer', 'verifier')


@dataclass(frozen=True)
class EvidenceTrust:
    producer: str
    verifier: str
    producer_key: bytes = field(repr=False)
    verifier_key: bytes = field(repr=False)

    def key(self, role):
        require(sha(self.producer) and sha(self.verifier) and self.producer != self.verifier
                and len(self.producer_key) >= 32 and len(self.verifier_key) >= 32
                and self.producer_key != self.verifier_key, 'independent evidence authority required')
        return self.producer_key if role == 'producer' else self.verifier_key


def supported_strategy(spec, identity):
    require(sha(identity) and digest(spec) == identity
            and set(spec) == {'source', 'guard', 'parameters', 'weights'}
            and spec['parameters'] == {} and spec['weights'] == {}
            and (spec['guard'] is None or spec['guard'] in FEATURES), 'unsupported strategy identity')
    return compile_strategy(spec['source'])


def _artifact(artifacts, identity):
    require(sha(identity) and digest(artifacts[identity]) == identity, 'source artifact identity mismatch')
    return artifacts[identity]


def validate(bundle, trust, policy, *, recovery_generation):
    """Resolve one complete bundle. Return its authenticated provenance receipt."""
    require(isinstance(trust, EvidenceTrust) and type(policy) is ExecutionPolicy
            and set(bundle) == {'certificate', 'campaign', 'verification', 'decision', 'dependencies',
                                'binding', 'attestations'}, 'unsupported evidence bundle')
    statement = {name: body for name, body in bundle.items() if name != 'attestations'}
    proof = bundle['attestations']
    require(set(proof) == set(WRITERS) and len(canonical(bundle)) <= MAX_BUNDLE, 'invalid attestations')
    for role in WRITERS:
        require(sha(proof[role]) and hmac.compare_digest(
            proof[role], authenticate(trust.key(role), 'phoenix-evidence/v1/' + role, statement)),
            'untrusted evidence attestation')
    binding = bundle['binding']
    require(binding == {'format': 1, 'recovery_generation': recovery_generation}
            and type(binding['recovery_generation']) is int, 'stale evidence recovery binding')

    cert, campaign, report, verification = (bundle[k] for k in
                                             ('certificate', 'campaign', 'decision', 'verification'))
    common = campaign['common']
    cid, days = digest(campaign), [row[0] for row in campaign['calendar']]
    require(cert['campaign'] == report['campaign'] == cid and cert['scope'] == campaign['scope'] == 'equity'
            and cert['protocol'] == campaign['protocol'] and cert['routing'] == campaign['routing']
            and cert['endpoint'] == campaign['calendar'][-1][2]
            and digest(verification) == cert['verification']
            and report['calendar'] == days and not report['missing_sessions']
            and report['certificates'][cert['candidate']] == digest(cert)
            and digest({k: v for k, v in report.items() if k != 'certificates'}) == cert['evidence'],
            'campaign, decision, certificate or verification mismatch')
    candidate = campaign['candidates'][cert['candidate']]
    shared = {k: campaign[k] for k in ('scope', 'dataset', 'common', 'calendar', 'protocol', 'routing', 'seed')}
    require(digest({**shared, **candidate}) == cert['candidate'], 'unbound campaign candidate identity')
    supported_strategy(candidate['spec'], digest(candidate['spec']))
    require(candidate['parent'] == cert['parent'] and campaign['arms'][cert['candidate']] == candidate['spec'],
            'unbound candidate strategy or parent')
    require(common['producer'] == verification['producer'] == trust.producer
            and common['verifier'] == verification['verifier'] == trust.verifier, 'wrong evidence authority')

    deps = bundle['dependencies']
    require(set(deps) == {'dataset', 'calibration_id', 'calibration', 'sessions', 'segments', 'artifacts'},
            'incomplete evidence dependencies')
    require(digest(deps['dataset']) == campaign['dataset'] and deps['dataset']['scope'] == 'equity',
            'unbound registered dataset')
    artifacts = deps['artifacts']
    expected = _artifacts(policy, common['universe'], common['delay_quotes'], common['gap_atr'])
    for kind, body in expected.items():
        require(_artifact(artifacts, common[kind]) == body, 'runtime source artifact mismatch')
    _artifact(artifacts, common['verifier'])
    model = _artifact(artifacts, common['null_model'])
    for field in ('data_quality', 'assumptions', 'safety'):
        require(verification[field]['passed'] is True, 'failed independent verification')
        _artifact(artifacts, verification[field]['artifact'])
    study = deps['calibration']
    expected_id = digest([model, len(campaign['family']), common['minimum_effect'], campaign['seed'],
                          campaign['protocol']['implementation']])
    require(deps['calibration_id'] == verification['calibration'] == expected_id
            and study['design'] == common['null_model'] and study['model'] == model
            and study['implementation'] == campaign['protocol']['implementation']
            and study['family_size'] == len(campaign['family']) and study['effect'] == common['minimum_effect']
            and study['bootstrap_seed'] == campaign['seed']
            and math.isfinite(study['null_upper']) and 0 <= study['null_upper'] <= CAMPAIGN_ALPHA
            and math.isfinite(study['power_lower']) and common['power_target'] <= study['power_lower'] <= 1,
            'unbound or inadequate calibration')
    require(len(days) == campaign['protocol']['sessions'] == len(set(days))
            and set(deps['sessions']) == set(deps['segments']) == set(verification['replay']) == set(days)
            and len(report['inputs']) == len(days), 'incomplete registered session evidence')
    for (day, _, close), output in zip(campaign['calendar'], report['inputs'], strict=True):
        entry, segment = deps['sessions'][day], deps['segments'][day]
        panel = entry['panel']
        require(close <= entry['at'] <= close + campaign['protocol']['close_grace_seconds']
                and digest(entry) == output and digest(panel) == segment['panel'] == verification['replay'][day]
                and panel['replay_inputs'] == replay_inputs(campaign, panel['event_digest']),
                'altered or untimely campaign input')
        raw = _artifact(artifacts, segment['segment'])
        require(isinstance(raw, list) and len(raw) == 4 and raw[:2] == ['portfolio-lineage-v1', day],
                'unbound retained source segment')
    return {'bundle': digest(bundle), 'campaign': cid, 'producer': trust.producer,
            'verifier': trust.verifier, 'attestations': proof, 'recovery_generation': recovery_generation}


def provision(directory, bundle, trust, policy, *, recovery_generation):
    """Publish verified bytes exclusively under the certificate identity."""
    receipt = validate(bundle, trust, policy, recovery_generation=recovery_generation)
    directory = Path(directory)
    info = directory.lstat()
    if directory.is_symlink() or not directory.is_dir() or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError('provisioning requires the private approval directory')
    target = directory / (digest(bundle['certificate']) + '.json')
    data = canonical(bundle)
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
    return receipt


def load_trust(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
        import stat
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid in (0, os.geteuid())
                and not info.st_mode & 0o077 and info.st_nlink == 1, 'unsafe evidence trust file')
        value = json.loads(stream.read(4097))
    return EvidenceTrust(value['producer'], value['verifier'],
                         bytes.fromhex(value['producer_key']), bytes.fromhex(value['verifier_key']))
