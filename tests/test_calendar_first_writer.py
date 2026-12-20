from datetime import datetime, timedelta
from pathlib import Path
import tempfile
import unittest

from app.core import WARSAW, event_body, normalize_proposal
from app.evaluation_calendar import VirtualCalendar
from app.evaluation_state import Workspace, create_run
from app.google_calendar import GoogleCalendarWriter
from test_core import NOW, message, proposal
from test_google_calendar import CALENDAR, OWNER, TARGET, TOKEN, Wire, change, resource


def body(proposed):
    return event_body(proposed, {'text': 'Prywatny tekst wiadomości'}, 'librus-calendar:fictional-marker',
                      NOW.isoformat())


class CalendarFirstProjectionTests(unittest.TestCase):
    def test_preparation_is_visible_on_the_needed_day_with_previous_evening_alarm(self):
        item = normalize_proposal(proposal(
            agenda_plan_id='plan', title='Przynieś niebieską teczkę', description='Teczka na zajęcia.',
            start='2030-03-31', all_day=True, temporal_kind='reminder', optional=True,
        ), NOW)
        event = body(item)
        self.assertEqual(item['status'], 'pending')
        self.assertEqual(event['summary'], '[Librus] 🎒 [Opcjonalne] Przynieś niebieską teczkę')
        self.assertEqual(event['start'], {'date': '2030-03-31'})
        minutes = event['reminders']['overrides'][0]['minutes']
        start = datetime.fromisoformat(event['start']['date']).replace(tzinfo=WARSAW)
        self.assertEqual((start - timedelta(minutes=minutes)).isoformat(), '2030-03-30T18:00:00+01:00')
        self.assertIn('Teczka na zajęcia.', event['description'])
        self.assertNotIn('Prywatny tekst', event['description'])

    def test_planned_information_is_visible_and_technical_end_is_replaceable(self):
        first = normalize_proposal(proposal(agenda_plan_id='plan', title='🎓 [Planowane] Występ szkolny'), NOW)
        event = body(first)
        self.assertEqual(first['status'], 'pending')
        self.assertEqual(event['summary'], '[Librus] 🎓 [Planowane] Występ szkolny')
        self.assertEqual(event['end']['dateTime'], '2030-11-10T10:00:00+01:00')
        self.assertIn('60 minut przyjęty automatycznie (koniec nieznany)', event['description'])

        moved = normalize_proposal(dict(first, start='2030-11-10T11:00:00+01:00'), NOW)
        self.assertEqual(body(moved)['end']['dateTime'], '2030-11-10T12:00:00+01:00')
        confirmed = normalize_proposal(proposal(agenda_plan_id='plan2', title='🎓 Występ szkolny',
                                                end='2030-11-10T13:00:00+01:00'), NOW)
        self.assertEqual(body(confirmed)['end']['dateTime'], '2030-11-10T13:00:00+01:00')
        self.assertNotIn('koniec nieznany', body(confirmed)['description'])

    def test_informational_optional_scope_does_not_authorize_extracurricular_participation(self):
        raw = proposal(agenda_plan_id='plan', optional=True, title='Turniej międzyszkolny')
        self.assertEqual(normalize_proposal(raw, NOW)['status'], 'pending')
        self.assertEqual(normalize_proposal(dict(raw, activity_scope='extracurricular'), NOW)['status'], 'review')
        for change in ({'kind': 'create'}, {'kind': 'cancel'}, {'kind': 'update', 'event_id': None}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                normalize_proposal(dict(raw, school_cancelled=True, **change), NOW)


class SoftWithdrawalTests(unittest.TestCase):
    def test_virtual_calendar_updates_same_owned_entry_without_alarms_or_changed_hours(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary).resolve()
            workspace = Workspace(home / 'evaluation', home / 'live' / 'state.sqlite3')
            run = create_run(workspace, {'dataset_id': 'a' * 64, 'start': '2026-10-01', 'end': '2026-10-10'}, 'A')
            with run.owner(), run.store() as store:
                calendar = VirtualCalendar(store)
                store.save_message(message())
                store.save_proposals('1', [proposal(title='Próba chóru')], NOW)
                original = store.queue_operations(NOW, direct_calendar=True)[0]
                self.assertTrue(store.claim_operation(original['operation_id'], original))
                receipt = calendar.execute(original)
                self.assertEqual(store.record_result(original['operation_id'], receipt), 'applied')

                eid = receipt['event_id']
                notice = 'Próba chóru została odwołana.'
                store.save_message(message('2', text=notice))
                item = store.save_proposals('2', [
                    proposal(kind='update', event_id=eid, school_cancelled=True,
                             title='🎓 Próba chóru', description=notice, source_quote=notice,
                             start='2030-11-11T14:00:00+01:00')
                ], NOW)[0]
                self.assertEqual(item['status'], 'pending')
                prepared = store.queue_operations(NOW, direct_calendar=True)[0]
                operation = store.hydrate_owned_operation(prepared['operation_id'], receipt['snapshot'], action='update')
                self.assertTrue(store.claim_operation(operation['operation_id'], operation))
                result = calendar.execute(operation)
                self.assertEqual(store.record_result(operation['operation_id'], result), 'applied')

                withdrawn = calendar.read_event(eid)
                self.assertEqual(withdrawn['summary'], '[Librus] [ODWOŁANE] 🎓 Próba chóru')
                self.assertEqual(withdrawn['start'], receipt['snapshot']['start'])
                self.assertEqual(withdrawn['end'], receipt['snapshot']['end'])
                self.assertEqual(withdrawn['reminders'], {'useDefault': False, 'overrides': []})
                self.assertEqual([row['action'] for row in calendar.history()], ['create', 'update'])
                self.assertEqual(store.list_events()[0]['id'], eid)
                self.assertTrue(calendar.reconcile(operation)['reconciled'])

    def test_google_writer_disables_reminders_with_guarded_patch_and_reconciles_read_only(self):
        wire = Wire()
        writer = GoogleCalendarWriter(CALENDAR, OWNER, lambda: TOKEN, transport=wire.send)
        intention = change(wire)
        intention['school_cancelled'] = True
        intention['event'].update(summary='[Librus] [ODWOŁANE] 🎓 Próba chóru',
                                  reminders={'useDefault': False, 'overrides': []})

        def mutate(method, path, query, data):
            self.assertEqual(method, 'PATCH')
            self.assertTrue(path.endswith('/' + TARGET))
            self.assertEqual(query, {'sendUpdates': ['none']})
            self.assertEqual(wire.calls[-1][3]['If-Match'], '"fixture-v1"')
            wire.events[TARGET] = resource(TARGET, data)
            return 200, wire.events[TARGET]

        wire.on_write = mutate
        updated = writer.apply(intention)
        self.assertEqual((updated['status'], updated['event_id']), ('applied', TARGET))
        self.assertEqual(updated['snapshot']['status'], 'confirmed')
        self.assertEqual(updated['snapshot']['reminders'], {'useDefault': False, 'overrides': []})
        self.assertTrue(writer.reconcile(intention)['reconciled'])
        self.assertEqual(len(wire.writes), 1)

    def test_google_writer_guards_live_edits_and_rejects_moving_the_withdrawn_event(self):
        for case in ('reminder edit', 'new time', 'new alarm', 'existing update'):
            with self.subTest(case=case):
                wire = Wire()
                writer = GoogleCalendarWriter(CALENDAR, OWNER, lambda: TOKEN, transport=wire.send)
                intention = change(wire)
                intention['event'].update(summary='[Librus] [ODWOŁANE] Próba chóru',
                                          reminders={'useDefault': False, 'overrides': []})
                if case != 'existing update':
                    intention['school_cancelled'] = True
                if case == 'reminder edit':
                    wire.events[TARGET]['reminders'] = {'useDefault': True}
                elif case == 'new time':
                    intention['event']['end'] = {'date': '2027-01-10'}
                elif case == 'new alarm':
                    intention['event']['reminders'] = {'useDefault': True}

                self.assertIn(writer.apply(intention)['status'], ('review', 'failed'))
                self.assertEqual(wire.writes, [])
