"""Read-only evidence verification for a trusted, separately owned provisioner.

The source connection must hold one read transaction. The caller supplies
authenticated artifacts and statements from outside the candidate's write
authority. Verification does not install approvals or open a routing gate.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
import json
import re
from math import isclose

from pandas import DataFrame

from campaign_calibration import upper_bound
from campaign_evidence import _measure
from campaign_registry import number, protocol, replay_inputs, sha
from experiment_store import needed
from historical_validation import dataset_hash
from learning_loop import digest, require
import statistical_release


RUNTIME_ARTIFACTS = ("code", "feature_schema", "risk_policy", "execution_policy", "cost_policy", "producer")
CHECKS = ("data_quality", "safety", "assumptions")


@dataclass(frozen=True)
class AuthenticatedStatement:
    """Claims returned by a trusted external authenticator, after signature and issuer checks."""
    principal: str
    role: str
    issuer: str
    subject: str
    issued_at: int
    expires_at: int


def _artifact(resolve, role, identity):
    require(sha(identity), f"invalid {role} artifact identity")
    body = resolve(role, identity)
    require(body is not None and digest(body) == identity, f"missing or altered {role} artifact")
    return body


def _statement(authenticate, role, issuer, subject, checked, endpoint):
    att = authenticate(role, issuer, subject)
    require(isinstance(att, AuthenticatedStatement) and bool(att.principal)
            and (att.role, att.issuer, att.subject) == (role, issuer, subject)
            and type(att.issued_at) is int and type(att.expires_at) is int
            and endpoint <= att.issued_at <= checked <= att.expires_at,
            f"missing, mismatched or stale {role} authentication")
    return att


def _identity(conn, cert_id):
    cert = needed(conn, "certificate", cert_id)
    campaign_id = cert["campaign"]
    campaign = needed(conn, "campaign", campaign_id)
    decision = needed(conn, "decision", campaign_id)
    verification = needed(conn, "verification", campaign_id)
    candidate = cert["candidate"]
    proposal = campaign["candidates"][candidate]
    shared = {key:campaign[key] for key in ("protocol","common","dataset","scope","calendar","routing","seed")}
    parent = digest(campaign["arms"].get("incumbent"))
    require(digest(cert) == cert_id and digest(campaign) == campaign_id
            and cert["type"] == "EvidenceCertificate/v1" and cert["scope"] == campaign["scope"] == "equity"
            and cert["evidence_class"] == decision["origin"] == "prospective_shadow"
            and cert["routing"] == campaign["routing"] and proposal["parent"] == cert["parent"] == parent
            and candidate == digest({**shared, **proposal}) and campaign["arms"][candidate] == proposal["spec"]
            and cert["protocol"] == campaign["protocol"] == protocol()
            and cert["endpoint"] == campaign["calendar"][-1][2]
            and decision["campaign"] == campaign_id and decision["certificates"].get(candidate) == cert_id
            and cert["evidence"] == digest({k:v for k,v in decision.items() if k != "certificates"})
            and cert["verification"] == digest(verification), "mismatched certificate, campaign or decision closure")
    return {"certificate":cert, "campaign":campaign, "decision":decision, "verification":verification}


def _calibration(conn, campaign, identity):
    study = needed(conn, "calibration", identity)
    model = study["model"]
    total = model["repetitions"]
    false_rejections, detections = study["false_positive_families"], study["detected_families"]
    require(type(total) is int and total > 0
            and all(type(k) is int and 0 <= k <= total for k in (false_rejections, detections)),
            "invalid calibration counts")
    impl = campaign["protocol"]["implementation"]
    size, seed, effect = len(campaign["family"]), campaign["seed"], campaign["common"]["minimum_effect"]
    require(study["design"] == campaign["common"]["null_model"] == digest(model)
            and study["family_size"] == size and study["bootstrap_seed"] == seed and study["effect"] == effect
            and study["implementation"] == impl and identity == digest([model,size,effect,seed,impl]),
            "mismatched calibration design")
    require(isclose(study["null_upper"],upper_bound(false_rejections,total),abs_tol=1e-12,rel_tol=0)
            and isclose(study["power_lower"],1-upper_bound(total-detections,total),abs_tol=1e-12,rel_tol=0),
            "calibration uncertainty does not match counts")
    return study


def _replay_view(prefix):
    """Compare decimal values across retained-source and replay encodings."""
    def terms(row, fields):
        return {key:Decimal(value) if key in fields else value for key,value in row.items()}

    rows = [{key:Decimal(value) for key,value in prefix[0].items()}]
    for day,frames,streams,regimes,benchmark_open,benchmark_close in prefix[1:]:
        quotes = [{**frame,"quotes":[terms(q,("bid","ask")) for q in frame["quotes"]]} for frame in frames]
        decisions = {strategy:{at:[terms(d,("atr",)) for d in batch]
                              for at,batch in by_poll.items()} for strategy,by_poll in streams.items()}
        rows.append([day,quotes,decisions,regimes,Decimal(benchmark_open),Decimal(benchmark_close)])
    return rows


def _receipts(conn, campaign_id, campaign, decision, verification, resolve, runtime):
    days = [day for day,_,_ in campaign["calendar"]]
    require(len(days) == campaign["protocol"]["sessions"] and len(days) == len(set(days))
            and days == decision["calendar"] and not decision["missing_sessions"]
            and set(verification["replay"]) == set(days) and len(decision["inputs"]) == len(days),
            "incomplete session or replay calendar")
    panels, segments, inputs = [], [], []
    prefix = [runtime]
    for index,(day,_,end) in enumerate(campaign["calendar"]):
        key = campaign_id+"/"+day
        receipt = needed(conn,"shadow_session",key)
        panel = receipt["panel"]
        seal = needed(conn,"portfolio_input_segment",key)
        segment = seal["segment"]
        source = needed(conn, "portfolio_session_inputs", segment)
        require(source == _artifact(resolve,"source_segment",segment) and source["day"] == day
                and source["producer"] == campaign["common"]["producer"]
                and source["version"] == "portfolio-lineage-v2"
                and bool(source["observations"]), "mismatched retained source segment")
        tape = source["tape"]
        prefix.append([day,tape["frames"],tape["decision_streams"],tape["regimes"],
                       tape["benchmark_open"],tape["benchmark_close"]])
        segments.append([day, segment])
        event = _artifact(resolve, "replay_event", panel["event_digest"])
        require(isinstance(event, list) and len(event) == 2 and sha(event[0]) and event[1] == segments,
                "mismatched sealed source prefix")
        require(_replay_view(_artifact(resolve,"normalized_replay",event[0])) == _replay_view(prefix),
                "normalized replay does not match retained runtime and tapes")
        require(number(receipt["at"]) and end <= receipt["at"] <= end+campaign["protocol"]["close_grace_seconds"]
                and panel["origin"] == "prospective_shadow"
                and panel["replay_inputs"] == replay_inputs(campaign,panel["event_digest"])
                and digest(panel) == seal["panel"] == verification["replay"][day]
                and digest(receipt) == decision["inputs"][index], "mismatched session receipt or independent replay")
        panels.append(panel)
        inputs.append(digest(receipt))
    return panels, inputs


def inspect_package(conn, cert_id, *, resolve, load_dataset, authenticate, approval_issuer, authority, checked):
    """Check the evidence closure for diagnostics. A return gives no release authority.

    resolve(role, digest) returns a retained canonical JSON artifact.
    load_dataset(content_digest) returns the original registered pandas panel.
    authenticate(role, issuer, subject) verifies a separately stored signed
    statement and resolves its controlling principal under the pinned trust policy.
    authority comes from the supervisor, never from the proposal.
    """
    require(conn.in_transaction, "evidence verification requires one read transaction")
    require(sha(cert_id) and sha(approval_issuer) and type(checked) is int
            and set(authority) == {"account","ledger","writer_generation","recovery_generation"}
            and sha(authority["account"]) and isinstance(authority["ledger"],str)
            and re.fullmatch("[0-9a-f]{32}|[0-9a-f]{64}",authority["ledger"]) is not None
            and all(type(authority[k]) is int and authority[k] >= 0
                    for k in ("writer_generation","recovery_generation")), "invalid approval context")
    bundle = _identity(conn,cert_id)
    cert,campaign,decision,verification = (bundle[x] for x in ("certificate","campaign","decision","verification"))
    common = campaign["common"]
    endpoint = cert["endpoint"]
    require(endpoint <= checked <= endpoint+campaign["protocol"]["verification_seconds"], "stale evidence endpoint")
    require(verification["producer"] == common["producer"] and verification["verifier"] == common["verifier"]
            and common["producer"] != common["verifier"], "mismatched replay parties")
    runtime_artifacts = {}
    for role in RUNTIME_ARTIFACTS:
        recorded = needed(conn,"portfolio_artifact",common[role])
        require(recorded == _artifact(resolve,role,common[role]) and recorded["kind"] == role,
                f"mismatched retained {role}")
        runtime_artifacts[role] = recorded
        if role in ("code","feature_schema"):
            require(bool(recorded["sources"]), f"missing retained {role} source inventory")
            for source_id in recorded["sources"].values():
                source = resolve("source_bytes",source_id)
                require(sha(source_id) and isinstance(source,bytes) and sha256(source).hexdigest() == source_id,
                        f"missing or altered {role} source bytes")
    execution = runtime_artifacts["execution_policy"]
    limits = runtime_artifacts["risk_policy"]["limits"]
    costs = runtime_artifacts["cost_policy"]
    require(execution["scope"] == campaign["scope"]
            and execution["benchmark"] == common["benchmark"]
            and execution["universe"] == sorted(common["universe"])
            and execution["delay_quotes"] == common["delay_quotes"]
            and Decimal(execution["gap_atr"]) == Decimal(str(common["gap_atr"]))
            and Decimal(limits["capital"]) == Decimal(str(campaign["protocol"]["capital"]))
            and Decimal(costs["scenario_bps"]) == Decimal(str(common["base_fill_bps"])),
            "retained policy does not match registered runtime terms")
    runtime = {**limits,**{k:costs[k] for k in ("fee_per_order","scenario_bps")}}
    _artifact(resolve,"verifier",common["verifier"])
    dataset = needed(conn,"dataset",campaign["dataset"])
    provenance = dataset["provenance"]
    frame = load_dataset(dataset["content"])
    require(digest(dataset) == campaign["dataset"] and dataset["scope"] == campaign["scope"]
            and dataset["sessions"][-1] < campaign["calendar"][0][0]
            and set(common["universe"]) <= set(provenance["universe"])
            and all(provenance[k] for k in ("feed","vintage","feature_version"))
            and isinstance(frame,DataFrame) and dataset_hash(frame) == dataset["content"], "mismatched registered dataset")
    _artifact(resolve,"dataset_quality",provenance["quality_evidence"])

    budget_rows = [(key,needed(conn,"budget",key)) for key,body in conn.execute(
        "SELECT id,body FROM experiment_records WHERE kind='budget'"
    ) if json.loads(body).get("campaign") == cert["campaign"]]
    require(len(budget_rows) == 1, "missing or repeated campaign charge")
    slot, charge = budget_rows[0]
    year = datetime.fromtimestamp(charge["at"],timezone.utc).year
    require(charge["at"] < campaign["calendar"][0][1]
            and slot in {f"{year}/{i}" for i in range(1,13)}, "mismatched campaign charge")
    for role in CHECKS:
        check = verification[role]
        require(check["passed"] is True, f"failed {role} verification")
        _artifact(resolve,role,check["artifact"])
    study = _calibration(conn,campaign,verification["calibration"])
    panels, inputs = _receipts(conn,cert["campaign"],campaign,decision,verification,resolve,runtime)
    stats = _measure(campaign,panels)
    require(stats == tuple(decision[k] for k in ("comparisons","portfolios","sensitivity")),
            "reported results disagree with sealed session receipts")

    # The independent signer attests to the actual data, policies, inference
    # assumptions and independence behind these references. Hashes alone cannot.
    subject = digest(["phoenix-evidence-closure-v1", cert_id, digest(bundle), digest(dataset),
                      slot,digest(charge),inputs,digest(study)])
    producer = _statement(authenticate,"producer",common["producer"],subject,checked,endpoint)
    verifier = _statement(authenticate,"verifier",common["verifier"],subject,checked,endpoint)
    require(approval_issuer not in (common["producer"],common["verifier"]), "approval issuer is not independent")
    approval_subject = digest(["phoenix-evidence-admission-v1",subject,authority])
    approver = _statement(authenticate,"approval",approval_issuer,approval_subject,checked,endpoint)
    require(len({producer.principal,verifier.principal,approver.principal}) == 3
            and producer.issued_at <= verifier.issued_at <= approver.issued_at,
            "evidence principals or approval ordering are not independent")
    return bundle


def verify_for_provisioning(conn, cert_id, **sources):
    """Verify eligibility without creating or installing any supervisor record."""
    bundle = inspect_package(conn,cert_id,**sources)
    cert,campaign = bundle["certificate"],bundle["campaign"]
    require(statistical_release.released(cert["protocol"]), statistical_release.BLOCKER)
    study = needed(conn,"calibration",bundle["verification"]["calibration"])
    decision = bundle["decision"]
    candidate = cert["candidate"]
    comparisons = [decision["comparisons"][name] for name,(arm,_) in campaign["family"].items() if arm == candidate]
    main = decision["portfolios"][candidate]
    scenarios = decision["sensitivity"][candidate]
    require(bool(comparisons) and all(result["status"] == "measured"
            and result["holm_p"] <= campaign["protocol"]["alpha"]
            and sum(x > 0 for x in result["thirds"]) >= 2 for result in comparisons)
            and all(0 < row["net_pnl"] and row["max_drawdown"] < .10-1e-12
                    for row in (main,*scenarios.values()))
            and all(row["net_pnl"] >= campaign["protocol"]["minimum_neighbor_profit_fraction"]*main["net_pnl"]
                    for name,row in scenarios.items() if name.startswith("neighbor/")), "statistical decision gates unmet")
    require(cert["status"] == "eligible" and cert["reasons"] == []
            and study["null_upper"] <= campaign["protocol"]["alpha"]
            and study["power_lower"] >= campaign["common"]["power_target"], "certificate or calibration ineligible")
    return bundle
