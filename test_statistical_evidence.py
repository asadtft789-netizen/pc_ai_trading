"""Test the provisioner verification boundary with disposable, synthetic evidence."""
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from campaign_calibration import upper_bound
from campaign_registry import record_session, replay_inputs
from experiment_store import append, needed
from learning_loop import digest, encode
from paper_store import db
from statistical_evidence import AuthenticatedStatement, inspect_package, verify_for_provisioning
import test_experiment_validation as fixtures


class EvidencePackage(TestCase):
    def setUp(self):
        f = fixtures.Tournament()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.f, self.path = f, f.path
        self.artifacts = {}
        self.retain("dataset_quality","fixture")
        runtime = {"capital":"10","fee_per_order":"0","scenario_bps":"1.5"}
        bodies = dict(risk_policy={"limits":{"capital":"10"}},cost_policy={k:runtime[k] for k in
                           ("fee_per_order","scenario_bps")},execution_policy={"scope":"equity",
                           "benchmark":"SPY","universe":["AAPL"],"delay_quotes":1,"gap_atr":"2"})
        policy = getattr(self, 'runtime_policy', None)
        if policy is not None:
            from portfolio_lineage import _artifacts
            runtime = {k: str(v) for k, v in vars(policy).items()}
            exact = _artifacts(policy, ['AAPL'], 1, 2)
            f.kw['common']['base_fill_bps'] = float(policy.scenario_bps)
        for role in ("code","feature_schema","risk_policy","execution_policy","cost_policy","producer"):
            artifact = {"kind":role,"fixture":True,**bodies.get(role,{})}
            if policy is not None:
                artifact = exact[role]
                for name, identity in artifact.get('sources', {}).items():
                    self.artifacts['source_bytes', identity] = Path(__file__).with_name(name).read_bytes()
            elif role in ("code","feature_schema"):
                content = f"synthetic {role}".encode()
                sha = sha256(content).hexdigest()
                self.artifacts["source_bytes",sha] = content
                artifact["sources"] = {"fixture":sha}
            identity = self.retain(role,artifact)
            f.kw["common"][role] = identity
            with db(self.path,True) as c:
                append(c,"portfolio_artifact",identity,artifact)
        f.kw["common"]["verifier"] = self.retain("verifier",{"independent":"test-reviewer"})
        model = {**f.model,"repetitions":1000}
        f.kw["common"]["null_model"] = digest(model)
        cid,m,candidate = f.start()
        self.campaign, self.candidate, self.endpoint = cid,candidate,m["calendar"][-1][2]
        self.checked = self.endpoint+300

        # Use the existing statistical fixture to build economic rows. Seal each
        # fixture's synthetic prefix through the real registry API.
        segments = []
        prefix = [runtime]
        def seal(path, identity, day, panel, *, clock):
            tape = {"frames":[{"at":day,"quotes":[]}],"decision_streams":{},"regimes":[],"benchmark_open":"100","benchmark_close":"100"}
            source = {"day":day,"producer":m["common"]["producer"],"version":"portfolio-lineage-v2",
                      "observations":{"fixture":True},"tape":tape}
            segment = self.retain("source_segment",source)
            segments.append([day,segment])
            prefix.append([day,tape["frames"],tape["decision_streams"],tape["regimes"],
                           tape["benchmark_open"],tape["benchmark_close"]])
            normalized = self.retain("normalized_replay",prefix.copy())
            event = self.retain("replay_event",[normalized,segments.copy()])
            panel.update(event_digest=event,replay_inputs=replay_inputs(m,event))
            with db(path,True) as c:
                append(c,"portfolio_session_inputs",segment,source)
                append(c,"portfolio_input_segment",identity+"/"+day,{"segment":segment,"panel":digest(panel)})
            record_session(path,identity,day,panel,clock=clock)

        with patch.object(fixtures,"record_session",side_effect=seal):
            panels = f.fill(cid,m,candidate)
        impl = m["protocol"]["implementation"]
        study_id = digest([model,len(m["family"]),m["common"]["minimum_effect"],m["seed"],impl])
        self.study_id = study_id
        bound = upper_bound(0,1000)
        study = dict(model=model,design=digest(model),implementation=impl,
                     bootstrap_seed=m["seed"],family_size=len(m["family"]),effect=m["common"]["minimum_effect"],
                     false_positive_families=0,detected_families=1000,null_upper=bound,power_lower=1-bound)
        # This is an artificial retained study record. No market assumptions or simulation are asserted.
        with db(self.path,True) as c:
            append(c,"calibration",study_id,study)
        from campaign_evidence import record_verification
        checks = {role:{"passed":True,"artifact":self.retain(role,{"fixture":role})}
                  for role in ("data_quality","safety","assumptions")}
        record_verification(self.path,cid,replay_panels={day:digest(panel) for day,panel in panels.items()},
                            producer=m["common"]["producer"],verifier=m["common"]["verifier"],
                            calibration=study_id,clock=lambda:self.endpoint+60,**checks)
        if getattr(self, 'fixture_release', False):
            with patch('statistical_release.RELEASED_PROTOCOLS', frozenset({digest(m['protocol'])})):
                decision = f.finish(cid,m)
        else:
            decision = f.finish(cid,m)
        self.certificate = decision["certificates"][candidate]
        authority = dict(account=digest("fixture-account"),ledger=digest("fixture-ledger"),
                         writer_generation=9,recovery_generation=2)
        self.approver = digest("fixture-approver")
        with db(self.path) as c:
            cert = needed(c,"certificate",self.certificate)
            verification = needed(c,"verification",cid)
            slot, = c.execute("SELECT id FROM experiment_records WHERE kind='budget'").fetchone()
            charge = needed(c,"budget",slot)
        bundle = dict(certificate=cert,campaign=m,decision=decision,verification=verification)
        subject = digest(["phoenix-evidence-closure-v1",self.certificate,digest(bundle),m["dataset"],
                          slot,digest(charge),decision["inputs"],digest(study)])
        approval = digest(["phoenix-evidence-admission-v1",subject,authority])
        self.attested = {}
        for index,(role,issuer,payload) in enumerate((
            ("producer",m["common"]["producer"],subject),("verifier",m["common"]["verifier"],subject),
            ("approval",self.approver,approval),
        )):
            self.attested[role,issuer,payload] = AuthenticatedStatement(
                f"fixture principal {index}",role,issuer,payload,self.endpoint+125+index,self.checked+5)
        self.inputs = dict(resolve=lambda role,key:self.artifacts.get((role,key)),
                           load_dataset=lambda _:f.frame,
                           authenticate=lambda *key:self.attested.get(key),
                           approval_issuer=self.approver,authority=authority,checked=self.checked)

    def retain(self, role, body):
        identity = digest(body)
        self.artifacts[role,identity] = body
        return identity

    def inspect(self, **changes):
        with db(self.path) as c:
            return inspect_package(c,self.certificate,**{**self.inputs,**changes})

    def test_complete_fixture_is_inspectable_but_provisioning_rejects_f16(self):
        self.assertEqual(self.inspect()["certificate"]["status"],"inconclusive")
        with db(self.path) as c, self.assertRaisesRegex(ValueError,"F16"):
            verify_for_provisioning(c,self.certificate,**self.inputs)

    def test_missing_and_altered_artifacts_at_each_level_fail_closed(self):
        for role in ("code","source_bytes","feature_schema","risk_policy","execution_policy","cost_policy","producer",
                     "verifier","dataset_quality","source_segment","normalized_replay","replay_event",
                     "data_quality","safety","assumptions"):
            key = next(key for scope,key in self.artifacts if scope == role)
            for body in (None,{"rewritten":True}):
                def resolve(scope, identity):
                    return body if (scope,identity)==(role,key) else self.artifacts.get((scope,identity))
                with self.subTest(role=role,body=body), self.assertRaisesRegex(ValueError,"artifact|source bytes"):
                    self.inspect(resolve=resolve)
        for frame in (None,self.f.frame.assign(momentum=0.)):
            with self.assertRaisesRegex(ValueError,"registered dataset"):
                self.inspect(load_dataset=lambda _:frame)

    def test_missing_ledger_records_and_rehashed_tampering_are_rejected(self):
        for kind in ("campaign","verification","certificate","decision","dataset","budget","calibration",
                     "shadow_session","portfolio_input_segment","portfolio_session_inputs","portfolio_artifact"):
            with self.subTest(kind=kind), db(self.path,True) as c:
                c.execute("DROP TRIGGER experiment_no_delete")
                c.execute("DELETE FROM experiment_records WHERE kind=?",(kind,))
                with self.assertRaises(ValueError):
                    inspect_package(c,self.certificate,**self.inputs)
                c.rollback()
        with db(self.path,True) as c:
            c.execute("DROP TRIGGER experiment_no_update")
            study = needed(c,"calibration",self.study_id)
            study["null_upper"] = 0.
            c.execute("UPDATE experiment_records SET body=?,sha256=? WHERE kind='calibration' AND id=?",
                      (encode(study),digest(["calibration",self.study_id,study]),self.study_id))
            with self.assertRaisesRegex(ValueError,"uncertainty"):
                inspect_package(c,self.certificate,**self.inputs)
            c.rollback()

    def test_authenticity_distinct_principals_freshness_and_authority_are_required(self):
        with self.assertRaisesRegex(ValueError,"authentication"):
            self.inspect(authenticate=lambda *args: None)
        def same_controller(*key):
            return replace(self.attested[key],principal="one controller")
        with self.assertRaisesRegex(ValueError,"independent"):
            self.inspect(authenticate=same_controller)
        with self.assertRaisesRegex(ValueError,"authentication"):
            self.inspect(checked=self.checked+6)
        for field,value in (("account",digest("wrong-account")),("ledger",digest("wrong-ledger")),
                            ("writer_generation",10),("recovery_generation",3)):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError,"approval authentication"):
                self.inspect(authority={**self.inputs["authority"],field:value})
