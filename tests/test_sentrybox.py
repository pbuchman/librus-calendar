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
import requests
from urllib3.exceptions import ReadTimeoutError

from app.cli import main
from app.google_oauth import CalendarPanel, GoogleOAuthError
from app.sentrybox import SAFE_CODES, load_reporter
from app.runtime_contract import RuntimeFailure
from app.sync import sync_lock
from app.web import create_app
from scripts.run_tests import isolated_test_environment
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
        self.assertEqual((info['type'], info['value']), ('RuntimeError', panel['title']))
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

    @isolated_test_environment()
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
        self.assertEqual(event['tags'], {'component': 'sync', 'code': 'missing_private_file', 'stage': 'credentials',
                                         'status': 'failed', 'impact': 'librus_login'})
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

    @isolated_test_environment()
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
        self.assertEqual(event['tags'], {'component': 'sync', 'code': 'agenda_collection_incomplete', 'stage': 'fetch',
                                         'status': 'partial', 'impact': 'none'})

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

    def test_every_code_reaches_the_wire_with_guidance_and_stable_grouping(self):
        reporter = self.enable()
        for code in sorted(SAFE_CODES):
            with self.subTest(code=code):
                reporter.capture('sync', code, stage='worker')
                event = self.event(self.requests[-1])
                self.assertNotEqual(event['title'], code)
                self.assertNotEqual(event['message'], event['title'])
                self.assertIn('SYNC / worker', event['message'])
                fingerprint = ['librus-calendar', 'sync', code, 'worker']
                if code == 'login_failed':
                    fingerprint += ['unknown', 'unexpected_failure']
                self.assertEqual(event['fingerprint'], fingerprint)

    def test_calendar_timeout_tags_are_bounded_and_do_not_change_grouping(self):
        reporter = self.enable()
        code = 'calendar_transport_unavailable'
        for phase, retry_phase, outcome in [('headers', 'body', 'failed'), (PRIVATE, PRIVATE, PRIVATE)]:
            reporter.observe_sync_failure(RuntimeFailure(code, sentry_facts={
                'calendar_operation': 'read_event', 'calendar_cause': 'timeout',
                'calendar_timeout_phase': phase, 'calendar_retry_timeout_phase': retry_phase,
                'calendar_retry_outcome': outcome}))
            reporter.capture_sync({'status': 'partial', 'error_code': code}, stage='analysis')
        failed, invalid = map(self.event, self.requests)
        self.assertEqual(failed['fingerprint'], ['librus-calendar', 'sync', code, 'analysis'])
        self.assertEqual(failed['fingerprint'], invalid['fingerprint'])
        self.assertEqual(failed['tags']['calendar_timeout_phase'], 'headers')
        self.assertEqual(failed['tags']['calendar_retry_timeout_phase'], 'body')
        self.assertEqual(failed['tags']['calendar_retry_outcome'], 'failed')
        self.assertNotIn('calendar_retry_outcome', invalid['tags'])

    def test_budget_facts_are_filtered_and_do_not_fragment_issues(self):
        reporter = self.enable()
        code = 'planner_budget_exhausted'
        for used in (300_000, 400_000):
            reporter.observe_sync_failure(RuntimeFailure(code, sentry_facts={
                'budget_scope': 'day', 'budget_unit': 'microusd', 'budget_used': used,
                'budget_limit': 500_000, 'budget_requested': 250_000, 'budget_reset': 'next_utc_day',
                'provider_reason': PRIVATE, 'learner_present': PRIVATE, 'http_status': PRIVATE, PRIVATE: PRIVATE}))
            reporter.capture_sync({'status': 'partial', 'error_code': code, 'calendar_writes': 0,
                                   'state': {'operations_unknown': 1}}, stage='analysis', impact={'planner'})
        first, second = map(self.event, self.requests)
        self.assertIn('Budget remaining: USD 0.200000', first['message'])
        self.assertIn('Budget remaining: USD 0.100000', second['message'])
        self.assertIn('Verify the Calendar outcome', first['message'])
        self.assertEqual(first['fingerprint'], second['fingerprint'])
        self.assertEqual(first['tags']['budget_scope'], 'day')

    def test_login_classification_and_collection_evidence_survive_without_payloads(self):
        from app.source_incidents import classified
        reporter = self.enable()
        reporter.observe_sync_failure(classified(ValueError(PRIVATE), 'json_decode_failed', actual=PRIVATE))
        reporter.capture_sync({'status': 'failed', 'error_code': 'login_failed'}, stage='login')
        reporter.capture_sync({'status': 'partial', 'error_code': 'agenda_collection_incomplete',
                               'calendar_writes': 2, 'agenda': {'model_calls': 1, 'plan_id': PRIVATE}},
                              stage='analysis', collection={
                                  'coverage': {'school_event': {'complete': 11, 'partial': 2, 'skipped': 0,
                                                                'list_complete': True}},
                                  'gaps': [{'kind': 'school_event', 'source_id': PRIVATE, 'code': PRIVATE,
                                            'blocking': True}]})
        login, partial = map(self.event, self.requests)
        self.assertIn('json decode failed', login['title'])
        self.assertNotIn('exception', partial)
        self.assertIn('School event: complete=11', partial['message'])
        self.assertIn('Gaps blocking: 1', partial['message'])
        self.assertIn('Confirmed calendar writes: 2', partial['message'])

    @isolated_test_environment()
    def test_real_sync_groups_login_timeouts_by_operation_and_transport(self):
        from test_source_incidents import response

        self.enable()
        config = replace(TEST_CONFIG, state_path=self.directory / 'state.sqlite3')
        entry = response(headers={'Location': '/fictional-authorize?token=' + PRIVATE}, status_code=302)
        bootstrap = response()
        attempts = (
            ((requests.ReadTimeout(PRIVATE),), requests.ConnectTimeout, 'login_entry', 'connect_timeout', 'GET'),
            ((requests.ConnectTimeout(PRIVATE),), requests.ReadTimeout, 'login_entry', 'read_timeout', 'GET'),
            ((entry, bootstrap), requests.ConnectTimeout, 'login_submit', 'connect_timeout', 'POST'),
            ((ConnectionResetError(PRIVATE),), requests.ConnectTimeout, 'login_entry', 'connect_timeout', 'GET'),
        )
        events = []
        for index, (preceding, error_type, operation, cause, method) in enumerate(attempts):
            with (
                self.subTest(operation=operation, cause=cause),
                patch('requests.Session') as session,
                patch('app.librus_client.sleep') as delay,
                patch('app.instance.build_runtime', return_value=object()),
                patch('app.librus_client.load_credentials', return_value={'login': PRIVATE, 'password': PRIVATE}),
                patch('app.sentrybox._release', return_value=str(index) * 40),
                patch.dict('os.environ', {'LIBRUS_INSTANCE': 'production'}),
                redirect_stdout(io.StringIO()) as output,
            ):
                request = session.return_value.request
                request.side_effect = [*preceding, error_type(f'{PRIVATE}-{index}')]
                self.assertEqual(main(['--config', str(self.directory / 'config.json'), 'sync'], config=config), 1)
                result = json.loads(output.getvalue())
                self.assertNotIn(PRIVATE, output.getvalue())
                self.assertEqual((result['status'], result['error_code']), ('failed', 'login_failed'))
                self.assertEqual(request.call_count, len(preceding) + 1)
                self.assertEqual(request.call_args.args[0], method)
                if operation == 'login_entry':
                    delay.assert_called_once_with(2)
                else:
                    delay.assert_not_called()
                self.assertEqual(len(self.requests), index + 1)
                event = self.event(self.requests[-1])
                events.append(event)
                self.assertEqual(event['tags'], {'component': 'sync', 'code': 'login_failed', 'stage': 'login',
                                                 'status': 'failed', 'impact': 'librus_login', 'reason': 'timeout',
                                                 'login_operation': operation, 'transport_cause': cause})
                self.assertEqual(event['fingerprint'], ['librus-calendar', 'sync', 'login_failed', 'login',
                                                        operation, cause])
                self.assertEqual(event['extra'], {'request_id': result['run_id']})
        self.assertEqual(len({tuple(event['fingerprint']) for event in events}), 3)
        self.assertEqual(len({event['extra']['request_id'] for event in events}), 4)

    def test_login_grouping_uses_bounded_reason_and_falls_back_for_missing_operation(self):
        from app.source_incidents import classified

        reporter = self.enable()
        result = {'status': 'failed', 'error_code': 'login_failed'}
        base = ['librus-calendar', 'sync', 'login_failed', 'login']
        for reason in ('login_target_missing', 'json_decode_failed'):
            error = classified(ValueError(PRIVATE), reason, actual=PRIVATE, transport_cause='connect_timeout')
            error._login_operation = 'login_submit'
            reporter.observe_sync_failure(error)
            reporter.capture_sync(result, stage='login')
            event = self.event(self.requests[-1])
            self.assertEqual(event['fingerprint'], [*base, 'login_submit', reason])
            self.assertEqual(event['tags']['login_operation'], 'login_submit')
            self.assertNotIn('transport_cause', event['tags'])

        for invalid_operation in (None, 'message_list', PRIVATE, [PRIVATE]):
            with self.subTest(operation=invalid_operation):
                error = requests.ReadTimeout(PRIVATE)
                error._login_operation = invalid_operation
                reporter.observe_sync_failure(error)
                reporter.capture_sync(result, stage='login')
                event = self.event(self.requests[-1])
                self.assertEqual(event['fingerprint'], [*base, 'unknown', 'read_timeout'])
                self.assertNotIn('login_operation', event['tags'])

        error = classified(ValueError(PRIVATE), PRIVATE, transport_cause=PRIVATE)
        error._login_operation = PRIVATE
        reporter.observe_sync_failure(error)
        reporter.capture_sync(result, stage='login')
        event = self.event(self.requests[-1])
        self.assertEqual(event['fingerprint'], [*base, 'unknown', 'unexpected_failure'])
        self.assertFalse({'login_operation', 'transport_cause', 'reason'} & event['tags'].keys())

    def test_login_read_timeout_group_ignores_request_exception_wrapper(self):
        reporter = self.enable()
        result = {'status': 'failed', 'error_code': 'login_failed'}
        failures = (
            (requests.ReadTimeout(PRIVATE), 'timeout'),
            (requests.ConnectionError(ReadTimeoutError(None, '/' + PRIVATE, PRIVATE)), 'connection_failure'),
        )
        for error, reason in failures:
            error._login_operation = 'login_entry'
            reporter.observe_sync_failure(error)
            reporter.capture_sync(result, stage='login')
            event = self.event(self.requests[-1])
            self.assertEqual(event['tags']['reason'], reason)
            self.assertEqual(event['tags']['transport_cause'], 'read_timeout')
        direct, wrapped = map(self.event, self.requests)
        self.assertEqual(direct['fingerprint'], wrapped['fingerprint'])

    def test_login_facts_are_scoped_to_sync_login_reports(self):
        reporter = self.enable()
        error = requests.ReadTimeout(PRIVATE)
        error._login_operation = 'login_entry'
        reporter.observe_sync_failure(error)
        reporter.capture_sync({'status': 'failed', 'error_code': 'fetch_failed'}, stage='fetch')
        reporter.capture('web', 'login_failed', stage='request', error=error)
        fetch, web = map(self.event, self.requests)
        self.assertEqual(fetch['fingerprint'], ['librus-calendar', 'sync', 'fetch_failed', 'fetch'])
        self.assertEqual(web['fingerprint'], ['librus-calendar', 'web', 'login_failed', 'request'])
        for event in (fetch, web):
            self.assertEqual(event['tags']['reason'], 'timeout')
            self.assertFalse({'login_operation', 'transport_cause'} & event['tags'].keys())

    def test_calendar_rejection_reaches_reporter_through_sync_without_changing_journal_result(self):
        from app.core import AppStore
        from app.google_calendar import GoogleCalendarWriter
        from app.sync import SyncController
        from test_google_calendar import CALENDAR, OWNER as CALENDAR_OWNER, TOKEN, Wire, operation
        from test_sync import FakeClient, FakeRuntime, NOW

        wire = Wire()
        wire.on_write = lambda *_: (429, {'error': {'code': 429, 'message': PRIVATE}})
        writer = GoogleCalendarWriter(CALENDAR, CALENDAR_OWNER, lambda: TOKEN, transport=wire.send)
        runtime = FakeRuntime()
        runtime.execute = lambda _: writer.apply(operation())
        reporter = self.enable()
        store = AppStore(self.directory / 'state.sqlite3', config=TEST_CONFIG)
        self.addCleanup(store.close)
        store.set_writes_paused(False)
        controller = SyncController(store, FakeClient(count=1), runtime, failure_observer=reporter.observe_sync_failure)
        result = controller.run(current=NOW)
        self.assertEqual(result['error_code'], 'operations_pending')
        reporter.capture_sync(result, stage=controller.stage, impact=controller.impact, collection=controller.collection)
        event = self.event(self.requests[-1])
        self.assertEqual(event['tags']['http_status'], '429')
        self.assertEqual(event['tags']['calendar_operation'], 'create')
        self.assertEqual(event['tags']['code'], 'operation_failed')
        self.assertNotIn('exception', event)

    def test_provider_diagnostic_is_closed_and_does_not_replace_primary_failure(self):
        from app.responses_planner import _ResponseFailure
        reporter = self.enable()
        reporter.observe_sync_failure(TimeoutError(PRIVATE), stage='fetch')
        reporter.observe_sync_failure(_ResponseFailure('schema', 'required', schema_path=['items', '*', 'title']))
        reporter.capture_sync({'status': 'partial', 'error_code': 'planner_response_invalid'}, stage='analysis')
        event = self.event(self.requests[-1])
        self.assertIn('Schema path: items.*.title', event['message'])
        self.assertIn('Response check: required', event['message'])
        self.assertNotIn('timeout', event['message'])

    def test_multiple_failures_only_describe_the_selected_write(self):
        reporter = self.enable()
        reporter.observe_sync_failure(RuntimeFailure('calendar_write_rejected', sentry_facts={
            'http_status': 429, 'calendar_operation': 'create'}), stage='write')
        reporter.capture_sync({'status': 'partial', 'error_code': 'calendar_event_id_mismatch'}, stage='write')
        event = self.event(self.requests[-1])
        self.assertNotIn('http_status', event['tags'])
        self.assertNotIn('429', event['message'])
