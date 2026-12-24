"""Calendar-first materialization with fictional sources and owned events."""
from copy import deepcopy
from datetime import timedelta
import json
from pathlib import Path
import tempfile
import unittest

from app.agenda import AgendaPlanner, validate_agenda_plan
from app.agenda_incremental import assemble_incremental_snapshot
from app.core import AppStore
from app.planner import PlannerIdentity, PlannerOutput
from app.planner_projection import PlannerProjection
from app.runtime_contract import RuntimeFailure
from test_agenda import LEARNER, NOW, action, item, plan
from test_agenda_integration import Calendar
from test_support import TEST_CONFIG


class CalendarFirstAgendaTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = AppStore(Path(temporary.name) / 'agenda.db', config=TEST_CONFIG)
        self.addCleanup(self.store.close)
        self.store.ingest_sources({'learner': LEARNER, 'sources': [], 'complete_kinds': []}, NOW)
        self.store.set_writes_paused(False)
        self.message('Szkoła planuje uroczystość 12 marca o 10:30.')
        with self.store.db:
            self.store.db.execute("UPDATE settings SET value='ok' WHERE key='source_last_collection_result'")
            for kind in ('message', 'announcement', 'school_event', 'substitution'):
                self.store.db.execute('INSERT OR REPLACE INTO source_health VALUES (?,?,?,?,?,?)',
                                      (kind, NOW.isoformat(), NOW.isoformat(), 'ok', None, 1))
        self.runtime = Calendar(lambda snapshot: [item(snapshot, action=dict(
            action(), title='🎓 [Planowane] Uroczystość', description='Zbiórka o 10:15.',
            start='2030-03-12T10:30:00+01:00', all_day=False, temporal_kind='event'))])
        self.planner = AgendaPlanner(self.store, self.runtime)

    def message(self, text):
        self.store.save_message({'id': 'fictional-ceremony', 'subject': 'Uroczystość', 'sender': 'Fikcyjna szkoła',
                                 'sent_at': NOW.isoformat(), 'text': text})

    def dispatch(self, at=NOW):
        queued = self.store.queue_operations(at)
        operation, = self.store.pending_operations()
        self.assertTrue(self.store.claim_operation(operation['operation_id'], expected_operation=operation))
        self.store.record_result(operation['operation_id'], self.runtime.execute(operation),
                                 agenda_calendar=self.planner.calendar, current=at)
        return queued[0]

    def test_one_event_preserves_planned_start_and_both_conflicting_meeting_times(self):
        first = 'Zbiórka na uroczystość 12 marca o 08:30.'
        second = 'Zbiórka na uroczystość 12 marca o 08:15.'
        self.message(first)
        self.store.save_message(dict(id='fictional-notice', subject='Uroczystość', sender='Fikcyjna szkoła',
                                     sent_at=NOW.isoformat(), text=second))

        def planned(snapshot):
            self.assertCountEqual([row['text'] for row in snapshot['sources']], [first, second])
            return [item(snapshot, action=dict(
                action(), title='🎓 [Do sprawdzenia] Uroczystość', description='Zbiórka o 08:15 lub 08:30.',
                start='2030-03-12T08:15:00+01:00', end='2030-03-12T12:00:00+01:00',
                all_day=False, temporal_kind='event'))]

        self.runtime.select = planned
        result, = self.planner.run(NOW)['items']
        self.assertEqual(len(result['sources']), 2)
        self.dispatch()
        event, = self.runtime.events.values()
        self.assertEqual(event['start']['dateTime'], '2030-03-12T08:15:00+01:00')
        self.assertIn('[Do sprawdzenia]', event['summary'])
        self.assertIn('08:15', event['description'])
        self.assertIn('08:30', event['description'])

    def test_arrival_preserves_return(self):
        def school(start, end):
            return dict(action(), title='Pokaz', all_day=False, temporal_kind='event',
                        start='2030-03-12T'+start+':00+01:00',
                        end='2030-03-12T'+end+':00+01:00' if end else None)
        self.runtime.select = lambda snap: [item(snap, action=school('11:20','15:35'))]
        initial, = self.planner.run(NOW)['items']
        self.dispatch()
        eid, = self.runtime.events
        for i, corrected in enumerate((None, '15:10'), 1):
            self.message('Korekta pokazu ' + str(i))
            self.runtime.select = lambda snap: [item(snap, 'update', action_id=initial['action_id'],
                                                     action=school('10:50',corrected))]
            at = NOW + timedelta(minutes=i)
            self.planner.run(at)
            self.dispatch(at)
            self.assertEqual(list(self.runtime.events), [eid])
            saved = self.runtime.events[eid]
            self.assertEqual(saved['end']['dateTime'][11:16], corrected or '15:35')
            self.assertEqual(saved['start']['dateTime'][11:16], '10:50')

    def original(self):
        created, = self.planner.run(NOW)['items']
        operation = self.dispatch()
        eid, = self.runtime.events
        self.assertEqual(operation['action'], 'create')
        self.assertIn('[Planowane]', self.runtime.events[eid]['summary'])
        return created['action_id'], eid

    @staticmethod
    def mark_cancelled(snapshot, aid):
        return item(snapshot, 'update', action_id=aid, action=dict(
            action(), title='🎓 Uroczystość', description='Szkoła odwołała uroczystość.',
            start='2030-03-12T16:30:00+01:00', end='2030-03-12T18:00:00+01:00',
            all_day=False, temporal_kind='event', school_cancelled=True))

    def test_explicit_cancellation_updates_same_calendar_event_and_disables_reminders(self):
        aid, eid = self.original()
        old_event = deepcopy(self.runtime.events[eid])
        self.assertTrue(old_event['reminders']['overrides'])
        self.message('Szkoła odwołała uroczystość 12 marca.')
        self.runtime.select = lambda snapshot: [self.mark_cancelled(snapshot, aid)]
        updated, = self.planner.run(NOW + timedelta(minutes=1))['items']
        self.assertEqual((updated['operation'], updated['action_id']), ('update', aid))
        self.assertIsNone(updated['action']['end'])  # The old technical end is no school statement.
        change = self.dispatch()
        self.assertEqual((change['action'], change['event_id']), ('update', eid))
        saved = self.runtime.events[eid]
        self.assertIn('[ODWOŁANE]', saved['summary'])
        self.assertIn('Szkoła odwołała uroczystość.', saved['description'])
        self.assertEqual(saved['reminders'], {'useDefault': False, 'overrides': []})
        self.assertEqual((saved['start'], saved['end']), (old_event['start'], old_event['end']))
        self.assertEqual(self.store.db.execute('SELECT state FROM events WHERE id=?', (eid,)).fetchone()[0], 'active')

        self.store.prune_source_content(NOW + timedelta(days=31), apply=True)
        payload, = self.store.db.execute('SELECT payload FROM canonical_actions WHERE id=?', (aid,)).fetchone()
        self.assertIs(json.loads(payload)['school_cancelled'], True)

    def test_historical_choice_distinguishes_withdrawal_from_update(self):
        from app.evaluation_choices import choice_candidate, match_choice
        proposed = dict(id='test', kind='update', title='Koncert', message_id='m', source_hash='a'*64)
        decision = dict(choice_candidate(proposed), verified=True)
        ordinary = choice_candidate(dict(proposed, school_cancelled=False))
        withdrawn = choice_candidate(dict(proposed, school_cancelled=True))
        self.assertEqual(match_choice(decision, [ordinary])['status'], 'matched')
        self.assertEqual(match_choice(decision, [withdrawn])['status'], 'missing')
        self.assertEqual(match_choice(dict(withdrawn, verified=True), [ordinary])['status'], 'missing')

    def test_confirmation_through_provider_keeps_target_and_replaces_estimated_end(self):
        aid, eid = self.original()
        self.message('Szkoła potwierdza uroczystość 12 marca, 10:30–12:15. Zbiórka o 10:15.')
        requests = []

        class FakeProvider:
            identity = PlannerIdentity('fictional', 'fictional-project', 'gpt-6.1-sol', 'high',
                                       'calendar-first-13', 'fictional-redaction', 'fictional-wire')

            def plan(self, request):
                requests.append(request)
                view = json.loads(request.prompt.rsplit('\n', 1)[1])['data']
                source, = view['sources']
                existing, = view['agenda']
                return PlannerOutput({'decision_reason': 'Szkoła potwierdziła termin.', 'items': [{
                    'operation': 'update', 'action_id': existing['id'], 'sources': [source['id']],
                    'reason': 'Potwierdzenie i podana godzina końca.', 'day_evidence': None,
                    'action': {'title': '🎓 Uroczystość', 'description': 'Zbiórka o 10:15.',
                               'start': '2030-03-12T10:30:00+01:00', 'end': '2030-03-12T12:15:00+01:00',
                               'all_day': False, 'temporal_kind': 'event', 'due_at': None,
                               'optional': False, 'school_cancelled': False}}]}, 'a' * 64, 800, 1, 200, 30, 0.1)

        self.planner = AgendaPlanner(self.store, self.runtime, provider=FakeProvider(),
                                     projection=PlannerProjection(b'f' * 32))
        updated, = self.planner.run(NOW + timedelta(minutes=1))['items']
        self.assertEqual((updated['operation'], updated['action_id']), ('update', aid))
        self.assertEqual(len(requests), 1)
        self.assertNotIn('snapshot_hash', requests[0].schema['properties'])
        self.assertNotIn('preferences', json.loads(requests[0].prompt.rsplit('\n', 1)[1])['data'])
        self.assertEqual(self.dispatch()['event_id'], eid)
        saved = self.runtime.events[eid]
        self.assertNotIn('[Planowane]', saved['summary'])
        self.assertEqual(saved['end']['dateTime'], '2030-03-12T12:15:00+01:00')
        self.assertIn('Zbiórka o 10:15.', saved['description'])

    def test_uncertain_ceremony_cannot_reopen_rejection_through_ordinary_review(self):
        self.runtime.select = lambda snapshot: [item(snapshot, 'review', review_change='create',
            action=dict(action(), title='Uroczystość', temporal_kind='event'))]
        original, = self.planner.run(NOW)['items']
        self.store.resolve_proposal(original['proposal_id'], 'ignore')
        self.message('Termin uroczystości nie jest potwierdzony. Prosimy przynieść teczkę 13 marca.')
        self.runtime.select = lambda snapshot: [
            item(snapshot, 'review', review_change='update', action_id=original['action_id'],
                 action=dict(action(), title='Uroczystość', temporal_kind='event',
                             description='Termin nie jest potwierdzony.')),
            item(snapshot, action=dict(action(), title='🎒 Przynieś teczkę', temporal_kind='reminder', start='2030-03-13')),
        ]
        ceremony, preparation = self.planner.run(NOW + timedelta(minutes=1))['items']
        self.assertEqual((ceremony['operation'], ceremony['proposal_id']), ('ignore', original['proposal_id']))
        self.assertEqual(preparation['operation'], 'create')
        self.assertEqual(len(self.store.list_proposals()), 2)
        self.assertEqual(self.dispatch()['event']['summary'], '[Librus] 🎒 Przynieś teczkę')
        self.assertEqual(len(self.runtime.writes), 1)

    def test_live_correction_of_ongoing_activity_replaces_estimate(self):
        aid, eid = self.original()
        self.message('Koniec uroczystości dziś o 12:15.')
        at = NOW.replace(day=12, hour=10, minute=40)
        self.runtime.select = lambda snapshot: [item(snapshot, 'update', action_id=aid, action=dict(
            action(), title='🎓 Uroczystość', all_day=False, temporal_kind='event',
            start='2030-03-12T10:30:00+01:00', end='2030-03-12T12:15:00+01:00'))]
        self.planner.run(at)
        self.assertEqual(self.dispatch(at)['event_id'], eid)
        self.assertEqual(self.runtime.events[eid]['end']['dateTime'], '2030-03-12T12:15:00+01:00')

    def test_context_or_catalog_cannot_authorize_cancellation(self):
        aid, eid = self.original()
        self.message('Szkoła odwołała uroczystość 12 marca.')
        snapshot, _ = assemble_incremental_snapshot(self.store, self.runtime.events, current=NOW,
                                                    owner_email=TEST_CONFIG.calendar_owner)
        cancellation = plan(snapshot, [self.mark_cancelled(snapshot, aid)])
        context = deepcopy(snapshot)
        context['sources'][0]['source_role'] = 'context'
        catalog = dict(snapshot, sources=[])
        for selected in (context, catalog):
            with self.subTest(sources=selected['sources']):
                with self.assertRaisesRegex(RuntimeFailure, 'agenda_source_body_required'):
                    validate_agenda_plan(cancellation, selected)

    def test_external_change_keeps_cancellation_in_review(self):
        aid, eid = self.original()
        self.runtime.events[eid]['summary'] = 'Rodzic zmienił tytuł uroczystości'
        self.message('Szkoła odwołała uroczystość 12 marca.')
        self.runtime.select = lambda snapshot: [self.mark_cancelled(snapshot, aid)]
        updated, = self.planner.run(NOW + timedelta(minutes=1))['items']
        self.assertEqual((updated['operation'], updated['review_change']), ('review', 'update'))
        self.assertEqual(self.store.queue_operations(NOW), [])
        self.assertEqual(len(self.runtime.writes), 1)

    def test_legacy_rejection_stays_with_its_action_and_preferences_stay_out_of_input(self):
        first, = self.planner.run(NOW)['items']
        with self.store.db:
            self.store.db.execute('INSERT INTO canonical_decisions VALUES (?,?,?)',
                                  (first['action_id'], json.dumps({'user_rejected': True}), NOW.isoformat()))
        self.message('Szkoła potwierdza uroczystość. Przygotuj granatową apaszkę.')

        def select(snapshot):
            self.assertNotIn('preferences', snapshot)
            self.assertNotIn('current_decision', snapshot['agenda'][0])
            self.assertEqual(snapshot['agenda'][0]['action'], {})
            return [item(snapshot, 'update', action_id=first['action_id']),
                    item(snapshot, action=dict(action(), title='🎒 Przygotuj apaszkę', temporal_kind='reminder'))]

        self.runtime.select = select
        rejected, new = self.planner.run(NOW + timedelta(minutes=1))['items']
        self.assertEqual((rejected['operation'], rejected['action_id']), ('ignore', first['action_id']))
        self.assertEqual((new['operation'], new['status']), ('create', 'pending'))
        self.assertNotEqual(new['action_id'], first['action_id'])
        operation, = self.store.queue_operations(NOW)
        self.assertEqual(operation['event']['summary'], '[Librus] 🎒 Przygotuj apaszkę')
        self.assertEqual(operation['event']['start'], {'date': '2030-03-12'})
        self.assertEqual(operation['event']['reminders'],
                         {'useDefault': False, 'overrides': [{'method': 'popup', 'minutes': 360}]})


if __name__ == '__main__':
    unittest.main()
