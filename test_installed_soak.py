from pathlib import Path
import unittest
from unittest.mock import patch

from installed_soak import CONFIGURATION, UNITS, check_configuration, qualify, sha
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

    def test_qualification_pins_config_bytes_and_explicitly_absent_files(self):
        revision = "a" * 40
        compatibility = f"/etc/phoenix/compatibility/{revision}.json"
        secret = Path(CONFIGURATION[1])
        values = {secret: b"fixture", Path(compatibility): b"schemas"}

        def read(path):
            if path not in values:
                raise FileNotFoundError(path)
            return values[path]

        settings = {"unit_sha256": {unit: sha(b"unit") for unit in UNITS},
                    "configuration_sha256": {name: sha(values[Path(name)]) if Path(name) in values else None
                                             for name in (*CONFIGURATION, compatibility)}}
        unit_properties = {"NeedDaemonReload": b"no\n", "ActiveState": b"active\n"}

        def systemctl(*args):
            return b"unit" if args[0] == "cat" else unit_properties[args[3]]

        with patch("installed_soak.systemctl", side_effect=systemctl), patch.object(Path, "read_bytes", read):
            check_configuration(settings, revision)
            unit_properties["NeedDaemonReload"] = b"yes\n"
            with self.assertRaisesRegex(ValueError, "requires a daemon reload"):
                check_configuration(settings, revision)
            unit_properties["NeedDaemonReload"] = b"no\n"
            unit_properties["ActiveState"] = b"inactive\n"
            with self.assertRaisesRegex(ValueError, "timer is inactive"):
                check_configuration(settings, revision)
            unit_properties["ActiveState"] = b"active\n"
            values[secret] = b"changed fixture"
            with self.assertRaisesRegex(ValueError, "configuration file changed"):
                check_configuration(settings, revision)
            values[secret] = b"fixture"
            values[Path(CONFIGURATION[2])] = b"newly enabled fixture"
            with self.assertRaisesRegex(ValueError, "configuration file changed"):
                check_configuration(settings, revision)
