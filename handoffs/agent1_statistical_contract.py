"""Independent checks against Agent 1's published bound producer, with fake receipts."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
import unittest

from experiment_store import append, needed, read
from learning_loop import digest
from paper_store import db
import test_portfolio_lineage


class BoundProducerStatisticalContract(unittest.TestCase):
    def setUp(self):
        self.fixture = test_portfolio_lineage.ProducerLineageTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def test_bound_producer_accounts_for_fees_and_rejects_changed_quality(self):
        f = self.fixture
        panel = f.record(f.d1)
        row = panel["portfolios"][f.candidate]
        # 1.00 entry + 0.98 exit notional, each charged $0.002 plus 1.5 bp.
        independently_expected = Decimal(10)-Decimal(".02")-Decimal(".004")-Decimal("1.98")*Decimal(".00015")
        self.assertAlmostEqual(row["marks"][-1][1],float(independently_expected))
        self.assertAlmostEqual(row["by_regime"]["trend_up"],float(independently_expected-10))
        self.assertAlmostEqual(row["turnover"],1.98)

        raw = f.market[f.d1]
        first_poll = raw.polls[0]
        quote, stamp = first_poll.observations[0]
        for changed, reason in ((replace(first_poll,observations=((quote,replace(stamp,quality="unverified")),)),
                                 "source observation"),
                                (replace(first_poll,observations=((replace(quote,entry_ok=False),stamp),)),
                                 "sealed prior")):
            market = {**f.market,f.d1:replace(raw,polls=(changed,*raw.polls[1:]))}
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError,reason):
                f.record(f.d2,market=market)
        with db(f.path) as c:
            self.assertIsNone(read(c,"portfolio_input_segment",f.identity+"/"+f.d2))
            self.assertIsNone(read(c,"shadow_session",f.identity+"/"+f.d2))

    def test_existing_alternate_artifacts_cannot_replace_runtime_identities(self):
        f = self.fixture
        common = f.registry.kw["common"].copy()
        with db(f.path) as c:
            artifact = needed(c,"portfolio_artifact",common["code"])
        source = Path(test_portfolio_lineage.__file__).with_name("portfolio_events.py")
        self.assertEqual(artifact["sources"][source.name],sha256(source.read_bytes()).hexdigest())

        mutations = {"code":{"sources":{source.name:digest("different implementation")}},
                     "feature_schema":{"version":"different features"},
                     "execution_policy":{"version":"different execution"}}
        for key, fields in mutations.items():
            with db(f.path,True) as c:
                modified = {**needed(c,"portfolio_artifact",common[key]),**fields}
                append(c,"portfolio_artifact",digest(modified),modified)
            f.registry.kw["common"] = {**common,key:digest(modified)}
            identity,_,_ = f.registry.start()
            with self.subTest(key=key), self.assertRaisesRegex(ValueError,f"runtime {key}"):
                f.record(f.d1,identity=identity)

    def test_current_producer_accepts_reused_feature_sequence(self):
        """Characterize an unresolved first-admission source identity rule."""
        f = self.fixture
        raw = f.market[f.d1]
        first,second,*tail = raw.features
        reused = replace(second,stamp=replace(second.stamp,sequence=first.stamp.sequence))
        revised = replace(raw,features=(first,reused,*tail))
        panel = f.record(f.d1,market={f.d1:revised})
        self.assertEqual(len(panel["portfolios"][f.candidate]["episodes"]),1)

    def test_duplicate_symbol_is_rejected_but_recalled_quote_gate_can_change(self):
        """A repeated quote can carry a different eligibility flag across polling times."""
        f = self.fixture
        raw = f.market[f.d1]
        index = next(i for i,poll in enumerate(raw.polls)
                     if poll.at == raw.features[0].decided_at+timedelta(seconds=1))
        first,second = raw.polls[index:index+2]
        quote,stamp = first.observations[0]
        duplicate = replace(first,observations=((quote,stamp),(replace(quote,entry_ok=False),stamp)))
        revised = replace(raw,polls=(*raw.polls[:index],duplicate,*raw.polls[index+1:]))
        with self.assertRaisesRegex(ValueError,"duplicate symbol"):
            f.record(f.d1,market={f.d1:revised})

        denied = replace(first,observations=((replace(quote,entry_ok=False),stamp),))
        recalled = replace(second,observations=((quote,stamp),))
        revised = replace(raw,polls=(*raw.polls[:index],denied,recalled,*raw.polls[index+2:]))
        panel = f.record(f.d1,market={f.d1:revised})
        row = panel["portfolios"][f.candidate]
        self.assertEqual(row["episodes"][0][0],int(second.at.timestamp()))
