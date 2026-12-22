"""Offline-only Responses protocol and cost guard fixtures."""
import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from requests import ConnectionError

from app import incidents
from app.core import AppStore
from app.planner import PlannerInput, PlannerIdentity
from app.responses_planner import (
    RESPONSES_ENDPOINT, ResponsesPlanner, SQLiteBudget, approved_fingerprint, provider_schema,
)
from app.runtime_contract import RuntimeFailure, SCHEMAS
from test_support import TEST_CONFIG


def identity(**changes):
    return PlannerIdentity(**({'provider': 'openai-responses', 'project': 'proj_fixture',
                              'model': 'fixture-model-2030-01-01', 'effort': 'high',
                              'prompt_version': 'fixture-v1', 'redaction_version': 'fixture-redaction-v1',
                              'input_version': 'fixture-wire-v1'} | changes))


def planner_input():
    return PlannerInput('Fictional example with no private data.', 'Only propose a schema-valid plan.',
                        json.loads((SCHEMAS / 'agenda_plan.json').read_text()))


def valid_reply(model='fixture-model-2030-01-01'):
    return {'status': 'completed', 'model': model, 'error': None, 'incomplete_details': None,
            'usage': {'input_tokens': 100, 'output_tokens': 25},
            'output': [{'type': 'reasoning', 'summary': []}, {'type': 'message', 'role': 'assistant',
                       'status': 'completed', 'content': [{'type': 'output_text',
                       'text': json.dumps({'decision_reason': 'Nothing changed.', 'items': []})}]}]}


class ResponsesPlannerTests(unittest.TestCase):
    def make(self, replies, **options):
        request = planner_input()
        chosen = options.pop('identity', identity())
        calls, reservations = [], []
        queue = iter(replies)

        def post(url, body, headers, timeout):
            calls.append((url, body, headers, timeout))
            next_value = next(queue)
            if isinstance(next_value, Exception):
                raise next_value
            return next_value

        auth = options.pop('approved', approved_fingerprint(chosen, request.instructions, request.schema))
        adapter = ResponsesPlanner(chosen, api_key='synthetic-key', approved=auth, post=post,
                                   reserve=options.pop('reserve', reservations.append), **options)
        return adapter, request, calls, reservations

    def test_exact_tool_free_stateless_request_and_one_assistant_result(self):
        adapter, data, calls, reserves = self.make([(200, json.dumps(valid_reply()).encode())])
        result = adapter.plan(data)
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(reserves), 1)
        url, body, headers, timeout = calls[0]
        self.assertEqual(url, RESPONSES_ENDPOINT)
        self.assertEqual(headers['OpenAI-Project'], 'proj_fixture')
        self.assertEqual(headers['Authorization'], 'Bearer synthetic-key')
        self.assertLessEqual(timeout, 300)
        bare = json.loads(body)
        self.assertEqual(bare['input'], data.prompt)
        self.assertEqual(bare['instructions'], data.instructions)
        self.assertFalse(bare['store'])
        self.assertEqual(bare['tools'], [])
        self.assertNotIn('previous_response_id', bare)
        self.assertNotIn('conversation', bare)
        self.assertTrue(bare['text']['format']['strict'])
        self.assertEqual(bare['text']['format']['type'], 'json_schema')
        self.assertEqual(bare['text']['format']['schema'], provider_schema(data.schema))
        self.assertIn('maxItems', data.schema['properties']['items'])
        self.assertEqual(result.plan['items'], [])
        self.assertEqual(result.input_tokens, 100)
        self.assertEqual(result.output_tokens, 25)

    def test_revoked_profile_blocks_before_reservation_or_transport(self):
        def reject():
            raise RuntimeFailure('planner_egress_unapproved')
        adapter, data, calls, reserves = self.make([], authorize=reject)
        with self.assertRaisesRegex(RuntimeFailure, 'planner_egress_unapproved'):
            adapter.plan(data)
        self.assertEqual((calls, reserves), ([], []))

    def test_revocation_during_sqlite_reservation_cannot_dispatch(self):
        expired = []
        posted = []
        def gate():
            if expired:
                raise RuntimeFailure('planner_egress_unapproved')
        def reserve(amount):
            expired.append(amount)
        def post(*_args):
            posted.append(True)
            return 200, json.dumps(valid_reply()).encode()
        request = planner_input()
        chosen = identity()
        adapter = ResponsesPlanner(chosen, api_key='synthetic-key', reserve=reserve,
                                   post=post, authorize=gate, approved=approved_fingerprint(
                                       chosen, request.instructions, request.schema))
        with self.assertRaisesRegex(RuntimeFailure, '^planner_egress_unapproved$'):
            adapter.plan(request)
        self.assertEqual(len(expired), 1)
        self.assertFalse(posted)

    def test_successful_response_after_approval_revocation_is_not_a_usable_plan(self):
        started = []
        request = planner_input()
        chosen = identity()
        def gate():
            if started:
                raise RuntimeFailure('planner_egress_unapproved')
        def post(*_args):
            started.append(True)
            return 200, json.dumps(valid_reply()).encode()
        reserves = []
        adapter = ResponsesPlanner(chosen, api_key='synthetic-key', reserve=reserves.append,
                                   post=post, authorize=gate, approved=approved_fingerprint(
                                       chosen, request.instructions, request.schema))
        with self.assertRaisesRegex(RuntimeFailure, '^planner_egress_unapproved$'):
            adapter.plan(request)
        self.assertEqual(len(started), 1)
        self.assertEqual(len(reserves), 1)

    def test_fingerprint_mismatch_and_limits_never_dispatch(self):
        blocked, data, calls, reserves = self.make([], approved='0' * 64)
        with self.assertRaisesRegex(RuntimeFailure, '^planner_egress_unapproved$'):
            blocked.plan(data)
        self.assertEqual((calls, reserves), ([], []))
        blocked, data, calls, reserves = self.make([], context_tokens=10_000, max_output_tokens=4096)
        with self.assertRaisesRegex(RuntimeFailure, '^planner_input_budget_exceeded$'):
            blocked.plan(PlannerInput('ó' * 15_000, data.instructions, data.schema))
        self.assertEqual((calls, reserves), ([], []))

    def test_refused_incomplete_malformed_and_wrong_model_never_retry(self):
        variants = [
            ({**valid_reply(), 'status': 'incomplete'}, 'planner_incomplete'),
            (valid_reply(model='other-model'), 'planner_model_mismatch'),
            ({**valid_reply(), 'output': [{'type': 'function_call'}]}, 'planner_response_invalid'),
            ({**valid_reply(), 'output': [{'type': 'message', 'role': 'assistant', 'status': 'completed',
                'content': [{'type': 'refusal', 'refusal': 'synthetic'}]}]}, 'planner_refused'),
            ({**valid_reply(), 'output': [valid_reply()['output'][1]] * 2}, 'planner_response_invalid'),
        ]
        for body, error in variants:
            with self.subTest(error=error):
                adapter, data, calls, _ = self.make([(200, json.dumps(body).encode())])
                with self.assertRaisesRegex(RuntimeFailure, '^' + error + '$'):
                    adapter.plan(data)
                self.assertEqual(len(calls), 1)

    def test_duplicate_json_and_unevaluated_local_constraints_fail_closed(self):
        reply = valid_reply()
        for text in ('{"decision_reason":"x","items":[],"items":[]}',
                     '{"decision_reason":" ","items":[]}',
                     '{"decision_reason":"x","items":[],"approval":true}'):
            reply['output'][1]['content'][0]['text'] = text
            adapter, data, calls, _ = self.make([(200, json.dumps(reply).encode())])
            with self.assertRaisesRegex(RuntimeFailure, '^planner_response_invalid$'):
                adapter.plan(data)
            self.assertEqual(len(calls), 1)

    def test_transient_failure_reuses_exact_request_and_reserves_again(self):
        adapter, data, calls, reserves = self.make([(503, b'fictional private detail'),
            (200, json.dumps(valid_reply()).encode())])
        result = adapter.plan(data)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][:3], calls[1][:3])
        self.assertEqual(len(reserves), 2)
        self.assertEqual(result.attempts, 2)
        for status in (400, 401, 403, 429):
            adapter, data, calls, reserves = self.make([(status, b'fictional private detail')])
            with self.assertRaisesRegex(RuntimeFailure, '^planner_http_[0-9]+$') as error:
                adapter.plan(data)
            self.assertNotIn('private detail', str(error.exception))
            self.assertEqual((len(calls), len(reserves)), (1, 1))

    def test_http_401_saves_only_a_closed_auth_category_without_retries(self):
        private_detail = b'PRIVATE-canary'
        key_error = b'{"error":{"code":"invalid_api_key","message":"PRIVATE-canary"}}'

        def denial(message, *, code='unrecognized', error_type='invalid_request_error'):
            return [json.dumps({'error': {'code': code, 'type': error_type, 'message': message}}).encode()]

        cases = (
            (False, [key_error], 'invalid_api_key'),
            (True, [b'{"error":{"code":null,"type":"invalid_project"}}'], 'invalid_project'),
            (False, [b'{"error":{"code":"PRIVATE-canary","message":"invalid_api_key"}}'], 'unknown'),
            (True, [b'{"error":{"code":"invalid_api_key","code":"invalid_project"}}'], 'unknown'),
            (False, [key_error.ljust(4096, b' '), b' ' * 4096, b' '], 'unknown'),
            (True, ConnectionError(private_detail), 'unknown'),
            (False, denial('PRIVATE-canary', code='expired_api_key'), 'expired_api_key'),
            (True, denial('PRIVATE-canary', code='api_key_expired'), 'expired_api_key'),
            (False, denial('PRIVATE-canary', code='key_expired'), 'expired_api_key'),
            (True, denial('Authentication failed: Your API key has expired. PRIVATE-canary'), 'expired_api_key'),
            (False, denial('The API key is expired! PRIVATE-canary'), 'expired_api_key'),
            (True, denial('API key expired. PRIVATE-canary'), 'expired_api_key'),
            (False, denial('Error: Expired API key. PRIVATE-canary'), 'expired_api_key'),
            (True, denial('The API key provided has expired. PRIVATE-canary'), 'expired_api_key'),
            (False, denial('This API key has expired. PRIVATE-canary'), 'expired_api_key'),
            (True, denial('The API key you provided has expired. PRIVATE-canary'), 'expired_api_key'),
            (False, denial('The provided API key has expired. PRIVATE-canary'), 'expired_api_key'),
            (True, denial('API key has expired. PRIVATE-canary', code='invalid_project'), 'invalid_project'),
            (False, denial('API key has expired. PRIVATE-canary', error_type='other'), 'unknown'),
            (True, denial('Your API key has not expired. PRIVATE-canary'), 'unknown'),
            (False, denial('This token has expired. PRIVATE-canary'), 'unknown'),
            (True, denial('No expired API key. PRIVATE-canary'), 'unknown'),
            (False, denial('If your API key has expired, rotate it. PRIVATE-canary'), 'unknown'),
            (True, denial('Your API key has expired? PRIVATE-canary'), 'unknown'),
            (False, denial('Expired API key detection failed. PRIVATE-canary'), 'unknown'),
            (True, denial('Expired API key, invalid organization, or revoked key.'), 'unknown'),
            (False, denial('API key has expired: false.'), 'unknown'),
            (True, denial('This key has expired: refresh token.'), 'unknown'),
            (False, denial('This key has expired.'), 'unknown'),
        )
        request = planner_input()
        chosen = identity()
        approved = approved_fingerprint(chosen, request.instructions, request.schema)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'auth.sqlite3'
            store = AppStore(path, config=TEST_CONFIG)
            self.addCleanup(store.close)
            for development, body, expected in cases:
                with self.subTest(development=development, expected=expected):
                    run = store.start_sync_run()
                    adapter = ResponsesPlanner(chosen, api_key='synthetic-key', approved=approved,
                        reserve=None if development else lambda _amount: None,
                        development=development, authorize=lambda: None)
                    with patch('app.responses_planner.requests.Session') as factory:
                        session = factory.return_value.__enter__.return_value
                        response = session.post.return_value.__enter__.return_value
                        response.status_code = 401
                        if isinstance(body, Exception):
                            response.iter_content.side_effect = body
                        else:
                            response.iter_content.return_value = iter(body)
                        with incidents.recording(store, run, lambda: 'analysis'):
                            with self.assertRaisesRegex(RuntimeFailure, '^planner_http_401$'):
                                adapter.plan(request)
                        session.post.assert_called_once()
                        response.iter_content.assert_called_once()
                    store.finish_sync_run(run, 'partial', 'planner_http_401')
                    saved = incidents.read_incident(path, run=run)
                    self.assertNotIn(private_detail.decode(), json.dumps(saved))
                    self.assertEqual(saved['run']['error_code'], 'planner_http_401')
                    event, = saved['report']['events']
                    self.assertEqual((event['kind'], event['domain'], event['operation'], event['reason']),
                                     ('observation', 'planner', 'provider_response', 'planner_http_401'))
                    self.assertEqual(event['evidence'], {'auth_category': expected})

    def test_http_401_diagnostic_deadline_preserves_the_recorded_reply(self):
        request = planner_input()
        chosen = identity()
        adapter = ResponsesPlanner(chosen, api_key='synthetic-key', reserve=None, development=True,
            authorize=lambda: None, timeout=1,
            approved=approved_fingerprint(chosen, request.instructions, request.schema))
        events, replies = [], []
        clock = 0.0

        def late_blocks():
            nonlocal clock
            clock = 2.0
            yield b'{"error":{"code":"invalid_api_key"}}'

        with (patch('app.responses_planner.requests.Session') as factory,
              patch('app.responses_planner.time.monotonic', side_effect=lambda: clock),
              incidents.capture(events.append)):
            session = factory.return_value.__enter__.return_value
            response = session.post.return_value.__enter__.return_value
            response.status_code = 401
            response.iter_content.return_value = late_blocks()
            with self.assertRaisesRegex(RuntimeFailure, '^planner_http_401$'):
                adapter.plan_recorded(request, lambda *reply: replies.append(reply))
            session.post.assert_called_once()
        self.assertEqual(replies, [(401, b'', 2.0)])
        event, = events
        self.assertEqual(event['evidence'], {'auth_category': 'unknown'})

    def test_durable_budget_rejects_retry_that_exceeds_day_or_month_cap(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'fixture.sqlite3'
            current = datetime(2030, 3, 5, tzinfo=timezone.utc)
            repo = sqlite3.connect(path)
            repo.execute('CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
            repo.commit()
            original = SQLiteBudget(repo, day_limit=100, month_limit=150, now=lambda: current)
            original.reserve(70)
            repo.close()
            repo = sqlite3.connect(path)
            reopened = SQLiteBudget(repo, day_limit=100, month_limit=150, now=lambda: current)
            with self.assertRaisesRegex(RuntimeFailure, '^planner_budget_exhausted$'):
                reopened.reserve(31)
            tomorrow = SQLiteBudget(repo, day_limit=100, month_limit=150,
                                    now=lambda: datetime(2030, 3, 6, tzinfo=timezone.utc))
            tomorrow.reserve(60)
            with self.assertRaisesRegex(RuntimeFailure, '^planner_budget_exhausted$'):
                tomorrow.reserve(21)
            repo.close()

class PlannerReuseTests(unittest.TestCase):
    def test_missing_direct_admission_cannot_apply_legacy_preview(self):
        from app.agenda import AgendaPlanner
        from app.core import AppStore, WARSAW
        from app.instance import BoundRuntime
        from test_agenda import item, plan
        from test_support import TEST_CONFIG

        class OldFixture:
            def read_events(self, expected):
                return {}

            def plan_agenda(self, snapshot):
                return plan(snapshot, [item(snapshot)])

        current = datetime(2030, 3, 5, 10, tzinfo=WARSAW)
        with tempfile.TemporaryDirectory() as temp:
            store = AppStore(Path(temp) / 'fixture.sqlite3', config=TEST_CONFIG)
            self.addCleanup(store.close)
            store.save_message(dict(id='fixture-1', subject='Fikcyjna szkoła', sender='Sekretariat',
                                    sent_at=current.isoformat(), text='Klasa 1x przynosi papier do 12 marca.'))
            store.ingest_sources({'learner': {'id': 'fixture-learner', 'class_id': '1x'},
                                  'sources': [], 'complete_kinds': []}, current)
            old = OldFixture()
            self.assertEqual(AgendaPlanner(store, old).run(current, preview=True)['status'], 'preview')
            for preview in (False, True):
                with self.assertRaisesRegex(RuntimeFailure, '^planner_egress_unapproved$'):
                    AgendaPlanner(store, BoundRuntime(old, planning_failure='planner_egress_unapproved')).run(
                        current, preview=preview)
            self.assertEqual(store.db.execute('SELECT status FROM agenda_plans').fetchall()[0][0], 'preview')
            self.assertEqual(store.db.execute('SELECT COUNT(*) FROM agenda_plans').fetchone()[0], 1)
            for table in ('proposals','agenda_processed_sources','operations'):
                self.assertEqual(store.db.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0], 0)

    def test_profile_revoked_during_materialization_rolls_back_every_active_row(self):
        from app.agenda import materialize_plan
        from app.agenda_incremental import assemble_incremental_snapshot
        from app.core import AppStore, WARSAW
        from test_agenda import item, plan
        from test_support import TEST_CONFIG

        at = datetime(2030, 3, 5, 10, tzinfo=WARSAW)
        with tempfile.TemporaryDirectory() as temp:
            store = AppStore(Path(temp) / 'fixture.sqlite3', config=TEST_CONFIG)
            self.addCleanup(store.close)
            store.save_message(dict(id='fixture-1', subject='Fikcyjna szkoła', sender='Sekretariat',
                                    sent_at=at.isoformat(), text='Klasa 1x przynosi papier do 12 marca.'))
            store.ingest_sources({'learner': {'id': 'fixture-learner', 'class_id': '1x'},
                                  'sources': [], 'complete_kinds': []}, at)
            snapshot, checkpoint = assemble_incremental_snapshot(store, {}, current=at, enforce_budget=False)
            for preview in (True, False):
                checks = []
                def gate():
                    checks.append(True)
                    if len(checks) == 2:
                        raise RuntimeFailure('planner_egress_unapproved')
                with self.assertRaisesRegex(RuntimeFailure, '^planner_egress_unapproved$'):
                    materialize_plan(store, snapshot, plan(snapshot, [item(snapshot)]), {}, current=at,
                                     preview=preview, checkpoint=checkpoint, check_admission=gate)
                self.assertEqual(len(checks), 2)
                for table in ('proposals','agenda_plans','agenda_processed_sources','operations'):
                    self.assertEqual(store.db.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0], 0)
                self.assertIsNone(store._setting('agenda_baseline_hash'))

    def test_new_provider_never_reuses_old_preview_id_or_reanalyzes_processed_ignored_history(self):
        from app.agenda import AgendaPlanner
        from app.core import AppStore, WARSAW
        from app.planner import PlannerOutput
        from app.planner_projection import PlannerProjection
        from test_support import TEST_CONFIG

        class Calendar:
            def read_events(self, expected):
                return {}

        class FakeProvider:
            def __init__(self, model):
                self.identity = identity(model=model)
                self.inputs = []

            def plan(self, request):
                self.inputs.append(request.prompt)
                wire = json.loads(request.prompt.rsplit('\n', 1)[1])['data']
                refs = [source['id'] for source in wire['sources']]
                return PlannerOutput({'decision_reason': 'Nothing actionable.',
                    'items': [{'operation': 'ignore', 'action_id': None, 'sources': refs,
                        'reason': 'Fictional.', 'action': None, 'day_evidence': None}] if refs else []},
                    'c' * 64, 250, 1, 120, 25, 0.1)

        current = datetime(2030, 3, 5, 10, tzinfo=WARSAW)
        with tempfile.TemporaryDirectory() as temp:
            store = AppStore(Path(temp) / 'fixture.sqlite3', config=TEST_CONFIG)
            try:
                store.ingest_sources({'learner': {'id': 'synthetic-learner', 'class_id': '1x'}, 'sources': [
                    {'kind': 'announcement', 'upstream_id': 'fictional-source', 'learner_id': 'synthetic-learner',
                     'title': 'Fictional school', 'sender': 'Synthetic', 'published_at': '2030-03-05T09:00:00+01:00',
                     'updated_at': None, 'text': 'Synthetic message with no duty.', 'metadata': {}, 'deleted': False},
                ], 'complete_kinds': []}, current)
                projection = PlannerProjection(b'b' * 32)
                first, second = FakeProvider('first-model'), FakeProvider('second-model')
                one = AgendaPlanner(store, Calendar(), provider=first, projection=projection)
                two = AgendaPlanner(store, Calendar(), provider=second, projection=projection)
                preview = one.run(current, preview=True)
                preview_again = two.run(current, preview=True)
                self.assertNotEqual(preview['plan_id'], preview_again['plan_id'])
                self.assertEqual(len(first.inputs), 1)
                self.assertEqual(len(second.inputs), 1)
                self.assertEqual(two.run(current)['model_calls'], 0)
                self.assertEqual(two.run(current)['status'], 'unchanged')
                third = FakeProvider('third-model')
                three = AgendaPlanner(store, Calendar(), provider=third, projection=projection)
                self.assertEqual(three.run(current)['model_calls'], 0)
                self.assertEqual(three.run(current)['status'], 'unchanged')
                self.assertEqual(third.inputs, [])
            finally:
                store.db.close()

    def test_lifetime_cap_survives_month_rollover(self):
        at = [datetime(2030, 1, 31, tzinfo=timezone.utc)]
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'fixture.sqlite3'
            with sqlite3.connect(path) as db:
                db.execute('CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)')
                SQLiteBudget(db, day_limit=100, month_limit=100, now=lambda: at[0],
                             total_limit=100, budget_scope='c' * 64).reserve(65)
            at[0] = datetime(2030, 2, 1, tzinfo=timezone.utc)
            with sqlite3.connect(path) as db:
                budget = SQLiteBudget(db, day_limit=100, month_limit=100, now=lambda: at[0],
                                      total_limit=100, budget_scope='c' * 64)
                with self.assertRaisesRegex(RuntimeFailure, 'planner_budget_exhausted'):
                    budget.reserve(36)
                budget.reserve(35)
