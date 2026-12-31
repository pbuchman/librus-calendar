"""End-to-end Calendar edits through the durable queue, HTTP UI and a fictional wire."""
from contextlib import ExitStack, closing, nullcontext
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.core import AppStore, event_body, synchronization_description
from app.data_admin import prune_state
from app.google_calendar import GoogleCalendarReader, GoogleCalendarWriter
from app.web import create_app
from test_core import NOW, message, proposal
from test_google_calendar import CALENDAR, OWNER, TOKEN, Wire, resource
from test_review_forms import ProposalInputs
from test_support import TEST_CONFIG, calendar_comparison_rows


def legacy_event_body(item, source, marker, stamp, **kwargs):
    body = event_body(item, source, marker, stamp, **kwargs)
    description = (
        f"{item['description'].strip()}\n\nŹródło: Librus, wiadomość {source['id']}"
        f"\n{source['subject']}\nNadawca: {source['sender']}\nWysłano: {source['sent_at']}"
        f"\nFragment: {item['source_quote']}"
    )
    if item['default_duration']:
        description += '\nCzas trwania 60 minut przyjęty automatycznie; wiadomość nie podaje końca.'
    body['description'] = synchronization_description(description, stamp, marker)
    body['summary'] = item['title']
    return body


class CalendarScenario(unittest.TestCase):
    original_description = ''
    note = 'Koniecznie zabrać legitymację.'
    legacy_footer = False

    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        config = replace(TEST_CONFIG, calendar_id=CALENDAR, calendar_owner=OWNER)
        self.session = self.enterContext(ExitStack())
        self.open_session(Path(directory) / 'state.db', config)
        self.store.set_writes_paused(False)
        self.wire = Wire()
        self.wire.on_write = self.write
        self.reader = GoogleCalendarReader(CALENDAR, OWNER, lambda: TOKEN, transport=self.wire.send)
        self.writer = GoogleCalendarWriter(CALENDAR, OWNER, lambda: TOKEN, transport=self.wire.send)

        self.store.save_message(message(subject='Pierwszy etap'))
        self.store.save_proposals('1', [proposal(description=self.original_description)], NOW)
        fixture = patch('app.core.event_body', legacy_event_body) if self.legacy_footer else nullcontext()
        with fixture:
            created = self.apply()
        self.assertEqual(created['status'], 'applied')
        self.eid = created['event_id']
        self.event = self.wire.events[self.eid]

    def open_session(self, path, config):
        self.store = self.session.enter_context(closing(AppStore(path, config=config)))
        self.client = self.session.enter_context(TestClient(
            create_app(self.store, lambda: None, allow_local=True, config=config, now=lambda: NOW),
            client=('127.0.0.1', 1234)))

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

    def correction(self, mid, description, **fields):
        self.store.save_message(message(mid))
        item, = self.store.save_proposals(mid, [
            proposal(kind='update', event_id=self.eid, description=description, **fields)], NOW)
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

    def restart(self):
        path, config = self.store.path, self.store.config
        cookies = self.client.cookies
        self.session.close()
        self.open_session(path, config)
        self.client.cookies.update(cookies)


class CalendarRetentionTests(CalendarScenario):
    original_description = 'Dawny opis zbiórki'

    def setUp(self):
        super().setUp()
        self.correction('2', 'Brama szkoły', needs_review=True, start='2030-11-10T12:00:00+01:00')

    def expire(self):
        with self.store.db:
            self.store.db.execute("UPDATE messages SET sent_at='2026-08-15T10:00:00+02:00' WHERE id='1'")
        prune_state(self.store, current=NOW, apply=True)

    def check_comparison(self):
        detail, card = self.pages()
        for page in (detail, card):
            changes = calendar_comparison_rows(page)
            self.assertEqual([label for label, _ in changes], ['Początek', 'Koniec'])
            self.assertIn('09:00 → 10.11.2030, 12:00', changes[0][1])
            self.assertIn('10:00 → 10.11.2030, 13:00', changes[1][1])
            self.assertIn('Opis pozostanie bez zmian', page)
            self.assertFalse(any('Brama szkoły' in change for _, change in changes))
            self.assertNotIn(self.original_description, page)
            self.assertNotIn('Pierwszy etap', page)
            self.assert_no_footer(page)
        return card

    def test_expired_description_is_preserved_from_comparison_to_worker_readback(self):
        from unittest.mock import patch
        from app.instance import BoundRuntime
        from app.sync import SyncController
        from test_direct_worker import FictionalLibrus

        before = self.reader.read_event(self.eid)
        self.assertIn(self.original_description, before['description'])
        _, old = self.pages()
        self.expire()
        self.assertEqual(self.submit(old), 409)
        self.assertEqual(self.submit(self.check_comparison()), 303)
        self.restart()
        op, = self.store.queue_operations(NOW, direct_calendar=True)
        self.assertTrue(op['preserve_description'])
        self.assertTrue(op['prior_snapshot']['_content_pruned'])
        self.assertNotIn(self.original_description, self.pages()[0])

        def unchanged(planner, *_args, **_kwargs):
            planner.calendar = planner.runtime.read_events({self.eid: before})
            return {'status': 'unchanged', 'items': [], 'model_calls': 0}

        runtime = BoundRuntime(self.reader, self.writer)
        with patch('app.agenda.AgendaPlanner.run', autospec=True, side_effect=unchanged):
            run = SyncController(self.store, FictionalLibrus(message('2')), runtime).run(current=NOW)
        self.assertEqual((run['status'], run['calendar_writes']), ('ok', 1), run)
        self.assertEqual([call[0] for call in self.wire.writes], ['POST', 'PATCH'])
        after = self.reader.read_event(self.eid)
        for data in (self.wire.writes[-1][-1], after):
            self.assertEqual({k for k, value in data.items() if before.get(k) != value}, {'start', 'end'})
            self.assertEqual(data['start']['dateTime'], '2030-11-10T12:00:00+01:00')
            self.assertEqual(data['end']['dateTime'], '2030-11-10T13:00:00+01:00')
            self.assertEqual(data['description'], before['description'])
        self.assertFalse(self.store.pending_operations())
        self.assertNotIn(self.original_description, self.pages()[0])

    def test_deleted_owner_invalidates_old_card_without_changing_fingerprint(self):
        _, old = self.pages()
        self.assertIn(self.original_description, old)
        with self.store.db:
            self.store.db.execute("UPDATE sources SET deleted=1 WHERE id='message:1'")
        self.assertEqual(self.submit(old), 409)
        self.assertFalse(self.store.pending_operations())
        self.assertEqual(self.submit(self.check_comparison()), 303)
        after = self.readback()
        self.assertIn(self.original_description, after['description'])
        self.assertNotIn('Brama szkoły', after['description'])

    def test_expiry_after_approval_requires_new_consent_to_time_only_change(self):
        _, card = self.pages()
        self.assertEqual(dict(calendar_comparison_rows(card)).get('Opis'), self.original_description + ' → Brama szkoły')
        self.assertEqual(self.submit(card), 303)
        self.expire()
        self.restart()
        self.assertFalse(self.store.queue_operations(NOW, direct_calendar=True))
        self.assertFalse(self.store.pending_operations())
        self.assertEqual(self.store.get_proposal(self.pid)['status'], 'review')
        self.assertEqual(self.submit(self.check_comparison(), 'reject'), 303)
        self.assertEqual([w[0] for w in self.wire.writes], ['POST'])

    def test_time_only_consent_survives_minimal_decision_storage(self):
        self.expire()
        self.assertEqual(self.submit(self.pages()[1]), 303)
        self.restart()
        record = self.store.db.execute('SELECT payload FROM decision_intents WHERE id=?', (self.pid,)).fetchone()[0]
        self.assertEqual(json.loads(record)['proposal'].get('description_policy'), 'preserve')
        self.assertNotIn(self.original_description, record)

    def test_time_only_retry_after_source_restoration_matches_saved_intent(self):
        with self.store.db:
            self.store.db.execute("UPDATE sources SET deleted=1 WHERE id='message:1'")
        before = self.reader.read_event(self.eid)
        self.assertEqual(self.submit(self.check_comparison()), 303)
        self.wire.on_write = lambda *_: (429, {})
        self.assertEqual(self.apply()['status'], 'failed')
        self.wire.on_write = self.write
        frozen, = self.store.pending_operations()
        self.assertTrue(frozen['preserve_description'])
        with self.store.db:
            self.store.db.execute("UPDATE sources SET deleted=0 WHERE id='message:1'")
        self.restart()
        detail, _ = self.pages()
        self.assertEqual([label for label, _ in calendar_comparison_rows(detail)], ['Początek', 'Koniec'])
        self.assertIn('Opis pozostanie bez zmian', detail)
        after = self.readback()
        self.assertEqual(self.wire.writes[-1][-1], frozen['event'])
        self.assertEqual(after['description'], before['description'])
        self.assertEqual(after['start']['dateTime'], '2030-11-10T12:00:00+01:00')

    def test_restored_owner_cannot_widen_an_approved_time_only_change(self):
        with self.store.db:
            self.store.db.execute("UPDATE sources SET deleted=1 WHERE id='message:1'")
        _, review = self.pages()
        self.assertEqual(self.submit(review), 303)
        with self.store.db:
            self.store.db.execute("UPDATE sources SET deleted=0 WHERE id='message:1'")
        self.assertFalse(self.store.queue_operations(NOW, direct_calendar=True))
        self.assertFalse(self.store.pending_operations())
        detail, card = self.pages()
        for page in (detail, card):
            self.assertEqual(dict(calendar_comparison_rows(page)).get('Opis'),
                             self.original_description + ' → Brama szkoły')
        self.assertEqual(self.submit(card), 303)
        self.assertIn('Brama szkoły', self.readback()['description'])


class CalendarEditTests(CalendarScenario):
    def setUp(self):
        super().setUp()
        self.correction('2', 'Brama szkoły')

    def test_note_between_source_and_sync_is_visible_and_survives_updates(self):
        self.add_note()
        detail, review = self.conflict()
        for page in (detail, review):
            self.assertIn(self.note, page)
            self.assertIn('Brama szkoły', page)
            self.assertFalse(dict(calendar_comparison_rows(page)).get('Opis', '').startswith('brak →'))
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

    def refused_update(self, *, legacy):
        self.add_note()
        _, review = self.conflict()
        self.assertEqual(self.submit(review), 303)
        self.store.queue_operations(NOW, direct_calendar=True)
        operation, = self.store.pending_operations()
        self.assertIn(self.note, operation['prior_snapshot']['description'])
        self.assertEqual(operation['event']['description'].count(self.note), 1)
        if legacy:
            # Import the pre-upgrade journal shape left by a refused PATCH.
            # Its plain source body omitted the note in the approved preimage.
            operation['event'] = event_body(self.store.get_proposal(self.pid), self.store.get_message('2'),
                                            operation['marker'], operation['synchronization_started_at'])
            result = dict(status='failed', error='calendar_write_rejected', event_id=self.eid)
            with self.store.db:
                self.store.db.execute('UPDATE operations SET payload=?,attempts=1,result=?,last_error=? WHERE id=?',
                                      (json.dumps(operation), json.dumps(result), result['error'], operation['operation_id']))
        else:
            self.wire.on_write = lambda *_: (429, {})
            result = self.apply()
            self.assertEqual((result['status'], result['error']), ('failed', 'calendar_write_rejected'))
            self.assertEqual(self.wire.writes[-1][-1], operation['event'])
            self.wire.on_write = self.write
        self.restart()
        self.store.queue_operations(NOW, direct_calendar=True)
        self.assertEqual(self.store.pending_operations(), [operation])
        return operation, review

    def resume(self):
        self.store.queue_operations(NOW, direct_calendar=True)
        op, = self.store.pending_operations()
        if self.store.claim_operation(op['operation_id'], expected_operation=op):
            self.store.record_result(op['operation_id'], self.writer.apply(op))
        return self.store.get_proposal(self.pid)['status']

    def test_old_refused_update_requires_fresh_approval_before_replacing_description(self):
        frozen, old_card = self.refused_update(legacy=True)
        before = len(self.wire.writes)
        self.assertEqual(self.resume(), 'review')
        self.assertEqual(len(self.wire.writes), before)
        self.assertEqual(self.reader.read_event(self.eid)['description'].count(self.note), 1)
        row = self.store.db.execute('SELECT payload,status FROM operations WHERE id=?',
                                    (frozen['operation_id'],)).fetchone()
        self.assertEqual(json.loads(row['payload']), frozen)
        self.assertEqual(row['status'], 'review')
        self.restart()
        detail, review = self.pages()
        for page in (detail, review):
            self.assertIn(self.note, page)
            self.assertIn('Brama szkoły', page)
            self.assert_no_footer(page)
        self.assertIn('Wstrzymano wcześniejszą zmianę', review)
        self.assertEqual(self.submit(old_card), 409)
        self.assertEqual(self.submit(review), 303)
        self.assertEqual(self.submit(review), 409)
        after = self.readback()
        self.assertEqual(len(self.wire.writes), before + 1)
        for data in (after, self.wire.writes[-1][-1]):
            self.assertEqual(data['description'].count(self.note), 1)
            self.assertIn('Brama szkoły', data['description'])

    def test_old_refused_update_can_be_rejected_without_resending(self):
        self.refused_update(legacy=True)
        before = len(self.wire.writes)
        self.assertEqual(self.resume(), 'review')
        _, review = self.pages()
        self.assertEqual(self.submit(review, 'reject'), 303)
        self.restart()
        self.assertFalse(self.store.queue_operations(NOW, direct_calendar=True))
        self.assertFalse(self.store.pending_operations())
        self.assertEqual(len(self.wire.writes), before)
        self.assertIn(self.note, self.reader.read_event(self.eid)['description'])

    def test_refused_update_cannot_replace_description_after_owner_content_expires(self):
        self.refused_update(legacy=False)
        before = len(self.wire.writes)
        with self.store.db:
            self.store.db.execute("UPDATE messages SET sent_at='2026-08-15T10:00:00+02:00' WHERE id='1'")
        prune_state(self.store, current=NOW, apply=True)
        self.restart()
        self.assertEqual(self.resume(), 'review')
        detail, review = self.pages()
        for page in (detail, review):
            self.assertNotIn(self.note, page)
            self.assert_no_footer(page)
        self.assertEqual(self.submit(review, 'reject'), 303)
        self.assertEqual(len(self.wire.writes), before)
        self.assertIn(self.note, self.reader.read_event(self.eid)['description'])

    def test_safe_refused_update_retries_exact_body_with_note_after_restart(self):
        frozen, _ = self.refused_update(legacy=False)
        after = self.readback()
        self.assertEqual([w[0] for w in self.wire.writes], ['POST', 'PATCH', 'PATCH'])
        self.assertEqual(self.wire.writes[-1][-1], frozen['event'])
        self.assertEqual(after['description'].count(self.note), 1)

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


class LegacyCalendarEditTests(CalendarScenario):
    legacy_footer = True

    def test_ambiguous_edited_footer_cannot_be_silently_replaced(self):
        self.correction('2', 'Brama szkoły')
        self.assertIn('Pierwszy etap', self.event['description'])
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
