"""Exercise the calendar-first route through the actual replay journal."""
from dataclasses import asdict, replace
import unittest
from unittest.mock import patch

from app.calendar_plan import SCHEMA
from app.core import digest
from app.evaluation_context import encode
from app.evaluation_profiles import resolve_profile
from app.evaluation_replay import replay
from app.evaluation_series import _variant
from app.evaluation_state import create_run
from app.planner import PlannerInput
from app.planner_projection import PlannerProjection
from app.responses_planner import ResponsesPlanner, approved_fingerprint
from app.runtime_contract import SCHEMAS, RuntimeFailure
from local_eval.bridge import DevBridge
from local_eval.stage9_context import pack_projected, restore_plan
import test_evaluation_replay as fixtures

END, START = fixtures.END, fixtures.START


class CalendarTrial(fixtures.Fiction):
    calendar_trial = True
    development = False
    profile = resolve_profile('A')
    request_body = ResponsesPlanner.request_body
    wire_hash = ResponsesPlanner.wire_hash

    def __init__(self):
        super().__init__(model=self.profile.model)
        self.policy = (SCHEMAS / 'agenda_plan.md').read_text(encoding='utf-8')
        self._approved = approved_fingerprint(self.identity, self.policy, SCHEMA)
        self._context = 400_000
        self._output = 16_384

    def __call__(self, snapshot):
        view, restore = super().__call__(snapshot)
        self.packed = encode(view, self.profile)
        return view, restore


class BoundCalendarTrial(CalendarTrial):
    development = True
    wire_hash = DevBridge.wire_hash

    def __init__(self, dataset):
        super().__init__()
        self.dataset = dataset
        self.private_projection = PlannerProjection(bytes(32)).for_evaluation()
        self.policy_fingerprint = self.private_projection.policy_fingerprint

    def __call__(self, snapshot):
        projected, restore = self.private_projection(snapshot)
        self.snapshot = projected
        self.packed = pack_projected(snapshot, projected, 'B', [])
        request = PlannerInput(self.packed[0], self.policy, SCHEMA)
        self.input_id = digest(asdict(request))
        self.wire = ResponsesPlanner.wire_hash(self, request)
        return projected, lambda plan: restore(restore_plan(plan, self.packed[1]))

    def plan(self, request):
        answer = super().plan(request)
        for item in answer.plan['items']:
            item['sources'] = [self.packed[1].aliases[sid] for sid in item['sources']]
        return answer


class CalendarFirstReplayTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ReplayTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def start(self, engine):
        self.fixture.put(0.5)
        self.fixture.put(1.5, 'Fikcyjna informacja z późniejszego cyklu', upstream_id='later')
        manifest = self.fixture.archive.freeze(START, END)
        return create_run(self.fixture.ws, manifest, engine.profile.name), manifest

    def test_calendar_changes_and_actual_request_size_are_observed(self):
        engine = CalendarTrial()
        self.fixture.put(0.5)
        manifest = self.fixture.archive.freeze(START, END)
        run = create_run(self.fixture.ws, manifest, 'A')
        result = replay(run, manifest, engine)
        self.assertEqual(result['status'], 'complete')
        plan, = self.fixture.rows(run, 'model')
        self.assertEqual(plan['same_state_bytes']['A'], _variant(run, 48)['request_bytes'])
        self.assertGreater(plan['same_state_bytes']['A'], len(engine.packed[0].encode('utf-8')))
        identity, = self.fixture.rows(run, 'planner')
        self.assertEqual(identity['schema_digest'], digest(SCHEMA))
        observed, = self.fixture.history(run)
        self.assertIn('Przynieść papier', observed['snapshot']['summary'])
        self.assertEqual(observed['snapshot']['start']['date'], '2030-03-12')

    def test_forward_alarm_evidence_describes_saved_event(self):
        from app.evaluation_state import database
        from local_eval.results import alarm_evidence
        self.fixture.put(0.5)
        manifest = self.fixture.archive.freeze(START, END)
        run = create_run(self.fixture.ws, manifest, 'A')
        self.assertEqual(replay(run, manifest, CalendarTrial())['status'], 'complete')
        with database(run.state_path, 'simulation:' + run.run_id, readonly=True) as db:
            alarm, = alarm_evidence(db)
        observed, = self.fixture.history(run)
        self.assertEqual(alarm['reminders'], observed['snapshot']['reminders'])
        self.assertEqual(alarm['mode'], 'native')
        self.assertNotIn('summary', alarm)

    def test_development_trial_binds_dataset_and_restores_compact_sources(self):
        self.fixture.put(0.5)
        manifest = self.fixture.archive.freeze(START, END)
        engine = BoundCalendarTrial('other dataset')
        run = create_run(self.fixture.ws, manifest, 'A')
        with self.assertRaisesRegex(ValueError, 'evaluation_profile_changed'):
            replay(run, manifest, engine)
        engine.dataset = manifest['dataset_id']
        self.assertEqual(replay(run, manifest, engine)['status'], 'complete')
        record, = self.fixture.rows(run, 'model')
        self.assertEqual(record['answer']['request_hash'], engine.wire)
        self.assertTrue(record['answer']['plan']['items'][0]['sources'][0].startswith('~'))
        with run.owner(), run.store() as store:
            proposal, = store.list_proposals()
        self.assertEqual(proposal['source_id'], manifest['versions'][0]['source']['id'])
        self.assertEqual(len(self.fixture.history(run)), 1)

    def test_complete_wire_overflow_stops_before_dispatch_and_later_input(self):
        engine = CalendarTrial()
        engine._context = engine._output + 2048
        run, manifest = self.start(engine)
        with self.assertRaisesRegex(RuntimeFailure, 'planner_input_budget_exceeded'):
            replay(run, manifest, engine)
        self.assertEqual(run.read()['reason'], 'planner_input_budget_exceeded')
        self.assertEqual(engine.calls, [])
        self.assertEqual(self.fixture.rows(run, 'model'), [])
        self.assertEqual(self.fixture.history(run), [])

    def test_mismatched_response_stops_and_cannot_be_retried(self):
        engine = CalendarTrial()
        run, manifest = self.start(engine)
        original_plan = engine.plan

        def mismatched(request):
            return replace(original_plan(request), request_hash=digest('other request'))

        with patch.object(engine, 'plan', side_effect=mismatched):
            for _ in range(2):
                with self.assertRaisesRegex(RuntimeFailure, 'evaluation_request_mismatch'):
                    replay(run, manifest, engine)
        self.assertEqual(len(engine.calls), 1)
        self.assertEqual(run.read()['reason'], 'evaluation_request_mismatch')
        model, = self.fixture.rows(run, 'model')
        self.assertEqual(model['error'], 'evaluation_request_mismatch')
        self.assertNotIn('answer', model)
        self.assertNotIn('raw', model)
        self.assertGreater(model['same_state_bytes']['A'], 0)
        self.assertEqual(self.fixture.history(run), [])
        with run.owner(), run.store() as store:
            self.assertIsNone(store.get_source('announcement:later'))


class BridgeSerializationTests(unittest.TestCase):
    def test_calendar_bridge_compares_remote_body_and_input_before_calling(self):
        import hashlib
        from local_eval.calendar_trial import CalendarBridge

        fixture = CalendarTrial()
        bridge = CalendarBridge.__new__(CalendarBridge)
        bridge.identity, bridge._approved = fixture.identity, fixture._approved
        bridge._context, bridge._output = fixture._context, fixture._output
        req = PlannerInput("{}", bridge.trial_policy, SCHEMA)
        body = fixture.request_body(req)
        bridge.input_id = digest(asdict(req))
        bridge.wire = hashlib.sha256(body).hexdigest()
        self.assertEqual(bridge.request_body(req), body)
        bridge.wire = "0" * 64
        with self.assertRaisesRegex(ValueError, "bodies differ"):
            bridge.request_body(req)
        bridge.input_id = "0" * 64
        with self.assertRaisesRegex(ValueError, "request mismatch"):
            bridge.request_body(req)
