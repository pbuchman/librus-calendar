"""Run the offline unittest suite in two independent Python processes."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
# These modules account for much of the elapsed time in CI. Keep their two
# groups fixed and balance the remaining discovery suites by test count.
SLOW_MODULE_GROUPS = {
    'test_failure_diagnostics': 0,
    'test_sync': 0,
    'test_agenda_integration': 1,
    'test_demo': 1,
    'test_holiday_batch_recovery': 1,
}


@contextmanager
def isolated_test_environment():
    """Keep default instance files and inherited overrides out of offline tests."""
    with tempfile.TemporaryDirectory(prefix='librus-offline-') as home:
        environment = {key: value for key, value in os.environ.items() if not key.startswith('LIBRUS_')}
        environment['HOME'] = home
        with patch.dict(os.environ, environment, clear=True):
            yield


class DiscoveryLoader(unittest.TestLoader):
    def __init__(self):
        super().__init__()
        self.module_names = {}

    def loadTestsFromModule(self, module, *, pattern=None):
        suite = super().loadTestsFromModule(module, pattern=pattern)
        self.module_names[id(suite)] = module.__name__
        return suite


def discover_groups():
    loader = DiscoveryLoader()
    discovery = loader.discover(str(ROOT / 'tests'))
    assignments = {}
    remaining = []
    for suite in discovery:
        module_name = loader.module_names.get(id(suite))
        if module_name in SLOW_MODULE_GROUPS:
            assignments[id(suite)] = SLOW_MODULE_GROUPS[module_name]
        else:
            remaining.append(suite)

    test_counts = [0, 0]
    for suite in sorted(remaining, key=lambda suite: -suite.countTestCases()):
        group = min(range(2), key=test_counts.__getitem__)
        assignments[id(suite)] = group
        test_counts[group] += suite.countTestCases()

    # Keep unittest's discovery order within each process, including any
    # loader-generated import errors and tests that are imported by other modules.
    return [unittest.TestSuite(suite for suite in discovery if assignments[id(suite)] == group)
            for group in range(2)]


def run_worker(group):
    return subprocess.run(
        [sys.executable, '-m', 'scripts.run_tests', '--group', str(group)],
        cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace',
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--group', type=int, choices=(0, 1), help='run a single test group')
    args = parser.parse_args()
    if args.group is not None:
        with isolated_test_environment():
            result = unittest.TextTestRunner(verbosity=2).run(discover_groups()[args.group])
        return int(not result.wasSuccessful())

    print('Running both unittest groups concurrently.', flush=True)
    exit_code = 0
    with ThreadPoolExecutor(max_workers=2) as workers:
        for group, result in enumerate(workers.map(run_worker, range(2)), start=1):
            print(f'\nUnittest group {group}/2', flush=True)
            print(result.stdout, end='', flush=True)
            if result.returncode:
                exit_code = 1
    return exit_code


if __name__ == '__main__':
    sys.exit(main())
