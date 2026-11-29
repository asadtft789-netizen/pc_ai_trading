"""Adversarial tests for the shared-base marked-session producer and registry."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
import unittest

from campaign_registry import record_session
from experiment_store import needed
from learning_loop import digest
from marked_session import SessionTape, replay_marked_session
from paper_store import db
from portfolio_events import Decision, ExecutionPolicy, MarketFrame, Quote
import test_experiment_validation as registry_fixtures


class MarkedEvidenceProvenance(unittest.TestCase):
    def setUp(self):
        fixture = registry_fixtures.Tournament()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.path = fixture.path
        self.cid,self.manifest,self.candidate = fixture.start()
        self.spec = digest(self.manifest["arms"][self.candidate])
        self.days = [day for day,_,_ in self.manifest["calendar"][:2]]
        self.tapes = {day:self.tape(opened,close,i==0)
                      for i,(day,opened,close) in enumerate(self.manifest["calendar"][:2])}

    def tape(self, opened, close, trade):
        opening = datetime.fromtimestamp(opened,timezone.utc)
        closing = datetime.fromtimestamp(close,timezone.utc)
        cut = opening + timedelta(hours=1)
        quotes = {datetime.fromtimestamp(t,timezone.utc):(100,100) for t in range(opened,close,3600)}
        quotes[closing] = 100,100
        signals = {digest(spec):{} for spec in self.manifest["arms"].values()}
        if trade:
            signals[self.spec][cut] = (Decision("AAPL",self.spec,opening,cut,cut,cut,1,D(1)),)
            quotes[cut+timedelta(seconds=2)] = 100,100
            quotes[cut+timedelta(seconds=3)] = 99,99
            quotes[cut+timedelta(seconds=4)] = 98,98
        frames = tuple(MarketFrame(at,opening,closing,quotes=(Quote("AAPL",at,D(bid),D(ask)),))
                       for at,(bid,ask) in sorted(quotes.items()))
        return SessionTape(frames,signals,((opened,"trend_up"),),D(100),D(101))

    def replay(self, i, *, tapes=None, policy=None):
        return replay_marked_session(self.manifest,self.days[i],self.tapes if tapes is None else tapes,
                                     policy=policy)

    def record(self, i, panel):
        day,_,close = self.manifest["calendar"][i]
        record_session(self.path,self.cid,day,panel,clock=lambda:close+1)

    def test_independent_marked_cash_fee_and_exposure_arithmetic(self):
        panel = self.replay(0)
        row = panel["portfolios"][self.candidate]
        opened = self.manifest["calendar"][0][1]
        # Buy 0.01 shares at 100. Spend 1.00 plus 0.00015 and mark 0.01 shares.
        cash = D(10)-D(1)-D(".00015")
        fees = D(".00015")+D(".000147")
        closed_cash = D(10)-D(".02")-fees
        marks = dict(row["marks"])
        self.assertAlmostEqual(marks[opened+3602],float(cash+D(1)))
        self.assertAlmostEqual(marks[opened+3603],float(cash+D(".99")))
        self.assertAlmostEqual(marks[opened+3604],float(closed_cash))
        self.assertEqual(row["episodes"][0][:3],[opened+3602,opened+3604,"AAPL"])
        self.assertAlmostEqual(row["turnover"],1.98)
        self.assertAlmostEqual(row["by_symbol"]["AAPL"],float(closed_cash-10))
        self.assertAlmostEqual(panel["portfolios"]["incumbent"]["marks"][-1][1],10.)
        self.record(0,panel)
        next_row = self.replay(1)["portfolios"][self.candidate]
        self.assertEqual(next_row["episodes"],[])
        self.assertTrue(all(value==float(closed_cash) for _,value in next_row["marks"]))

    def test_unready_unavailable_wrong_identity_and_reordered_frames_are_rejected(self):
        day = self.days[0]
        tape = self.tapes[day]
        cut, = tape.decision_streams[self.spec]
        decision, = tape.decision_streams[self.spec][cut]
        for changed in (replace(decision,ready=False), replace(decision,published=cut+timedelta(seconds=1)),
                        replace(decision,strategy="different-policy")):
            streams = dict(tape.decision_streams)
            streams[self.spec] = {cut:(changed,)}
            with self.subTest(changed=changed), self.assertRaisesRegex(ValueError,"decision stream"):
                self.replay(0,tapes={day:replace(tape,decision_streams=streams)})
        with self.assertRaisesRegex(ValueError,"grid"):
            self.replay(0,tapes={day:replace(tape,frames=(tape.frames[1],tape.frames[0],*tape.frames[2:]))})

    def test_legacy_intake_exposes_runtime_artifact_binding_gap(self):
        """Reproduce a blocker in the legacy interface until the bound producer is available."""
        baseline = self.replay(0)
        changed = self.replay(0,policy=replace(ExecutionPolicy(),fee_per_order=D(".01")))
        self.assertNotEqual(changed["event_digest"],baseline["event_digest"])
        # Registered cost/risk/execution/code identities are identical. Only the event digest changes.
        self.assertAlmostEqual(changed["portfolios"][self.candidate]["marks"][-1][1],
                               baseline["portfolios"][self.candidate]["marks"][-1][1]-.02)
        self.record(0,changed)
        with self.assertRaisesRegex(ValueError,"conflicting session"):
            self.record(0,baseline)

    def test_legacy_next_receipt_cannot_detect_rewritten_prior_prefix(self):
        """Reproduce the missing link to an already sealed session on the shared base."""
        self.record(0,self.replay(0))
        first,second = self.days
        tape = self.tapes[first]
        frame = tape.frames[0]
        quote, = frame.quotes
        revisions = {
            "quality":replace(tape,frames=(replace(frame,quotes=(replace(quote,entry_ok=False),)),*tape.frames[1:])),
            "benchmark":replace(tape,benchmark_close=D(102)),
        }
        original = self.replay(1)
        for revision in revisions.values():
            changed = self.replay(1,tapes={first:revision,second:self.tapes[second]})
            self.assertNotEqual(original["event_digest"],changed["event_digest"])
            self.assertEqual(original["portfolios"],changed["portfolios"])
        self.record(1,changed)
        with db(self.path) as c:
            self.assertEqual(needed(c,"shadow_session",self.cid+"/"+second)["panel"],changed)
