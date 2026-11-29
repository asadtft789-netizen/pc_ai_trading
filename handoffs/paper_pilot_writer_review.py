"""Independent authority race probe against the real reconciliation consumer."""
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


if __name__ == '__main__':
    unittest.main()
