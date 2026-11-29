"""Independent authority race probe against the real reconciliation consumer."""
import os
import unittest
from unittest.mock import patch

from paper_store import db, get, put
import test_hourly


class WriterReview(unittest.TestCase):
    def test_protection_failure_cannot_overwrite_new_writer_state(self):
        fixture = test_hourly.Hourly()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        supervisor = fixture.e
        self.assertTrue(supervisor.reconcile_trades()[1])
        expected = {
            'snapshot': 'ok',
            'snapshot_reason': 'new_owner_fixture',
            'protection_status': 'verified',
            'protection_incident': 'previous_resolved_fixture',
        }

        def venue_response_after_cutover():
            with db(fixture.p, True) as c:
                put(c, 'writer_generation', supervisor._fence.generation + 1)
                for key, value in expected.items():
                    put(c, key, value)
            raise TimeoutError('fixture transport unavailable after ownership changed')

        with patch.object(fixture.b, 'protection_snapshot', side_effect=venue_response_after_cutover):
            self.assertFalse(supervisor.reconcile_trades()[1])
        with db(fixture.p) as c:
            self.assertEqual(get(c, 'writer_generation'), str(supervisor._fence.generation + 1))
            actual = {key: get(c, key) for key in expected}
        self.assertEqual(actual, expected)
        self.assertEqual(fixture.b.submits, [])


    def test_stale_dispatch_refusal_does_not_change_reserved_intent(self):
        fixture = test_hourly.Hourly()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        decision = fixture.seed_decision()
        observe = fixture.b.snapshot
        calls = 0
        reserved = []

        def snapshot():
            nonlocal calls
            calls += 1
            if calls == 2:
                with db(fixture.p, True) as c:
                    row, = c.execute("SELECT id,state FROM intents")
                    self.assertEqual(row['state'], 'reserved_local')
                    reserved.append(row['id'])
                    put(c, 'writer_generation', fixture.e._fence.generation + 1)
                raise TimeoutError('fixture transport lost at writer cutover')
            return observe()

        with patch.dict(os.environ, {'PAPER_ENTRIES_ENABLED': 'YES'}), \
                patch.object(fixture.b, 'snapshot', side_effect=snapshot):
            self.assertIsNone(fixture.e._open_position('AAPL', '.01', 's', '2', decision))
        self.assertEqual(len(reserved), 1)
        self.assertEqual(fixture.b.submits, [])
        with db(fixture.p) as c:
            state, = c.execute("SELECT state FROM intents WHERE id=?", (reserved[0],)).fetchone()
        self.assertEqual(state, 'reserved_local')


if __name__ == '__main__':
    unittest.main()
