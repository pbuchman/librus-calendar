"""Release decisions use synthetic GitHub responses and isolated targets."""
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

from scripts import ci_artifact, deploy, release

SHA = 'a' * 40


class ReleaseTests(unittest.TestCase):
    def test_only_exact_successful_unexpired_pr_attempt_replaces_main_tests(self):
        run = dict(id=19, head_sha=SHA, event='pull_request', run_attempt=2,
                   head_repository={'full_name': ci_artifact.REPO}, conclusion='success')
        item = dict(name=f'wheel-{SHA}-2', expired=False, digest='sha256:' + 'b' * 64)

        def lookup(candidate=run, artifact=item):
            request = Mock(side_effect=[json.dumps({'workflow_runs': [candidate]}),
                                        json.dumps({'artifacts': [artifact]})])
            return ci_artifact.find(SHA, request=request, pr_only=True)

        self.assertEqual(lookup(), item)
        self.assertIsNone(ci_artifact.find(SHA, request=lambda _: json.dumps({'workflow_runs': [run]})))
        main = {**run, 'event': 'push', 'head_branch': 'main', 'id': 20}
        request = Mock(side_effect=[json.dumps({'workflow_runs': [main, run]}),
                                    json.dumps({'artifacts': []}), json.dumps({'artifacts': [item]})])
        self.assertEqual(ci_artifact.find(SHA, request=request), item)
        for change in (dict(head_sha='c' * 40), dict(head_repository=None), dict(event='push'),
                       dict(conclusion='failure'), dict(run_attempt=3)):
            self.assertIsNone(lookup({**run, **change}))
        for change in (dict(expired=True), dict(digest=None), dict(name='other')):
            self.assertIsNone(lookup(artifact={**item, **change}))

    def test_download_checks_digest_before_writing(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, 'w') as archive:
            archive.writestr('librus_calendar-0.1.0-py3-none-any.whl', b'sample')
        item = dict(id=13, digest='sha256:' + hashlib.sha256(data.getvalue()).hexdigest())
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):
                ci_artifact.download(item, folder, request=lambda _: b'changed')
            self.assertFalse(list(Path(folder).iterdir()))
            wheel = ci_artifact.download(item, folder, request=lambda _: data.getvalue())
            self.assertEqual(wheel.read_bytes(), b'sample')

    def test_targets_and_promotion(self):
        calls = []
        with patch.object(deploy, 'source_sha'), patch.object(ci_artifact, 'find', return_value={'id': 7}), \
                patch.object(ci_artifact, 'download', return_value=Path('fixture.whl')) as download, \
                patch.object(release.subprocess, 'run', side_effect=lambda *a, **k: calls.append('dev')) as dev, \
                patch.object(release, 'production', side_effect=lambda *a: calls.append('prod')):
            for targets in (['dev'], ['prod'], ['dev', 'prod']):
                calls.clear()
                download.reset_mock()
                release.deliver(targets, SHA, '.', False)
                self.assertEqual(calls, targets)
                download.assert_called_once()
            calls.clear()
            release.deliver(['dev', 'prod'], SHA, '.', True)
            dev.side_effect = deploy.DeploymentError('DEV failed')
            with self.assertRaises(deploy.DeploymentError):
                release.deliver(['dev', 'prod'], SHA, '.', False)
            self.assertEqual(calls, [])

    def test_waits_for_prod_writer_and_fresh_monitor_without_reactivating(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with patch.object(deploy, 'release_path', return_value=root), \
                    patch.object(deploy, 'safe_path'), patch.object(deploy, 'source_sha'), \
                    patch.object(deploy, 'digest', return_value='same'), \
                    patch.object(deploy, 'validate_release', return_value=root), \
                    patch.object(deploy, 'service_state', return_value={'ActiveState': 'active'}), \
                    patch.object(deploy, 'activate', side_effect=[deploy.WriterBusy(), root]) as activate, \
                    patch.object(deploy, 'verify', side_effect=[deploy.DeploymentError(), root]) as verify, \
                    patch.object(deploy, 'command') as command, patch.object(release.time, 'sleep'):
                release.production(SHA, Path('fixture.whl'))
                self.assertEqual(activate.call_count, 2)
                self.assertEqual(verify.call_count, 2)
                self.assertEqual([c.args[0][-1] for c in command.call_args_list],
                                 ['librus-sync.timer', 'librus-monitor.service', 'librus-monitor.service'])
