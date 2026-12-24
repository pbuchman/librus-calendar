"""Verify the ordinary Responses route with a local fictional Calendar and transport."""
from dataclasses import asdict
from hashlib import sha256
import json
import unittest
from unittest.mock import patch

from app import agenda, agenda_compact
from app.agenda_incremental import assemble_incremental_snapshot
from app.calendar_plan import SCHEMA
from app.core import digest
from app.incidents import capture
from app.planner import PlannerInput
from app.planner_projection import PlannerProjection
from app.responses_planner import ResponsesPlanner, approved_fingerprint
from app.runtime_contract import RuntimeFailure, event_fingerprint
import test_agenda as fixtures
from test_agenda_integration import Calendar
from test_responses_planner import identity, valid_reply


class DirectCompactCalendarTests(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.AgendaTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        self.store = fixture.store
        self.calendar = Calendar(None)
        self.now = fixtures.NOW
        self.projection = PlannerProjection(b'a' * 32)
        self.instructions = (agenda.SCHEMAS / 'agenda_plan.md').read_text(encoding='utf-8')
        self.identity = identity(model=agenda.AGENDA_MODEL, input_version=agenda_compact.CALENDAR_WIRE_VERSION)
        self.posted, self.reserved = [], []
        self.response = None
        self.planner = ResponsesPlanner(self.identity, api_key='synthetic-key', post=self.post,
                                        reserve=self.reserved.append,
                                        approved=approved_fingerprint(self.identity, self.instructions, SCHEMA))
        self.run = agenda.AgendaPlanner(self.store, self.calendar, provider=self.planner, projection=self.projection)

    def post(self, url, body, headers, timeout):
        self.posted.append(body)
        reply = valid_reply(self.identity.model)
        reply['output'][1]['content'][0]['text'] = json.dumps(self.response)
        return 200, json.dumps(reply).encode()

    def compact_request(self, protected=()):
        snapshot, _ = assemble_incremental_snapshot(self.store, self.calendar.events, current=self.now,
                                                    owner_email=self.store.config.calendar_owner, enforce_budget=False)
        view = agenda.model_snapshot(snapshot)
        tagged = agenda_compact.with_position_tags(view)
        projected, _ = self.projection(tagged)
        positions = [i for i, row in enumerate(view['agenda']) if row['id'] in protected]
        prompt, refs = agenda_compact.pack_projected(tagged, projected, 'B', positions)
        response = dict(decision_reason='Fikcyjna decyzja', items=[dict(
            operation='ignore', action_id=None, action=None, day_evidence=None, reason='Fikcyjna wiadomość',
            sources=[refs.aliases[source['id']] for source in projected['sources']])])
        return snapshot, PlannerInput(prompt, self.instructions, SCHEMA), response, refs

    def test_direct_request_restores_aliases_and_ignores_old_preview(self):
        snapshot, request, self.response, _ = self.compact_request()
        old_key = digest([asdict(self.identity), self.instructions, SCHEMA, self.projection.policy_fingerprint, None])
        old_plan = fixtures.plan(snapshot, [fixtures.item(snapshot)])
        with self.store.db:
            self.store.db.execute('INSERT INTO agenda_plans VALUES (?,?,?,?,?,?,NULL)', (
                'old-preview', digest([snapshot['snapshot_hash'], old_key]), json.dumps(old_plan), '{}',
                'preview', self.now.isoformat()))
        result = self.run.run(self.now)
        self.assertEqual(result['model_calls'], 1)
        expected = self.planner.request_body(request)
        self.assertEqual(self.posted, [expected])
        self.assertEqual(result['input_bytes'], len(expected))
        self.assertEqual(result['items'][0]['operation'], 'ignore')
        self.assertEqual({source['source_id'] for source in result['items'][0]['sources']},
                         {source['id'] for source in snapshot['sources']})
        self.assertEqual(self.store.latest_agenda_plan()['metadata']['request_hash'], sha256(expected).hexdigest())
        self.assertNotEqual(self.store._setting('agenda_planner_baseline'), old_key)
        self.assertEqual(self.run.run(self.now)['status'], 'unchanged')
        self.assertEqual(len(self.posted), 1)

    def test_trip_confirmation_from_references_requires_a_new_parent_decision(self):
        self.store.set_writes_paused(False)
        message = dict(id='fictional-message', subject='Wycieczka', sender='Fikcyjna szkoła',
                       sent_at=self.now.isoformat())
        self.store.save_message(dict(message, text='Planujemy wycieczkę klasy 1x 12 marca. Termin nie jest potwierdzony.'))
        snapshot, _, self.response, _ = self.compact_request()
        ignored, = self.response['items']
        reference = next(alias for source, alias in zip(snapshot['sources'], ignored['sources'], strict=True)
                         if source['kind'] == 'message')
        ignored['sources'].remove(reference)
        tentative = dict(fixtures.action(), title='[Planowane] Wycieczka klasy 1x', temporal_kind='event',
                         description='Termin nie jest potwierdzony.', school_cancelled=False)
        del tentative['activity_scope']
        self.response['items'].append(dict(ignored, operation='review', sources=[reference], action=tentative))
        _, original = self.run.run(self.now)['items']
        self.store.resolve_proposal(original['proposal_id'], 'ignore')
        rejected = self.store.db.execute('SELECT status, payload FROM proposals WHERE id=?',
                                         (original['proposal_id'],)).fetchone()[:]
        ledger = [tuple(row) for row in self.store.db.execute('SELECT * FROM agenda_processed_sources')]

        self.store.save_message(dict(message, text='Potwierdzamy wcześniej planowaną wycieczkę klasy 1x na 14 marca, od 9 do 13.'))
        _, request, self.response, refs = self.compact_request(protected={original['action_id']})
        target, = refs.allowed['actions']
        entry, = agenda_compact.unpack(request.prompt, refs)['agenda']
        self.assertEqual((entry['action'], entry['calendar']), ({}, []))
        self.assertTrue(entry['links'])
        self.assertEqual(set(entry), {'id', 'action', 'calendar', 'links'})
        confirmed = dict(tentative, title='Wycieczka klasy 1x', description='',
                         start='2030-03-14T09:00:00+01:00', end='2030-03-14T13:00:00+01:00', all_day=False)
        verification, = self.response['items']
        verification.update(operation='review_trip_confirmation', action_id=target, action=confirmed)
        for malformed in (dict(action_id=None), dict(action=None),
                          dict(action=dict(confirmed, temporal_kind='reminder'))):
            with self.subTest(malformed=malformed):
                self.response['items'] = [{**verification, **malformed}]
                evidence = []
                with capture(evidence.append), self.assertRaisesRegex(RuntimeFailure, 'agenda_plan_invalid'):
                    self.run.run(self.now)
                self.assertIn('invalid_trip_confirmation', [event['reason'] for event in evidence])
                self.assertEqual([tuple(row) for row in self.store.db.execute('SELECT * FROM agenda_processed_sources')], ledger)
                self.assertEqual(len(self.store.list_proposals()), 1)
                self.assertEqual(self.store.pending_operations(), [])

        self.response['items'] = [verification]
        calls = len(self.posted)
        revised, = self.run.run(self.now)['items']
        self.assertEqual(len(self.posted), calls + 1)
        self.assertEqual(self.posted[-1], self.planner.request_body(request))
        self.assertEqual((revised['operation'], revised['action_id']), ('review', original['action_id']))
        self.assertNotEqual(revised['proposal_id'], original['proposal_id'])
        proposal = next(p for p in self.store.list_proposals() if p['id'] == revised['proposal_id'])
        self.assertEqual((proposal['kind'], proposal['status'], proposal['start']),
                         ('create', 'review', confirmed['start']))
        self.assertEqual(self.store.db.execute('SELECT status, payload FROM proposals WHERE id=?',
                                              (original['proposal_id'],)).fetchone()[:], rejected)
        self.assertEqual(self.store.queue_operations(self.now), [])
        self.assertEqual(self.calendar.writes, [])

    def test_bad_alias_and_complete_wire_overflow_preserve_source_ledger(self):
        _, request, self.response, _ = self.compact_request()
        self.response['items'][0]['sources'][0] = 'unknown-source-alias'
        with self.assertRaisesRegex(RuntimeFailure, 'planner_projection_reference_invalid'):
            self.run.run(self.now)
        self.assertEqual(len(self.posted), 1)
        with patch.object(agenda, 'MAX_INPUT_BYTES', len(request.prompt.encode()) - 1):
            with self.assertRaises(agenda.AgendaContextOverflow) as caught:
                self.run.run(self.now)
        error = caught.exception
        self.assertEqual(error.input_bytes, len(request.prompt.encode()))
        self.assertEqual(sum(error.section_bytes.values()), error.input_bytes)
        self.assertEqual(len(self.posted), 1)
        self.assertEqual(len(self.reserved), 1)
        self.assertEqual(list(self.store.db.execute('SELECT * FROM agenda_processed_sources')), [])
        self.assertEqual(self.store.list_proposals(), [])
        self.assertEqual(self.calendar.writes, [])

    def test_journal_protection_keeps_finished_action_out_of_the_past_index(self):
        stamp = self.now.isoformat()
        with self.store.db:
            for name in ('finished', 'locked'):
                action = dict(fixtures.action(), title=name, start='2030-02-20', end='2030-02-21')
                event = dict(id=f'event-{name}', summary=name, description=f'marker-{name}',
                             start={'date': action['start']}, end={'date': action['end']})
                self.store.db.execute('INSERT INTO canonical_actions VALUES (?,?,?,?,?)',
                                      (name, f'proposal-{name}', json.dumps(action), 'applied', stamp))
                self.store.db.execute('INSERT INTO action_sources VALUES (?,?,?,?,?,?)',
                                      (name, f'old-source-{name}', 'old-version', '', 'supports', stamp))
                self.store.db.execute('INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?)', (
                    event['id'], self.store.calendar_id, 'old-message', f'proposal-{name}', json.dumps(event),
                    event_fingerprint(event, self.store.config.calendar_owner), event['description'], stamp, 'active'))
                self.calendar.events[event['id']] = event
            self.store.db.execute('INSERT INTO operations VALUES (?,?,?,?,?,?,?,?,?)', (
                'pending-operation', 'different-proposal', json.dumps({'canonical_action_id': 'locked'}),
                'pending', 0, None, None, stamp, stamp))
        _, request, self.response, refs = self.compact_request(protected={'locked'})
        target, = refs.index
        self.response['items'][0].update(operation='link', action_id=target)
        result = self.run.run(self.now, preview=True)
        self.assertEqual(result['items'][0]['action_id'], 'finished')
        self.assertEqual(self.posted, [self.planner.request_body(request)])
        expanded = agenda_compact.unpack(request.prompt, refs)
        self.assertEqual([row['title'] for row in expanded['past_index']], ['finished'])
        self.assertEqual([row['action']['title'] for row in expanded['agenda']], ['locked'])
        self.assertEqual(list(self.store.db.execute('SELECT * FROM agenda_processed_sources')), [])
        self.assertEqual(self.calendar.writes, [])
