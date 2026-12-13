"""End-to-end Calendar edits through the durable queue, HTTP UI and a fictional wire."""
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fastapi.testclient import TestClient

from app.core import AppStore
from app.data_admin import prune_state
from app.google_calendar import GoogleCalendarReader, GoogleCalendarWriter
from app.web import create_app
from test_core import NOW, message, proposal
from test_google_calendar import CALENDAR, OWNER, TOKEN, Wire, resource
from test_review_forms import ProposalInputs
from test_support import TEST_CONFIG


class CalendarEditTests(unittest.TestCase):
    note = 'Koniecznie zabrać legitymację.'

    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        config = replace(TEST_CONFIG, calendar_id=CALENDAR, calendar_owner=OWNER)
        self.store = self.enterContext(closing(AppStore(Path(directory) / 'state.db', config=config)))
        self.store.set_writes_paused(False)
        self.wire = Wire()
        self.wire.on_write = self.write
        self.reader = GoogleCalendarReader(CALENDAR, OWNER, lambda: TOKEN, transport=self.wire.send)
        self.writer = GoogleCalendarWriter(CALENDAR, OWNER, lambda: TOKEN, transport=self.wire.send)
        self.client = self.enterContext(TestClient(
            create_app(self.store, lambda: None, allow_local=True, config=config, now=lambda: NOW),
            client=('127.0.0.1', 1234)))

        self.store.save_message(message(subject='Pierwszy etap'))
        self.store.save_proposals('1', [proposal(description='')], NOW)
        created = self.apply()
        self.assertEqual(created['status'], 'applied')
        self.eid = created['event_id']
        self.event = self.wire.events[self.eid]
        self.correction('2', 'Brama szkoły')

    def write(self, method, path, query, body):
        if method == 'POST':
            eid = body['id']
            self.assertNotIn(eid, self.wire.events)
            self.wire.events[eid] = resource(eid, body)
        else:
            self.assertEqual(method, 'PATCH')
            eid = path.rsplit('/', 1)[1]
            self.assertEqual(eid, self.eid)
            self.wire.events[eid].update(body)
        return 200, self.wire.events[eid]

    def correction(self, mid, description):
        self.store.save_message(message(mid))
        item, = self.store.save_proposals(mid, [
            proposal(kind='update', event_id=self.eid, description=description)], NOW)
        self.pid = item['id']
        self.endpoint = '/proposals/' + self.pid

    def apply(self):
        self.store.queue_operations(NOW, direct_calendar=True)
        op, = self.store.pending_operations()
        self.assertTrue(self.store.claim_operation(op['operation_id']))
        result = self.writer.apply(op)
        self.store.record_result(op['operation_id'], result)
        return result

    def conflict(self):
        result = self.apply()
        self.assertEqual((result['status'], result['error']), ('review', 'manual_edit_conflict'))
        self.assertEqual(result['snapshot'], self.event)
        self.assertEqual([call[0] for call in self.wire.writes], ['POST'])
        return self.pages()

    def pages(self):
        pages = []
        for path in ('/actions/' + self.pid, '/review'):
            page = self.client.get(path)
            self.assertEqual(page.status_code, 200)
            pages.append(page.text)
        return pages

    def submit(self, review, action='approve'):
        fields = ProposalInputs(self.endpoint, review).fields
        self.assertIn('expected_revision', fields)
        return self.client.post(self.endpoint, data={**fields, 'action': action},
                                headers={'origin': 'http://testserver'}, follow_redirects=False).status_code

    def readback(self):
        result = self.apply()
        self.assertEqual(result['status'], 'applied')
        after = self.reader.read_events({self.eid: {}})[self.eid]
        self.assertEqual(result['snapshot'], after)
        self.assertEqual(self.store.list_events()[0]['snapshot'], after)
        self.assertFalse(self.store.pending_operations())
        return after

    def add_note(self):
        self.event['description'] = self.event['description'].replace(
            '\nSynchronizacja rozpoczęta:', '\n' + self.note + '\nSynchronizacja rozpoczęta:')
        self.assertIn(self.note, self.event['description'])

    def assert_no_footer(self, page):
        for part in ('Źródło: Librus,', 'Nadawca:', 'Wysłano:', 'Fragment:',
                     'Synchronizacja rozpoczęta:', 'librus-calendar:', 'Czas trwania 60 minut'):
            self.assertNotIn(part, page)

    def test_note_between_source_and_sync_is_visible_and_survives_updates(self):
        self.add_note()
        detail, review = self.conflict()
        for page in (detail, review):
            self.assertIn(self.note, page)
            self.assertIn('Brama szkoły', page)
            self.assertNotIn('Opis</strong> brak →', page)
            self.assert_no_footer(page)
        self.assertEqual(self.submit(review), 303)
        updated = self.readback()
        self.assertEqual([call[0] for call in self.wire.writes], ['POST', 'PATCH'])
        for data in (self.wire.writes[-1][-1], updated):
            text = data['description']
            self.assertIn('Brama szkoły', text)
            self.assertNotIn('Pierwszy etap', text)
            self.assertEqual(text.count(self.note), 1)
            self.assertEqual(text.count('librus-calendar:'), 1)
        self.correction('3', 'Wejście boczne')
        detail, review = self.pages()
        self.assertIn(self.note, detail)
        self.assertIn(self.note, review)
        self.assertEqual(self.submit(review), 303)
        again = self.readback()['description']
        self.assertIn('Wejście boczne', again)
        self.assertEqual(again.count(self.note), 1)

    def test_expired_note_cannot_be_revealed_or_overwritten_by_an_old_form(self):
        self.add_note()
        _, previous = self.conflict()
        with self.store.db:
            self.store.db.execute("UPDATE messages SET sent_at='2026-08-15T10:00:00+02:00' WHERE id='1'")
        prune_state(self.store, current=NOW, apply=True)
        self.assertTrue(self.store.list_events()[0]['snapshot']['_content_pruned'])
        detail, review = self.pages()
        for page in (detail, review):
            self.assertIn('wcześniejsza treść niedostępna', page)
            self.assertNotIn(self.note, page)
            self.assert_no_footer(page)
        self.assertNotIn('value="approve"', review)
        self.assertEqual(self.submit(previous), 409)
        with self.assertRaisesRegex(ValueError, 'Calendar note'):
            self.store.resolve_proposal(self.pid, 'approve', current=NOW)
        self.assertEqual(self.submit(review, 'reject'), 303)
        self.assertFalse(self.store.queue_operations(NOW, direct_calendar=True))
        self.assertTrue(self.store.list_events()[0]['snapshot']['_content_pruned'])
        self.assertEqual(len(self.wire.writes), 1)
        self.assertIn(self.note, self.event['description'])

    def test_ambiguous_edited_footer_cannot_be_silently_replaced(self):
        self.event['description'] = self.event['description'].replace('Pierwszy etap', self.note)
        detail, review = self.conflict()
        for page in (detail, review):
            self.assertIn('Nie można bezpiecznie oddzielić', page)
            self.assertNotIn(self.note, page)
            self.assert_no_footer(page)
        self.assertNotIn('value="approve"', review)
        with self.assertRaisesRegex(ValueError, 'Calendar note'):
            self.store.resolve_proposal(self.pid, 'approve', current=NOW)
        self.assertFalse(self.store.queue_operations(NOW, direct_calendar=True))
        self.assertEqual(len(self.wire.writes), 1)
        self.assertIn(self.note, self.event['description'])

    def test_deleted_original_source_also_blocks_the_earlier_decision(self):
        self.add_note()
        _, previous = self.conflict()
        with self.store.db:
            self.store.db.execute("UPDATE sources SET deleted=1 WHERE id='message:1'")
        for page in self.pages():
            self.assertNotIn(self.note, page)
            self.assert_no_footer(page)
        self.assertEqual(self.submit(previous), 409)
        self.assertFalse(self.store.pending_operations())
        self.assertEqual(len(self.wire.writes), 1)
        self.assertIn(self.note, self.event['description'])

    def test_note_survives_a_second_conflict_during_an_approved_update(self):
        self.add_note()
        _, first = self.conflict()
        self.assertEqual(self.submit(first), 303)
        newer = 'Zabrać również bilet.'
        self.event['description'] = self.event['description'].replace(self.note, self.note + '\n' + newer)
        detail, second = self.conflict()
        for page in (detail, second):
            self.assertIn(self.note, page)
            self.assertIn(newer, page)
            self.assert_no_footer(page)
        self.assertEqual(self.submit(first), 409)
        self.assertEqual(self.submit(second), 303)
        updated = self.readback()
        for line in (self.note, newer):
            self.assertEqual(updated['description'].count(line), 1)
        self.assertEqual([call[0] for call in self.wire.writes], ['POST', 'PATCH'])

    def check_reminders(self, settings, *labels):
        self.event['reminders'] = settings
        detail, review = self.conflict()
        for page in (detail, review):
            self.assertIn('Przypomnienia', page)
            self.assertIn('pozostaną bez zmian', page)
            for label in labels:
                self.assertIn(label, page)
        self.assertEqual(self.submit(review), 303)
        updated = self.readback()
        self.assertIn('Brama szkoły', updated['description'])
        self.assertEqual([call[0] for call in self.wire.writes], ['POST', 'PATCH'])
        self.assertEqual(self.wire.writes[-1][-1]['reminders'], settings)
        self.assertEqual(updated['reminders'], settings)
        self.correction('3', 'Wejście boczne')
        _, review = self.pages()
        self.assertEqual(self.submit(review), 303)
        self.assertEqual(self.readback()['reminders'], settings)

    def test_fifteen_minute_reminder_survives_description_changes(self):
        self.check_reminders({'useDefault': False, 'overrides': [{'method': 'popup', 'minutes': 15}]},
                             'Powiadomienie 15 min przed rozpoczęciem')

    def test_calendar_defaults_stay_enabled(self):
        self.check_reminders({'useDefault': True}, 'Domyślne ustawienia kalendarza')

    def test_disabled_reminders_stay_disabled(self):
        self.check_reminders({'useDefault': False}, 'Wyłączone')

    def test_email_and_popup_at_start_are_preserved_together(self):
        self.check_reminders({'useDefault': False, 'overrides': [
            {'method': 'email', 'minutes': 90}, {'method': 'popup', 'minutes': 0}]},
            'E-mail 90 min przed rozpoczęciem', 'Powiadomienie w chwili rozpoczęcia')

    def test_later_reminder_edit_still_requires_fresh_confirmation(self):
        self.add_note()
        reminder = {'useDefault': False, 'overrides': [{'method': 'popup', 'minutes': 15}]}
        self.event['reminders'] = reminder
        _, first = self.conflict()
        self.assertEqual(self.submit(first), 303)
        later = {'useDefault': False, 'overrides': [{'method': 'email', 'minutes': 30}]}
        self.event['reminders'] = later
        detail, second = self.conflict()
        for page in (detail, second):
            self.assertIn(self.note, page)
            self.assertIn('E-mail 30 min przed rozpoczęciem', page)
            self.assertNotIn('15 min przed rozpoczęciem', page)
        self.assertEqual(self.submit(first), 409)
        self.assertEqual(self.submit(second), 303)
        updated = self.readback()
        self.assertEqual(updated['reminders'], later)
        self.assertEqual(updated['description'].count(self.note), 1)
        self.assertEqual([call[0] for call in self.wire.writes], ['POST', 'PATCH'])
