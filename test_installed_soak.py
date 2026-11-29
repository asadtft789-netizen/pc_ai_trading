from pathlib import Path
import unittest

from installed_soak import qualify
from integrated_soak import REQUIRED_SECONDS, run


class InstalledSoakEvidenceTests(unittest.TestCase):
    def test_elapsed_and_recovery_evidence_required(self):
        windows = {"supervisor": [300, 400]}
        observed = {"supervisor": 321}
        self.assertFalse(qualify(REQUIRED_SECONDS - 1, "snapshot", windows, observed))
        self.assertFalse(qualify(REQUIRED_SECONDS, None, windows, observed))
        self.assertFalse(qualify(REQUIRED_SECONDS, "snapshot", windows, {}))
        self.assertTrue(qualify(REQUIRED_SECONDS, "snapshot", windows, observed))

    def test_shared_component_runner_cannot_qualify(self):
        with self.assertRaisesRegex(ValueError, "only supports --smoke"):
            run(Path("/not-used"), "a" * 40, False)
