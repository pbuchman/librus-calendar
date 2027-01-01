"""Offline Librus retry checks with fictional inbox, learner and Calendar data."""
import json
from pathlib import Path
from socket import gaierror
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import requests
from urllib3.exceptions import ProtocolError, ReadTimeoutError

from app.core import AppStore
from app.incidents import capture, read_incident
from app.librus_client import DiscoveryParsingError, INBOX_URL, LibrusClient, PocError
from app.source_collectors import ORIGIN, SourceCollectionError, _read, collect_sources
from app.source_incidents import validate_event
from app.sync import SyncController
from test_agenda_integration import Calendar
from test_resilient_sync_flow import School, school_plan
from test_source_collectors import CURRENT, page
from test_support import TEST_CONFIG
from test_sync import FakeClient, FakeRuntime, NOW


PRIVATE = 'fictional-private-retry-canary'
ANNOUNCEMENT_URL = ORIGIN + '/ogloszenia'
CALENDAR_URL = ORIGIN + '/terminarz'


def response(url, *, status=200, payload=None, html=None):
    result = requests.Response()
    result.url, result.status_code = url, status
    result.headers['Content-Type'] = 'text/html' if html is not None else 'application/json'
    result._content = (html if html is not None else json.dumps(payload)).encode()
    if status == 302:
        result.headers['Location'] = '/loguj/' + PRIVATE
    return result


def reset():
    return requests.ConnectionError(ProtocolError(PRIVATE, ConnectionResetError(PRIVATE)))


def interrupted_body(reply, failure):
    def stream(*args, **kwargs):
        yield b'<html>'
        raise failure

    reply._content = False  # Leave body consumption to requests.
    reply.raw = SimpleNamespace(stream=stream, close=Mock())
    return reply


class Inbox(FakeClient, LibrusClient):
    messages = LibrusClient.messages

    def __init__(self, count):
        super().__init__(count=count)
        self.failures = {}
        self.session = Mock()
        self.session.request.side_effect = self.inbox_request

    def inbox_request(self, method, url, *, params, **kwargs):
        if (method, url) != ('GET', INBOX_URL):
            raise AssertionError('Unexpected operation on the inbox')
        number = params['page']
        self.pages.append(number)
        failures = self.failures.get(number, [])
        if failures:
            raise failures.pop(0)
        snippets, total = FakeClient.messages(self, **params)
        # The fixture records successful list calls itself; retain only the transport trace.
        self.pages.pop()
        return response(url, payload={'data': snippets, 'total': total})


class AnnouncementSchool(School):
    def __init__(self, *initial_outcomes):
        super().__init__()
        self.announcement_client = object.__new__(LibrusClient)
        self.announcement_request = Mock(side_effect=[
            *initial_outcomes, response(ANNOUNCEMENT_URL, html=self.announcements),
        ])
        self.announcement_client.session = SimpleNamespace(request=self.announcement_request)

    def read_source(self, path):
        if path == '/ogloszenia':
            return self.announcement_client.read_source(path)
        return self.follow(ORIGIN + path)


class RetryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'state.sqlite3'
        self.store = AppStore(self.path, config=TEST_CONFIG)
        self.addCleanup(self.store.close)
        self.store.set_writes_paused(False)
        sleeper = patch('app.librus_client.sleep')
        self.sleep = sleeper.start()
        self.addCleanup(sleeper.stop)

    def report(self, result):
        report = read_incident(self.path, run=result['run_id'])
        self.assertNotIn(PRIVATE, json.dumps(report))
        self.assertNotIn(PRIVATE, json.dumps(result['state']['sync_diagnostics']))
        return report

    def assert_retry(self, report, *, operation, cause, recovered, count=1):
        retries = [event for event in report['report']['events']
                   if event['domain'] == 'source' and event['operation'] == operation
                   and event['reason'] in ('retry_succeeded', 'retry_failed')]
        retry, = retries
        self.assertEqual((retry['kind'], retry['reason'], retry['decision'], retry['count']),
                         ('observation', 'retry_succeeded', 'recovered', count) if recovered else
                         ('observation', 'retry_failed', 'stopped', count))
        self.assertEqual(retry['evidence']['transport_cause'], cause)
        self.assertEqual(retry['evidence']['method'], 'get')
        return retry

    def assert_delays(self, count):
        self.assertEqual(self.sleep.call_count, count)
        for delay in self.sleep.call_args_list:
            self.assertGreaterEqual(delay.args[0], 2)
            self.assertLessEqual(delay.args[0], 5)

    def calendar_school(self, *calendar_outcomes):
        school = School()
        follow = school.follow
        outcomes = iter(calendar_outcomes)
        client = object.__new__(LibrusClient)
        client.session = requests.Session()
        client.session.trust_env = False
        self.addCleanup(client.session.close)

        def send(request, **kwargs):
            self.assertEqual((request.method, request.url), ('GET', CALENDAR_URL))
            outcome = next(outcomes, None)
            if isinstance(outcome, Exception):
                raise outcome
            if outcome is not None:
                return outcome
            return response(CALENDAR_URL, html=follow(CALENDAR_URL).text)

        adapter = Mock(spec=requests.adapters.BaseAdapter)
        adapter.send.side_effect = send
        client.session.mount('https://', adapter)

        def read(url):
            return client.read_source('/terminarz') if url == CALENDAR_URL else follow(url)

        school.follow = read
        return school, adapter.send

    def test_calendar_initial_recovers_from_a_truncated_response(self):
        first = interrupted_body(response(CALENDAR_URL, html=''),
                                 ProtocolError(PRIVATE, ConnectionResetError(PRIVATE)))
        school, calendar_get = self.calendar_school(first)

        result = SyncController(self.store, school, Calendar(school_plan)).run(current=CURRENT)

        self.assertEqual((result['status'], result.get('error_code')), ('ok', None))
        self.assertEqual(calendar_get.call_count, 3)  # Initial, retry, restore.
        self.assertEqual([int(post['miesiac']) for post in school.posts], [4, 5, 6, 7, 5])
        self.sleep.assert_called_once_with(2)
        report = self.report(result)
        self.assertEqual(report['collection']['open'], 0)
        for kind in ('school_event', 'substitution'):
            self.assertTrue(report['collection']['coverage'][kind]['list_complete'])
            self.assertEqual(report['collection']['coverage'][kind]['complete'], 1)
        retry = self.assert_retry(report, operation='calendar_initial', cause='connection_reset', recovered=True)
        self.assertEqual(retry['evidence']['step'], 'read_calendar')
        self.assertFalse(any(event['kind'] == 'incident' and event['operation'] == 'calendar_initial'
                             for event in report['report']['events']))

    def test_exhausted_calendar_initial_retry_keeps_two_blocking_gaps_and_final_cause(self):
        school, calendar_get = self.calendar_school(requests.ReadTimeout(PRIVATE), reset())

        result = SyncController(self.store, school, Calendar(school_plan)).run(current=CURRENT)

        self.assertEqual((result['status'], result['error_code']), ('partial', 'agenda_collection_incomplete'))
        self.assertEqual(calendar_get.call_count, 2)
        self.assertEqual(school.posts, [])
        self.sleep.assert_called_once_with(2)
        report = self.report(result)
        collection = report['collection']
        for kind in ('message', 'announcement'):
            self.assertTrue(collection['coverage'][kind]['list_complete'])
        for kind in ('school_event', 'substitution'):
            self.assertFalse(collection['coverage'][kind]['list_complete'])
        self.assertCountEqual([(gap['kind'], gap['scope'], gap['code'], gap['blocking'])
                               for gap in collection['gaps']],
                              [(kind, 'list', 'school_event_collection_failed', True)
                               for kind in ('school_event', 'substitution')])
        retry = self.assert_retry(report, operation='calendar_initial', cause='read_timeout', recovered=False)
        self.assertEqual(retry['evidence']['step'], 'read_calendar')
        incident, = [event for event in report['report']['events']
                     if event['kind'] == 'incident' and event['operation'] == 'calendar_initial']
        self.assertEqual((incident['reason'], incident['decision']), ('connection_failure', 'skip_kind'))
        self.assertEqual(incident['evidence']['transport_cause'], 'connection_reset')
        self.assertEqual(incident['evidence']['step'], 'read_calendar')

    def test_calendar_initial_preserves_rejection_when_the_response_body_is_interrupted(self):
        for reply, reason in (
            (response(CALENDAR_URL, status=503), 'http_failure'),
            (response(CALENDAR_URL, status=302), 'source_session_invalid'),
            (response(CALENDAR_URL + '?unexpected=' + PRIVATE), 'source_session_invalid'),
        ):
            with self.subTest(status=reply.status_code):
                first = interrupted_body(reply, ReadTimeoutError(None, CALENDAR_URL, PRIVATE))
                school, calendar_get = self.calendar_school(first)

                incidents, observations = [], []
                with capture(incidents.append, observation=observations.append):
                    result = collect_sources(school, current=CURRENT)

                self.assertEqual(result['status'], 'partial')
                calendar_get.assert_called_once()
                self.sleep.assert_not_called()
                first.raw.close.assert_called_once()
                self.assertEqual(observations, [])
                incident, = incidents
                self.assertEqual((incident['operation'], incident['reason']), ('calendar_initial', reason))
                self.assertEqual(incident['evidence']['http_status'], reply.status_code)
                self.assertNotIn('transport_cause', incident['evidence'])

    def test_calendar_initial_markup_failure_does_not_repeat_the_read(self):
        school, calendar_get = self.calendar_school(response(CALENDAR_URL, html=page(f'<p>{PRIVATE}</p>')))

        result = SyncController(self.store, school, Calendar(school_plan)).run(current=CURRENT)

        self.assertEqual((result['status'], result['error_code']), ('partial', 'agenda_collection_incomplete'))
        calendar_get.assert_called_once()
        self.sleep.assert_not_called()
        incident, = [event for event in self.report(result)['report']['events']
                     if event['operation'] == 'calendar_initial']
        self.assertEqual((incident['kind'], incident['reason']), ('incident', 'calendar_form_count'))

    def test_calendar_restore_get_does_not_retry_the_same_route(self):
        school, calendar_get = self.calendar_school(None, reset())

        result = SyncController(self.store, school, Calendar(school_plan)).run(current=CURRENT)

        self.assertEqual((result['status'], result['error_code']), ('partial', 'agenda_collection_incomplete'))
        self.assertEqual(calendar_get.call_count, 2)  # Initial, failed restore.
        self.assertEqual([int(post['miesiac']) for post in school.posts], [4, 5, 6, 7])
        self.sleep.assert_not_called()
        incident, = [event for event in self.report(result)['report']['events']
                     if event['operation'] == 'calendar_restore']
        self.assertEqual((incident['kind'], incident['reason']), ('incident', 'connection_failure'))
        self.assertEqual(incident['evidence']['step'], 'restore_view')

    def test_inbox_recovery_retains_page_parameters_and_writes_each_result_once(self):
        inbox = Inbox(count=11)
        runtime = FakeRuntime()
        for number in (1, 2):
            inbox.failures[number] = [requests.ConnectionError(ReadTimeoutError(None, INBOX_URL, PRIVATE))]

        result = SyncController(self.store, inbox, runtime, max_messages=20).run(current=NOW)

        self.assertEqual((result['status'], result['listed'], result['fetched']), ('ok', 11, 11))
        self.assertEqual(inbox.pages, [1, 1, 2, 2])
        self.assertEqual([call.kwargs['params'] for call in inbox.session.request.call_args_list],
                         [{'page': number, 'limit': 10} for number in (1, 1, 2, 2)])
        self.assertCountEqual(inbox.details, map(str, range(11)))
        self.assertCountEqual([operation['message_id'] for operation in runtime.executed], map(str, range(11)))
        self.assert_delays(2)
        report = self.report(result)
        self.assertEqual(report['collection']['open'], 0)
        self.assertTrue(report['collection']['coverage']['message']['list_complete'])
        self.assert_retry(report, operation='message_list', cause='read_timeout', recovered=True, count=2)
        self.assertFalse(any(event['kind'] == 'incident' and event['operation'] == 'message_list'
                             for event in report['report']['events']))

    def test_exhausted_inbox_retry_keeps_tail_cursor_and_records_blocking_gap(self):
        inbox = Inbox(count=11)
        runtime = FakeRuntime()
        controller = SyncController(self.store, inbox, runtime, max_messages=10)
        first = controller.run(current=NOW)
        self.assertEqual(first['fetched'], 10)
        cursor_keys = ('discovery_page', 'discovery_page_offset', 'discovery_page_prefix',
                       'discovery_preceding_page', 'discovery_initialized_at')
        prior = [self.store._setting(key) for key in cursor_keys]
        self.assertEqual(prior[:2], ['2', '0'])
        prior_writes = list(runtime.executed)
        inbox.pages.clear()
        inbox.failures[2] = [reset(), reset()]

        failed = controller.run(current=NOW)

        self.assertEqual((failed['status'], failed['error_code']), ('partial', 'discovery_connection_failed'))
        self.assertEqual(inbox.pages, [1, 2, 2])
        self.assert_delays(1)
        self.assertEqual([self.store._setting(key) for key in cursor_keys], prior)
        self.assertIsNone(self.store.get_message('10'))
        self.assertEqual(runtime.executed, prior_writes)
        report = self.report(failed)
        self.assertFalse(report['collection']['coverage']['message']['list_complete'])
        gap, = [gap for gap in report['collection']['gaps'] if gap['kind'] == 'message'
                and gap['code'] == 'discovery_connection_failed']
        self.assertTrue(gap['blocking'])
        self.assert_retry(report, operation='message_list', cause='connection_reset', recovered=False)
        incident, = [event for event in report['report']['events']
                     if event['kind'] == 'incident' and event['operation'] == 'message_list']
        self.assertEqual(incident['reason'], 'connection_failure')
        self.assertEqual(incident['evidence']['transport_cause'], 'connection_reset')

        recovered = controller.run(current=NOW)

        self.assertEqual(recovered['status'], 'ok')
        self.assertIsNotNone(self.store.get_message('10'))
        self.assertEqual([operation['message_id'] for operation in runtime.executed[len(prior_writes):]], ['10'])
        self.assertEqual(self.report(recovered)['collection']['open'], 0)
        self.assert_delays(1)

    def test_calendar_profile_reset_retries_get_without_replaying_month_posts(self):
        school = School()
        follow = school.follow
        reads = []

        def verify_learner(url):
            if url == ORIGIN + '/informacja' and school.month == 6:
                reads.append(url)
                if len(reads) == 1:
                    raise reset()
            return follow(url)

        school.follow = verify_learner
        result = SyncController(self.store, school, Calendar(school_plan)).run(current=CURRENT)

        self.assertEqual(result['status'], 'ok')
        self.assertEqual(len(reads), 2)
        self.assertEqual([int(post['miesiac']) for post in school.posts], [4, 5, 6, 7, 5])
        self.assert_delays(1)
        retry = self.assert_retry(self.report(result), operation='calendar_scan',
                                  cause='connection_reset', recovered=True)
        self.assertEqual(retry['evidence']['step'], 'verify_learner')

    def test_announcement_retry_collects_list_in_same_run(self):
        school = AnnouncementSchool(reset())
        result = SyncController(self.store, school, Calendar(school_plan)).run(current=CURRENT)

        self.assertEqual((result['status'], result.get('error_code')), ('ok', None))
        self.assertEqual([call.args for call in school.announcement_request.call_args_list],
                         [('GET', ANNOUNCEMENT_URL)] * 2)
        self.sleep.assert_called_once_with(2)
        report = self.report(result)
        self.assertEqual(report['collection']['open'], 0)
        self.assertTrue(report['collection']['coverage']['announcement']['list_complete'])
        self.assertEqual(report['collection']['coverage']['announcement']['complete'], 1)
        retry = self.assert_retry(report, operation='announcement', cause='connection_reset', recovered=True)
        self.assertEqual(retry['evidence']['step'], 'read_announcement')
        self.assertFalse(any(event['kind'] == 'incident' and event['operation'] == 'announcement'
                             for event in report['report']['events']))

    def test_exhausted_announcement_retry_keeps_blocking_list_gap_and_final_cause(self):
        school = AnnouncementSchool(reset(), requests.ReadTimeout(PRIVATE))
        result = SyncController(self.store, school, Calendar(school_plan)).run(current=CURRENT)

        self.assertEqual((result['status'], result['error_code']), ('partial', 'agenda_collection_incomplete'))
        self.assertEqual([call.args for call in school.announcement_request.call_args_list],
                         [('GET', ANNOUNCEMENT_URL)] * 2)
        self.sleep.assert_called_once_with(2)
        report = self.report(result)
        self.assertFalse(report['collection']['coverage']['announcement']['list_complete'])
        self.assertTrue(report['collection']['coverage']['school_event']['list_complete'])
        gap, = [gap for gap in report['collection']['gaps'] if gap['kind'] == 'announcement']
        self.assertEqual((gap['scope'], gap['code'], gap['blocking']),
                         ('list', 'announcement_collection_failed', True))
        retry = self.assert_retry(report, operation='announcement', cause='connection_reset', recovered=False)
        self.assertEqual(retry['evidence']['step'], 'read_announcement')
        incident, = [event for event in report['report']['events']
                     if event['kind'] == 'incident' and event['operation'] == 'announcement']
        self.assertEqual((incident['reason'], incident['decision']), ('timeout', 'skip_kind'))
        self.assertEqual(incident['evidence']['transport_cause'], 'read_timeout')
        self.assertEqual(incident['evidence']['step'], 'read_announcement')

    def test_announcement_markup_failure_does_not_repeat_the_read(self):
        school = AnnouncementSchool(response(ANNOUNCEMENT_URL, html=page(f'<p>{PRIVATE}</p>')))
        result = SyncController(self.store, school, Calendar(school_plan)).run(current=CURRENT)

        self.assertEqual((result['status'], result['error_code']), ('partial', 'agenda_collection_incomplete'))
        school.announcement_request.assert_called_once()
        self.sleep.assert_not_called()
        report = self.report(result)
        incident, = [event for event in report['report']['events'] if event['operation'] == 'announcement']
        self.assertEqual((incident['kind'], incident['reason']), ('incident', 'announcement_markup_invalid'))

    def test_inbox_retry_rejects_an_invalid_second_response_without_a_third_get(self):
        for invalid, reason, error_code in (
            (response(INBOX_URL, status=302), 'source_session_invalid', 'discovery_failed'),
            (response(INBOX_URL, html=PRIVATE), 'json_decode_failed', 'discovery_parsing_failed'),
        ):
            with self.subTest(reason=reason):
                inbox = Inbox(count=0)
                inbox.session.request.side_effect = [reset(), invalid]
                self.sleep.reset_mock()

                result = SyncController(self.store, inbox, FakeRuntime()).run(current=NOW)

                self.assertEqual((result['status'], result['error_code']), ('partial', error_code))
                self.assertEqual([call.args for call in inbox.session.request.call_args_list],
                                 [('GET', INBOX_URL)] * 2)
                self.assert_delays(1)
                report = self.report(result)
                self.assert_retry(report, operation='message_list', cause='connection_reset', recovered=False)
                incident, = [event for event in report['report']['events']
                             if event['kind'] == 'incident' and event['operation'] == 'message_list']
                self.assertEqual(incident['reason'], reason)

    def test_opted_in_reads_do_not_retry_nontransient_failures(self):
        for url in (INBOX_URL, ORIGIN + '/informacja', ANNOUNCEMENT_URL):
            client = object.__new__(LibrusClient)
            client.session = Mock()
            inbox = url == INBOX_URL
            read = client.messages if inbox else lambda: _read(client, url.removeprefix(ORIGIN))
            for name, failure, error in (
                ('unclassified connection', requests.ConnectionError('Connection reset ' + PRIVATE),
                 requests.ConnectionError),
                ('DNS', requests.ConnectionError(gaierror(PRIVATE)), requests.ConnectionError),
                ('TLS', requests.exceptions.SSLError(reset()), requests.exceptions.SSLError),
                ('proxy', requests.exceptions.ProxyError(reset()), requests.exceptions.ProxyError),
                ('HTTP 503', response(url, status=503), requests.HTTPError),
                ('redirect', response(url, status=302), PocError if inbox else SourceCollectionError),
            ):
                with self.subTest(url=url, failure=name):
                    client.session.request.reset_mock(side_effect=True, return_value=True)
                    client.session.request.side_effect = [failure]
                    with self.assertRaises(error):
                        read()
                    client.session.request.assert_called_once()

            if inbox:
                client.session.request.reset_mock(side_effect=True, return_value=True)
                client.session.request.return_value = response(url, html=PRIVATE)
                with self.assertRaises(DiscoveryParsingError):
                    read()
                client.session.request.assert_called_once()

        self.assert_delays(0)

    def test_transport_failures_do_not_replay_message_body_or_calendar_post(self):
        client = object.__new__(LibrusClient)
        client.session = Mock()
        client.session.request.side_effect = [reset(), reset()]
        with self.assertRaises(requests.ConnectionError):
            client.message('fictional')
        client.session.request.assert_called_once()

        school = School()
        request = school.request

        def select_month(method, url, *, data):
            observed = request(method, url, data=data)
            if int(data['miesiac']) == 6:
                raise reset()
            return observed

        school.request = select_month
        result = SyncController(self.store, school, Calendar(school_plan)).run(current=CURRENT)
        self.assertEqual(result['status'], 'partial')
        self.assertEqual([int(post['miesiac']) for post in school.posts], [4, 5, 6, 5])
        self.assert_delays(0)

    def test_rejected_response_is_not_retried_when_its_body_times_out(self):
        client = object.__new__(LibrusClient)
        for url, read, invalid_session in (
            (INBOX_URL, client.messages, PocError),
            (ORIGIN + '/informacja', lambda: _read(client, '/informacja'), SourceCollectionError),
            (ANNOUNCEMENT_URL, lambda: _read(client, '/ogloszenia'), SourceCollectionError),
        ):
            request_url = url + '?page=1&limit=10' if url == INBOX_URL else url
            rejections = [(response(url, status=302), invalid_session),
                          (response(url, status=503), requests.HTTPError)]
            if url != INBOX_URL:
                rejections.append((response(url + '?unexpected=' + PRIVATE), invalid_session))
            for reply, error in rejections:
                with self.subTest(url=url, status=reply.status_code), requests.Session() as session:
                    reply._content = False  # Leave body consumption to requests.
                    reply.raw = SimpleNamespace(
                        stream=Mock(side_effect=ReadTimeoutError(None, url, PRIVATE)),
                        close=Mock(),
                    )

                    adapter = Mock(spec=requests.adapters.BaseAdapter)
                    adapter.send.side_effect = [reply]
                    session.trust_env = False
                    session.mount('https://', adapter)
                    client.session = session

                    with self.assertRaises(error):
                        read()
                    adapter.send.assert_called_once()
                    prepared = adapter.send.call_args.args[0]
                    self.assertEqual((prepared.method, prepared.url), ('GET', request_url))
                    reply.raw.close.assert_called_once()

        self.assert_delays(0)

    def test_retry_evidence_rejects_private_values_and_unsupported_steps(self):
        evidence = {'method': 'get', 'transport_cause': 'connection_reset'}
        validate_event('message_list', 'retry_succeeded', 'recovered', evidence)
        validate_event('announcement', 'retry_failed', 'stopped', evidence | {'step': 'read_announcement'})
        validate_event('calendar_initial', 'retry_succeeded', 'recovered', evidence | {'step': 'read_calendar'})

        for operation, details in (
            ('message_list', evidence | {'transport_cause': PRIVATE}),
            ('message_list', evidence | {'url': PRIVATE}),
            ('message_list', evidence | {'transport_cause': 'dns'}),
            ('calendar_scan', evidence | {'step': 'verify_learner', 'method': 'post'}),
            ('calendar_scan', evidence | {'step': 'read_calendar'}),
            ('calendar_initial', evidence),
            ('calendar_initial', evidence | {'step': 'restore_view'}),
            ('calendar_restore', evidence | {'step': 'restore_view'}),
            ('announcement', evidence),
            ('announcement', evidence | {'step': 'read_calendar'}),
            ('message_body', evidence),
        ):
            with self.subTest(operation=operation, details=details):
                with self.assertRaises(ValueError):
                    validate_event(operation, 'retry_succeeded', 'recovered', details)
