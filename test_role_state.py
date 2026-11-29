"""Service startup refuses the legacy shared authorization boundary."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from role_state import private_state_path


@unittest.skipUnless(os.name == 'posix', 'POSIX service permissions')
class RoleState(unittest.TestCase):
    def setUp(self):
        if os.geteuid() == 0:
            self.skipTest('service runs without root')
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.supervisor = self.root / 'supervisor' / 'operational.sqlite'
        self.research = self.root / 'research' / 'research.sqlite'
        for path in (self.supervisor, self.research):
            path.parent.mkdir(mode=0o700)
        env = patch.dict(os.environ, {
            'PAPER_DB': str(self.supervisor),
            'PHOENIX_SUPERVISOR_DB': str(self.supervisor),
            'PHOENIX_RESEARCH_DB': str(self.research),
        })
        env.start()
        self.addCleanup(env.stop)

    def test_research_ignores_legacy_shared_path(self):
        self.assertEqual(private_state_path('research'), self.research)
        self.assertEqual(private_state_path('supervise'), self.supervisor)
        self.assertEqual(private_state_path('preflight'), self.supervisor)
        del os.environ['PHOENIX_RESEARCH_DB']
        with self.assertRaises(ValueError):
            private_state_path('research')

    def test_shared_writable_state_refused(self):
        self.supervisor.parent.chmod(0o770)
        with self.assertRaises(ValueError):
            private_state_path('supervise')

    def test_sidecar_symlink_and_hardlink_refused(self):
        target = self.root / 'foreign.sqlite'
        target.touch(mode=0o600)
        wal = self.supervisor.with_name(self.supervisor.name + '-wal')
        wal.symlink_to(target)
        with self.assertRaises(ValueError):
            private_state_path('supervise')
        wal.unlink()
        os.link(target, self.supervisor)
        with self.assertRaises(ValueError):
            private_state_path('supervise')
