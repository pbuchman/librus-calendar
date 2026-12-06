"""Storage/migration safety retained after replacing the per-source planner."""
from datetime import timedelta
import json
import unittest
import test_agenda as fixtures
from app.core import AppStore
from app.source_admin import cleanup_existing
from test_support import TEST_CONFIG


class SourceStoreContracts(unittest.TestCase):
    setUp = fixtures.AgendaTests.setUp
    tearDown = fixtures.AgendaTests.tearDown

    def batch(self, sources, **changes):
        result = {'learner': fixtures.LEARNER, 'sources': sources, 'complete_kinds': [], 'status': 'ok'}
        result.update(changes)
        return result

    def test_fetch_clock_and_window_do_not_change_content_version(self):
        original = next(source for source in self.store.list_sources() if source['kind'] == 'school_event')
        source = dict(original, metadata={'fetched_at': 'later', 'page': 8, 'window_start': '2030-03-01', 'window_end': '2030-05-01'})
        self.store.ingest_sources(self.batch([source]), fixtures.NOW + timedelta(hours=1))
        self.assertEqual(original['content_hash'], self.store.get_source(source['id'])['content_hash'])

    def test_learner_pin_cannot_switch_without_mutating_sources(self):
        before = self.store.list_sources()
        with self.assertRaises(ValueError):
            self.store.ingest_sources(self.batch([], learner={'id': 'other-fictional-child', 'class_id': '1x'}), fixtures.NOW)
        self.assertEqual(before, self.store.list_sources())

    def test_incomplete_or_outside_calendar_window_absence_never_deletes(self):
        self.store.ingest_sources(self.batch([]), fixtures.NOW)
        self.assertFalse(any(source['deleted'] for source in self.store.list_sources()))
        self.store.ingest_sources(self.batch([], complete_kinds=['school_event'], window_start='2030-04-01', window_end='2030-04-30'), fixtures.NOW)
        self.assertFalse(any(source['deleted'] for source in self.store.list_sources()))

    def test_complete_announcement_absence_does_not_delete_calendar(self):
        event = fixtures.AgendaTests.inventory(self)
        self.store.ingest_sources(self.batch([], complete_kinds=['announcement']), fixtures.NOW)
        self.assertTrue(next(source for source in self.store.list_sources() if source['kind'] == 'announcement')['deleted'])
        self.assertEqual(self.store.db.execute('SELECT id FROM events').fetchone()[0], event['id'])

    def test_partial_source_preserves_previous_range_without_current_authority(self):
        from test_source_collectors import CURRENT, FakeClient, collect_sources, detail, detail_with_time_range
        self.store.close()
        self.store = AppStore(self.path.with_name('calendar-source.sqlite3'), config=TEST_CONFIG)
        client = FakeClient()
        route = '/terminarz/szczegoly/87001'
        client.details[route] = detail_with_time_range('08:05 - 13:40')
        self.store.ingest_sources(collect_sources(client, current=CURRENT), CURRENT)
        previous = next(source for source in self.store.list_sources() if source['upstream_id'] == 'detail:87001')
        client.details[route] = detail_with_time_range('08:05 - 13:60').replace('Bring a notebook.', 'Bring fictional paper.')
        result = self.store.ingest_sources(collect_sources(client, current=CURRENT), CURRENT)
        partial = self.store.get_source(previous['id'])
        self.assertEqual(partial['metadata']['last_confirmed']['event_range'],
                         {'source_hash': previous['content_hash'], 'observed_at': previous['fetched_at'],
                          'value': ['2028-05-16T08:05:00+02:00', '2028-05-16T13:40:00+02:00']})
        self.assertIn('Bring fictional paper.', partial['text'])
        self.assertNotIn('13:40', partial['text'])
        self.assertIsNone(partial['metadata']['event_end'])
        self.assertTrue(partial['metadata']['partial_text_changed'])
        self.assertEqual(result['gaps'][0]['source_id'], previous['id'])
        later = CURRENT + timedelta(hours=1)
        self.assertEqual(self.store.ingest_sources(collect_sources(client, current=later), later)['changed'], 0)
        client.details[route] = detail(published='2028-05-01 10:20:30')
        recovered = self.store.ingest_sources(collect_sources(client, current=later), later)
        self.assertNotIn('last_confirmed', self.store.get_source(previous['id'])['metadata'])
        proof = next(item for item in recovered['gap_proofs'] if item['source_id'] == previous['id'])
        self.assertIn('text', proof['fields'])
        self.assertNotIn('event_range', proof['fields'])
        client.details[route] = detail_with_time_range('08:05 - 13:40')
        recovered = self.store.ingest_sources(collect_sources(client, current=later), later)
        proof = next(item for item in recovered['gap_proofs'] if item['source_id'] == previous['id'])
        self.assertIn('event_range', proof['fields'])

    def test_missing_detail_or_time_does_not_make_previous_listing_new(self):
        from test_source_collectors import CURRENT, FakeClient, calendar_cell, collect_sources, detail_with_time_range, page
        self.store.close()
        self.store = AppStore(self.path.with_name('calendar-source.sqlite3'), config=TEST_CONFIG)
        client = FakeClient()
        route = '/terminarz/szczegoly/87001'
        client.details[route] = detail_with_time_range('08:05 - 13:40')
        self.store.ingest_sources(collect_sources(client, current=CURRENT), CURRENT)
        sid = next(item['id'] for item in self.store.list_sources() if item['upstream_id'] == 'detail:87001')
        client.details[route] = detail_with_time_range('08:05 - 13:60')
        self.store.ingest_sources(collect_sources(client, current=CURRENT), CURRENT)
        self.assertFalse(self.store.get_source(sid)['metadata']['partial_text_changed'])
        client.details[route] = page('<p>Details are unavailable.</p>')
        self.store.ingest_sources(collect_sources(client, current=CURRENT), CURRENT)
        self.assertFalse(self.store.get_source(sid)['metadata']['visible_text_changed'])
        client.events[(2028, 5)][16] = calendar_cell('Bring fictional paper for science')
        self.store.ingest_sources(collect_sources(client, current=CURRENT), CURRENT)
        self.assertTrue(self.store.get_source(sid)['metadata']['visible_text_changed'])
        later = CURRENT + timedelta(hours=1)
        self.store.ingest_sources(collect_sources(client, current=later), later)
        self.assertTrue(self.store.get_source(sid)['metadata']['visible_text_changed'])

    def test_incomplete_listing_keeps_absent_rows_but_partial_items_do_not_hide_list_coverage(self):
        coverage = {'announcement': {'complete': 0, 'partial': 1, 'skipped': 1, 'list_complete': False}}
        original = next(source for source in self.store.list_sources() if source['kind'] == 'announcement')
        self.store.ingest_sources(self.batch([], complete_kinds=['announcement'], coverage=coverage), fixtures.NOW)
        self.assertFalse(self.store.get_source(original['id'])['deleted'])
        coverage['announcement']['list_complete'] = True
        self.store.ingest_sources(self.batch([], coverage=coverage), fixtures.NOW)
        self.assertTrue(self.store.get_source(original['id'])['deleted'])

    def test_retention_ages_previous_private_text_independently_of_current_partial_version(self):
        original = next(item for item in self.store.list_sources() if item['kind'] == 'school_event')
        day = (fixtures.NOW + timedelta(days=60)).date().isoformat()
        partial_since = fixtures.NOW + timedelta(days=10)
        expiration = fixtures.NOW + timedelta(days=31)
        original.update(text='Fictional prior private note.', metadata={'event_precision': 'minute',
                        'event_start': day + 'T09:00:00+02:00', 'event_end': day + 'T11:00:00+02:00'})
        self.store.ingest_sources(self.batch([original]), fixtures.NOW)
        partial = dict(original, text='', metadata={'partial_fields': ['text', 'event_range'], 'event_start': day})
        self.store.ingest_sources(self.batch([partial]), partial_since)
        recent = dict(partial, title='Updated fictional school title')
        self.store.ingest_sources(self.batch([recent]), expiration)
        before = self.store.get_source(original['id'])
        self.assertIn('text', before['metadata']['last_confirmed'])
        with self.store.db:
            self.store.prune_source_content(expiration, apply=True)
        after = self.store.get_source(original['id'])
        self.assertEqual(after['content_hash'], before['content_hash'])
        self.assertEqual(after['title'], recent['title'])
        self.assertNotIn('text', after['metadata']['last_confirmed'])
        self.assertIn('event_range', after['metadata']['last_confirmed'])
        with self.store.db:
            self.store.prune_source_content(expiration + timedelta(days=5), apply=True)
        self.assertIn('event_range', self.store.get_source(original['id'])['metadata']['last_confirmed'])
        with self.store.db:
            self.store.prune_source_content(expiration + timedelta(days=31), apply=True)
        self.assertNotIn('last_confirmed', self.store.get_source(original['id'])['metadata'])

    def test_expired_source_text_is_not_rehydrated_by_unchanged_ingestion(self):
        original = next(source for source in self.store.list_sources() if source['kind'] == 'announcement')
        with self.store.db:
            self.store.prune_source_content(fixtures.NOW + timedelta(days=31), apply=True)
        self.store.ingest_sources(self.batch([original]), fixtures.NOW + timedelta(days=32))
        retained = self.store.get_source(original['id'])
        self.assertEqual(retained['text'], '')
        self.assertEqual(retained['status'], 'retained')
        self.assertEqual(retained['content_hash'], original['content_hash'])

    def test_legacy_event_id_and_human_inventory_survive_repeated_initialization(self):
        event = fixtures.AgendaTests.inventory(self)
        before = [tuple(row) for row in self.store.db.execute('SELECT * FROM events')]
        self.store.close()
        self.store = AppStore(self.path, config=TEST_CONFIG)
        self.assertEqual(before, [tuple(row) for row in self.store.db.execute('SELECT * FROM events')])
        self.assertEqual(len(self.store.list_actions()), 1)
        self.assertEqual(self.store.list_actions()[0]['id'], 'existing-action')
        self.assertEqual(self.store.list_actions()[0]['event_ids'], [event['id']])

    def test_message_subject_change_versions_mirrored_source(self):
        before = self.store.get_source('message:fictional-message')
        message = self.store.get_message('fictional-message')
        self.store.save_message(dict(message, subject='Fikcyjna nowa wersja tytułu'))
        after = self.store.get_source(before['id'])
        self.assertNotEqual(before['content_hash'], after['content_hash'])
        self.assertEqual(before['id'], after['id'])

    def test_message_preserves_known_publication_as_history_when_current_value_is_missing(self):
        original = self.store.get_source('message:fictional-message')
        message = self.store.get_message('fictional-message')
        partial = dict(message, sent_at=None, partial_fields=['published_at'], text='Now read the fictional notice.')
        self.assertTrue(self.store.save_message(partial))
        source = self.store.get_source(original['id'])
        self.assertEqual(source['text'], partial['text'])
        self.assertIsNone(source['published_at'])
        self.assertEqual(source['metadata']['partial_fields'], ['published_at'])
        self.assertEqual(source['metadata']['last_confirmed']['published_at'],
                         {'value': original['published_at'], 'source_hash': original['content_hash'],
                          'observed_at': original['fetched_at']})
        self.assertFalse(self.store.save_message(partial))
        self.assertEqual(source['content_hash'], self.store.get_source(original['id'])['content_hash'])

    def test_cleanup_stale_decision_cannot_retire_approved_intent(self):
        raw = dict(fixtures.action(), kind='create', confidence='low', needs_review=True,
                   source_quote='Klasa 1x przynosi papier do 12 marca.', review_reason='Do decyzji.')
        proposal = self.store.save_proposals('fictional-message', [raw], fixtures.NOW)[0]
        path = self.path.parent / 'fictional-cleanup.json'
        cleanup_existing(self.store, plan_path=path, request={'changes': [{'proposal_id': proposal['id'], 'reason': 'Fikcyjna korekta.'}]})
        self.store.resolve_proposal(proposal['id'], 'ignore')
        with self.assertRaisesRegex(ValueError, 'changed'):
            cleanup_existing(self.store, plan_path=path, apply=True)
        self.assertEqual(self.store.list_events(), [])
