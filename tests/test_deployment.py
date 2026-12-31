"""Deployment uses synthetic homes/repos, packaged artifacts and fake systemd only."""
from pathlib import Path
import json
import os
import py_compile
import shutil
import shlex
import sqlite3
import subprocess
import sys
import tempfile
import tomllib
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile
from app.sync import sync_lock
from scripts import deploy

ROOT = Path(__file__).resolve().parents[1]
SHA = 'a' * 40


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.release = deploy.release_path(self.home, SHA)
        deploy.private_mkdir(self.release)
        self.copy_deploy(self.release)
        self.units = self.home / '.config/systemd/user'
        self.config = self.home / '.config/librus-calendar'

    def copy_deploy(self, release):
        target = release / 'deploy'
        shutil.copytree(ROOT / 'deploy', target, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        target.chmod(0o700)
        for path in target.rglob('*'):
            if path.is_dir():
                path.chmod(0o700)

    def packaged_release(self, sha, resources, *, declared=False):
        """Install a fictional wheel into a real isolated interpreter, without pip/network."""
        release = deploy.release_path(self.home, sha)
        deploy.private_mkdir(release)
        if not (release / 'deploy').exists():
            self.copy_deploy(release)
        subprocess.run([sys.executable, '-m', 'venv', '--without-pip', str(release / '.venv')],
                       check=True, capture_output=True, umask=0o077)
        app = next((release / '.venv/lib').glob('python*/site-packages')) / 'app'
        deploy.private_mkdir(app)
        for name in ('__init__.py', 'web.py', 'codex_runtime.py', 'monitoring.py'):
            (app / name).write_text('import sys; assert sys.flags.isolated == 1\n')
        if 'schemas/agenda_plan.json' in resources:
            (app / 'agenda.py').write_text('import sys; assert sys.flags.isolated == 1\n')
        for name in resources:
            path = app / name
            deploy.private_mkdir(path.parent)
            path.write_text('fictional packaged resource\n')
        wheel = release / 'artifacts/librus_calendar-0.0.0-py3-none-any.whl'
        deploy.private_mkdir(wheel.parent)
        with zipfile.ZipFile(wheel, 'w') as archive:
            for path in app.rglob('*'):
                if path.is_file():
                    archive.write(path, 'app/' + path.relative_to(app).as_posix())
        artifacts = {path.relative_to(release).as_posix(): deploy.digest(path)
                     for folder in (release / 'deploy', wheel.parent, app)
                     for path in folder.rglob('*') if path.is_file()}
        manifest = {'sha': sha, 'checks': ['offline_tests', 'source_privacy', 'package_probe'],
                    'artifacts': artifacts, 'backup_policy': 'disabled'}
        if declared:
            manifest['resources'] = sorted(resources)
        (release / 'release.json').write_text(json.dumps(manifest))
        return release, app, manifest

    def test_release_includes_agenda_assets(self):
        required_files = {'static/agenda.js', 'static/review-position.js', 'static/style.css',
                          'schemas/agenda_plan.json', 'schemas/agenda_internal.json'}
        required_files.update('templates/' + p.name for p in (ROOT / 'app/templates').glob('*.html'))
        release, app, manifest = self.packaged_release(SHA, deploy.RESOURCES, declared=True)
        self.assertTrue(required_files <= set(manifest['resources']), required_files - set(manifest['resources']))
        self.assertEqual(deploy.validate_release(self.home, SHA), release)
        for missing in ('static/agenda.js', 'static/review-position.js',
                        'templates/offer_group.html', 'templates/summary.html', 'schemas/agenda_internal.json'):
            with self.subTest(missing=missing):
                path = app / missing
                content = path.read_bytes()
                path.unlink()
                try:
                    with self.assertRaises(deploy.DeploymentError):
                        deploy.validate_release(self.home, SHA)
                finally:
                    path.write_bytes(content)

    def test_packaged_fixture_ignores_bytecode_under_group_writable_umask(self):
        checkout = self.home / 'checkout'
        shutil.copytree(ROOT / 'deploy', checkout / 'deploy')
        collector = checkout / 'deploy/netdata/librus.chart.py'
        previous = os.umask(0o002)
        try:
            cache = collector.parent / '__pycache__'
            cache.mkdir(exist_ok=True)
            cache.chmod(0o775)
            py_compile.compile(str(collector), doraise=True)
            with patch(f'{__name__}.ROOT', checkout):
                release, _, manifest = self.packaged_release('b' * 40, deploy.RESOURCES, declared=True)
            self.assertTrue(list(cache.glob('*.pyc')))
            self.assertFalse(list((release / 'deploy').rglob('__pycache__')))
            self.assertTrue(all('__pycache__' not in name for name in manifest['artifacts']))
            self.assertEqual(deploy.validate_release(self.home, release.name), release)
            self.assertTrue(all(path.stat().st_mode & 0o777 == 0o700
                                for path in (release, *release.rglob('*')) if path.is_dir()))
        finally:
            os.umask(previous)

    def test_upgrade_validates_real_legacy_current_package_against_its_own_resources(self):
        previous, old_app, old_manifest = self.packaged_release('b' * 40, ('templates/inbox.html', 'static/style.css', 'schemas/tool.json',
            'schemas/executor.md', 'schemas/agenda_plan.json', 'schemas/agenda_plan.md'))
        target, _, target_manifest = self.packaged_release(SHA, deploy.RESOURCES, declared=True)
        self.assertNotIn('resources', old_manifest)
        self.assertEqual(len(target_manifest['resources']), len(deploy.RESOURCES))
        self.assertFalse((old_app / deploy.RESOURCES[-1]).exists())
        deploy.install_units(self.home, previous)
        current = deploy.release_base(self.home) / 'current'
        current.symlink_to(Path('releases') / previous.name)
        self.assertEqual(deploy.current_release(self.home), previous)
        deploy.preflight_units(self.home, target)
        service_calls = []
        state_path = self.home / 'new.sqlite3'
        original_command = deploy.command

        def run(args, **kwargs):
            if args[0] == 'systemd-run':
                return None
            if args[0] == 'systemctl':
                service_calls.append(args)
                if args[2:4] == ['enable', '--now'] and 'librus-sync.timer' in args[4:]:
                    with sync_lock(state_path) as acquired:
                        self.assertTrue(acquired, 'A timer catch-up must be able to acquire the worker lock.')
            else:
                return original_command(args, **kwargs)

        with patch.object(deploy, 'preflight_runtime_config', return_value=SimpleNamespace(state_path=state_path)), \
             patch.object(deploy, 'preflight_effective_units'), \
             patch.object(deploy, 'service_state', return_value={'LoadState': 'not-found'}), \
             patch.object(deploy, 'command', side_effect=run):
            self.assertEqual(deploy.activate(self.home, SHA), target)
        self.assertEqual(deploy.current_release(self.home), target)
        self.assertEqual(service_calls[-1], ['systemctl', '--user', 'enable', '--now',
                                           'librus-web.service', 'librus-monitor.timer', 'librus-sync.timer'])
        self.assertFalse(list(self.home.rglob('*.sqlite3')))

    def test_corrupt_or_missing_legacy_resource_refuses_upgrade_before_service_commands(self):
        previous, app, manifest = self.packaged_release('b' * 40, ('templates/inbox.html', 'static/style.css', 'schemas/tool.json',
            'schemas/executor.md', 'schemas/agenda_plan.json', 'schemas/agenda_plan.md'))
        self.packaged_release(SHA, deploy.RESOURCES, declared=True)
        current = deploy.release_base(self.home) / 'current'
        current.symlink_to(Path('releases') / previous.name)
        resource = app / deploy.RESOURCES[0]
        content = resource.read_bytes()
        original_command = deploy.command
        service_calls = []

        def run(args, **kwargs):
            if args[0] == 'systemctl':
                service_calls.append(args)
            else:
                return original_command(args, **kwargs)

        for mutation in ('missing', 'tampered', 'symlink', 'rehashed-tamper'):
            with self.subTest(mutation=mutation):
                resource.unlink()
                if mutation in {'tampered', 'rehashed-tamper'}:
                    resource.write_text('altered fictional resource\n')
                elif mutation == 'symlink':
                    resource.symlink_to(app / deploy.RESOURCES[1])
                invalid = json.loads(json.dumps(manifest))
                if mutation == 'rehashed-tamper':
                    invalid['artifacts'][resource.relative_to(previous).as_posix()] = deploy.digest(resource)
                (previous / 'release.json').write_text(json.dumps(invalid))
                with patch.object(deploy, 'command', side_effect=run), \
                     self.assertRaises(deploy.DeploymentError):
                    deploy.activate(self.home, SHA)
                self.assertEqual(current.resolve(), previous)
                self.assertEqual(service_calls, [])
                resource.unlink(missing_ok=True)
                resource.write_bytes(content)

    def test_new_package_probe_prepare_reuse_and_activation_require_current_resources(self):
        # A self-consistent old-style wheel is valid as an old release, but cannot
        # pass the strict probe used when preparing a new target from this source.
        release, _, _ = self.packaged_release(SHA, deploy.RESOURCES[:-1], declared=True)
        self.assertEqual(deploy.validate_release(self.home, SHA), release)
        with self.assertRaises(deploy.DeploymentError):
            deploy.package_probe(release)
        with patch.object(deploy, 'source_sha'), self.assertRaises(deploy.DeploymentError):
            deploy.prepare(ROOT, self.home, SHA)
        with patch.object(deploy, 'preflight_units') as preflight, \
             self.assertRaises(deploy.DeploymentError):
            deploy.activate(self.home, SHA)
        preflight.assert_not_called()

    def test_release_contract_rejects_malformed_or_unbound_manifest(self):
        release, _, manifest = self.packaged_release(SHA, deploy.RESOURCES, declared=True)
        path = release / 'release.json'
        app_name = next(name for name in manifest['artifacts'] if name.endswith('/app/__init__.py'))
        resource_name = next(name for name in manifest['artifacts'] if name.endswith('/' + deploy.RESOURCES[0]))
        wheel_name = next(name for name in manifest['artifacts'] if name.endswith('.whl'))
        cases = [[], {'artifacts': []}, {'artifacts': {}}, {'resources': None},
                 {'resources': []}, {'resources': [*manifest['resources'], manifest['resources'][0]]},
                 {'resources': ['../outside']}, {'resources': ['/outside']},
                 {'resources': ['schemas//analysis.json']}, {'resources': ['schemas\\analysis.json']}]
        for name in ('../outside', '/outside', 'deploy/../outside', 'deploy//outside', './outside', ''):
            cases.append({'artifacts': {**manifest['artifacts'], name: '0' * 64}})
        for missing in (app_name, resource_name, wheel_name):
            cases.append({'artifacts': {name: value for name, value in manifest['artifacts'].items()
                                        if name != missing}})
        cases.append({'artifacts': {**manifest['artifacts'], app_name: 'not-a-sha256'}})
        for index, changes in enumerate(cases):
            with self.subTest(case=index):
                invalid = changes if isinstance(changes, list) else {**manifest, **changes}
                path.write_text(json.dumps(invalid))
                with patch.object(deploy, 'package_probe') as probe, \
                     self.assertRaisesRegex(deploy.DeploymentError, 'manifest or artifact'):
                    deploy.validate_release(self.home, SHA)
                probe.assert_not_called()
        path.write_text(json.dumps(manifest))
        self.assertEqual(deploy.validate_release(self.home, SHA), release)

    def test_release_contract_rejects_malformed_wheel_and_ambiguous_package_paths(self):
        release, _, manifest = self.packaged_release(SHA, deploy.RESOURCES)
        path = release / 'release.json'
        wheel_name = next(name for name in manifest['artifacts'] if name.endswith('.whl'))
        wheel = release / wheel_name
        original = wheel.read_bytes()
        app_name = next(name for name in manifest['artifacts'] if name.endswith('/app/__init__.py'))
        for mutation in ('not-zip', 'unsafe-member', 'second-wheel', 'second-app-root'):
            with self.subTest(mutation=mutation):
                invalid = json.loads(json.dumps(manifest))
                if mutation == 'not-zip':
                    wheel.write_bytes(b'fictional non-wheel')
                elif mutation == 'unsafe-member':
                    with zipfile.ZipFile(wheel, 'a') as archive:
                        archive.writestr('../outside', 'fictional')
                else:
                    extra = ('artifacts/librus_calendar-0.0.1-py3-none-any.whl'
                             if mutation == 'second-wheel'
                             else '.venv/lib/python0.1/site-packages/app/__init__.py')
                    target = release / extra
                    deploy.private_mkdir(target.parent)
                    shutil.copyfile(wheel if mutation == 'second-wheel' else release / app_name, target)
                    invalid['artifacts'][extra] = deploy.digest(target)
                invalid['artifacts'][wheel_name] = deploy.digest(wheel)
                path.write_text(json.dumps(invalid))
                with patch.object(deploy, 'package_probe') as probe, \
                     self.assertRaisesRegex(deploy.DeploymentError, 'manifest or artifact'):
                    deploy.validate_release(self.home, SHA)
                probe.assert_not_called()
                wheel.write_bytes(original)

    def test_repeat_unit_install_preserves_secrets_and_never_starts_or_backs_up(self):
        deploy.private_mkdir(self.config)
        private = self.config / 'web.env'
        private.write_text('SYNTHETIC=retained-value\n')
        private.chmod(0o600)
        with patch.object(deploy, 'command') as command:
            deploy.install_units(self.home, self.release)
            deploy.install_units(self.home, self.release)
        command.assert_not_called()
        self.assertEqual(private.read_text(), 'SYNTHETIC=retained-value\n')
        self.assertEqual(set(p.name for p in self.units.iterdir()), set(deploy.UNITS))
        self.assertFalse(list(self.home.rglob('*.sqlite3')))
        for name in deploy.UNITS:
            self.assertEqual((self.units / name).stat().st_mode & 0o777, 0o600)

    def test_private_installation_parents_are_secure_under_group_writable_umask(self):
        previous = os.umask(0o002)
        try:
            deploy.install_units(self.home, self.release)
            path = self.home / 'fresh/.local/lib/librus-calendar/releases'
            deploy.private_mkdir(path)
        finally:
            os.umask(previous)
        for parent in (self.home / '.config', self.home / '.config/systemd', self.units,
                       self.config, self.home / 'fresh/.local', path.parent, path):
            self.assertEqual(parent.stat().st_mode & 0o777, 0o700)

    def test_all_service_interpreters_ignore_inherited_pythonpath(self):
        injected = self.home / 'injected-checkout'
        injected.mkdir()
        for name in ('librus-web.service', 'librus-sync.service', 'librus-monitor.service'):
            text = (ROOT / 'deploy' / name).read_text()
            start = next(line.removeprefix('ExecStart=') for line in text.splitlines()
                         if line.startswith('ExecStart='))
            args = shlex.split(start)
            module_index = args.index('-m')
            # Exercise the exact interpreter options deployed by each service.
            probe = subprocess.run([sys.executable, *args[1:module_index], '-c',
                'import sys; assert sys.flags.isolated == 1; '
                f'assert {str(injected)!r} not in sys.path'], cwd=injected,
                env={**os.environ, 'PYTHONPATH': str(injected)}, text=True, capture_output=True)
            self.assertEqual(probe.returncode, 0, name + ': ' + probe.stderr)

    def test_web_service_uses_private_runtime_directory_without_private_tmp_namespace(self):
        deploy.install_units(self.home, self.release)
        unit = (self.units / 'librus-web.service').read_text().splitlines()
        self.assertIn('RuntimeDirectory=librus-calendar-web', unit)
        self.assertIn('RuntimeDirectoryMode=0700', unit)
        self.assertIn('Environment=TMPDIR=%t/librus-calendar-web', unit)
        self.assertFalse(any(line.startswith('PrivateTmp=') for line in unit))

    def test_preflight_all_units_and_config_before_any_install_write(self):
        for kind in ('unit', 'config', 'directory'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as temp:
                home = Path(temp)
                units = home / '.config/systemd/user'
                deploy.private_mkdir(units)
                if kind == 'unit':
                    (units / 'librus-monitor.timer').write_text('Unrelated admin unit')
                elif kind == 'config':
                    config = home / '.config/librus-calendar'
                    deploy.private_mkdir(config)
                    (config / 'credentials.json').symlink_to(home / 'missing')
                else:
                    shutil.rmtree(units)
                    units.symlink_to(home / 'missing')
                with self.assertRaises(deploy.DeploymentError):
                    deploy.install_units(home, self.release)
                self.assertFalse((units / 'librus-web.service').exists())

    def test_legacy_replacement_requires_explicit_activation_and_exact_known_units(self):
        deploy.private_mkdir(self.units)
        for name in deploy.UNITS + deploy.BACKUP_UNITS:
            text = (self.release / 'deploy/legacy' / name).read_text().replace('%h/librus-calendar', '%h/librus-poc')
            (self.units / name).write_text(text)
        with self.assertRaises(deploy.DeploymentError):
            deploy.install_units(self.home, self.release)
        with self.assertRaises(deploy.DeploymentError):
            deploy.install_units(self.home, self.release, migrate=True)
        deploy.install_units(self.home, self.release, migrate=True, activation=True)
        for name in deploy.BACKUP_UNITS:
            self.assertFalse((self.units / name).exists())
        target = self.units / 'librus-sync.service'
        target.write_text(target.read_text() + 'ExecStartPost=/bin/false\n')
        with self.assertRaises(deploy.DeploymentError):
            deploy.preflight_units(self.home, self.release, migrate=True)

    def test_activation_prepares_all_checks_before_stop_and_sets_packaged_current(self):
        calls = []
        with patch.object(deploy, 'validate_release', return_value=self.release) as validation, \
             patch.object(deploy, 'package_probe'), \
             patch.object(deploy, 'preflight_effective_units'), \
             patch.object(deploy, 'check_manager_environment') as manager, \
             patch.object(deploy, 'preflight_runtime_config', return_value=SimpleNamespace(state_path=self.home/'new.sqlite3')), \
             patch.object(deploy, 'service_state', return_value={'LoadState': 'loaded', 'ActiveState': 'inactive'}), \
             patch.object(deploy, 'command', side_effect=lambda args, **kw: calls.append(args)):
            deploy.activate(self.home, SHA)
        self.assertTrue(validation.called)
        self.assertEqual(manager.call_count, 2)
        self.assertEqual(calls[0][2], 'stop')
        self.assertEqual((deploy.release_base(self.home) / 'current').resolve(), self.release)
        self.assertEqual(calls[-1][2:4], ['enable', '--now'])
        self.assertNotIn('librus-backup.timer', str(calls))

    def test_running_sync_worker_prevents_switch_and_is_never_killed(self):
        calls = []
        def state(unit):
            return {'LoadState': 'loaded', 'ActiveState': 'activating' if unit.endswith('.service') else 'active'}
        with patch.object(deploy, 'validate_release', return_value=self.release), \
             patch.object(deploy, 'package_probe'), \
             patch.object(deploy, 'preflight_effective_units'), \
             patch.object(deploy, 'check_manager_environment'), \
             patch.object(deploy, 'preflight_runtime_config', return_value=SimpleNamespace(state_path=self.home/'new.sqlite3')), \
             patch.object(deploy, 'service_state', side_effect=state), \
             patch.object(deploy, 'command', side_effect=lambda args, **kw: calls.append(args)):
            with self.assertRaisesRegex(deploy.DeploymentError, 'worker still running'):
                deploy.activate(self.home, SHA)
        self.assertEqual(calls, [['systemctl', '--user', 'stop', 'librus-sync.timer']])
        self.assertFalse((deploy.release_base(self.home) / 'current').exists())
        self.assertFalse(self.units.exists())

    def test_fresh_activation_handles_missing_units_without_stop_errors(self):
        calls = []
        with patch.object(deploy, 'validate_release', return_value=self.release), \
             patch.object(deploy, 'package_probe'), \
             patch.object(deploy, 'preflight_runtime_config', return_value=SimpleNamespace(state_path=self.home/'new.sqlite3')), \
             patch.object(deploy, 'service_state', return_value={'LoadState': 'not-found'}), \
             patch.object(deploy, 'command', side_effect=lambda args, **kw: calls.append(args)):
            deploy.activate(self.home, SHA, no_sync=True)
        self.assertFalse(any('stop' in call for call in calls))
        self.assertEqual(calls[-1], ['systemctl', '--user', 'enable', '--now',
                                    'librus-web.service', 'librus-monitor.timer'])

    def test_failed_preflight_never_stops_live_services(self):
        deploy.private_mkdir(self.units)
        (self.units / 'librus-web.service').write_text('unrelated')
        with patch.object(deploy, 'validate_release', return_value=self.release), \
             patch.object(deploy, 'package_probe'), \
             patch.object(deploy, 'command') as command:
            with self.assertRaises(deploy.DeploymentError):
                deploy.activate(self.home, SHA)
        command.assert_not_called()

    def test_dropin_override_refused_before_service_commands(self):
        dropins = self.units / 'librus-web.service.d'
        deploy.private_mkdir(dropins)
        (dropins / 'override.conf').write_text('[Service]\nExecStart=/bin/false\n')
        with patch.object(deploy, 'validate_release', return_value=self.release), \
             patch.object(deploy, 'package_probe'), \
             patch.object(deploy, 'command') as command:
            with self.assertRaisesRegex(deploy.DeploymentError, 'drop-ins'):
                deploy.activate(self.home, SHA)
        command.assert_not_called()

    def test_systemd_effective_override_or_foreign_unit_refused(self):
        base = {'LoadState': 'loaded', 'FragmentPath': str(self.units / 'librus-web.service')}
        for changes in ({'DropInPaths': '/etc/systemd/user/override.conf'},
                        {'FragmentPath': '/etc/systemd/user/librus-web.service'}):
            with patch.object(deploy, 'service_state', return_value={**base, **changes}), \
                 self.assertRaises(deploy.DeploymentError):
                deploy.preflight_effective_units(self.home)

    def test_monitor_must_follow_configured_private_state_and_policy(self):
        deploy.private_mkdir(self.config)
        config = json.loads((ROOT / 'deploy/config.json.example').read_text())
        config['state_path'] = str(self.home / 'new-state.sqlite3')
        path = self.config / 'config.json'
        path.write_text(json.dumps(config))
        path.chmod(0o600)
        shutil.copyfile(ROOT / 'deploy/web.env.example', self.config / 'web.env')
        monitor = self.config / 'monitor.env'
        monitor.write_text((ROOT / 'deploy/monitor.env.example').read_text())
        with self.assertRaisesRegex(deploy.DeploymentError, 'matching state'):
            deploy.preflight_runtime_config(self.home)
        monitor.write_text(monitor.read_text() + 'LIBRUS_STATE_PATH=' + config['state_path'] + '\n')
        for legacy in ('codex_binary', 'calendar_connector'):
            config[legacy] = ''
        path.write_text(json.dumps(config))
        self.assertEqual(deploy.preflight_runtime_config(self.home).state_path, Path(config['state_path']))
        web = self.config / 'web.env'
        original = web.read_text()
        web.write_text(original + '\nLIBRUS_CONFIG_FILE=/different/config.json\n')
        with self.assertRaisesRegex(deploy.DeploymentError, 'override'):
            deploy.preflight_runtime_config(self.home)
        web.write_text(original)
        path.write_text(json.dumps(dict(config, state_path='relative.sqlite3')))
        with self.assertRaisesRegex(deploy.DeploymentError, 'absolute'):
            deploy.preflight_runtime_config(self.home)
        path.write_text(json.dumps(config))
        path.write_text(json.dumps(dict(config, calendar_id='', calendar_owner='owner@example.test')))
        with self.assertRaises(deploy.DeploymentError):
            deploy.preflight_runtime_config(self.home)
        path.write_text(json.dumps(dict(config, calendar_id='', calendar_owner='')))
        self.assertFalse(deploy.preflight_runtime_config(self.home).calendar_id)
        path.write_text(json.dumps(config))
        monitor.write_text(monitor.read_text().replace('LIBRUS_BACKUP_ENABLED=0', 'LIBRUS_BACKUP_ENABLED=1'))
        with self.assertRaisesRegex(deploy.DeploymentError, 'backup policy'):
            deploy.preflight_runtime_config(self.home)

    def test_manager_probe_refuses_inherited_overrides_without_showing_values(self):
        with patch.object(deploy, 'command') as command:
            deploy.check_manager_environment(self.home)
        args = command.call_args.args[0]
        self.assertEqual(args[0], 'systemd-run')
        for change, expected in (({}, 0), ({'LIBRUS_CONFIG_FILE': '/wrong'}, 1), ({'HOME': '/other'}, 1)):
            result = subprocess.run(args[args.index('/usr/bin/python3'):],
                env={'HOME': str(self.home), **change}, capture_output=True)
            self.assertEqual(result.returncode, expected)
            self.assertEqual(result.stdout + result.stderr, b'')

    def test_existing_state_protects_calendar_binding_and_staged_handoff(self):
        state = self.home / 'state.sqlite3'
        config = SimpleNamespace(state_path=state, calendar_id='calendar@example.test',
                                 calendar_owner='owner@example.test')
        with sqlite3.connect(state) as db:
            db.executescript('CREATE TABLE settings (key, value); '
                             'CREATE TABLE operations (status); CREATE TABLE metadata_refresh (status);')
            db.executemany('INSERT INTO settings VALUES (?,?)', (
                ('calendar_binding', config.calendar_id), ('calendar_owner_binding', config.calendar_owner),
                ('google_grant_binding_v1', '{}'), ('writes_paused', 'true'),
            ))
            db.execute("INSERT INTO metadata_refresh VALUES ('unknown')")
        db.close()
        state.chmod(0o600)
        before = state.read_bytes()
        deploy.check_handoff(config, no_sync=False)
        with self.assertRaisesRegex(deploy.DeploymentError, 'Settle both direct journals'):
            deploy.check_handoff(config, no_sync=True)
        config.calendar_id = 'other@example.test'
        with self.assertRaisesRegex(deploy.DeploymentError, 'different Calendar'):
            deploy.check_handoff(config, no_sync=False)
        self.assertEqual(state.read_bytes(), before)

    def test_source_requires_clean_exact_sha_reachable_origin_main(self):
        repo = self.home / 'repo'
        repo.mkdir()
        def git(*args):
            return subprocess.run(['git', '-C', str(repo), *args], check=True,
                text=True, capture_output=True).stdout.strip()
        git('init', '-b', 'main')
        git('config', 'user.name', 'Synthetic Test')
        git('config', 'user.email', 'synthetic@example.test')
        (repo / 'tracked.txt').write_text('first')
        git('add', '.')
        git('commit', '-m', 'Synthetic source')
        sha = git('rev-parse', 'HEAD')
        with self.assertRaises(deploy.DeploymentError):
            deploy.source_sha(repo, sha)
        git('update-ref', 'refs/remotes/origin/main', sha)
        self.assertEqual(deploy.source_sha(repo, sha), sha)
        git('commit', '--allow-empty', '-m', 'Unmerged extension')
        branch = git('rev-parse', 'HEAD')
        with self.assertRaises(deploy.DeploymentError):
            deploy.source_sha(repo, branch)
        git('commit', '--allow-empty', '-m', 'Upstream move')
        git('update-ref', 'refs/remotes/origin/main', git('rev-parse', 'HEAD'))
        git('switch', '--detach', branch)
        self.assertEqual(deploy.source_sha(repo, branch), branch)
        release, _, _ = self.packaged_release(branch, deploy.RESOURCES, declared=True)
        prepared = subprocess.run(
            [sys.executable, str(ROOT / 'scripts/deploy.py'), '--source', str(repo),
             'prepare', '--sha', branch],
            env={**os.environ, 'HOME': str(self.home)}, cwd=self.home, text=True, capture_output=True,
        )
        self.assertEqual(prepared.returncode, 0, prepared.stderr)
        self.assertEqual(prepared.stdout.strip(), 'prepare complete: ' + release.name)
        self.assertFalse((deploy.release_base(self.home) / 'current').exists())
        self.assertFalse((self.home / '.config').exists())
        git('switch', '--detach', sha)
        for invalid in ('main', sha[:12], 'b' * 40):
            with self.assertRaises(deploy.DeploymentError):
                deploy.source_sha(repo, invalid)
        (repo / 'untracked.txt').write_text('changes')
        with self.assertRaises(deploy.DeploymentError):
            deploy.source_sha(repo, sha)
        (repo / 'untracked.txt').unlink()
        (repo / 'tracked.txt').write_text('dirty')
        with self.assertRaises(deploy.DeploymentError):
            deploy.source_sha(repo, sha)

    def test_prepare_checks_source_before_writes_or_service_calls(self):
        with patch.object(deploy, 'source_sha', side_effect=deploy.DeploymentError('dirty')), \
             patch.object(deploy, 'command') as command:
            with self.assertRaises(deploy.DeploymentError):
                deploy.prepare(ROOT, self.home, SHA)
        command.assert_not_called()

    def test_package_wheel_import_and_resources_outside_source_checkout(self):
        # Build/install without a network or production HOME. Wheel metadata itself declares pins.
        source = self.home / 'source'
        source.mkdir()
        shutil.copytree(ROOT / 'app', source / 'app', ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copy2(ROOT / 'pyproject.toml', source / 'pyproject.toml')
        wheels = self.home / 'wheels'
        built = subprocess.run([sys.executable, '-m', 'pip', 'wheel', '--no-build-isolation',
            '--no-deps', '--wheel-dir', str(wheels), str(source)], cwd=self.home,
            text=True, capture_output=True)
        self.assertEqual(built.returncode, 0, built.stderr)
        version = tomllib.loads((source / 'pyproject.toml').read_text(encoding='utf-8'))['project']['version']
        wheel, = wheels.glob('*.whl')
        self.assertEqual(wheel.name, f'librus_calendar-{version}-py3-none-any.whl')
        with zipfile.ZipFile(wheel) as package:
            metadata = f'librus_calendar-{version}.dist-info/METADATA'
            self.assertIn(f'Version: {version}', package.read(metadata).decode().splitlines())
            self.assertFalse(any(path.startswith(('local_eval/', 'tests/', 'scripts/')) for path in package.namelist()))
            for name in deploy.RESOURCES:
                self.assertEqual(package.read(f'app/{name}'), (source / 'app' / name).read_bytes(), name)
        target = self.release / '.venv/lib/python3.12/site-packages'
        installed = subprocess.run([sys.executable, '-m', 'pip', 'install', '--no-deps',
            '--target', str(target), str(wheel)], cwd=self.home,
            text=True, capture_output=True)
        self.assertEqual(installed.returncode, 0, installed.stderr)
        shutil.rmtree(source)
        code = ('import sys; from pathlib import Path; '
                f'sys.path.insert(0,{str(target)!r}); import app; '
                'p=Path(app.__file__).parent; '
                f'assert p.is_relative_to(Path({str(target)!r})); '
                f'assert all((p/n).is_file() for n in {deploy.RESOURCES!r})')
        probe = subprocess.run([sys.executable, '-I', '-c', code], cwd=self.home,
                               text=True, capture_output=True)
        self.assertEqual(probe.returncode, 0, probe.stderr)
        artifact = self.release / 'artifacts' / wheel.name
        deploy.private_mkdir(artifact.parent)
        shutil.copyfile(wheel, artifact)
        artifacts = {path.relative_to(self.release).as_posix(): deploy.digest(path)
                     for path in (target / 'app').rglob('*')
                     if path.is_file() and '__pycache__' not in path.parts}
        artifacts[artifact.relative_to(self.release).as_posix()] = deploy.digest(artifact)
        app, resources = deploy.package_contract(self.release, {'artifacts': artifacts})
        self.assertEqual(app, target / 'app')
        self.assertTrue(set(deploy.RESOURCES).issubset(resources))


if __name__ == '__main__':
    unittest.main()
