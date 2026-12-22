"""Exercise DEV release selection using temporary paths and simulated systemd."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import call, patch

from scripts import release_dev as release


class DevReleaseTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(release, 'writer_lock'))
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.base = Path(workspace.name)
        self.previous = self.base / 'releases' / ('a' * 40)
        self.target = self.base / 'releases' / ('b' * 40)
        for directory in (self.previous, self.target):
            interpreter = directory / '.venv/bin/python'
            interpreter.parent.mkdir(parents=True)
            interpreter.touch()
        self.current = self.base / 'current'
        self.current.symlink_to(self.previous)
        lstat = Path.lstat

        def root_owned(path):
            original = list(lstat(path))
            original[4] = 0  # Synthetic root ownership, preserving actual file type and mode.
            return os.stat_result(original)

        lstat_patch = patch.object(Path, 'lstat', root_owned)
        lstat_patch.start()
        self.addCleanup(lstat_patch.stop)
        self.triggers = {
            release.TRIGGERS[0]: {'ActiveState': 'active', 'UnitFileState': 'enabled'},
            release.TRIGGERS[1]: {'ActiveState': 'inactive', 'UnitFileState': 'disabled'},
        }
        systemctl_patch = patch.object(release, 'systemctl', side_effect=self.manage)
        self.systemctl = systemctl_patch.start()
        self.addCleanup(systemctl_patch.stop)

    def manage(self, action, *names):
        if action in {'start', 'stop'}:
            for name in names:
                self.triggers[name]['ActiveState'] = 'active' if action == 'start' else 'inactive'
        else:
            self.assertEqual((action, *names), ('restart', release.WEB))

    def status(self):
        return {name: state.copy() for name, state in self.triggers.items()}

    def test_selects_target_only_after_worker_finishes_and_restores_active_timer_only(self):
        before = self.status()

        def wait_until_idle():
            self.assertEqual(release.current_release(self.base), self.previous)
            self.assertEqual(set(state['ActiveState'] for state in self.triggers.values()), {'inactive'})

        def verify(base, target):
            self.assertEqual(release.current_release(base), target)

        with patch.object(release, 'trigger_state', side_effect=self.status), \
             patch.object(release, 'wait_worker', side_effect=wait_until_idle), \
             patch.object(release, 'verify_web', side_effect=verify):
            release.activate(self.base, self.previous, self.target)

        self.assertEqual(release.current_release(self.base), self.target)
        self.assertEqual(self.status(), before)
        self.assertEqual(self.systemctl.call_args_list, [
            call('stop', *release.TRIGGERS), call('restart', release.WEB), call('start', release.TRIGGERS[0]),
        ])

    def test_worker_timeout_keeps_current_and_restores_triggers_without_stopping_worker(self):
        before = self.status()
        with patch.object(release, 'trigger_state', side_effect=self.status), \
             patch.object(release, 'wait_worker', side_effect=release.ReleaseError('worker timeout')), \
             patch.object(release, 'verify_web') as probe:
            with self.assertRaisesRegex(release.ReleaseError, 'worker timeout'):
                release.activate(self.base, self.previous, self.target)

        self.assertEqual(release.current_release(self.base), self.previous)
        self.assertEqual(self.status(), before)
        probe.assert_not_called()
        self.assertEqual(self.systemctl.call_args_list, [
            call('stop', *release.TRIGGERS), call('start', release.TRIGGERS[0]),
        ])

    def test_failed_post_switch_web_probe_leaves_sync_paused(self):
        with patch.object(release, 'trigger_state', side_effect=self.status), \
             patch.object(release, 'wait_worker'), \
             patch.object(release, 'verify_web', side_effect=release.ReleaseError('web failure')):
            with self.assertRaisesRegex(release.ReleaseError, 'web failure.*triggers remain stopped'):
                release.activate(self.base, self.previous, self.target)

        self.assertEqual(release.current_release(self.base), self.target)
        self.assertEqual(set(state['ActiveState'] for state in self.triggers.values()), {'inactive'})
        self.assertEqual(self.systemctl.call_args_list, [
            call('stop', *release.TRIGGERS), call('restart', release.WEB),
        ])

    def test_retries_only_the_trigger_that_failed_to_start(self):
        timer, path = release.TRIGGERS
        self.triggers[path]['ActiveState'] = 'active'
        before = self.status()
        path_attempts = []

        def partial_start(action, *names):
            if (action, names) == ('start', (path,)) and not path_attempts:
                path_attempts.append(path)
                raise release.ReleaseError('temporary trigger start failure')
            self.manage(action, *names)

        self.systemctl.side_effect = partial_start
        with patch.object(release, 'trigger_state', side_effect=self.status), \
             patch.object(release, 'wait_worker'), patch.object(release, 'verify_web'):
            release.activate(self.base, self.previous, self.target)

        self.assertEqual(release.current_release(self.base), self.target)
        self.assertEqual(self.status(), before)
        self.assertEqual(self.systemctl.call_args_list, [
            call('stop', *release.TRIGGERS), call('restart', release.WEB),
            call('start', timer), call('start', path), call('start', path),
        ])

    def test_refuses_current_pointing_outside_or_via_symlink_release(self):
        self.current.unlink()
        self.current.symlink_to(self.base / ('c' * 40))
        with self.assertRaises(release.ReleaseError):
            release.current_release(self.base)
        symlink = self.base / 'releases' / ('c' * 40)
        symlink.symlink_to(self.previous)
        self.current.unlink()
        self.current.symlink_to(symlink)
        with self.assertRaises(release.ReleaseError):
            release.current_release(self.base)

    def test_waits_for_pending_job_as_well_as_activating_worker(self):
        series = [{'ActiveState': 'inactive', 'Job': '124'}, {'ActiveState': 'activating', 'Job': '124'},
                  {'ActiveState': 'inactive', 'Job': '0'}]
        with patch.object(release, 'unit', side_effect=series) as state, patch.object(release.time, 'sleep'):
            release.wait_worker()
        self.assertEqual(state.call_count, 3)


if __name__ == '__main__':
    unittest.main()
