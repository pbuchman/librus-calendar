"""Whole-agenda integration against SQLite and a fictional Calendar."""
import copy
from contextlib import redirect_stdout
from dataclasses import replace
import io
import json
from datetime import timedelta
from unittest.mock import patch

from test_agenda import AgendaTests, NOW, action, item, plan
from app.agenda import AgendaPlanner, assemble_agenda_snapshot, materialize_plan, agenda_prompt, model_snapshot, MAX_INPUT_BYTES
from legacy_codex_runtime import event_fingerprint, RuntimeFailure
from app.sync import SyncController
from scripts.run_tests import isolated_test_environment
from test_support import TEST_CONFIG


class Calendar:
    def __init__(self, select):
        self.select = select
        self.calls = 0
        self.events = {}
        self.writes = []
        self.timeout_after_write = False
        self.on_plan = None
        self.last_agenda_metadata = {'model': 'gpt-6.1-sol', 'effort': 'high', 'prompt_version': 'fictional'}

    def probe(self):
        return {'calendar_id': TEST_CONFIG.calendar_id, 'access_role': 'owner'}

    def read_events(self, expected_events):
        result = {}
        for eid, expected in expected_events.items():
            try:
                result[eid] = self.read_event(eid, expected)
            except RuntimeFailure as error:
                if error.code != 'calendar_event_not_found':
                    raise
                result[eid] = None
        return result

    def read_event(self, eid, expected=None):
        if eid not in self.events:
            raise RuntimeFailure('calendar_event_not_found')
        return copy.deepcopy(self.events[eid])

    def plan_agenda(self, snapshot):
        self.calls += 1
        result = plan(snapshot, self.select(snapshot))
        if self.on_plan:
            self.on_plan()
        return result

    def execute(self, operation):
        eid = operation.get('event_id') or 'fictional-' + operation['operation_id']
        if operation.get('reconcile_only'):
            found = next((event for event in self.events.values() if operation['marker'] in event['description']), None)
            return {'status': 'applied', 'event_id': found['id'], 'snapshot': found,
                    'fingerprint': event_fingerprint(found), 'reconciled': True} if found else {'status': 'unknown'}
        event = ({**self.events[eid], 'status': 'cancelled'} if operation['action'] == 'cancel'
                 else {**operation['event'], 'id': eid})
        self.events[eid] = event
        self.writes.append(operation)
        if self.timeout_after_write:
            self.timeout_after_write = False
            return {'status': 'unknown', 'error': 'codex_timeout'}
        return {'status': 'applied', 'event_id': eid, 'snapshot': event, 'fingerprint': event_fingerprint(event)}


class AgendaIntegrationTests(AgendaTests):
    def test_collected_cancellation_cannot_create_or_cancel_calendar_actions(self):
        from app.source_collectors import collect_calendar
        from test_source_collectors import CURRENT, FETCHED, FakeClient, cancellation_row
        from test_agenda import LEARNER
        client = FakeClient()
        event = self.inventory()
        before = [tuple(row) for row in self.store.db.execute('SELECT * FROM events')]
        for operation in ('create', 'cancel'):
            with self.subTest(operation=operation):
                client.events = {(2028, 5): {16: cancellation_row().replace('Example subject', 'Example ' + operation + ' subject')}}
                sources = collect_calendar(client, learner_id=LEARNER['id'], fetched_at=FETCHED,
                                           start=CURRENT.date(), end=CURRENT.date() + timedelta(days=2))
                source, = sources
                self.assertEqual(source['kind'], 'substitution')
                self.store.ingest_sources({'learner': LEARNER, 'sources': sources, 'complete_kinds': []}, NOW)
                snapshot = self.snapshot({event['id']: event})
                ref = next(entry for entry in snapshot['sources'] if entry['title'] == source['title'])
                selected = item(snapshot, 'create' if operation == 'create' else 'review',
                                sources=[{'source_id': ref['id'], 'source_hash': ref['content_hash']}],
                                action=action() if operation == 'create' else None,
                                action_id=None if operation == 'create' else 'existing-action',
                                review_change=None if operation == 'create' else 'cancel')
                result = materialize_plan(self.store, snapshot, plan(snapshot, [selected]),
                                          {event['id']: event}, current=NOW)
                self.assertFalse(result.get('reused', False))
                self.assertEqual(result['items'][0]['operation'], 'ignore')
                self.assertIsNone(result['items'][0]['proposal_id'])
                self.assertEqual(self.store.list_proposals(), [])
                self.store.set_writes_paused(False)
                self.assertEqual(self.store.queue_operations(NOW), [])
                self.assertEqual(self.store.pending_operations(), [])
                self.assertEqual([tuple(row) for row in self.store.db.execute('SELECT * FROM events')], before)

    def ready(self):
        with self.store.db:
            self.store.db.execute("UPDATE settings SET value='ok' WHERE key='source_last_collection_result'")
            for kind in ('message', 'announcement', 'school_event', 'substitution'):
                self.store.db.execute('INSERT OR REPLACE INTO source_health VALUES (?,?,?,?,?,?)',
                    (kind, NOW.isoformat(), NOW.isoformat(), 'ok', None, 1))
        return self.store

    def apply(self, select):
        runtime = Calendar(select)
        self.ready()
        planner = AgendaPlanner(self.store, runtime)
        result = planner.run(NOW)
        return result, runtime, planner

    def execute_pending(self, runtime, planner):
        queued = self.store.queue_operations(NOW)
        for operation in self.store.pending_operations():
            self.assertTrue(self.store.claim_operation(operation['operation_id'], expected_operation=operation))
            self.store.record_result(operation['operation_id'], runtime.execute(operation),
                                     agenda_calendar=planner.calendar, current=NOW)
        return queued

    def test_missing_event_time_defers_only_its_action_and_keeps_good_message(self):
        from app.source_store import source_identity
        school_id = source_identity('school_event', 'fictional-school_event', 'fictional-child')
        with self.store.db:
            self.store.db.execute("UPDATE sources SET payload=json_set(payload,'$.metadata.partial_fields',json('[\"event_range\"]')) WHERE id=?", (school_id,))
            self.store.db.execute("UPDATE source_health SET last_result='partial' WHERE kind='school_event'")
        self.store.set_writes_paused(False)

        def select(snapshot):
            refs = {row['kind']: {'source_id': row['id'], 'source_hash': row['content_hash']}
                    for row in snapshot['sources']}
            return [item(snapshot, sources=[refs['message']]),
                    item(snapshot, sources=[refs['school_event']], action=dict(action(), start='2030-03-13')),
                    item(snapshot, 'ignore', action=None, sources=[refs['announcement']])]

        runtime = Calendar(select)
        planner = AgendaPlanner(self.store, runtime)
        result = planner.run(NOW)
        self.assertEqual(result['model_calls'], 1)
        self.assertEqual(len(self.execute_pending(runtime, planner)), 1)
        self.assertEqual(len(runtime.writes), 1)
        self.assertEqual(runtime.writes[0]['message_id'], 'fictional-message')

    def test_partial_calendar_visible_date_only_duty_can_execute(self):
        from app.source_audience import AUDIENCE_KEY, mint_calendar_audience
        from app.source_store import source_identity
        from test_agenda import LEARNER
        visible = 'Klasa 1x przynosi papier 12 marca.'
        source = {'kind': 'school_event', 'upstream_id': 'fictional-new-deadline', 'learner_id': LEARNER['id'],
                  'title': 'Materiały', 'sender': '', 'published_at': None, 'updated_at': None, 'text': '',
                  'metadata': {'event_start': '2030-03-12', 'event_precision': 'date', 'visible_text': visible,
                               'visible_text_changed': True,
                               'partial_fields': ['event_range', 'fields', 'text']}, 'deleted': False}
        source['metadata'][AUDIENCE_KEY] = mint_calendar_audience(source, LEARNER)
        self.store.ingest_sources({'learner': LEARNER, 'sources': [source], 'complete_kinds': [], 'status': 'partial'}, NOW)
        self.store.set_writes_paused(False)

        def select(snapshot):
            refs = [{'source_id': row['id'], 'source_hash': row['content_hash']} for row in snapshot['sources']]
            cited = next(ref for ref in refs if ref['source_id'] == source_identity('school_event', source['upstream_id'], LEARNER['id']))
            return [item(snapshot, sources=[cited], day_evidence={'source_id': cited['source_id'], 'quote': visible}),
                    item(snapshot, 'ignore', action=None, sources=[ref for ref in refs if ref != cited])]

        runtime = Calendar(select)
        planner = AgendaPlanner(self.store, runtime)
        planner.run(NOW)
        self.assertEqual(len(self.execute_pending(runtime, planner)), 1)
        self.assertEqual(runtime.writes[0]['event']['start'], {'date': '2030-03-12'})
        source.update(text=visible, metadata={'event_start': '2030-03-12', 'event_precision': 'date'})
        source['metadata'][AUDIENCE_KEY] = mint_calendar_audience(source, LEARNER)
        self.store.ingest_sources({'learner': LEARNER, 'sources': [source], 'complete_kinds': [], 'status': 'ok'}, NOW)
        runtime.select = lambda snapshot: [item(snapshot)]
        self.assertEqual(planner.run(NOW)['items'][0]['operation'], 'link')
        self.assertEqual(self.execute_pending(runtime, planner), [])
        self.assertEqual(len(runtime.writes), 1)

    def test_exact_complete_recovery_does_not_replay_ignored_body(self):
        self.ready()
        self.store.set_writes_paused(False)

        def initial(snapshot):
            rows = {source['kind']: {'source_id': source['id'], 'source_hash': source['content_hash']}
                    for source in snapshot['sources']}
            return [item(snapshot, sources=[rows.pop('message')]),
                    item(snapshot, 'ignore', action=None, sources=list(rows.values()))]

        runtime = Calendar(initial)
        planner = AgendaPlanner(self.store, runtime)
        planner.run(NOW)
        self.execute_pending(runtime, planner)
        source = self.store.db.execute("SELECT id,content_hash,payload FROM sources WHERE kind='school_event'").fetchone()
        with self.store.db:
            self.store.db.execute("UPDATE sources SET content_hash='another-partial-version',status='pending', "
                                  "payload=json_set(payload,'$.metadata.partial_fields',json('[\"event_range\"]')) WHERE id=?",
                                  (source['id'],))
        runtime.select = lambda snapshot: [item(snapshot, 'ignore', action=None)]
        self.assertEqual(planner.run(NOW)['model_calls'], 1)
        with self.store.db:
            self.store.db.execute("UPDATE sources SET content_hash=?,payload=?,status='pending' WHERE id=?",
                                  (source['content_hash'], source['payload'], source['id']))
        self.assertEqual(planner.run(NOW)['model_calls'], 0)
        self.assertEqual(self.store.get_source(source['id'])['status'], 'analyzed')
        self.assertEqual(len(runtime.writes), 1)

        with self.store.db:
            self.store.db.execute("UPDATE sources SET content_hash='deferred-partial-version',status='pending', "
                                  "payload=json_set(payload,'$.metadata.partial_fields',json('[\"event_range\"]')) WHERE id=?",
                                  (source['id'],))
        runtime.select = lambda snapshot: [item(snapshot)]
        self.assertEqual(planner.run(NOW)['items'][0]['operation'], 'ignore')
        self.assertEqual(self.store.get_source(source['id'])['status'], 'pending')
        with self.store.db:
            self.store.db.execute("UPDATE sources SET content_hash=?,payload=?,status='pending' WHERE id=?",
                                  (source['content_hash'], source['payload'], source['id']))
        self.assertEqual(planner.run(NOW)['model_calls'], 0)
        self.assertEqual(self.store.get_source(source['id'])['status'], 'analyzed')

    def rejected_trip(self, **trip_fields):
        with self.store.db:
            self.store.db.execute("UPDATE sources SET content_hash='fictional-tentative-trip',payload=json_set(payload,'$.text',?) WHERE kind='announcement'",
                ('Planujemy wycieczkę klasy 1x. Termin nie jest potwierdzony.',))
        trip = dict(action(), title='Wycieczka klasy 1x', temporal_kind='event', activity_scope='unknown',
                    description='Termin nie jest potwierdzony.')
        trip.update(trip_fields)
        result, runtime, planner = self.apply(lambda snapshot: [item(snapshot, 'review', review_change='create', action=trip)])
        original = result['items'][0]
        self.store.resolve_proposal(original['proposal_id'], 'ignore')
        return original, runtime, planner

    def confirm_trip(self, original, runtime):
        with self.store.db:
            self.store.db.execute("UPDATE sources SET content_hash='fictional-confirmed-trip',payload=json_set(payload,'$.text',?) WHERE kind='announcement'",
                ('Wycieczka klasy 1x jest potwierdzona 14 marca od 9 do 13. Prosimy o jednego rodzica do pomocy.',))
        runtime.select = lambda snapshot: [item(snapshot, 'review', review_change='update', trip_confirmation=True,
            action_id=original['action_id'], action=dict(action(), title='Wycieczka klasy 1x', temporal_kind='event',
            start='2030-03-14T09:00:00+01:00', end='2030-03-14T13:00:00+01:00', all_day=False))]

    def test_new_trip_confirmation_reviews_same_action_and_preserves_rejection(self):
        original, runtime, planner = self.rejected_trip()
        old_proposal = tuple(self.store.db.execute('SELECT * FROM proposals WHERE id=?', (original['proposal_id'],)).fetchone())
        old_intent = tuple(self.store.db.execute('SELECT * FROM decision_intents WHERE id=?', (original['proposal_id'],)).fetchone())
        self.confirm_trip(original, runtime)
        revised = planner.run(NOW)['items'][0]
        self.assertEqual(revised['operation'], 'review')
        self.assertEqual(revised['action_id'], original['action_id'])
        self.assertNotEqual(revised['proposal_id'], original['proposal_id'])
        proposal = next(p for p in self.store.list_proposals() if p['id'] == revised['proposal_id'])
        self.assertEqual((proposal['kind'], proposal['status'], proposal['start']), ('create', 'review', '2030-03-14T09:00:00+01:00'))
        self.store.set_writes_paused(False)
        self.assertEqual(self.store.queue_operations(NOW), [])
        self.assertEqual(runtime.writes, [])
        self.assertEqual(tuple(self.store.db.execute('SELECT * FROM proposals WHERE id=?', (original['proposal_id'],)).fetchone()), old_proposal)
        self.assertEqual(tuple(self.store.db.execute('SELECT * FROM decision_intents WHERE id=?', (original['proposal_id'],)).fetchone()), old_intent)
        self.assertEqual(planner.run(NOW)['status'], 'unchanged')
        self.assertEqual(len(self.store.list_proposals()), 2)

    def test_repeated_all_day_trip_does_not_open_a_new_review(self):
        tentative = dict(title='🚌 [Planowane] Wycieczka klasy 1x', activity_scope='school', description='')
        original, runtime, planner = self.rejected_trip(**tentative)
        for version, title in enumerate((tentative['title'], '📅 [Planowane] Wycieczka klasy 1x'), 1):
            with self.subTest(title=title):
                self.store.save_message(dict(id='fictional-message', sent_at=NOW.isoformat(),
                    text=f'Komunikat {version}. Nadal planujemy wycieczkę klasy 1x 12 marca.'))
                runtime.select = lambda snapshot: [item(snapshot, 'review', review_change='update',
                    trip_confirmation=True, action_id=original['action_id'],
                    action=dict(action(), title=title, temporal_kind='event'))]
                repeated, = planner.run(NOW)['items']
                self.assertEqual((repeated['operation'], repeated['proposal_id']), ('ignore', original['proposal_id']))
                self.assertEqual(len(self.store.list_proposals()), 1)
        self.assertEqual(runtime.writes, [])

    def test_confirmation_removes_tentative_label_at_the_same_time(self):
        title = '🚌 Wycieczka klasy 1x'
        details = dict(all_day=False, start='2030-03-12T09:00:00+01:00',
                       end='2030-03-12T13:00:00+01:00', description='Zbiórka w szkole.', activity_scope='school')
        original, runtime, planner = self.rejected_trip(**dict(details, title='🚌 [Planowane] Wycieczka klasy 1x'))
        self.store.save_message(dict(id='fictional-message', sent_at=NOW.isoformat(),
            text='Potwierdzamy planowaną wycieczkę klasy 1x 12 marca od 9 do 13. Zbiórka w szkole.'))
        runtime.select = lambda snapshot: [item(snapshot, 'review', review_change='update',
            trip_confirmation=True, action_id=original['action_id'],
            action=dict(details, title=title, temporal_kind='event', due_at=None, optional=False))]
        revised, = planner.run(NOW)['items']
        self.assertEqual((revised['operation'], revised['action_id']), ('review', original['action_id']))
        self.assertNotEqual(revised['proposal_id'], original['proposal_id'])
        self.assertEqual(runtime.writes, [])

    def test_trip_confirmation_preserves_an_approved_trip_and_its_queued_write(self):
        self.store.save_message(dict(id='fictional-message', subject='Wycieczka', sender='Fikcyjna szkoła',
                                     sent_at=NOW.isoformat(), text='Wycieczka klasy 1x odbędzie się 12 marca.'))

        def initial(snapshot):
            trip, other = [], []
            for source in snapshot['sources']:
                refs = trip if source['kind'] == 'message' else other
                refs.append(dict(source_id=source['id'], source_hash=source['content_hash']))
            return [
                item(snapshot, 'review', review_change='create', sources=trip,
                     action=dict(action(), title='Wycieczka klasy 1x', temporal_kind='event')),
                item(snapshot, 'ignore', sources=other, action=None),
            ]

        result, runtime, planner = self.apply(initial)
        original = result['items'][0]
        self.store.resolve_proposal(original['proposal_id'], 'approve')
        self.store.set_writes_paused(False)
        queued, = self.store.queue_operations(NOW)
        pending = self.store.pending_operations()

        cases = [('2030-03-15', False), ('invalid-date', False), ('2030-03-15', True)]
        for version, (start, fresh) in enumerate(cases, 1):
            with self.subTest(start=start, fresh=fresh):
                body = ('Potwierdzamy wycieczkę klasy 1x na 15 marca.' if fresh
                        else f'Zmieniono numer sali biblioteki na {version}.')
                with self.store.db:
                    self.store.db.execute(
                        "UPDATE sources SET content_hash=?,payload=json_set(payload,'$.text',?) WHERE kind='announcement'",
                        (f'fictional-announcement-{version}', body))

                def proposed_confirmation(snapshot):
                    if fresh:
                        source = next(source for source in snapshot['sources'] if source['kind'] == 'announcement')
                    else:
                        source = next(source for source in snapshot['source_catalog'] if source['kind'] == 'message')
                        self.assertNotIn(source['id'], {changed['id'] for changed in snapshot['sources']})
                    return [
                        item(snapshot, 'review', review_change='update', trip_confirmation=True,
                             action_id=original['action_id'],
                             sources=[dict(source_id=source['id'], source_hash=source['content_hash'])],
                             action=dict(action(), title='Wycieczka klasy 1x', temporal_kind='event', start=start)),
                        item(snapshot, 'ignore', action=None),
                    ]

                runtime.select = proposed_confirmation
                preview = planner.run(NOW, preview=True)
                self.assertEqual(preview['status'], 'preview')
                self.assertEqual(self.store.pending_operations(), pending)
                committed = planner.run(NOW)
                self.assertEqual(committed['model_calls'], 0)
                ignored, unrelated = committed['items']
                self.assertEqual((ignored['operation'], ignored['proposal_id']), ('ignore', original['proposal_id']))
                self.assertEqual(unrelated['operation'], 'ignore')
                approved, = self.store.list_proposals()
                self.assertEqual((approved['id'], approved['status'], approved['user_approved']),
                                 (original['proposal_id'], 'pending', True))
                self.assertEqual(self.store.pending_operations(), pending)

        self.assertEqual(runtime.writes, [])
        self.execute_pending(runtime, planner)
        written, = runtime.writes
        self.assertEqual(written['operation_id'], queued['operation_id'])

    def test_new_trip_approval_governs_after_later_inference_and_one_calendar_write(self):
        from app.agenda import _rejected
        original, runtime, planner = self.rejected_trip()
        self.confirm_trip(original, runtime)
        revised = planner.run(NOW)['items'][0]
        self.assertEqual(revised['operation'], 'review')
        self.store.resolve_proposal(revised['proposal_id'], 'approve')
        runtime.select = lambda snapshot: [item(snapshot, 'link', action_id=original['action_id'], action=None)]
        planner.run(NOW)  # New human decision with both approval and rejection history.
        entry = self.snapshot()['agenda'][0]
        self.assertEqual(entry['current_decision'], {'user_approved': True})
        self.assertTrue(any((decision.get('proposal') or decision).get('user_rejected') for decision in entry['decisions']))
        self.assertFalse(_rejected(entry))
        self.store.set_writes_paused(False)
        self.assertEqual(len(self.execute_pending(runtime, planner)), 1)
        self.assertEqual(self.store.queue_operations(NOW), [])
        self.assertEqual(len(runtime.writes), 1)
        self.assertEqual(planner.run(NOW)['status'], 'unchanged')
        with self.store.db:
            self.store.db.execute("UPDATE sources SET content_hash='fictional-later-trip-update' WHERE kind='announcement'")
        runtime.select = lambda snapshot: [item(snapshot, 'update', action_id=original['action_id'],
            action=dict(action(), title='Wycieczka klasy 1x', start='2030-03-15'))]
        changed = planner.run(NOW)['items'][0]
        self.assertEqual(changed['operation'], 'review')
        self.assertEqual(changed['review_change'], 'update')
        self.assertFalse(_rejected(self.snapshot(runtime.events)['agenda'][0]))
        self.assertEqual(len(runtime.writes), 1)

    def test_parent_click_without_source_change(self):
        original, runtime, planner = self.rejected_trip()
        self.confirm_trip(original, runtime)
        revised = planner.run(NOW)['items'][0]
        self.assertEqual(revised['operation'], 'review')
        self.store.resolve_proposal(revised['proposal_id'], 'ignore')
        calls = runtime.calls
        repeated = planner.run(NOW)
        self.assertEqual((repeated['items'], repeated['model_calls'], runtime.calls), ([], 0, calls))
        self.assertEqual(planner.run(NOW)['status'], 'unchanged')
        self.assertEqual(len(self.store.list_proposals()), 2)
        self.assertEqual(runtime.writes, [])

    def test_reconfirmation_guards_require_changed_available_referenced_school_body(self):
        from app.agenda import _prepare_item
        from app.agenda_incremental import assemble_incremental_snapshot
        original, runtime, _ = self.rejected_trip()
        self.confirm_trip(original, runtime)
        snapshot, _ = assemble_incremental_snapshot(self.store, {}, current=NOW)
        for mode in ('context', 'catalog', 'deleted', 'retained', 'substitution', 'unreferenced', 'same_version',
                     'unchanged', 'ordinary_review', 'automatic', 'cancel', 'extracurricular', 'candidate', 'offer'):
            with self.subTest(mode=mode):
                selected = copy.deepcopy(snapshot)
                proposed = runtime.select(selected)[0]
                changed = next(source for source in selected['sources'] if source['kind'] == 'announcement')
                if mode == 'context':
                    changed['source_role'] = 'context'
                elif mode == 'catalog':
                    selected['sources'] = [source for source in selected['sources'] if source != changed]
                elif mode in ('deleted', 'retained'):
                    changed['body_available'] = False
                    changed['deleted'] = mode == 'deleted'
                    changed['status'] = mode
                elif mode == 'substitution':
                    changed['kind'] = 'substitution'
                elif mode == 'unreferenced':
                    proposed['sources'] = [ref for ref in proposed['sources'] if ref['source_id'] != changed['id']]
                elif mode in ('same_version', 'unchanged'):
                    target = next(entry for entry in selected['agenda'] if entry['id'] == original['action_id'])
                    if mode == 'same_version':
                        target['links'].extend(proposed['sources'])
                    else:
                        target['action']['activity_scope'] = 'school'
                        proposed['action'] = target['action']
                elif mode == 'ordinary_review':
                    del proposed['trip_confirmation']
                elif mode == 'automatic':
                    proposed.update(operation='update', review_change=None)
                elif mode == 'cancel':
                    proposed.update(review_change='cancel', action=None)
                elif mode == 'extracurricular':
                    proposed['action']['activity_scope'] = 'extracurricular'
                elif mode == 'candidate':
                    proposed['candidate_action_ids'] = [original['action_id']]
                elif mode == 'offer':
                    proposed['new_offer_key'] = 'fictional-offer'
                prepared, proposal = _prepare_item(self.store, selected, proposed, 'fictional-guard-plan', 0, NOW)
                self.assertEqual(prepared['operation'], 'ignore')
                self.assertIsNone(proposal)
        self.assertEqual(runtime.writes, [])

    def test_reconfirmation_cannot_reopen_implicit_school_offer_membership(self):
        result, runtime, planner = self.apply(lambda snapshot: [item(snapshot, 'review', review_change='create',
            action=dict(action(), title='Wycieczka klasy 1x', temporal_kind='event', start='2030-03-%02d' % day),
            new_offer_key='fictional-class-offer') for day in (12, 13)])
        target = result['items'][0]['action_id']
        group = self.store.list_proposal_groups()[0]
        # Legacy rejection authority may coexist with still-open membership.
        with self.store.db:
            self.store.db.execute('INSERT INTO canonical_decisions VALUES (?,?,?)',
                (target, '{"user_rejected":true}', NOW.isoformat()))
            self.store.db.execute("UPDATE sources SET content_hash='fictional-new-class-offer-confirmation' WHERE kind='announcement'")
        runtime.select = lambda snapshot: [item(snapshot, 'review', action_id=target, review_change='update',
            trip_confirmation=True, action=dict(action(), title='Wycieczka klasy 1x', temporal_kind='event', start='2030-03-15'))]
        guarded = planner.run(NOW)['items'][0]
        self.assertEqual(guarded['operation'], 'ignore')
        self.assertEqual(len(self.store.list_proposals()), 2)
        self.assertEqual(self.store.list_proposal_groups()[0]['status'], group['status'])
        self.assertEqual(self.store.queue_operations(NOW), [])
        self.assertEqual(runtime.writes, [])

    def test_v8_authority_baseline_does_not_replay_history_on_v9_upgrade(self):
        from app.agenda_incremental import assemble_incremental_snapshot
        from app.core import digest
        original, runtime, planner = self.rejected_trip()
        runtime.select = lambda snapshot: [item(snapshot, 'ignore', action=None)]
        planner.run(NOW)  # The old rejection and its exact source versions were handled.
        previous = self.snapshot()
        old_authority = {}
        for entry in previous['agenda']:
            controlled = any(entry['action'].get(flag) for flag in
                ('user_approved', 'user_edited', 'user_rejected', 'deletion_approved'))
            old_authority[entry['id']] = digest({'decisions': entry['decisions'],
                'human_action': entry['action'] if controlled else {}, 'calendar': entry['calendar']})
        with self.store.db:
            self.store.db.execute("UPDATE settings SET value=? WHERE key='agenda_authority_baseline'", (json.dumps(old_authority),))
            self.store.db.execute("UPDATE settings SET value='fictional-v8-content-baseline' WHERE key='agenda_baseline_hash'")
        upgraded, _ = assemble_incremental_snapshot(self.store, {}, current=NOW)
        self.assertEqual(upgraded['sources'], [])
        self.assertEqual(len(upgraded['source_catalog']), 3)
        self.assertEqual(runtime.writes, [])

    def test_scoped_cleanup_retires_only_unwritten_review_without_replaying_sources(self):
        from app.agenda_incremental import assemble_incremental_snapshot
        from app.source_admin import cleanup_existing

        def reviews(snapshot):
            return [item(snapshot, 'review', review_change='create',
                         action=dict(action(), title='Fikcyjna propozycja %d' % index),
                         sources=[{'source_id': source['id'], 'source_hash': source['content_hash']}])
                    for index, source in enumerate(snapshot['sources'])]

        result, runtime, planner = self.apply(reviews)
        target = result['items'][0]['proposal_id']
        others = [entry['proposal_id'] for entry in result['items'][1:]]
        before = {table: [tuple(row) for row in self.store.db.execute('SELECT * FROM ' + table + ' ORDER BY 1')]
                  for table in ('agenda_processed_sources', 'action_sources', 'canonical_decisions',
                                'decision_intents', 'events', 'operations')}
        other_proposals = [tuple(self.store.db.execute('SELECT * FROM proposals WHERE id=?', (pid,)).fetchone())
                           for pid in others]
        other_actions = [tuple(row) for row in self.store.db.execute(
            'SELECT * FROM canonical_actions WHERE proposal_id<>? ORDER BY id', (target,))]
        path = self.path.parent / 'fictional-scoped-cleanup.json'
        request = {'changes': [{'proposal_id': target,
                               'reason': 'Fikcyjna korekta: same godziny dostępu nie stanowią aktywności ucznia.'}]}
        self.assertEqual(cleanup_existing(self.store, plan_path=path, request=request)['status'], 'preview')
        self.assertEqual(cleanup_existing(self.store, plan_path=path, apply=True)['calendar_writes'], 0)
        self.assertEqual(self.store.db.execute('SELECT status FROM proposals WHERE id=?', (target,)).fetchone()[0], 'superseded')
        self.assertEqual(other_proposals, [tuple(self.store.db.execute('SELECT * FROM proposals WHERE id=?', (pid,)).fetchone())
                                           for pid in others])
        self.assertEqual(other_actions, [tuple(row) for row in self.store.db.execute(
            'SELECT * FROM canonical_actions WHERE proposal_id<>? ORDER BY id', (target,))])
        for table, rows in before.items():
            self.assertEqual(rows, [tuple(row) for row in self.store.db.execute('SELECT * FROM ' + table + ' ORDER BY 1')])
        snapshot, _ = assemble_incremental_snapshot(self.store, {}, current=NOW)
        self.assertEqual(snapshot['sources'], [])
        self.assertEqual(len(snapshot['source_catalog']), 3)
        self.assertEqual(runtime.writes, [])

    def test_planner_policy_change_invalidates_reuse_without_reselecting_ignored_history(self):
        from app.agenda import AGENDA_VERSION
        from app.agenda_incremental import INCREMENTAL_VERSION

        self.assertEqual(AGENDA_VERSION, INCREMENTAL_VERSION)
        result, runtime, planner = self.apply(lambda snapshot: [item(snapshot, 'ignore', action=None)])
        ledger = [tuple(row) for row in self.store.db.execute('SELECT * FROM agenda_processed_sources ORDER BY source_id')]
        self.assertEqual(planner.run(NOW)['status'], 'unchanged')
        from app.agenda_incremental import assemble_incremental_snapshot
        before, previous = assemble_incremental_snapshot(self.store, {}, current=NOW)
        with patch('app.agenda.AGENDA_VERSION', 'fictional-new-policy'), \
             patch('app.agenda_incremental.INCREMENTAL_VERSION', 'fictional-new-policy'):
            snapshot, contract = assemble_incremental_snapshot(self.store, {}, current=NOW)
            self.assertEqual(snapshot['sources'], [])
            self.assertEqual(len(snapshot['source_catalog']), 3)
            self.assertNotEqual(snapshot['snapshot_hash'], before['snapshot_hash'])
            self.assertNotEqual(contract['full_snapshot_hash'], previous['full_snapshot_hash'])
            self.assertFalse(planner.run(NOW)['reused'])
        self.assertEqual(ledger, [tuple(row) for row in self.store.db.execute('SELECT * FROM agenda_processed_sources ORDER BY source_id')])
        self.assertEqual(runtime.writes, [])

    def test_wire_policy_hash_invalidates_preview_without_replaying_processed_sources(self):
        import tempfile
        from pathlib import Path
        from app.agenda import SCHEMAS
        self.ready()
        runtime = Calendar(lambda snapshot: [item(snapshot)] if snapshot['sources'] else [])
        planner = AgendaPlanner(self.store, runtime)
        with tempfile.TemporaryDirectory() as directory:
            schemas = Path(directory)
            for name in ('agenda_plan.md', 'agenda_plan.json', 'agenda_internal.json'):
                (schemas / name).write_text((SCHEMAS / name).read_text())
            (schemas / 'agenda_plan.md').write_text('Fictional preceding wire policy.\n' + (SCHEMAS / 'agenda_plan.md').read_text())
            with patch('app.agenda.SCHEMAS', schemas):
                planner.run(NOW)
                planner.run(NOW, preview=True)
                previous = self.store.latest_agenda_plan(preview=True)
        ledger = [tuple(row) for row in self.store.db.execute('SELECT * FROM agenda_processed_sources ORDER BY source_id')]
        before_calls = runtime.calls
        result = planner.run(NOW)
        self.assertEqual(result['model_calls'], 0)
        self.assertFalse(result['reused'])
        self.assertEqual(runtime.calls, before_calls)
        self.assertEqual(result['source_count'], 0)
        current = self.store.latest_agenda_plan()
        self.assertNotEqual(previous['input_hash'], current['input_hash'])
        self.assertNotEqual(previous['metadata']['request_hash'], current['metadata']['request_hash'])
        self.assertEqual(ledger, [tuple(row) for row in self.store.db.execute('SELECT * FROM agenda_processed_sources ORDER BY source_id')])
        self.assertEqual(runtime.writes, [])

    def saved_cancellation_preview(self, aid, events, proposed=None):
        from fastapi.testclient import TestClient
        from app.web import create_app
        from scripts.agenda_fixture import fixed_time

        snapshot = self.snapshot(events)
        change = item(snapshot, 'review', action_id=aid, action=proposed, review_change='cancel',
                      reason='Nowy komunikat organizatora.')
        before = self.store.db.total_changes
        with fixed_time(NOW):
            saved = materialize_plan(self.store, snapshot, plan(snapshot, [change]), events,
                                     current=NOW, preview=True)
        self.assertEqual(saved['status'], 'preview')
        self.assertEqual(self.store.db.total_changes, before + 1)
        app = create_app(self.store, lambda: self.fail('preview requested sync'),
                         config=TEST_CONFIG, demo_mode=True, now=lambda: NOW)
        with TestClient(app, client=('127.0.0.1', 50001)) as client:
            for _ in range(2):
                page = client.get('/preview')
                self.assertEqual(page.status_code, 200)
                self.assertNotIn('<form', page.text)
                self.assertIn('Historyczny podgląd', page.text)
        self.assertEqual(self.store.db.total_changes, before + 1)
        card = page.text.split('<article class="planned"', 1)[1].split('</article>', 1)[0]
        self.assertIn('Proponowane odwołanie', card)
        self.assertIn('Podgląd nie odwołał wydarzenia', card)
        self.assertIn('/actions/' + aid, card)
        self.assertNotIn('Proponowana zmiana wobec obecnego działania', card)
        return card

    def test_preview_cancellation_without_action_uses_confirmed_event(self):
        result, runtime, planner = self.apply(lambda snapshot: [item(snapshot)])
        self.store.set_writes_paused(False)
        self.execute_pending(runtime, planner)
        card = self.saved_cancellation_preview(result['items'][0]['action_id'], runtime.events)
        self.assertIn('Przynieść papier', card)
        self.assertIn('12.03.2030', card)
        self.assertEqual(len(self.store.list_events()), 1)
        self.assertEqual([op['action'] for op in runtime.writes], ['create'])
        self.assertEqual(self.store.pending_operations(), [])

    def test_preview_cancellation_with_action_does_not_misidentify_calendar_entry(self):
        event = self.inventory()
        card = self.saved_cancellation_preview('existing-action', {event['id']:event}, action())
        self.assertIn('Uroczystość', card)
        self.assertIn('12.03.2030, 10:30', card)
        self.assertNotIn('Przynieść papier', card)

    def test_preview_cancellation_without_record_is_explicit(self):
        result, runtime, _ = self.apply(lambda snapshot: [item(snapshot)])
        card = self.saved_cancellation_preview(result['items'][0]['action_id'], runtime.events)
        self.assertIn('Brak potwierdzonych danych wpisu do odwołania', card)
        self.assertNotIn('Ostatni znany wpis', card)
        self.assertEqual(runtime.writes, [])

    def approved_cancel(self):
        result, runtime, planner = self.apply(lambda snapshot: [item(snapshot)])
        self.store.set_writes_paused(False)
        self.execute_pending(runtime, planner)
        target = self.store.list_events()[0]['id']
        aid = result['items'][0]['action_id']
        runtime.select = lambda snapshot: [item(snapshot, 'review', action_id=aid,
                                               review_change='cancel', action=None)]
        snapshot = self.snapshot(runtime.events)
        cancellation = materialize_plan(self.store, snapshot, plan(snapshot, runtime.select(snapshot)),
                                        runtime.events, current=NOW)['items'][0]
        self.store.resolve_proposal(cancellation['proposal_id'], 'confirm_cancel')
        return aid, cancellation['proposal_id'], target, runtime, planner

    def test_approved_pending_cancel_survives_duplicate_model_review_and_queues_once(self):
        aid, pid, target, runtime, planner = self.approved_cancel()
        before = tuple(self.store.db.execute('SELECT * FROM decision_intents WHERE id=?', (pid,)).fetchone())
        runtime.select = lambda snapshot: [item(snapshot, 'review', action_id=aid,
            review_change='cancel', action=dict(action(), title='Opis modelu zmieniony',
                                              description='Inne uzasadnienie odwołania.', optional=True))]
        from app.agenda import _prepare_item
        snapshot = self.snapshot(runtime.events)
        repeated, proposal = _prepare_item(self.store, snapshot, runtime.select(snapshot)[0],
                                           'fictional-repeated-cancel', 0, NOW)
        self.assertIsNone(proposal)
        self.assertEqual((repeated['operation'], repeated['proposal_id']), ('link', pid))
        self.assertEqual(planner.run(NOW)['model_calls'], 0)
        retained = next(p for p in self.store.list_proposals() if p['id'] == pid)
        self.assertEqual(retained['status'], 'pending')
        self.assertTrue(retained['user_approved'] and retained['deletion_approved'])
        self.assertEqual(tuple(self.store.db.execute('SELECT * FROM decision_intents WHERE id=?', (pid,)).fetchone()), before)
        self.assertEqual(self.store.get_action(aid)['proposal_id'], pid)
        queued = self.store.queue_operations(NOW)
        self.assertEqual([(op['action'], op['proposal_id'], op['event_id']) for op in queued], [('cancel', pid, target)])
        self.assertEqual(self.store.queue_operations(NOW), [])
        self.assertEqual(planner.run(NOW)['status'], 'unchanged')
        self.assertEqual(len(self.store.pending_operations()), 1)
        operation = self.store.pending_operations()[0]
        self.assertTrue(self.store.claim_operation(operation['operation_id'], expected_operation=operation))
        self.store.record_result(operation['operation_id'], runtime.execute(operation), agenda_calendar=planner.calendar, current=NOW)
        self.assertEqual(self.store.queue_operations(NOW), [])
        self.assertEqual(len([op for op in runtime.writes if op['action'] == 'cancel']), 1)
        self.assertEqual(self.store.list_events(), [])
        self.assertEqual(self.store.list_events(include_cancelled=True)[0]['id'], target)
        calls = runtime.calls
        self.assertEqual(planner.run(NOW)['status'], 'unchanged')
        self.assertEqual(runtime.calls, calls)

    def test_changed_source_does_not_reuse_pending_cancel_approval(self):
        aid, pid, target, runtime, planner = self.approved_cancel()
        with self.store.db:
            self.store.db.execute("UPDATE sources SET content_hash='new-material-information' WHERE kind='announcement'")
        revised = planner.run(NOW)['items'][0]
        self.assertEqual(revised['operation'], 'review')
        self.assertNotEqual(revised['proposal_id'], pid)
        self.assertFalse(self.store.get_action(aid)['payload']['deletion_approved'])
        self.assertEqual(self.store.queue_operations(NOW), [])
        self.assertIsNotNone(self.store.db.execute('SELECT 1 FROM decision_intents WHERE id=?', (pid,)).fetchone())

    def test_external_edit_does_not_reuse_pending_cancel_approval(self):
        aid, pid, target, runtime, planner = self.approved_cancel()
        runtime.events[target]['summary'] = 'Ręczna zmiana Calendar'
        revised = planner.run(NOW)['items'][0]
        self.assertEqual(revised['operation'], 'review')
        self.assertNotEqual(revised['proposal_id'], pid)
        self.assertEqual(self.store.queue_operations(NOW), [])

    def test_changed_owned_target_does_not_reuse_pending_cancel_approval(self):
        aid, pid, target, runtime, planner = self.approved_cancel()
        replacement = 'fictional-replacement-target'
        runtime.events[replacement] = dict(runtime.events.pop(target), id=replacement)
        with self.store.db:
            self.store.db.execute('UPDATE events SET id=?,snapshot=? WHERE id=?',
                                  (replacement, json.dumps(runtime.events[replacement]), target))
        revised = planner.run(NOW)['items'][0]
        self.assertEqual(revised['operation'], 'review')
        self.assertNotEqual(revised['proposal_id'], pid)
        self.assertEqual(self.store.get_action(aid)['payload']['event_id'], replacement)
        self.assertEqual(self.store.queue_operations(NOW), [])

    def test_different_change_kind_does_not_inherit_cancel_approval(self):
        aid, pid, target, runtime, planner = self.approved_cancel()
        runtime.select = lambda snapshot: [item(snapshot, 'review', action_id=aid,
            review_change='update', action=dict(action(), title='Nowa czynność'))]
        with self.store.db:
            self.store.db.execute("UPDATE sources SET content_hash='different-change' WHERE kind='announcement'")
        revised = planner.run(NOW)['items'][0]
        self.assertEqual(revised['operation'], 'review')
        self.assertNotEqual(revised['proposal_id'], pid)
        self.assertEqual(self.store.queue_operations(NOW), [])

    def test_unknown_cancel_write_cannot_reuse_or_bypass_pending_approval(self):
        aid, pid, target, runtime, planner = self.approved_cancel()
        operation = self.store.queue_operations(NOW)[0]
        self.assertTrue(self.store.claim_operation(operation['operation_id'], expected_operation=operation))
        self.store.record_result(operation['operation_id'], {'status': 'unknown'}, agenda_calendar=planner.calendar, current=NOW)
        with self.store.db:
            self.store.db.execute("UPDATE sources SET content_hash='change-during-cancel' WHERE kind='announcement'")
        revised = planner.run(NOW)['items'][0]
        self.assertEqual(revised['operation'], 'review')
        with self.assertRaisesRegex(ValueError, 'prior write'):
            self.store.resolve_proposal(revised['proposal_id'], 'confirm_cancel')
        self.assertEqual(self.store.queue_operations(NOW), [])

    def test_three_sources_one_action_review_is_local_and_replay_skips_inference(self):
        result, runtime, planner = self.apply(lambda snapshot: [item(snapshot),
            item(snapshot, 'review', review_change='create', action=None, reason='Odbiorca lub data wymaga decyzji.')])
        self.assertEqual(result['model_calls'], 1)
        self.assertEqual(len(self.store.list_actions()), 2)
        clear = next(entry for entry in result['items'] if entry['operation'] == 'create')
        self.assertEqual(len(self.store.get_action(clear['action_id'])['source_links']), 3)
        self.store.set_writes_paused(False)
        self.assertEqual(len(self.execute_pending(runtime, planner)), 1)
        self.assertEqual(len(runtime.writes), 1)
        self.assertEqual(planner.run(NOW)['status'], 'unchanged')
        self.assertEqual(runtime.calls, 1)
        self.assertEqual(len(self.store.list_events()), 1)
        self.assertEqual(self.store.agenda_status()['latest_plan']['status'], 'applied')

    def test_omitted_legacy_pending_requires_review_but_explicit_approval_keeps_ids(self):
        raw = dict(action(), kind='create', confidence='high', needs_review=False,
                   source_quote='Klasa 1x przynosi papier do 12 marca.')
        legacy, approved = self.store.save_proposals('fictional-message',
            [raw, dict(raw, title='Drugi obowiązek', start='2030-03-13')], NOW)
        self.store.resolve_proposal(approved['id'], 'approve')
        before_ids = {entry['id'] for entry in self.store.list_actions()}
        self.assertNotIn('canonical_action_id', legacy)
        self.apply(lambda snapshot: [item(snapshot, 'ignore', action=None)])
        queued = self.store.queue_operations(NOW)
        self.assertEqual([operation['proposal_id'] for operation in queued], [approved['id']])
        proposals = {entry['id']: entry for entry in self.store.list_proposals()}
        self.assertEqual(proposals[legacy['id']]['status'], 'review')
        self.assertEqual(proposals[approved['id']]['status'], 'pending')
        self.assertTrue(proposals[approved['id']]['user_approved'])
        self.assertEqual({entry['id'] for entry in self.store.list_actions()}, before_ids)
        self.assertEqual(set(proposals), {legacy['id'], approved['id']})

    def test_omitted_legacy_already_queued_operation_cannot_be_claimed(self):
        raw = dict(action(), kind='create', confidence='high', needs_review=False,
                   source_quote='Klasa 1x przynosi papier do 12 marca.')
        legacy = self.store.save_proposals('fictional-message', [raw], NOW)[0]
        operation = self.store.queue_operations(NOW)[0]
        self.apply(lambda snapshot: [item(snapshot, 'ignore', action=None)])
        self.store.set_writes_paused(False)
        self.assertFalse(self.store.claim_operation(operation['operation_id'], expected_operation=operation))
        self.assertEqual(self.store.list_proposals()[0]['id'], legacy['id'])
        self.assertEqual(self.store.list_proposals()[0]['status'], 'review')
        saved = self.store.db.execute('SELECT id,status,attempts FROM operations').fetchone()
        self.assertEqual(tuple(saved), (operation['operation_id'], 'review', 0))
        self.assertEqual(self.store.list_events(), [])

    def test_fresh_link_refreshes_unwritten_refs_without_replacing_human_intent(self):
        result, runtime, planner = self.apply(lambda snapshot: [item(snapshot)])
        original = result['items'][0]
        self.store.resolve_proposal(original['proposal_id'], 'approve', {'title': 'Tytuł wybrany przez rodzica'})
        with self.store.db:
            self.store.db.execute("UPDATE sources SET content_hash='fresh-announcement' WHERE kind='announcement'")
        self.assertEqual(self.store.queue_operations(NOW), [])
        before = self.store.list_proposals()[0]
        runtime.select = lambda snapshot: [item(snapshot, 'link', action_id=original['action_id'], action=None,
            sources=[{'source_id': source['id'], 'source_hash': source['content_hash']}
                     for source in snapshot['source_catalog']])]
        linked = planner.run(NOW)
        after = self.store.list_proposals()[0]
        self.assertEqual(linked['items'][0]['proposal_id'], original['proposal_id'])
        self.assertEqual(after['id'], before['id'])
        for key in ('title', 'user_approved', 'user_edited', 'status'):
            self.assertEqual(after[key], before[key])
        self.assertEqual(len(after['agenda_sources']), 3)
        self.assertEqual(next(ref['source_hash'] for ref in after['agenda_sources']
                              if ref['source_id'].startswith('announcement:')), 'fresh-announcement')
        # A link alone does not clear a review created by the stale-source guard.
        self.assertEqual(after['status'], 'review')
        self.store.resolve_proposal(after['id'], 'approve')
        self.assertEqual([op['proposal_id'] for op in self.store.queue_operations(NOW)], [before['id']])
        self.assertEqual(len(self.store.list_actions()), 1)
        self.assertEqual(runtime.writes, [])

    def changed_approved_message(self):
        result, runtime, planner = self.apply(lambda snapshot: [item(snapshot, 'review', review_change='create',
            action=dict(action(), temporal_kind='event', activity_scope='extracurricular'),
            sources=[{'source_id': source['id'], 'source_hash': source['content_hash']}
                     for source in sorted(snapshot['sources'], key=lambda source: source['kind'] != 'message')])])
        original = result['items'][0]
        approved = self.store.resolve_proposal(original['proposal_id'], 'approve', {'title': 'Tytuł rodzica'})
        self.store.set_writes_paused(False)
        operation, = self.store.queue_operations(NOW)
        message = self.store.get_message('fictional-message')
        self.store.save_message({**message, 'text': message['text'] + ' Dziękujemy!'})
        return original, approved, operation, runtime, planner

    def test_changed_message_waits_for_its_exact_link_then_executes_the_same_approval(self):
        original, approved, operation, runtime, planner = self.changed_approved_message()
        self.assertFalse(self.store.claim_operation(operation['operation_id'], expected_operation=operation))
        self.assertEqual(self.store.queue_operations(NOW), [])
        self.assertEqual(self.store.pending_operations(), [])
        pending, = self.store.list_proposals()
        self.assertEqual(pending['status'], 'pending')
        self.assertTrue(pending['user_approved'])

        runtime.select = lambda snapshot: [item(snapshot, 'link', action=None, action_id=original['action_id'],
            sources=[{'source_id': source['id'], 'source_hash': source['content_hash']}
                     for source in snapshot['source_catalog'] if source['kind'] != 'message']),
            item(snapshot, 'ignore', action=None,
                 sources=[{'source_id': source['id'], 'source_hash': source['content_hash']}
                          for source in snapshot['sources'] if source['kind'] == 'message'])]
        planner.run(NOW)
        self.execute_pending(runtime, planner)
        self.assertEqual(runtime.writes, [])
        self.assertEqual(self.store.list_proposals()[0]['agenda_sources'], approved['agenda_sources'])

        message = self.store.get_message('fictional-message')
        self.store.save_message({**message, 'text': message['text'] + ' Pozdrawiamy!'})
        runtime.select = lambda snapshot: [item(snapshot, 'link', action=None, action_id=original['action_id'])]
        linked, = planner.run(NOW)['items']
        self.assertEqual(linked['proposal_id'], approved['id'])
        self.execute_pending(runtime, planner)
        applied, = self.store.list_proposals()
        self.assertEqual((applied['id'], applied['status'], applied['title']), (approved['id'], 'applied', approved['title']))
        self.assertTrue(applied['user_approved'])
        self.assertEqual([write['operation_id'] for write in runtime.writes], [operation['operation_id']])
        self.assertEqual(planner.run(NOW)['status'], 'unchanged')

    def test_changed_message_with_moved_action_requires_new_approval(self):
        original, approved, operation, runtime, planner = self.changed_approved_message()
        runtime.select = lambda snapshot: [item(snapshot, 'update', action_id=original['action_id'],
            action=dict(action(), temporal_kind='event', activity_scope='extracurricular', start='2030-03-19'))]
        revision, = planner.run(NOW)['items']
        self.assertEqual((revision['operation'], revision['action_id']), ('review', original['action_id']))
        previous = next(proposal for proposal in self.store.list_proposals() if proposal['id'] == approved['id'])
        self.assertEqual(previous['status'], 'superseded')
        self.assertTrue(previous['user_approved'])
        current, = self.store.list_proposals('review')
        self.assertFalse(current['user_approved'])
        self.assertEqual(current['start'], '2030-03-19')
        self.assertFalse(self.store.claim_operation(operation['operation_id'], expected_operation=operation))
        self.execute_pending(runtime, planner)
        self.assertEqual(runtime.writes, [])

    def test_changed_message_link_preserves_a_rejection(self):
        original, approved, operation, runtime, planner = self.changed_approved_message()
        self.store.resolve_proposal(approved['id'], 'ignore')
        runtime.select = lambda snapshot: [item(snapshot, 'link', action=None, action_id=original['action_id'])]
        planner.run(NOW)
        rejected, = self.store.list_proposals()
        self.assertEqual((rejected['id'], rejected['status']), (approved['id'], 'ignored'))
        self.assertTrue(rejected['user_rejected'])
        self.assertFalse(self.store.claim_operation(operation['operation_id'], expected_operation=operation))
        self.execute_pending(runtime, planner)
        self.assertEqual(runtime.writes, [])

    def test_preview_isolated_and_failed_plan_has_safe_separate_status(self):
        self.ready()
        tables = ('proposals', 'canonical_actions', 'decision_intents', 'operations', 'proposal_groups', 'action_sources')
        before = {table: [tuple(row) for row in self.store.db.execute('SELECT * FROM ' + table)] for table in tables}
        runtime = Calendar(lambda snapshot: [item(snapshot)])
        planner = AgendaPlanner(self.store, runtime)
        self.assertEqual(planner.run(NOW, preview=True)['status'], 'preview')
        self.assertEqual(before, {table: [tuple(row) for row in self.store.db.execute('SELECT * FROM ' + table)] for table in tables})
        self.assertIsNone(self.store.agenda_status()['latest_plan'])
        self.assertEqual(self.store.agenda_status()['latest_preview']['status'], 'preview')
        with self.store.db:
            self.store.db.execute("UPDATE sources SET content_hash='new-input-for-failure' WHERE kind='announcement'")
        runtime.select = lambda snapshot: [item(snapshot, 'link', action_id='foreign', action=None)]
        with self.assertRaisesRegex(RuntimeFailure, 'agenda_action_reference_invalid'):
            planner.run(NOW)
        self.assertEqual(self.store.pending_operations(), [])
        status = self.store.agenda_status()
        self.assertEqual(status['latest_plan']['error_code'], 'agenda_action_reference_invalid')
        self.assertNotIn('payload', status['latest_plan'])

    def test_exact_snapshot_preview_reused_by_preview_and_active_without_more_inference(self):
        self.ready()
        runtime = Calendar(lambda snapshot: [item(snapshot)])
        planner = AgendaPlanner(self.store, runtime)
        self.assertEqual(planner.run(NOW, preview=True)['model_calls'], 1)
        self.assertEqual(planner.run(NOW, preview=True)['model_calls'], 0)
        self.assertEqual(self.store.list_actions(), [])
        applied = planner.run(NOW)
        self.assertEqual(applied['model_calls'], 0)
        self.assertTrue(applied['reused'])
        self.assertEqual(len(self.store.list_actions()), 1)
        self.assertEqual(runtime.calls, 1)

    def test_concurrent_decision_invalidates_plan_without_any_materialization(self):
        self.ready()
        runtime = Calendar(lambda snapshot: [item(snapshot)])
        runtime.on_plan = lambda: self.store.set_setting('source_learner_context', json.dumps({'id': 'fictional-child', 'class_id': '1x', 'role': 'changed'}))
        with self.assertRaisesRegex(RuntimeFailure, 'agenda_plan_stale'):
            AgendaPlanner(self.store, runtime).run(NOW)
        self.assertEqual(self.store.list_proposals(), [])
        self.assertEqual(self.store.pending_operations(), [])

    def test_materialization_failure_rolls_back_plan_and_all_group_members(self):
        self.ready()
        snapshot = self.snapshot()
        orphan = item(snapshot, 'review', review_change='create', new_offer_key='incomplete-offer')
        with self.assertRaisesRegex(RuntimeFailure, 'agenda_group_reference_invalid'):
            materialize_plan(self.store, snapshot, plan(snapshot, [item(snapshot), orphan]), {}, current=NOW)
        self.assertEqual(self.store.list_proposals(), [])
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM agenda_plans').fetchone()[0], 0)

    def test_own_timeout_reconciles_without_second_create_and_skips_next_plan(self):
        result, runtime, planner = self.apply(lambda snapshot: [item(snapshot)])
        self.store.set_writes_paused(False)
        runtime.timeout_after_write = True
        self.execute_pending(runtime, planner)
        unknown = self.store.reconcile_operations()[0]
        outcome = runtime.execute(unknown)
        self.assertTrue(outcome['reconciled'])
        self.store.record_result(unknown['operation_id'], outcome, agenda_calendar=planner.calendar, current=NOW)
        self.assertEqual(len(runtime.writes), 1)
        self.assertEqual(planner.run(NOW)['status'], 'unchanged')
        self.assertEqual(runtime.calls, 1)

    def test_new_agenda_revision_targets_known_create_after_verification_conflict(self):
        from test_runtime import FakeRuntime

        initial, runtime, planner = self.apply(lambda snapshot: [item(snapshot)])
        original, = initial['items']
        self.store.set_writes_paused(False)
        operation, = self.store.queue_operations(NOW)
        self.assertTrue(self.store.claim_operation(operation['operation_id']))
        outcome = runtime.execute(operation)
        eid = outcome['event_id']
        runtime.events[eid]['location'] = 'Sala 12'
        observed = runtime.events[eid]
        self.store.record_result(operation['operation_id'], {
            'status': 'review', 'error': 'write_verification_mismatch', 'event_id': eid,
            'snapshot': observed, 'fingerprint': event_fingerprint(observed)}, agenda_calendar=planner.calendar, current=NOW)

        message = self.store.get_message('fictional-message')
        self.store.save_message({**message, 'text': message['text'] + ' Przełożono na 19 marca.'})
        runtime.select = lambda snapshot: [item(snapshot, 'update', action_id=original['action_id'],
                                               action=dict(action(), start='2030-03-19'))]
        revision, = planner.run(NOW)['items']
        self.assertEqual(revision['operation'], 'review')
        self.assertNotEqual(revision['proposal_id'], original['proposal_id'])
        new = next(proposal for proposal in self.store.list_proposals() if proposal['id'] == revision['proposal_id'])
        self.assertEqual((new['kind'], new['event_id'], new['start']), ('update', eid, '2030-03-19'))
        self.assertEqual(self.store.queue_operations(NOW), [])
        self.store.resolve_proposal(new['id'], 'approve')
        queued, = self.store.queue_operations(NOW)
        self.assertEqual((queued['action'], queued['event_id']), ('update', eid))
        self.assertTrue(self.store.claim_operation(queued['operation_id']))
        writer = FakeRuntime([{'event': observed}])
        check = writer.execute(queued)
        self.assertEqual((check['status'], check['error']), ('review', 'manual_edit_conflict'))
        self.assertEqual([tool for tool, args in writer.calls], ['read_event'])
        self.store.record_result(queued['operation_id'], check, agenda_calendar=planner.calendar, current=NOW)
        self.assertEqual(list(runtime.events), [eid])
        self.assertEqual([write['action'] for write in runtime.writes], ['create'])

    def test_unverified_known_create_blocks_new_agenda_revision_approval(self):
        initial, runtime, planner = self.apply(lambda snapshot: [item(snapshot)])
        original, = initial['items']
        self.store.set_writes_paused(False)
        operation, = self.store.queue_operations(NOW)
        self.assertTrue(self.store.claim_operation(operation['operation_id']))
        outcome = runtime.execute(operation)
        del runtime.events[outcome['event_id']]
        self.store.record_result(operation['operation_id'], {
            'status': 'review', 'error': 'event_deleted_or_unavailable', 'event_id': outcome['event_id']},
            agenda_calendar=planner.calendar, current=NOW)

        message = self.store.get_message('fictional-message')
        self.store.save_message({**message, 'text': message['text'] + ' Przełożono na 19 marca.'})
        runtime.select = lambda snapshot: [item(snapshot, 'update', action_id=original['action_id'],
                                               action=dict(action(), start='2030-03-19'))]
        revision, = planner.run(NOW)['items']
        self.assertNotEqual(revision['proposal_id'], original['proposal_id'])
        self.assertEqual(revision['status'], 'review')
        with self.assertRaisesRegex(ValueError, 'Reconcile the prior write'):
            self.store.resolve_proposal(revision['proposal_id'], 'approve')
        self.assertEqual(self.store.queue_operations(NOW), [])
        self.assertEqual(len(runtime.writes), 1)

    def test_external_event_edit_forces_review_but_link_preserves_human_hours(self):
        event = self.inventory()
        self.ready()
        runtime = Calendar(lambda snapshot: [item(snapshot, 'link', action_id='existing-action', action=None)])
        runtime.events[event['id']] = event
        planner = AgendaPlanner(self.store, runtime)
        linked = planner.run(NOW)
        self.assertEqual(linked['items'][0]['proposal_id'], 'existing-proposal')
        self.assertEqual(self.store.db.execute('SELECT snapshot FROM events').fetchone()[0], json.dumps(event))
        runtime.events[event['id']]['summary'] = 'Rodzic zmienił tytuł'
        runtime.select = lambda snapshot: [item(snapshot, 'update', action_id='existing-action')]
        revised = planner.run(NOW)
        self.assertEqual(revised['items'][0]['operation'], 'review')
        self.assertEqual(self.store.queue_operations(NOW), [])
        # Old event's proposal ID remains history; one canonical action survives.
        self.assertEqual(len(self.snapshot(runtime.events)['agenda']), 1)

    def test_remote_calendar_cancellation_invalidates_reuse_with_preserved_content_or_not_found(self):
        from app.agenda import read_calendar
        from test_support import CodexRuntime

        initial, runtime, planner = self.apply(lambda snapshot: [item(snapshot)])
        aid = initial['items'][0]['action_id']
        self.store.set_writes_paused(False)
        self.execute_pending(runtime, planner)
        eid, = runtime.events
        active = runtime.events[eid]
        cancelled = dict(active, status='cancelled')
        self.assertEqual(event_fingerprint(active), event_fingerprint(cancelled))

        class BatchReader(CodexRuntime):
            def _tool(self, tool, args):
                if tool != 'batch_read_event':
                    raise AssertionError(tool)
                not_found = {'error': 'Failed to read event',
                             'detail': '404: HTTP request failed (Response: ' + json.dumps({'error': {
                                 'errors': [{'domain': 'global', 'reason': 'notFound', 'message': 'Not Found'}],
                                 'code': 404, 'message': 'Not Found'}}) + ')'}
                return {'responses': [copy.deepcopy(runtime.events.get(eid, not_found)) for eid in args['event_ids']]}

        runtime.read_events = BatchReader().read_events
        runtime.select = lambda snapshot: [item(snapshot, 'link', action=None, action_id=aid)]
        self.assertEqual(planner.run(NOW)['status'], 'unchanged')
        for visible in (True, False):
            with self.subTest(cancelled_response_keeps_content=visible):
                if visible:
                    runtime.events[eid] = cancelled
                else:
                    del runtime.events[eid]
                calls = runtime.calls
                self.assertEqual(planner.run(NOW)['status'], 'applied')
                self.assertEqual(runtime.calls, calls + 1)
                projection, = self.snapshot(read_calendar(self.store, runtime))['agenda'][0]['calendar']
                self.assertTrue(projection['externally_changed'])
                if visible:
                    self.assertEqual(projection['state'], 'cancelled')
                    self.assertEqual(projection['current']['summary'], active['summary'])
                else:
                    self.assertIsNone(projection['current'])
                self.assertEqual(planner.run(NOW)['status'], 'unchanged')
        self.assertEqual(len(runtime.writes), 1)

    def test_new_offer_five_choices_selects_one_and_closed_choice_is_not_revived(self):
        result, runtime, planner = self.apply(lambda snapshot: [item(snapshot, 'review', review_change='create',
            action=dict(action(), activity_scope='extracurricular', temporal_kind='event', start='2030-03-%02d' % day),
            new_offer_key='fictional-one-of-five') for day in range(12, 17)])
        group = self.store.list_proposal_groups()[0]
        self.assertEqual(len(group['members']), 5)
        chosen = group['members'][0]['id']
        self.store.resolve_proposal_group(group['id'], 'select', chosen, expected_revision=group['revision'], current=NOW)
        self.store.set_writes_paused(False)
        self.assertEqual(len(self.execute_pending(runtime, planner)), 1)
        with self.store.db:
            self.store.db.execute("UPDATE sources SET content_hash='repeat-closed-offer' WHERE kind='announcement'")
        runtime.select = lambda snapshot: [item(snapshot, 'review', review_change='create', offer_group_id=group['id'])]
        held = planner.run(NOW)
        self.assertEqual(held['items'][0]['operation'], 'ignore')
        self.assertEqual(len(self.store.list_proposal_groups()), 1)
        self.assertEqual(len(self.store.queue_operations(NOW)), 0)
        self.assertEqual(len(runtime.writes), 1)

    def test_selected_offer_changes_require_approval_and_keep_closed_membership(self):
        result, runtime, planner = self.apply(lambda snapshot: [item(snapshot, 'review', review_change='create',
            action=dict(action(), activity_scope='extracurricular', temporal_kind='event', start='2030-03-%02d' % day),
            new_offer_key='selected-offer') for day in (12, 13)])
        group = self.store.list_proposal_groups()[0]
        chosen = group['members'][0]['id']
        aid = next(entry['action_id'] for entry in result['items'] if entry['proposal_id'] == chosen)
        self.store.resolve_proposal_group(group['id'], 'select', chosen, expected_revision=group['revision'], current=NOW)
        self.store.set_writes_paused(False)
        self.execute_pending(runtime, planner)
        eid = self.store.list_events()[0]['id']
        original_group = [tuple(row) for row in self.store.db.execute('SELECT * FROM proposal_groups')]
        original_members = [tuple(row) for row in self.store.db.execute('SELECT * FROM proposal_group_members')]
        for change in ('update', 'cancel'):
            with self.subTest(change=change):
                with self.store.db:
                    self.store.db.execute('UPDATE sources SET content_hash=? WHERE kind=?', ('changed-' + change, 'announcement'))
                runtime.select = lambda snapshot: [item(snapshot, 'review', action_id=aid, offer_group_id=group['id'],
                    review_change=change, action=None if change == 'cancel' else dict(action(), title='Nowy opis wybranego terminu', activity_scope='extracurricular', temporal_kind='event'))]
                revised = planner.run(NOW)['items'][0]
                self.assertEqual(revised['operation'], 'review')
                self.assertEqual(self.store.queue_operations(NOW), [])
                self.assertEqual([tuple(row) for row in self.store.db.execute('SELECT * FROM proposal_groups')], original_group)
                self.assertEqual([tuple(row) for row in self.store.db.execute('SELECT * FROM proposal_group_members')], original_members)
                decision = 'confirm_cancel' if change == 'cancel' else 'approve'
                self.store.resolve_proposal(revised['proposal_id'], decision)
                self.store.resolve_proposal(revised['proposal_id'], decision)
                queued = self.execute_pending(runtime, planner)
                self.assertEqual([(op['action'], op['event_id']) for op in queued], [(change, eid)])
                self.assertEqual(self.store.queue_operations(NOW), [])
        self.assertEqual(len(runtime.writes), 3)
        self.assertEqual([op['event_id'] for op in runtime.writes[1:]], [eid, eid])

    def test_rejected_offer_cannot_admit_selected_change_path(self):
        result, runtime, planner = self.apply(lambda snapshot: [item(snapshot, 'review', review_change='create',
            action=dict(action(), activity_scope='extracurricular', temporal_kind='event', start='2030-03-%02d' % day),
            new_offer_key='rejected-offer') for day in (12, 13)])
        group = self.store.list_proposal_groups()[0]
        self.store.resolve_proposal_group(group['id'], 'reject', expected_revision=group['revision'], current=NOW)
        with self.store.db:
            self.store.db.execute("UPDATE sources SET content_hash='changed-rejected-offer' WHERE kind='announcement'")
        runtime.select = lambda snapshot: [item(snapshot, 'review', action_id=result['items'][0]['action_id'],
            offer_group_id=group['id'], review_change='cancel', action=None)]
        self.assertEqual(planner.run(NOW)['items'][0]['operation'], 'ignore')
        self.assertEqual(self.store.queue_operations(NOW), [])
        self.assertEqual(self.store.list_proposal_groups()[0]['status'], 'rejected')
        self.assertEqual(runtime.writes, [])

    def test_unknown_old_revision_blocks_new_revision_and_cannot_be_approved(self):
        result, runtime, planner = self.apply(lambda snapshot: [item(snapshot)])
        self.store.set_writes_paused(False)
        runtime.timeout_after_write = True
        self.execute_pending(runtime, planner)
        aid = result['items'][0]['action_id']
        runtime.select = lambda snapshot: [item(snapshot, 'review', action_id=aid, review_change='update')]
        # A separate changed input triggers a plan while the old create is unknown.
        with self.store.db:
            self.store.db.execute("UPDATE sources SET content_hash='changed-version' WHERE kind='announcement'")
        newer = planner.run(NOW)['items'][0]
        with self.assertRaisesRegex(ValueError, 'prior write'):
            self.store.resolve_proposal(newer['proposal_id'], 'approve')
        self.assertEqual(len(self.store.reconcile_operations()), 1)
        self.assertEqual(self.store.queue_operations(NOW), [])
        self.assertEqual(len(self.snapshot()['agenda']), 1)

    def test_existing_group_member_cannot_escape_membership_via_new_proposal(self):
        result, runtime, planner = self.apply(lambda snapshot: [item(snapshot, 'review', review_change='create',
            action=dict(action(), activity_scope='extracurricular', temporal_kind='event', start='2030-03-%02d' % day),
            new_offer_key='offer') for day in (12, 13)])
        target = result['items'][0]['action_id']
        with self.store.db:
            self.store.db.execute("UPDATE sources SET content_hash='new-version' WHERE kind='announcement'")
        runtime.select = lambda snapshot: [item(snapshot, 'update', action_id=target)]
        newer = planner.run(NOW)['items'][0]
        with self.assertRaisesRegex(ValueError, 'existing offer'):
            self.store.resolve_proposal(newer['proposal_id'], 'approve')
        with self.store.db:
            self.store.db.execute("UPDATE proposals SET status='pending' WHERE id=?", (newer['proposal_id'],))
        self.assertEqual(self.store.queue_operations(NOW), [])

    def test_realistic_budget_growth_and_changed_input_remains_bounded(self):
        # Representative current legacy inventory, with full source bodies kept.
        with self.store.db:
            for index in range(32):
                raw = dict(action(), title='Fikcyjny istniejący obowiązek %d' % index,
                           description='Opis zachowany. ' * 350, user_approved=True, source_quote='Historyczny cytat. ' * 20)
                self.store.db.execute('INSERT INTO canonical_actions VALUES (?,?,?,?,?)',
                    ('legacy-%d' % index, 'legacy-proposal-%d' % index, json.dumps(raw), 'applied', NOW.isoformat()))
            row = self.store.db.execute("SELECT id,payload FROM sources WHERE kind='announcement'").fetchone()
            payload = json.loads(row['payload'])
            payload['text'] = 'Pełny fikcyjny tekst. ' * 3000
            self.store.db.execute('UPDATE sources SET payload=? WHERE id=?', (json.dumps(payload), row['id']))
        self.ready()
        # Leave 12 kB below the operational cap using fictional padding, then
        # exercise two-create/seven-review growth without dropping text.
        current_size = len(agenda_prompt(self.snapshot()).encode())
        payload['text'] += 'x' * (308000 - current_size)
        with self.store.db:
            if len(payload['text']) > 90000:
                other = self.store.db.execute("SELECT id,payload FROM sources WHERE kind='school_event'").fetchone()
                other_payload = json.loads(other['payload'])
                other_payload['text'] += payload['text'][90000:]
                payload['text'] = payload['text'][:90000]
                self.store.db.execute('UPDATE sources SET payload=? WHERE id=?', (json.dumps(other_payload), other['id']))
            self.store.db.execute('UPDATE sources SET payload=? WHERE id=?', (json.dumps(payload), row['id']))
        before = len(agenda_prompt(self.snapshot()).encode())
        result, runtime, planner = self.apply(lambda snapshot: [item(snapshot, action=dict(action(), title='Nowy %d' % index)) if index < 2 else
            item(snapshot, 'review', review_change='create', action=dict(action(), title='Do decyzji %d' % index)) for index in range(9)])
        after = len(agenda_prompt(self.snapshot()).encode())
        self.assertGreater(after, before)
        self.assertGreaterEqual(before, 308000)
        self.assertLess(after, MAX_INPUT_BYTES)
        self.store.set_writes_paused(False)
        self.assertEqual(len(self.execute_pending(runtime, planner)), 2)
        self.assertLess(len(agenda_prompt(self.snapshot(runtime.events)).encode()), MAX_INPUT_BYTES)
        self.assertEqual(planner.run(NOW)['model_calls'], 0)
        with self.store.db:
            self.store.db.execute("UPDATE sources SET content_hash='next-version' WHERE kind='announcement'")
        self.assertLess(len(agenda_prompt(self.snapshot(runtime.events)).encode()), MAX_INPUT_BYTES)
        self.assertEqual(len(self.store.list_actions()), 41)
        # One additional ordinary full source can exceed this deliberately tight
        # fixture. Fail visibly before another model call or local/Calendar write.
        sources = [source for source in self.store.list_sources() if source['kind'] != 'message']
        added = [dict(sources[0], upstream_id=f'fictional-next-announcement-{n}', kind='announcement',
                      text=f'Nowa fikcyjna informacja {n}. ' + 'x' * 75000, metadata={}) for n in range(4)]
        self.store.ingest_sources({'learner': {'id': 'fictional-child', 'class_id': '1x'},
            'sources': sources + added, 'complete_kinds': ['announcement','school_event','substitution'], 'status':'ok'}, NOW)
        calls = runtime.calls
        ledger = [tuple(row) for row in self.store.db.execute('SELECT * FROM agenda_processed_sources ORDER BY source_id')]
        with self.assertRaisesRegex(RuntimeFailure, 'agenda_context_overflow'):
            planner.run(NOW)
        self.assertEqual(runtime.calls, calls)
        self.assertEqual(ledger, [tuple(row) for row in self.store.db.execute('SELECT * FROM agenda_processed_sources ORDER BY source_id')])
        self.assertEqual(len(self.store.list_actions()), 41)
        self.assertEqual(len(runtime.writes), 2)
        self.assertEqual(self.store.agenda_status()['latest_plan']['status'], 'failed')
        self.assertEqual(self.store.agenda_status()['latest_plan']['error_code'], 'agenda_context_overflow')
        failed = self.store.latest_agenda_plan()
        self.assertEqual(failed['payload'], {})
        with patch('app.agenda.MAX_INPUT_BYTES', 1000000):
            from app.agenda_incremental import assemble_incremental_snapshot
            oversized = assemble_incremental_snapshot(self.store, runtime.events, current=NOW, enforce_budget=False)[0]
            full_prompt = agenda_prompt(model_snapshot(oversized))
            full_input_bytes = len(full_prompt.encode())
        wire = json.loads(full_prompt.rsplit('\n', 1)[1])
        sections = {key: len(json.dumps(wire[key], ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode())
                         if key in wire else 0
                    for key in ('sources', 'source_catalog', 'agenda', 'offer_groups', 'unsettled_operations')}
        sections['envelope'] = full_input_bytes - sum(sections.values())
        self.assertEqual(failed['metadata'], {
            'input_bytes': full_input_bytes,
            'input_limit_bytes': 320000,
            'section_bytes': sections, 'source_count': len(oversized['sources']),
            'catalog_count': len(oversized['source_catalog']), 'agenda_count': len(oversized['agenda'])})

    def test_one_byte_over_limit_preserves_agenda_ledger_and_decisions_before_model_call(self):
        from app.agenda_incremental import assemble_incremental_snapshot
        event = self.inventory()
        with self.store.db:
            self.store.db.execute('INSERT INTO canonical_decisions VALUES (?,?,?)',
                ('existing-action', json.dumps({'proposal': dict(action(), user_rejected=True)}), NOW.isoformat()))
            # Multibyte text keeps every individual source below its character
            # limit while testing the exact complete-request UTF-8 byte cap.
            for source in self.store.db.execute('SELECT id,kind,payload FROM sources').fetchall():
                source_payload = json.loads(source['payload'])
                source_payload['text'] = 'ż' * 50000
                self.store.db.execute('UPDATE sources SET payload=? WHERE id=?', (json.dumps(source_payload), source['id']))
                if source['kind'] == 'announcement':
                    row, payload = source, source_payload
        self.ready()
        calendar = {event['id']: event}
        with patch('app.agenda.MAX_INPUT_BYTES', 1000000):
            snapshot = assemble_incremental_snapshot(self.store, calendar, current=NOW, enforce_budget=False)[0]
            initial_bytes = len(agenda_prompt(model_snapshot(snapshot)).encode('utf-8'))
        payload['text'] += 'x' * (320001 - initial_bytes)
        with self.store.db:
            self.store.db.execute('UPDATE sources SET payload=? WHERE id=?', (json.dumps(payload), row['id']))
        tables = ('sources', 'agenda_processed_sources', 'canonical_actions', 'proposals', 'events',
                  'action_sources', 'canonical_decisions', 'decision_intents', 'operations')
        before = {table: [tuple(row) for row in self.store.db.execute('SELECT * FROM ' + table + ' ORDER BY 1')]
                  for table in tables}
        runtime = Calendar(lambda snapshot: [item(snapshot)])
        runtime.events = calendar
        with self.assertRaisesRegex(RuntimeFailure, 'agenda_context_overflow') as caught:
            AgendaPlanner(self.store, runtime).run(NOW)
        self.assertEqual((caught.exception.input_bytes, caught.exception.input_limit_bytes), (320001, 320000))
        self.assertEqual(sum(caught.exception.section_bytes.values()), 320001)
        self.assertEqual(runtime.calls, 0)
        self.assertEqual(runtime.writes, [])
        self.assertEqual({table: [tuple(row) for row in self.store.db.execute('SELECT * FROM ' + table + ' ORDER BY 1')]
                          for table in tables}, before)
        self.assertEqual(self.store.latest_agenda_plan()['metadata']['input_limit_bytes'], 320000)

    def test_exact_duplicate_create_plan_fails_before_persistence_or_queue(self):
        self.ready()
        runtime = Calendar(lambda snapshot: [item(snapshot), item(snapshot)])
        with self.assertRaisesRegex(RuntimeFailure, 'agenda_conflicting_operations'):
            AgendaPlanner(self.store, runtime).run(NOW)
        self.assertEqual(self.store.list_actions(), [])
        self.assertEqual(self.store.list_proposals(), [])
        self.assertEqual(self.store.queue_operations(NOW), [])

    def test_complete_local_post_plan_state_has_no_prompt_byte_budget(self):
        from app.agenda_incremental import assemble_incremental_snapshot
        self.ready()
        runtime = Calendar(lambda snapshot: [item(snapshot)])
        original_bytes = len(agenda_prompt(assemble_incremental_snapshot(self.store, {}, current=NOW)[0]).encode())
        budget = original_bytes + 100
        # Complete CAS/baseline state is local and never rejected just because
        # the old all-body projection grows. Only actual requests are measured.
        with patch('app.agenda.MAX_INPUT_BYTES', budget):
            planner = AgendaPlanner(self.store, runtime)
            result = planner.run(NOW)
            self.assertEqual(result['status'], 'applied')
            self.assertEqual(planner.run(NOW)['model_calls'], 0)
        self.assertEqual(runtime.calls, 1)
        self.assertEqual(len(self.store.list_actions()), 1)
        self.assertEqual(len(self.store.list_proposals()), 1)

    @isolated_test_environment()
    def test_cli_preview_and_sync_summary_never_print_private_planned_items(self):
        from app.cli import main
        self.ready()
        sentinel = 'FICTIONAL_PRIVATE_ACTION_SENTINEL'
        runtime = Calendar(lambda snapshot: [item(snapshot, action=dict(action(), title=sentinel, description=sentinel))])
        runtime.last_agenda_metadata['decision_reason'] = sentinel
        output = io.StringIO()
        with patch('app.instance.build_runtime', return_value=runtime), redirect_stdout(output):
            code = main(['--state', str(self.path), 'agenda-preview'], config=replace(TEST_CONFIG, state_path=self.path))
        self.assertEqual(code, 0)
        self.assertNotIn(sentinel, output.getvalue())
        self.assertNotIn('sources', json.dumps(json.loads(output.getvalue())['agenda']))
        self.assertIn(sentinel, json.dumps(self.store.latest_agenda_plan(preview=True)['payload']))
        self.assertNotIn(sentinel, json.dumps(self.store.agenda_status()))

    def test_plan_prose_expires_without_losing_future_operational_bindings(self):
        result, runtime, planner = self.apply(lambda snapshot: [item(snapshot, reason='FICTIONAL_PRIVATE_PLAN_PROSE')])
        proposal = self.store.list_proposals()[0]
        with self.store.db:
            self.store.db.execute("UPDATE agenda_plans SET created_at='2030-01-01T00:00:00+01:00'")
            counts = self.store.prune_source_content(NOW, apply=True)
        self.assertEqual(counts['agenda_plans_pruned'], 1)
        retained = self.store.latest_agenda_plan()
        self.assertNotIn('FICTIONAL_PRIVATE_PLAN_PROSE', json.dumps(retained))
        self.assertTrue(retained['payload']['content_expired'])
        self.assertEqual(retained['payload']['items'][0]['proposal_id'], proposal['id'])
        from app.data_admin import minimal_proposal
        minimal = minimal_proposal(proposal)
        self.assertEqual(minimal['agenda_sources'], proposal['agenda_sources'])
        self.assertEqual(minimal['agenda_plan_id'], result['plan_id'])

    def test_incremental_checkpoint_rollback_is_atomic_after_injected_failure(self):
        from app.agenda_incremental import content_baseline_hash
        tables = ('sources','messages','canonical_actions','proposals','action_sources','agenda_processed_sources','settings')
        def state():
            return {table: [tuple(row) for row in self.store.db.execute('SELECT * FROM ' + table + ' ORDER BY 1')]
                    for table in tables}
        self.ready()
        before = state()
        def fail_after_authority(snapshot):
            if self.store._setting('agenda_authority_baseline') is not None:
                raise RuntimeError('fictional injected crash')
            return content_baseline_hash(snapshot)
        runtime = Calendar(lambda snapshot: [item(snapshot)])
        with patch('app.agenda_incremental.content_baseline_hash', side_effect=fail_after_authority):
            with self.assertRaisesRegex(RuntimeError, 'injected crash'):
                AgendaPlanner(self.store, runtime).run(NOW)
        self.assertEqual(state(), before)
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM agenda_plans WHERE status='applied'").fetchone()[0], 0)
        self.assertEqual(runtime.writes, [])

    def test_incremental_checkpoint_scopes_message_id_hash_and_excludes_upstream_collision(self):
        with self.store.db:
            self.store.db.execute("INSERT INTO messages(id,payload,payload_hash,status) VALUES ('unrelated-pending','{}','unrelated-hash','analysis_pending')")
            self.store.db.execute("INSERT INTO messages(id,status) VALUES ('unrelated-fetch','fetch_pending')")
            self.store.db.execute("UPDATE sources SET upstream_id='unrelated-pending' WHERE kind='announcement'")
        result, runtime, planner = self.apply(lambda snapshot: [item(snapshot)])
        self.assertEqual(self.store.get_message('fictional-message')['status'], 'analyzed')
        self.assertEqual(tuple(self.store.db.execute("SELECT status,analyzed_hash FROM messages WHERE id='unrelated-pending'").fetchone()), ('analysis_pending', None))
        self.assertEqual(self.store.get_message('unrelated-fetch')['status'], 'fetch_pending')
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM agenda_processed_sources').fetchone()[0], 3)
        metadata = self.store.latest_agenda_plan()['metadata']
        self.assertEqual((metadata['source_count'], metadata['catalog_count']), (3, 3))
        self.assertGreater(metadata['input_bytes'], 0)
        self.assertEqual(len(metadata['request_hash']), 64)

    def test_incremental_committed_plan_restart_before_queue_reuses_one_intent_next_day(self):
        from app.core import AppStore
        result, runtime, planner = self.apply(lambda snapshot: [item(snapshot)])
        self.assertEqual(self.store.pending_operations(), [])
        ids = {entry['id'] for entry in self.store.list_proposals()}
        self.store.close()
        self.store = AppStore(self.path, config=TEST_CONFIG)
        planner = AgendaPlanner(self.store, runtime)
        self.assertEqual(planner.run(NOW + timedelta(days=1))['model_calls'], 0)
        self.assertEqual({entry['id'] for entry in self.store.list_proposals()}, ids)
        self.store.set_writes_paused(False)
        self.assertEqual(len(self.execute_pending(runtime, planner)), 1)
        self.assertEqual(len(runtime.writes), 1)
        self.assertEqual(planner.run(NOW + timedelta(days=1))['model_calls'], 0)

    def test_incremental_own_create_update_cancel_advance_both_baselines(self):
        from app.agenda_incremental import assemble_incremental_snapshot
        result, runtime, planner = self.apply(lambda snapshot: [item(snapshot)])
        self.store.set_writes_paused(False)
        self.execute_pending(runtime, planner)
        aid = result['items'][0]['action_id']
        def baseline_matches():
            from app.agenda import read_calendar
            _, contract = assemble_incremental_snapshot(self.store, read_calendar(self.store, runtime), current=NOW)
            self.assertEqual(json.loads(self.store._setting('agenda_authority_baseline')), contract['authority_versions'])
            self.assertEqual(self.store._setting('agenda_baseline_hash'), contract['full_snapshot_hash'])
            self.assertEqual(planner.run(NOW + timedelta(days=1))['model_calls'], 0)
        baseline_matches()
        with self.store.db:
            self.store.db.execute("UPDATE sources SET content_hash='fictional-update-version' WHERE kind='announcement'")
        runtime.select = lambda snapshot: [item(snapshot, 'update', action_id=aid, action=dict(action(), start='2030-03-13'))]
        updated = planner.run(NOW)
        self.assertEqual(updated['items'][0]['operation'], 'update')
        self.execute_pending(runtime, planner)
        baseline_matches()
        with self.store.db:
            self.store.db.execute("UPDATE sources SET content_hash='fictional-cancel-version' WHERE kind='announcement'")
        runtime.select = lambda snapshot: [item(snapshot, 'review', review_change='cancel', action_id=aid, action=None)]
        cancellation = planner.run(NOW)['items'][0]
        self.store.resolve_proposal(cancellation['proposal_id'], 'confirm_cancel')
        runtime.select = lambda snapshot: [item(snapshot, 'link', action_id=aid, action=None)]
        planner.run(NOW)  # Observe the new explicit decision before executing it.
        self.execute_pending(runtime, planner)
        baseline_matches()
        self.assertEqual(len(runtime.writes), 3)

    def test_incremental_preview_stale_and_overflow_do_not_advance_checkpoint(self):
        self.ready()
        runtime = Calendar(lambda snapshot: [item(snapshot)])
        planner = AgendaPlanner(self.store, runtime)
        planner.run(NOW, preview=True)
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM agenda_processed_sources').fetchone()[0], 0)
        self.assertIsNone(self.store._setting('agenda_authority_baseline'))
        self.assertIsNone(self.store._setting('agenda_baseline_hash'))
        with self.store.db:
            self.store.db.execute('DELETE FROM agenda_plans')
        def race():
            with self.store.db:
                self.store.db.execute("UPDATE sources SET content_hash='fictional-CAS-race' WHERE kind='announcement'")
        runtime.on_plan = race
        with self.assertRaisesRegex(RuntimeFailure, 'agenda_plan_stale'):
            planner.run(NOW)
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM agenda_processed_sources').fetchone()[0], 0)
        self.assertEqual(self.store.list_proposals(), [])
        runtime.on_plan = None
        before_calls = runtime.calls
        with patch('app.agenda.MAX_INPUT_BYTES', 1):
            with self.assertRaisesRegex(RuntimeFailure, 'agenda_context_overflow'):
                planner.run(NOW)
        self.assertEqual(runtime.calls, before_calls)
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM agenda_processed_sources').fetchone()[0], 0)
        self.assertIsNone(self.store._setting('agenda_baseline_hash'))

    def test_incremental_unknown_action_is_protected_independent_same_source_duty_executes(self):
        from fastapi.testclient import TestClient
        from app.agenda_view import read_agenda
        from app.web import create_app

        result, runtime, planner = self.apply(lambda snapshot: [item(snapshot)])
        aid = result['items'][0]['action_id']
        self.store.set_writes_paused(False)
        runtime.timeout_after_write = True
        self.execute_pending(runtime, planner)
        self.assertEqual(len(runtime.writes), 1)
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM operations WHERE status='unknown'").fetchone()[0], 1)
        with self.store.db:
            self.store.db.execute("UPDATE sources SET content_hash='changed-during-unknown' WHERE kind='announcement'")
        runtime.select = lambda snapshot: [item(snapshot, 'update', action_id=aid),
            item(snapshot, action=dict(action(), title='Independent new duty', start='2030-03-14'))]
        guarded = planner.run(NOW)
        self.assertTrue(next(proposal for proposal in self.store.list_proposals()
            if proposal['id'] == guarded['items'][0]['proposal_id'])['deferred_unknown_operation'])
        self.assertEqual(guarded['items'][1]['operation'], 'create')
        pid = guarded['items'][0]['proposal_id']
        app = create_app(self.store, lambda: None, allow_local=True, config=TEST_CONFIG, now=lambda: NOW)
        with TestClient(app, base_url='http://testserver', client=('127.0.0.1', 1234)) as client:
            view = read_agenda(self.store, at=NOW)
            case = view['by_action'][aid]
            self.assertTrue(all(source['version_matches'] for source in case['sources']))
            self.assertEqual(case['delivery'], 'unknown')
            self.assertNotIn(aid, view['positions'])
            detail = client.get('/actions/' + aid).text
            self.assertIn('Wynik zapisu nieznany', detail)
            self.assertNotIn('Otwórz decyzję', detail)
            form = f'action="/proposals/{pid}"'
            self.assertNotIn(form, client.get('/review').text)

            self.assertEqual(len(self.execute_pending(runtime, planner)), 1)
            self.assertEqual(len(runtime.writes), 2)
            operation, = self.store.reconcile_operations()
            self.assertTrue(operation['reconcile_only'])
            self.store.record_result(operation['operation_id'], runtime.execute(operation),
                                     agenda_calendar=planner.calendar, current=NOW)
            self.assertEqual(client.get('/review').text.count(form), 1)
            self.assertIn('Otwórz decyzję', client.get('/actions/' + aid).text)
        self.assertEqual(len(runtime.writes), 2)  # Marker read finds original, never another create.
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM operations WHERE status='unknown'").fetchone()[0], 0)

    def test_exact_unmapped_legacy_decision_blocks_only_its_obligation(self):
        from app.core import normalize_proposal

        retained = dict(action(), title='Fikcyjna odrzucona czynność', start='2030-07-14')
        source = self.store.db.execute("SELECT id FROM sources WHERE kind='announcement'").fetchone()[0]
        decision = {'proposal': dict(normalize_proposal(retained, NOW), source_id=source, user_rejected=True)}
        with self.store.db:
            self.store.db.execute('INSERT INTO decision_intents VALUES (?,?,?,?,?)',
                                  ('unmapped-decision', 'fictional-message', 'fictional-old-version',
                                   json.dumps(decision), NOW.isoformat()))
        result, _, _ = self.apply(lambda snapshot: [
            item(snapshot, action=retained),
            item(snapshot, action=dict(retained, title='Niezależna czynność', start='2030-07-15'))])
        blocked, independent = result['items']
        self.assertEqual((blocked['operation'], blocked['action_id']), ('ignore', None))
        self.assertEqual(independent['operation'], 'create')

    def test_protected_create_after_edit_and_retention(self):
        original_action = dict(action(), title='Pierwotna fikcyjna czynność',
                               description='Instrukcja szkoły', start='2030-07-14')
        result, runtime, planner = self.apply(lambda snapshot: [item(snapshot, action=original_action)])
        original = result['items'][0]
        self.store.resolve_proposal(original['proposal_id'], 'approve',
                                    {'title': 'Ręczny tytuł rodzica', 'description': 'Ręczny opis'})
        self.store.set_writes_paused(False)
        self.assertEqual(len(self.execute_pending(runtime, planner)), 1)
        source = self.store.db.execute("SELECT id,payload FROM sources WHERE kind='announcement'").fetchone()
        with self.store.db:
            self.store.prune_source_content(current=NOW + timedelta(days=45), apply=True)
            self.store.db.execute("UPDATE sources SET status='pending',payload=?,content_hash='fictional-recovery' WHERE id=?",
                                  (source['payload'], source['id']))
        def select(snapshot):
            refs = [{'source_id': row['id'], 'source_hash': row['content_hash']} for row in snapshot['sources']]
            shared = [ref for ref in refs if ref['source_id'] == source['id']]
            unavailable = [ref for ref in refs if ref['source_id'] != source['id']]
            return [
                item(snapshot, action=original_action, sources=shared),
                item(snapshot, action=dict(original_action, title='Niezależna czynność', start='2030-07-15'),
                     sources=shared),
                item(snapshot, 'ignore', action=None, sources=unavailable),
            ]
        runtime.select = select
        changed = planner.run(NOW + timedelta(days=45))
        linked, new, _ = changed['items']
        self.assertEqual((linked['operation'], linked['action_id']), ('link', original['action_id']))
        self.assertEqual(new['operation'], 'create')
        self.assertEqual(len(self.store.queue_operations(NOW + timedelta(days=45))), 1)
        self.assertEqual(len(runtime.writes), 1)
        event, = runtime.events.values()
        self.assertIn('Ręczny tytuł rodzica', event['summary'])

    def test_incremental_missing_ledger_row_is_processed_despite_same_content_baseline(self):
        result, runtime, planner = self.apply(lambda snapshot: [item(snapshot)])
        with self.store.db:
            self.store.db.execute("DELETE FROM agenda_processed_sources WHERE source_id IN (SELECT id FROM sources WHERE kind='announcement')")
        runtime.select = lambda snapshot: [item(snapshot, 'ignore', action=None)]
        result = planner.run(NOW)
        self.assertEqual(result['status'], 'applied')
        self.assertEqual(result['model_calls'], 1)
        self.assertEqual(self.store.latest_agenda_plan()['metadata']['source_count'], 1)
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM agenda_processed_sources').fetchone()[0], 3)

    def test_incremental_cached_preview_retains_actual_original_request_evidence(self):
        runtime = Calendar(lambda snapshot: [item(snapshot)])
        self.ready()
        planner = AgendaPlanner(self.store, runtime)
        planner.run(NOW, preview=True)
        preview_metadata = self.store.latest_agenda_plan(preview=True)['metadata']
        result = planner.run(NOW + timedelta(hours=1))
        active_metadata = self.store.latest_agenda_plan()['metadata']
        self.assertEqual(result['model_calls'], 0)
        self.assertEqual(runtime.calls, 1)
        self.assertEqual(active_metadata['request_hash'], preview_metadata['request_hash'])
        self.assertEqual(active_metadata['input_bytes'], preview_metadata['input_bytes'])

    def test_incremental_exact_unknown_creation_links_without_duplicate_and_independent_duty_executes(self):
        result, runtime, planner = self.apply(lambda snapshot: [item(snapshot)])
        original_aid = result['items'][0]['action_id']
        original_pid = result['items'][0]['proposal_id']
        self.store.set_writes_paused(False)
        runtime.timeout_after_write = True
        self.execute_pending(runtime, planner)
        with self.store.db:
            self.store.db.execute("UPDATE sources SET content_hash='changed-after-exact-unknown' WHERE kind='announcement'")
        runtime.select = lambda snapshot: [item(snapshot),
            item(snapshot, action=dict(action(), title='Independent duty', start='2030-03-15'))]
        result = planner.run(NOW)
        self.assertEqual([entry['operation'] for entry in result['items']], ['link', 'create'])
        self.assertEqual(result['items'][0]['action_id'], original_aid)
        self.assertEqual(result['items'][0]['proposal_id'], original_pid)
        self.assertEqual(len(self.store.list_actions()), 2)  # Original obligation plus independent duty.
        self.assertEqual(len(self.execute_pending(runtime, planner)), 1)
        self.assertEqual(len(runtime.writes), 2)
        operation = self.store.reconcile_operations()[0]
        self.store.record_result(operation['operation_id'], runtime.execute(operation), agenda_calendar=planner.calendar, current=NOW)
        self.assertEqual(len(runtime.writes), 2)

    def test_incremental_unknown_candidate_cannot_be_approved_before_reconciliation(self):
        result, runtime, planner = self.apply(lambda snapshot: [item(snapshot)])
        aid = result['items'][0]['action_id']
        self.store.set_writes_paused(False)
        runtime.timeout_after_write = True
        self.execute_pending(runtime, planner)
        with self.store.db:
            self.store.db.execute("UPDATE sources SET content_hash='candidate-related-change' WHERE kind='announcement'")
        runtime.select = lambda snapshot: [item(snapshot, candidate_action_ids=[aid], action=dict(action(), title='Changed candidate title')),
            item(snapshot, action=dict(action(), title='Independent duty', start='2030-03-16'))]
        result = planner.run(NOW)
        dependent = result['items'][0]['proposal_id']
        with self.assertRaisesRegex(ValueError, 'Reconcile the prior write'):
            self.store.resolve_proposal(dependent, 'approve')
        queued = self.execute_pending(runtime, planner)
        self.assertEqual(len(queued), 1)
        self.assertEqual(len(runtime.writes), 2)
        self.assertNotEqual(queued[0]['proposal_id'], dependent)

    def test_incremental_exact_unknown_link_resolution_rechecks_target_conflicts(self):
        result, runtime, planner = self.apply(lambda snapshot: [item(snapshot)])
        aid = result['items'][0]['action_id']
        self.store.set_writes_paused(False)
        runtime.timeout_after_write = True
        self.execute_pending(runtime, planner)
        with self.store.db:
            self.store.db.execute("UPDATE sources SET content_hash='unknown-target-conflict' WHERE kind='announcement'")
        checkpoint = [tuple(row) for row in self.store.db.execute('SELECT * FROM agenda_processed_sources ORDER BY 1')]
        runtime.select = lambda snapshot: [item(snapshot), item(snapshot, 'update', action_id=aid)]
        with self.assertRaisesRegex(RuntimeFailure, 'agenda_conflicting_operations'):
            planner.run(NOW)
        self.assertEqual(len(self.store.list_actions()), 1)
        self.assertEqual(len(runtime.writes), 1)
        self.assertEqual([tuple(row) for row in self.store.db.execute('SELECT * FROM agenda_processed_sources ORDER BY 1')], checkpoint)
