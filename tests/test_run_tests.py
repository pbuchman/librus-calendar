"""Offline runner isolation applies before either group's discovery."""
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import run_tests


class OfflineRunnerTests(unittest.TestCase):
    def test_each_group_discovers_and_runs_with_a_separate_empty_home(self):
        homes = []
        ran = []

        def discover():
            home = Path.home()
            homes.append(home)
            self.assertTrue(home.is_dir())
            self.assertEqual(list(home.iterdir()), [])
            self.assertFalse(any(key.startswith('LIBRUS_') for key in os.environ))
            return [unittest.TestSuite([unittest.FunctionTestCase(lambda: run(0, home))]),
                    unittest.TestSuite([unittest.FunctionTestCase(lambda: run(1, home))])]

        def run(group, home):
            self.assertEqual(Path.home(), home)
            ran.append(group)

        with tempfile.TemporaryDirectory() as folder:
            parent_home = Path(folder)
            config = parent_home / '.config/librus-calendar/config.json'
            config.parent.mkdir(parents=True)
            config.write_text('{}')
            environment = {'HOME': folder, 'LIBRUS_CONFIG_FILE': str(config), 'LIBRUS_INSTANCE': 'fictional'}
            with (patch.dict(os.environ, environment, clear=True),
                  patch.object(run_tests, 'discover_groups', side_effect=discover), patch('sys.stderr', new=io.StringIO())):
                for group in range(2):
                    with patch('sys.argv', ['run_tests.py', '--group', str(group)]):
                        self.assertEqual(run_tests.main(), 0)
                    self.assertEqual(dict(os.environ), environment)
            self.assertTrue(config.exists())

        self.assertEqual(ran, [0, 1])
        self.assertEqual(len(set(homes)), 2)
        self.assertTrue(all(not home.exists() for home in homes))
