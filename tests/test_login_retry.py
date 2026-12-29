"""Offline retry and transport evidence tests for the Librus sign-in sequence."""
from http.client import RemoteDisconnected
import json
from socket import gaierror
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import requests
from urllib3.exceptions import ProtocolError, ReadTimeoutError

from app.incidents import capture
from app.librus_client import LOGIN_URL, OAUTH_URL, LibrusClient, PocError


PRIVATE = 'fictional-login-canary'
BOOTSTRAP_URL = 'https://api.librus.pl/example-authorize'
OAUTH_REDIRECT_URL = 'https://synergia.librus.pl/example-authenticated'
OAUTH_FINISH_URL = 'https://synergia.librus.pl/example-finish'
MESSAGE_SESSION_URL = 'https://synergia.librus.pl/wiadomosci3'


def response(url, *, status=200, location=None, payload=None):
    reply = requests.Response()
    reply.url = url
    reply.status_code = status
    reply.headers['Content-Type'] = 'application/json' if payload is not None else 'text/html'
    if location is not None:
        reply.headers['Location'] = location
    reply._content = json.dumps(payload).encode() if payload is not None else b''
    return reply


def login_responses():
    return [
        response(LOGIN_URL, status=302, location=BOOTSTRAP_URL),
        response(BOOTSTRAP_URL),
        response(OAUTH_URL, payload={'goTo': OAUTH_REDIRECT_URL}),
        response(OAUTH_REDIRECT_URL, status=302, location=OAUTH_FINISH_URL),
        response(OAUTH_FINISH_URL),
        response(MESSAGE_SESSION_URL),
    ]


def session_fixture(responses):
    session = Mock()
    session.cookies = [
        SimpleNamespace(name='oauth_token', domain='synergia.librus.pl'),
        SimpleNamespace(name='example_session', domain='wiadomosci.librus.pl'),
    ]
    session.request.side_effect = responses
    return session


class LoginRetryTests(unittest.TestCase):
    def setUp(self):
        delay = patch('app.librus_client.sleep')
        self.delay = delay.start()
        self.addCleanup(delay.stop)
        self.incidents = []
        self.observations = []

    def recorded_login(self, session):
        with patch('requests.Session', return_value=session), capture(
                self.incidents.append, observation=self.observations.append):
            return LibrusClient(PRIVATE, PRIVATE)

    def test_transient_entry_failures_retry_before_post_once(self):
        for error, cause in (
            (requests.ConnectTimeout(PRIVATE), 'connect_timeout'),
            (requests.ConnectionError(ReadTimeoutError(None, LOGIN_URL, PRIVATE)), 'read_timeout'),
            (requests.ConnectionError(ProtocolError(PRIVATE, ConnectionResetError(PRIVATE))), 'connection_reset'),
            (requests.ConnectionError(ProtocolError(PRIVATE, RemoteDisconnected(PRIVATE))), 'peer_closed'),
            (requests.Timeout(PRIVATE), 'timeout'),
        ):
            with self.subTest(cause=cause):
                self.delay.reset_mock()
                self.observations.clear()
                session = session_fixture([error, *login_responses()])

                self.recorded_login(session)

                self.delay.assert_called_once_with(2)
                self.assertEqual([call.args for call in session.request.call_args_list], [
                    ('GET', LOGIN_URL), ('GET', LOGIN_URL), ('GET', BOOTSTRAP_URL),
                    ('POST', OAUTH_URL), ('GET', OAUTH_REDIRECT_URL),
                    ('GET', OAUTH_FINISH_URL), ('GET', MESSAGE_SESSION_URL),
                ])
                self.assertEqual(self.incidents, [])
                self.assertEqual(self.observations, [{
                    'domain': 'source', 'operation': 'login_entry', 'reason': 'retry_succeeded',
                    'decision': 'recovered', 'evidence': {'method': 'get', 'transport_cause': cause},
                }])

    def test_exhausted_retry_records_initial_and_final_causes_separately(self):
        final_error = requests.ConnectionError(ReadTimeoutError(None, LOGIN_URL, PRIVATE))
        session = session_fixture([requests.ConnectTimeout(PRIVATE), final_error])

        with self.assertRaises(requests.ConnectionError) as raised:
            self.recorded_login(session)

        self.assertIs(raised.exception, final_error)
        self.assertEqual(raised.exception._login_operation, 'login_entry')
        self.delay.assert_called_once_with(2)
        self.assertEqual([call.args for call in session.request.call_args_list], [('GET', LOGIN_URL)] * 2)
        self.assertEqual(self.incidents, [{
            'domain': 'source', 'operation': 'login_entry', 'reason': 'connection_failure',
            'decision': 'abort_login', 'evidence': {
                'method': 'get', 'redirect_hop': 0, 'transport_cause': 'read_timeout',
            },
        }])
        self.assertEqual(self.observations, [{
            'domain': 'source', 'operation': 'login_entry', 'reason': 'retry_failed',
            'decision': 'stopped', 'evidence': {'method': 'get', 'transport_cause': 'connect_timeout'},
        }])

    def test_later_stages_keep_transport_evidence_without_replaying_requests(self):
        for index, operation, method, hop in (
            (1, 'login_oauth_bootstrap', 'get', 0),
            (2, 'login_submit', 'post', 0),
            (4, 'login_oauth_redirect', 'get', 1),
            (5, 'login_message_session', 'get', 0),
        ):
            with self.subTest(operation=operation):
                self.incidents.clear()
                session = session_fixture([*login_responses()[:index], requests.ReadTimeout(PRIVATE)])

                with self.assertRaises(requests.ReadTimeout) as raised:
                    self.recorded_login(session)

                self.assertEqual(raised.exception._login_operation, operation)
                self.assertEqual(session.request.call_count, index + 1)
                self.assertEqual(self.incidents, [{
                    'domain': 'source', 'operation': operation, 'reason': 'timeout',
                    'decision': 'abort_login', 'evidence': {
                        'method': method, 'redirect_hop': hop, 'transport_cause': 'read_timeout',
                    },
                }])
                self.assertEqual(self.observations, [])

        self.delay.assert_not_called()

    def test_entry_rejections_do_not_retry(self):
        for first, error, calls, operation, reason, cause in (
            (requests.ConnectionError(gaierror(PRIVATE)), requests.ConnectionError, 1,
             'login_entry', 'connection_failure', 'dns'),
            (requests.exceptions.SSLError(PRIVATE), requests.exceptions.SSLError, 1,
             'login_entry', 'connection_failure', 'tls'),
            (response(LOGIN_URL, status=429), requests.HTTPError, 1, 'login_entry', 'http_failure', None),
            (response(LOGIN_URL), PocError, 1, 'login_entry', 'login_redirect_missing', None),
            (response(LOGIN_URL, status=302, location='https://example.invalid/' + PRIVATE),
             PocError, 1, 'login_oauth_bootstrap', 'unexpected_destination', None),
        ):
            with self.subTest(error=error, operation=operation, reason=reason, cause=cause):
                self.incidents.clear()
                session = session_fixture([first])

                with self.assertRaises(error):
                    self.recorded_login(session)

                self.assertEqual(session.request.call_count, calls)
                incident, = self.incidents
                self.assertEqual((incident['operation'], incident['reason']), (operation, reason))
                self.assertEqual(incident['evidence'].get('transport_cause'), cause)
                self.assertNotIn(PRIVATE, json.dumps(incident))
                self.assertEqual(self.observations, [])

        self.delay.assert_not_called()

    def test_rejected_headers_take_precedence_over_a_body_timeout(self):
        for status, error, reason in (
            (503, requests.HTTPError, 'http_failure'),
            (200, PocError, 'login_redirect_missing'),
        ):
            with self.subTest(status=status), requests.Session() as session:
                self.incidents.clear()
                reply = response(LOGIN_URL, status=status)
                reply._content = False  # Leave body consumption to requests.
                reply.raw = SimpleNamespace(
                    stream=Mock(side_effect=ReadTimeoutError(None, LOGIN_URL, PRIVATE)),
                    close=Mock(),
                )
                adapter = Mock(spec=requests.adapters.BaseAdapter)
                adapter.send.side_effect = [reply]
                session.trust_env = False
                session.mount('https://', adapter)

                with self.assertRaises(error):
                    self.recorded_login(session)

                adapter.send.assert_called_once()
                self.assertEqual(adapter.send.call_args.args[0].method, 'GET')
                incident, = self.incidents
                self.assertEqual((incident['operation'], incident['reason']), ('login_entry', reason))
                self.assertEqual(incident['evidence']['http_status'], status)
                self.assertNotIn('transport_cause', incident['evidence'])
                self.assertEqual(self.observations, [])

        self.delay.assert_not_called()

    def test_login_operation_is_available_without_local_capture(self):
        session = session_fixture(login_responses()[:2] + [requests.ReadTimeout(PRIVATE)])
        with patch('requests.Session', return_value=session):
            with self.assertRaises(requests.ReadTimeout) as raised:
                LibrusClient(PRIVATE, PRIVATE)

        self.assertEqual(raised.exception._login_operation, 'login_submit')
        self.delay.assert_not_called()
