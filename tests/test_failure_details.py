"""Safe structured details at the point where a runtime failure is raised."""
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock

from app.agenda import AgendaContextOverflow, MAX_INPUT_BYTES, assemble_agenda_snapshot
from app.core import AppStore
from app.google_calendar import GoogleCalendarReader, GoogleCalendarWriter, HttpResponse
from app.google_oauth import GoogleOAuthError
from app.responses_planner import ResponsesPlanner, SQLiteBudget, approved_fingerprint
from app.runtime_contract import RuntimeFailure, observe_calendar_failure
from test_agenda import LEARNER, NOW
from test_google_calendar import CALENDAR, OWNER, TARGET, TOKEN, Wire, operation
from test_responses_planner import identity, planner_input
from test_support import TEST_CONFIG


class FailureDetailsTests(unittest.TestCase):
    def test_budget_reports_the_blocking_window_and_original_usage(self):
        cases = (
            ('day', 10, 20, None, 'next_utc_day'),
            ('month', 10, 12, None, 'next_utc_month'),
            ('total', 10, 20, 12, 'no_reset'),
        )
        for scope, day, month, total, reset in cases:
            with self.subTest(scope=scope):
                db = sqlite3.connect(':memory:')
                self.addCleanup(db.close)
                db.execute('CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
                now = datetime(2030, 3, 1, tzinfo=timezone.utc)
                budget = SQLiteBudget(db, day_limit=day, month_limit=month, total_limit=total,
                                      budget_scope='a' * 64, now=lambda: now)
                budget.reserve(8)
                if scope != 'day':
                    now = now.replace(day=2)
                before = db.execute('SELECT * FROM settings ORDER BY key').fetchall()
                with self.assertRaisesRegex(RuntimeFailure, '^planner_budget_exhausted$') as caught:
                    budget.reserve(5)
                self.assertEqual(caught.exception.sentry_facts, {
                    'budget_scope': scope, 'budget_unit': 'microusd', 'budget_reset': reset,
                    'budget_limit': 10 if scope == 'day' else 12, 'budget_used': 8, 'budget_requested': 5,
                })
                self.assertEqual(db.execute('SELECT * FROM settings ORDER BY key').fetchall(), before)

    def test_input_budget_keeps_measured_units(self):
        error = AgendaContextOverflow(MAX_INPUT_BYTES + 10, {})
        self.assertEqual(error.sentry_facts, {'budget_scope': 'agenda_input', 'budget_unit': 'bytes',
                                             'budget_limit': MAX_INPUT_BYTES, 'budget_requested': MAX_INPUT_BYTES + 10})
        request = planner_input()
        chosen = identity()
        planner = ResponsesPlanner(chosen, api_key='synthetic-key', post=Mock(), development=True, reserve=None,
                                   authorize=Mock(), context_tokens=10, max_output_tokens=1,
                                   approved=approved_fingerprint(chosen, request.instructions, request.schema))
        with self.assertRaisesRegex(RuntimeFailure, '^planner_input_budget_exceeded$') as rejected:
            planner.plan(request)
        facts = rejected.exception.sentry_facts
        self.assertEqual({key: value for key, value in facts.items() if key != 'budget_requested'},
                         {'budget_scope': 'planner_context', 'budget_unit': 'tokens', 'budget_limit': 10})
        self.assertGreater(facts['budget_requested'], 10)

    def test_planner_http_denial_keeps_only_the_closed_provider_reason(self):
        request = planner_input()
        chosen = identity()
        for reason, public in (('insufficient_quota', 'planner_insufficient_quota'),
                               ('private-fixture-reason', 'planner_http_429')):
            with self.subTest(reason=reason):
                raw = json.dumps({'error': {'code': reason, 'message': 'private-fixture-reason'}}).encode()
                planner = ResponsesPlanner(chosen, api_key='synthetic-key', post=Mock(return_value=(429, raw)),
                                           development=True, reserve=None, authorize=Mock(),
                                           approved=approved_fingerprint(chosen, request.instructions, request.schema))
                with self.assertRaisesRegex(RuntimeFailure, f'^{public}$') as caught:
                    planner.plan(request)
                expected = {'provider': 'openai_responses', 'http_status': 429}
                if public != 'planner_http_429':
                    expected['provider_reason'] = public
                self.assertEqual(caught.exception.sentry_facts, expected)

    def test_calendar_keeps_operation_status_and_only_closed_provider_reasons(self):
        for reason, cause, code in (('quotaExceeded', 'provider', 'calendar_rate_limited'),
                                    ('fixture-private-url', 'authorization', 'calendar_permission_denied')):
            with self.subTest(reason=reason):
                raw = json.dumps({'error': {'code': 403, 'errors': [{'message': 'fixture-private', 'reason': reason}]}})
                reader = GoogleCalendarReader(CALENDAR, OWNER, lambda: TOKEN,
                                              transport=Mock(return_value=HttpResponse(403, {}, raw.encode())))
                with self.assertRaisesRegex(RuntimeFailure, f'^{code}$') as caught:
                    reader.read_event(TARGET)
                expected = {'provider': 'google_calendar', 'calendar_operation': 'read_event', 'calendar_cause': cause,
                            'http_status': 403}
                if reason == 'quotaExceeded':
                    expected['provider_reason'] = reason
                self.assertEqual(caught.exception.sentry_facts, expected)
                self.assertEqual(caught.exception.retryable_probe, reason == 'quotaExceeded')

    def test_calendar_separates_token_supply_timeout_and_invalid_response(self):
        cases = (
            (Mock(side_effect=GoogleOAuthError('google_binding_changed')), Wire().send,
             'calendar_authorization_unavailable', {'calendar_cause': 'authorization', 'authorization_reason': 'google_binding_changed'}),
            (Mock(side_effect=GoogleOAuthError('fixture-private')), Wire().send,
             'calendar_authorization_unavailable', {'calendar_cause': 'authorization', 'authorization_reason': 'token_supplier_failed'}),
            (lambda: TOKEN, Mock(side_effect=TimeoutError('fixture-private')),
             'calendar_transport_unavailable', {'calendar_cause': 'timeout', 'calendar_timeout_phase': 'unknown'}),
            (lambda: TOKEN, Mock(return_value=HttpResponse(200, {}, b'fixture-private')),
             'calendar_result_unreadable', {'calendar_cause': 'response', 'http_status': 200}),
        )
        for supply, transport, code, facts in cases:
            with self.subTest(facts=facts):
                reader = GoogleCalendarReader(CALENDAR, OWNER, supply, transport=transport)
                with self.assertRaisesRegex(RuntimeFailure, f'^{code}$') as caught:
                    reader.probe()
                self.assertEqual(caught.exception.sentry_facts, {
                    'provider': 'google_calendar', 'calendar_operation': 'verify_target', **facts,
                })

    def test_calendar_write_observer_preserves_rejection_and_uncertain_outcomes(self):
        cases = (
            (None, None, 'unknown', 'calendar_dispatch_uncertain',
             {'calendar_cause': 'timeout', 'calendar_timeout_phase': 'unknown'}),
            (201, None, 'unknown', 'calendar_result_unreadable', {'calendar_cause': 'response', 'http_status': 201}),
            (400, 'fixture-private-code', 'failed', 'calendar_write_rejected', {'http_status': 400}),
            (429, 'rateLimitExceeded', 'failed', 'calendar_write_rejected',
             {'http_status': 429, 'provider_reason': 'rateLimitExceeded'}),
            (503, 'backendError', 'unknown', 'calendar_dispatch_uncertain',
             {'http_status': 503, 'provider_reason': 'backendError'}),
        )
        for status, reason, outcome_status, code, details in cases:
            with self.subTest(status=status):
                wire = Wire()
                if status is None:
                    wire.on_write = Mock(side_effect=TimeoutError('fixture-private'))
                elif status == 201:
                    wire.on_write = Mock(return_value=(status, 'fixture-private'))
                else:
                    wire.on_write = Mock(return_value=(status, {'error': {
                        'code': status, 'errors': [{'message': 'fixture-private', 'reason': reason}],
                    }}))
                writer = GoogleCalendarWriter(CALENDAR, OWNER, lambda: TOKEN, transport=wire.send)
                observed = []
                baseline = writer.apply(operation())
                with observe_calendar_failure(observed.append):
                    result = writer.apply(operation())
                self.assertEqual(result, baseline)
                self.assertEqual((result['status'], result['error']), (outcome_status, code))
                self.assertEqual(len(wire.writes), 2)
                failure, = observed
                self.assertIs(type(failure), RuntimeFailure)
                self.assertEqual(failure.code, code)
                self.assertEqual(failure.possible_write, outcome_status == 'unknown')
                self.assertIsNone(failure.__context__)
                self.assertIsNone(failure.__traceback__)
                self.assertEqual(failure.sentry_facts, {
                    'provider': 'google_calendar', 'calendar_operation': 'create', 'calendar_cause': 'provider', **details,
                })

    def test_calendar_reconcile_observer_is_scoped_and_fails_open(self):
        wire = Wire()
        supply = Mock(side_effect=GoogleOAuthError('google_binding_changed'))
        reader = GoogleCalendarReader(CALENDAR, OWNER, supply, transport=wire.send)
        observed = []
        broken = Mock(side_effect=RuntimeError('observer failure'))
        with observe_calendar_failure(observed.append):
            with observe_calendar_failure(broken):
                baseline = reader.reconcile(operation())
            self.assertEqual(reader.reconcile(operation()), baseline)
        self.assertEqual(reader.reconcile(operation()), baseline)
        broken.assert_called_once()
        self.assertEqual((baseline['status'], baseline['error']), ('unknown', 'calendar_authorization_unavailable'))
        failure, = observed
        self.assertEqual(failure.sentry_facts, {
            'provider': 'google_calendar', 'calendar_operation': 'create', 'calendar_cause': 'authorization',
            'authorization_reason': 'google_binding_changed',
        })
        self.assertFalse(failure.possible_write)
        self.assertEqual(wire.calls, [])

    def test_learner_failures_report_only_comparison_flags(self):
        with tempfile.TemporaryDirectory() as directory:
            store = AppStore(Path(directory) / 'state.sqlite3', config=TEST_CONFIG)
            try:
                store.ingest_sources({'learner': LEARNER, 'sources': [
                    {'kind': 'announcement', 'upstream_id': 'fictional-announcement', 'learner_id': LEARNER['id'],
                     'title': 'Fikcyjna wiadomość', 'sender': 'Fikcyjna szkoła', 'text': 'Test.', 'metadata': {},
                     'published_at': '2030-03-01T09:00:00+01:00', 'updated_at': None, 'deleted': False},
                ], 'complete_kinds': []}, NOW)
                store.set_setting('source_learner_verified', 'false')
                with self.assertRaisesRegex(RuntimeFailure, '^agenda_learner_unverified$') as unverified:
                    assemble_agenda_snapshot(store, {}, current=NOW)
                self.assertEqual(unverified.exception.sentry_facts, {
                    'learner_verified': False, 'learner_present': True, 'learner_pin_matches': True,
                })
                store.set_setting('source_learner_verified', 'true')
                with store.db:
                    store.db.execute("UPDATE sources SET learner_id='another-fictional-child'")
                with self.assertRaisesRegex(RuntimeFailure, '^agenda_learner_mismatch$') as mismatch:
                    assemble_agenda_snapshot(store, {}, current=NOW)
                self.assertEqual(mismatch.exception.sentry_facts, {
                    'learner_verified': True, 'learner_present': True, 'learner_pin_matches': True,
                    'learner_source_matches': False,
                })
            finally:
                store.close()
