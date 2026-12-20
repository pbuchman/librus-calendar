from contextlib import redirect_stdout
from dataclasses import replace
from functools import partial
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlunsplit

from fastapi.testclient import TestClient
import httpx

from app.cli import main
from app.google_oauth import CalendarPanel, GoogleOAuthError
from app.sentrybox import load_reporter
from app.sync import sync_lock
from app.web import create_app
from test_support import TEST_CONFIG
from test_web import FakeStore


OWNER = TEST_CONFIG.tailscale_owner
HOST = TEST_CONFIG.allowed_hosts[0]
ORIGIN = 'https://' + HOST
PRIVATE = 'PRIVATE-SYNTHETIC-VALUE'
RUN_ID = 'a' * 32


class SentryBoxTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name).resolve()
        self.settings = self.directory / 'sentrybox.json'
        self.requests = []
        self.response = httpx.Response(200)
        self.httpx_client = httpx.Client
        transport = httpx.MockTransport(self.receive)
        client = patch('app.sentrybox.httpx.Client', side_effect=partial(self.httpx_client, transport=transport))
        self.client_factory = client.start()
        self.addCleanup(client.stop)

    def receive(self, request):
        self.requests.append(request)
        if isinstance(self.response, Exception):
            raise self.response
        return self.response

    def enable(self):
        self.settings.write_text(json.dumps({'dsn': 'https://FictionalIngress@collector.example.test/1',
                                              'environment': 'staging'}))
        self.settings.chmod(0o600)
        return load_reporter(self.directory)

    def event(self, request):
        envelope, item, body = request.content.splitlines()
        event = json.loads(body)
        self.assertEqual(json.loads(envelope), {'event_id': event['event_id']})
        self.assertEqual(json.loads(item), {'type': 'event', 'length': len(body)})
        self.assertEqual(request.method, 'POST')
        self.assertEqual(str(request.url), 'https://collector.example.test/api/1/envelope/')
        self.assertEqual(request.headers['content-type'], 'application/x-sentry-envelope')
        self.assertEqual(request.headers['x-sentry-auth'], 'Sentry sentry_version=7, sentry_key=FictionalIngress')
        for value in (PRIVATE, OWNER, HOST, 'FictionalIngress', str(self.directory)):
            self.assertNotIn(value.encode(), request.content)
        return event

    def web(self, store=None, sync_request=lambda: None, **kwargs):
        app = create_app(store or FakeStore(), sync_request, config=TEST_CONFIG, **kwargs)
        return TestClient(app, base_url=ORIGIN, client=('127.0.0.1', 1234),
                          headers={'Tailscale-User-Login': OWNER}, raise_server_exceptions=False)

    def post(self, client, path, **fields):
        client.get('/')
        csrf = next(value for key, value in client.cookies.items() if key.startswith('__Host-librus_csrf'))
        return client.post(path, data={'csrf': csrf, **fields}, headers={'Origin': ORIGIN}, follow_redirects=False)

    def test_protected_config_missing_unsafe_and_invalid_do_not_connect(self):
        self.assertIsNone(load_reporter(self.directory))
        self.enable()
        self.settings.chmod(0o644)
        with self.assertLogs('app.sentrybox', level='WARNING') as logs:
            self.assertIsNone(load_reporter(self.directory))
            self.settings.chmod(0o600)
            for url in ('http://FictionalIngress@collector.example.test/1',
                        urlunsplit(('https', 'FictionalIngress:synthetic-password@collector.example.test', '/1', '', '')),
                        'https://FictionalIngress@collector.example.test/1?ignored=private'):
                self.settings.write_text(json.dumps({'dsn': url, 'environment': 'staging'}))
                self.assertIsNone(load_reporter(self.directory))
            self.settings.unlink()
            self.settings.symlink_to(self.directory / 'missing')
            self.assertIsNone(load_reporter(self.directory))
        self.assertTrue(all(log.endswith(':sentrybox_configuration_unavailable') for log in logs.output))
        self.client_factory.assert_not_called()

    def test_panel_and_api_send_one_event_without_request_data_and_keep_default_response(self):
        store = FakeStore()
        store.list_messages = Mock(side_effect=RuntimeError(PRIVATE))
        store.get_action = Mock(side_effect=RuntimeError(PRIVATE))
        client = self.web(store, sentrybox=self.enable())
        with patch('app.sentrybox._release', return_value='1' * 40):
            for path in ('/messages/', '/api/actions/', '/messages/'):
                response = client.get(path + PRIVATE + '?field=' + PRIVATE, headers={'Cookie': 'synthetic=' + PRIVATE})
                self.assertEqual((response.status_code, response.text), (500, 'Internal Server Error'))
        panel, api, panel_again = map(self.event, self.requests)
        self.assertEqual((panel['tags'], api['tags']), (
            {'component': 'web', 'code': 'unhandled_exception', 'stage': 'request', 'route': '/messages/{message_id}'},
            {'component': 'api', 'code': 'unhandled_exception', 'stage': 'request', 'route': '/api/actions/{action_id}'},
        ))
        self.assertEqual(panel['server_name'], 'librus-web')
        self.assertEqual(api['server_name'], 'librus-api')
        self.assertEqual(panel['environment'], 'staging')
        self.assertEqual(panel['release'], '1' * 40)
        self.assertEqual(panel['fingerprint'], panel_again['fingerprint'])
        self.assertNotEqual(panel['event_id'], panel_again['event_id'])
        info, = panel['exception']['values']
        self.assertEqual((info['type'], info['value']), ('RuntimeError', 'unhandled_exception'))
        for frame in info['stacktrace']['frames']:
            self.assertEqual(set(frame), {'filename', 'lineno', 'in_app'})
            self.assertEqual(frame['filename'], 'app/web.py')

    def test_web_expected_outcomes_and_demo_do_not_report(self):
        reporter = self.enable()
        with self.web(sentrybox=reporter) as client:
            self.assertEqual(client.get('/messages/missing').status_code, 404)
            self.assertEqual(client.get('/api/sources?limit=invalid').status_code, 422)
            self.assertEqual(client.post('/sync', data={'path': PRIVATE}).status_code, 403)
        store = FakeStore()
        store.status = Mock(side_effect=RuntimeError(PRIVATE))
        self.assertEqual(self.web(store, sentrybox=None).get('/api/status').status_code, 500)
        app = create_app(store, lambda: None, config=TEST_CONFIG, demo_mode=True, sentrybox=reporter)
        with TestClient(app, client=('127.0.0.1', 1234), raise_server_exceptions=False) as client:
            self.assertEqual(client.get('/api/status').status_code, 500)
        self.client_factory.assert_not_called()

    def test_sync_launch_error_does_not_redirect_or_retry_delivery(self):
        reporter = self.enable()
        client = self.web(sync_request=Mock(side_effect=OSError(PRIVATE)), sentrybox=reporter)
        self.response = httpx.Response(307, headers={'Location': 'https://redirect.example.test/private'})
        with self.assertLogs('app.sentrybox', level='WARNING') as logs:
            response = self.post(client, '/sync', form_field=PRIVATE)
        self.assertEqual(response.status_code, 503)
        self.assertIn('Nie udało się rozpocząć sprawdzania', response.json()['detail'])
        request, = self.requests
        self.assertEqual(self.event(request)['tags']['code'], 'sync_launch_failed')
        self.assertEqual(logs.output, ['WARNING:app.sentrybox:sentrybox_delivery_unavailable'])
        self.client_factory.assert_called_once_with(timeout=2, follow_redirects=False, trust_env=False)

    def test_oauth_only_persistence_failures_report_and_expected_redirects_survive(self):
        google = SimpleNamespace(host=HOST, settings=SimpleNamespace(tailnet_owner=OWNER),
                                 session_cookie='oauth-browser', panel=Mock(return_value=CalendarPanel('unconnected')),
                                 confirm=Mock())
        client = self.web(google_integration=google, trusted_serve=lambda request: True, sentrybox=self.enable())
        client.cookies.set(google.session_cookie, PRIVATE)
        for code, notice in [('google_binding_changed', 'google_failed'), ('google_confirmation_busy', 'google_busy'),
                             ('google_grant_not_saved', 'google_failed'), ('google_binding_commit_uncertain', 'google_failed')]:
            google.confirm.side_effect = GoogleOAuthError(code)
            result = self.post(client, '/integrations/google/confirm', confirmation=PRIVATE)
            self.assertEqual((result.status_code, result.headers['location']), (303, f'/?notice={notice}#google-calendar'))
        self.assertEqual([self.event(request)['tags']['stage'] for request in self.requests], ['grant_save', 'binding_commit'])

    def test_cli_reports_final_run_after_unlock_and_preserves_output_when_delivery_fails(self):
        self.enable()
        config = replace(TEST_CONFIG, state_path=self.directory / 'state.sqlite3')
        self.response = httpx.ConnectError(PRIVATE)
        lock_results = []

        def verify_unlocked(request):
            with sync_lock(config.state_path) as acquired:
                lock_results.append(acquired)
            return self.receive(request)

        transport = httpx.MockTransport(verify_unlocked)
        self.client_factory.side_effect = partial(self.httpx_client, transport=transport)
        with (patch('app.instance.build_runtime', return_value=object()),
              patch('app.librus_client.load_credentials', side_effect=FileNotFoundError(PRIVATE)),
              patch.dict('os.environ', {'LIBRUS_INSTANCE': 'production'}),
              redirect_stdout(io.StringIO()) as output, self.assertLogs('app.sentrybox', level='WARNING') as logs):
            self.assertEqual(main(['--config', str(self.directory / 'config.json'), 'sync'], config=config), 1)
        self.assertEqual(logs.output, ['WARNING:app.sentrybox:sentrybox_delivery_unavailable'])
        self.assertEqual(lock_results, [True])
        result = json.loads(output.getvalue())
        self.assertEqual((result['status'], result['error_code']), ('failed', 'missing_private_file'))
        self.assertNotIn(PRIVATE, output.getvalue())
        request, = self.requests
        event = self.event(request)
        self.assertEqual(event['tags'], {'component': 'sync', 'code': 'missing_private_file', 'stage': 'credentials'})
        self.assertEqual(event['extra'], {'request_id': result['run_id']})
        self.assertEqual(event['exception']['values'][0]['type'], 'FileNotFoundError')

    def test_startup_error_is_reported_only_for_ordinary_sync(self):
        self.enable()
        with (patch('app.instance.load_instance', side_effect=FileNotFoundError(PRIVATE)),
              patch.dict('os.environ', {'LIBRUS_INSTANCE': 'production'}), redirect_stdout(io.StringIO()) as output):
            for command in (['sync', '--dry-run'], ['status'], ['agenda-preview'], ['sync']):
                self.assertEqual(main(['--config', str(self.directory / 'config.json'), *command]), 2)
        with patch.dict('os.environ', {'LIBRUS_INSTANCE': 'demo'}), redirect_stdout(io.StringIO()):
            self.assertEqual(main(['--config', str(self.directory / 'config.json'), 'sync']), 2)
        self.assertNotIn(PRIVATE, output.getvalue())
        request, = self.requests
        event = self.event(request)
        self.assertEqual(event['tags']['stage'], 'configuration')
        self.assertNotIn('extra', event)

    def test_partial_message_collection_reports_even_with_discovery_backlog(self):
        self.enable()
        config = replace(TEST_CONFIG, state_path=self.directory / 'state.sqlite3')
        result = {'status': 'partial', 'error_code': 'discovery_incomplete', 'run_id': RUN_ID,
                  'state': {'collection': {'coverage': {'message': {'partial': 1}}}}}
        controller = SimpleNamespace(impact=set(), stage='discovery', run=Mock(return_value=result))
        with (patch('app.sync.SyncController', return_value=controller),
              patch.dict('os.environ', {'LIBRUS_INSTANCE': 'production'}), redirect_stdout(io.StringIO()) as output):
            self.assertEqual(main(['--config', str(self.directory / 'config.json'), 'sync'], config=config), 1)
        self.assertEqual(json.loads(output.getvalue())['error_code'], 'discovery_incomplete')
        request, = self.requests
        event = self.event(request)
        self.assertEqual(event['tags'], {'component': 'sync', 'code': 'agenda_collection_incomplete', 'stage': 'fetch'})

    def test_backlog_only_is_ignored_even_when_other_partials_are_reported(self):
        reporter = self.enable()
        for status in ('ok', 'already_running', 'paused', 'review', 'dry_run'):
            reporter.capture_sync({'status': status})
        for code in ('discovery_incomplete', 'messages_pending', 'operations_pending'):
            reporter.capture_sync({'status': 'partial', 'error_code': code})
        self.client_factory.assert_not_called()
        base = {'status': 'partial', 'error_code': 'operations_pending', 'run_id': RUN_ID}
        reporter.capture_sync(base, impacted=True)
        reporter.capture_sync({**base, 'state': {'operations_unknown': 1}}, stage='write')
        reporter.capture_sync({**base, 'analysis_failures': 1}, stage='write')
        reporter.capture_sync({**base, 'sources': {'status': 'partial'}}, stage='write')
        reporter.capture_sync({**base, 'fetch_failures': 1}, stage='write')
        reporter.capture_sync({**base, 'status': 'interrupted', 'error_code': 'sync_timeout'}, stage='analysis')
        reporter.capture_sync({**base, 'error_code': PRIVATE, 'run_id': PRIVATE}, stage='analysis')
        events = [self.event(request) for request in self.requests]
        self.assertEqual([event['tags']['code'] for event in events], ['operation_failed', 'operations_unknown',
                         'analysis_failed', 'agenda_collection_incomplete', 'fetch_failed', 'sync_timeout', 'operation_failed'])
        self.assertNotIn('extra', events[-1])
