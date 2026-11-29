"""Independent acceptance of the corrected producer on its published branch."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D
from unittest import TestCase

from campaign_strategy import campaign_spec
from experiment_store import read
from paper_store import db
from research_spec import StrategySpec
import test_portfolio_lineage


class FinalProducerReview(TestCase):
    def setUp(self):
        self.f = test_portfolio_lineage.ProducerLineageTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def test_first_admission_rejects_same_source_sequence_with_changed_features_or_quote_gate(self):
        f = self.f
        original = f.market[f.d1]
        first,second,*tail = original.features
        reused = replace(second,stamp=replace(second.stamp,sequence=first.stamp.sequence))
        index = next(i for i,poll in enumerate(original.polls)
                     if poll.at == first.decided_at+timedelta(seconds=1))
        first_poll,second_poll = original.polls[index:index+2]
        quote,stamp = first_poll.observations[0]
        revised_poll = replace(second_poll,observations=((replace(quote,entry_ok=False),stamp),))
        for item,reason in (
            (replace(original,features=(first,reused,*tail)), "changed feature observation identity"),
            (replace(original,polls=(*original.polls[:index+1],revised_poll,*original.polls[index+2:])),
             "changed quote observation identity"),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError,reason):
                f.record(f.d1,market={f.d1:item})
            with db(f.path) as c:
                self.assertIsNone(read(c,"portfolio_input_segment",f.identity+"/"+f.d1))
                self.assertIsNone(read(c,"shadow_session",f.identity+"/"+f.d1))
        f.record(f.d1)
        self.assertEqual(f.record(f.d2),f.record(f.d2))

    def test_typed_strict_threshold_and_execution_accounting_are_independently_checked(self):
        f = self.f
        spec = campaign_spec(StrategySpec({"feature":"rsi14","op":"lt","value":40}).to_dict())
        f.registry.proposal["spec"] = spec
        original = f.market[f.d1]
        for first_value, trade in ((D(40),False),(D("39.99"),True)):
            with self.subTest(first_value=first_value):
                f.registry.kw["seed"] += 1
                cid,manifest,cand = f.registry.start()
                typed = replace(original,features=tuple(
                    replace(feature,numeric=(("rsi14",first_value if i==0 else D(55)),))
                    for i,feature in enumerate(original.features)
                ))
                panel = f.record(f.d1,identity=cid,market={f.d1:typed})
                row = panel["portfolios"][cand]
                opened = manifest["calendar"][0][1]
                if trade:
                    cash = D(10)-D(1)-D(".00215")
                    # $1.98 turnover across the two fills. Dollar fees are
                    # .00215 at entry and .002147 at exit.
                    expected = cash+D(".98")-D(".002147")
                    self.assertAlmostEqual(dict(row["marks"])[opened+3601],float(cash+1))
                    self.assertEqual(row["episodes"][0][:3],[opened+3601,opened+3603,"AAPL"])
                    self.assertAlmostEqual(row["turnover"],1.98)
                    self.assertAlmostEqual(row["by_regime"]["trend_up"],float(expected-10))
                else:
                    expected = D(10)
                    self.assertEqual(row["episodes"],[])
                    self.assertEqual(row["turnover"],0.)
                self.assertAlmostEqual(row["marks"][-1][1],float(expected))
                self.assertEqual(panel["portfolios"]["incumbent"]["marks"][-1][1],10.)


class BoundProducerEvidenceClosure(TestCase):
    """The adapter and package checker share only the retained contract."""

    def test_real_retained_prefix_can_be_reconstructed_for_a_held_certificate(self):
        from pathlib import Path

        from campaign_calibration import upper_bound
        from campaign_evidence import record_verification
        from experiment_store import append, needed
        from learning_loop import digest
        from statistical_evidence import AuthenticatedStatement, inspect_package, verify_for_provisioning

        f = test_portfolio_lineage.ProducerLineageTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        artifacts = {}
        def retain(role, body):
            identity = digest(body)
            artifacts[role,identity] = body
            return identity
        retain("dataset_quality","fixture")
        model = {**f.registry.model,"repetitions":1000}
        common = f.registry.kw["common"]
        common["verifier"] = retain("verifier",{"fixture":"outside reviewer"})
        common["null_model"] = digest(model)
        f.registry.kw["seed"] += 1
        cid,manifest,candidate = f.registry.start()
        manifest_days = manifest["calendar"]
        f.closes = {d:end for d,_,end in manifest_days}

        from portfolio_lineage import record_bound_session
        def dollar(value):
            exact = format(D(value),"f")
            return exact.rstrip("0").rstrip(".") if "." in exact else exact

        event_source = []
        tape_segments = []
        observations, panels = {}, {}
        root = Path(test_portfolio_lineage.__file__).parent
        with db(f.path) as c:
            for role in ("code","feature_schema","risk_policy","execution_policy","cost_policy","producer"):
                body = needed(c,"portfolio_artifact",common[role])
                self.assertEqual(retain(role,body),common[role])
                for name,source_id in body.get("sources",{}).items():
                    artifacts["source_bytes",source_id] = (root/name).read_bytes()
            limits = needed(c,"portfolio_artifact",common["risk_policy"])["limits"]
            costs = needed(c,"portfolio_artifact",common["cost_policy"])
            runtime = {**limits,**{k:costs[k] for k in ("fee_per_order","scenario_bps")}}
            event_source.append({k:dollar(v) for k,v in runtime.items()})
        for day,opened,end in manifest_days:
            observations[day] = test_portfolio_lineage.facts(opened,end)
            panel = record_bound_session(f.path,cid,day,observations,policy=f.policy,clock=lambda:end+1)
            panels[day] = digest(panel)
            with db(f.path) as c:
                seal = needed(c,"portfolio_input_segment",cid+"/"+day)
                raw = needed(c,"portfolio_session_inputs",seal["segment"])
            self.assertEqual(retain("source_segment",raw),seal["segment"])
            tape = raw["tape"]
            frames = [{**frame,"quotes":[{**q,"bid":dollar(q["bid"]),"ask":dollar(q["ask"])}
                                        for q in frame["quotes"]]} for frame in tape["frames"]]
            streams = {key:{at:[{**d,"atr":dollar(d["atr"])} for d in batch]
                            for at,batch in stream.items()} for key,stream in tape["decision_streams"].items()}
            event_source.append([day,frames,streams,tape["regimes"],
                                 dollar(tape["benchmark_open"]),dollar(tape["benchmark_close"])])
            tape_segments.append([day,seal["segment"]])
            normalized = retain("normalized_replay",event_source.copy())
            event = retain("replay_event",[normalized,tape_segments.copy()])
            self.assertEqual(panel["event_digest"],event)

        impl = manifest["protocol"]["implementation"]
        size, effect, seed = len(manifest["family"]),common["minimum_effect"],manifest["seed"]
        study_id = digest([model,size,effect,seed,impl])
        bound = upper_bound(0,1000)
        study = dict(model=model,design=digest(model),implementation=impl,bootstrap_seed=seed,
                     family_size=size,effect=effect,false_positive_families=0,detected_families=1000,
                     null_upper=bound,power_lower=1-bound)
        with db(f.path,True) as c:
            append(c,"calibration",study_id,study)
        checks = {role:{"passed":True,"artifact":retain(role,{"test":role})}
                  for role in ("safety","data_quality","assumptions")}
        endpoint = manifest_days[-1][2]
        record_verification(f.path,cid,replay_panels=panels,producer=common["producer"],
                            verifier=common["verifier"],calibration=study_id,clock=lambda:endpoint+20,**checks)
        report = f.registry.finish(cid,manifest)
        cert = report["certificates"][candidate]
        authority = dict(account=digest("account"),ledger="a"*32,writer_generation=5,recovery_generation=3)
        approver = digest("disposable approval issuer")
        # This callable stands for the separate trust system. It supplies no
        # market provenance and is never passed to a supervisor.
        def authenticate(role,issuer,subject):
            return AuthenticatedStatement(role,role,issuer,subject,endpoint+125,endpoint+600)
        kwargs = dict(resolve=lambda role,key:artifacts.get((role,key)),load_dataset=lambda _:f.registry.frame,
                      authenticate=authenticate,approval_issuer=approver,authority=authority,checked=endpoint+130)
        with db(f.path) as c:
            self.assertEqual(inspect_package(c,cert,**kwargs)["decision"],report)
            with self.assertRaisesRegex(ValueError,"F16"):
                verify_for_provisioning(c,cert,**kwargs)
