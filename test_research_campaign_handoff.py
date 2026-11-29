"""A real development cycle delivers a typed proposal to the bound registry."""
from dataclasses import replace
from datetime import date
from unittest import TestCase
from unittest.mock import patch

import numpy as np

from campaign_strategy import evaluator
from config import Settings, UniverseConfig
from experiment_store import needed
from paper_store import db
from research_director import direct
from research_nominations import campaign_challengers, freeze_nominations
from research_proposal import MockProposalProvider
import test_portfolio_lineage
import test_research_director
import test_research_resilience


class NominationHandoffTests(TestCase):
    def test_development_lesson_then_supported_registry_proposal(self):
        fixture = test_portfolio_lineage.ProducerLineageTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        path = fixture.path
        settings = replace(Settings.load(), universe=UniverseConfig(['AAPL', 'SPY']))
        raw, _ = test_research_resilience.ResearchResilienceTests.panel(
            None, date(2025, 7, 1), date(2025, 12, 30))
        aapl = raw.index.get_level_values('symbol') == 'AAPL'
        days = raw.loc[aapl].index.get_level_values('timestamp').date
        phase = raw.loc[aapl].groupby(days).cumcount().to_numpy()
        price = np.where(phase == 2, 110., 100.)
        raw.loc[aapl, 'open'] = raw.loc[aapl, 'close'] = price
        raw.loc[aapl, 'low'] = price - 1
        raw.loc[aapl, 'high'] = price + 1
        raw.loc[aapl, 'volume'] = np.where(phase == 0, 500., 100.)
        pulse = test_research_director.pulse('ge', 1.25)
        cycle = direct(path, settings, raw, {},
                       provider=MockProposalProvider([pulse.to_dict()] * 5))
        with db(path) as c:
            jobs = c.execute("SELECT id FROM research_jobs WHERE batch=? ORDER BY rowid",
                             (cycle['batch'],)).fetchall()
            shortlist = []
            for job, in jobs:
                request = needed(c, 'exploratory_registration', job)
                result = needed(c, 'exploratory_result', job)['result']
                if request['experiment'] == 'screen':
                    self.assertEqual(result['direction'], 'supports', result)
                    shortlist.append(job)
                else:
                    self.assertEqual(request['parent_job'], shortlist[0])
                    self.assertTrue(request['context']['parent_evidence'])
            self.assertEqual(len(jobs), 2)

        registry = fixture.registry
        with patch('research_nominations.evaluator', side_effect=ValueError('unsupported evaluator')):
            with self.assertRaisesRegex(ValueError, 'unsupported evaluator'):
                freeze_nominations(path, 'prepared', 'trend_up', shortlist)
        selected = freeze_nominations(path, 'prepared', 'trend_up', shortlist)
        model = evaluator(selected[0]['campaign_spec'])
        self.assertEqual(model.spec.identity, pulse.identity)
        registry.kw['challengers'] = campaign_challengers(selected, registry.kw['incumbent'])
        registry.kw['seed'] += 1
        _, manifest, candidate = registry.start()
        self.assertEqual(manifest['candidates'][candidate]['spec'], selected[0]['campaign_spec'])
