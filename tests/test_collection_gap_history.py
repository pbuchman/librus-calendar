import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from app import collection_gaps, incidents
from app.core import AppStore
from app.health_state import read_monitoring_state
from test_support import TEST_CONFIG


START = datetime(2031, 1, 5, 9, tzinfo=timezone.utc)
KIND = 'school_event'
PRIVATE_ID = 'school_event:synthetic-private-source'
PROBLEM = 'calendar_detail_markup_invalid'


def issue(source=PRIVATE_ID, code=PROBLEM, *, fields=('start', 'end'), blocking=True):
    return dict(kind=KIND, source_id=source, code=code, fields=list(fields), blocking=blocking)


def proof(source=PRIVATE_ID, fields=None):
    return dict(kind=KIND, source_id=source, fields=fields)


class CollectionGapHistory(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / 'state.sqlite3'
        self.store = AppStore(self.path, config=TEST_CONFIG)
        self.addCleanup(lambda: self.store.close())

    def run_sync(self, hour, *, gaps=(), proofs=(), list_complete=False, scheduled=True,
                 result='ok', impact=None, recovery=(), collect=True):
        current = START + timedelta(hours=hour)
        with patch('app.core.utcnow', return_value=current.isoformat()):
            run_id = self.store.start_sync_run()
            with self.store.db:
                if collect:
                    batch = dict(gaps=gaps, gap_proofs=proofs, coverage={KIND: dict(
                        complete=2, partial=1, skipped=0, list_complete=list_complete)})
                    collection_gaps.record_collection(self.store.db, run_id, batch, current=current)
                collection_gaps.finish_run(self.store.db, run_id, current=current,
                    scheduled=scheduled, result=result, stage='fetch', error_code='fetch_failed' if impact else None,
                    impact=impact, recovery=recovery)
            self.store.finish_sync_run(run_id, result)
        return run_id

    def test_third_timer_hour_alerts_after_restart_and_same_hour_retries(self):
        first = self.run_sync(0, gaps=[issue()])
        self.run_sync(0.1, gaps=[issue()])
        self.run_sync(0.2, gaps=[issue()], scheduled=False)
        self.run_sync(0.3, gaps=[issue()], result='dry_run')
        self.run_sync(1, gaps=[issue()])
        self.store.close()
        self.store = AppStore(self.path, config=TEST_CONFIG)
        self.assertEqual(read_monitoring_state(self.path)['collection']['alerting'], 0)
        third = self.run_sync(2, gaps=[issue()])
        self.assertEqual(read_monitoring_state(self.path)['collection']['alerting'], 1)
        self.run_sync(3, gaps=[issue()])
        recovered = self.run_sync(4, proofs=[proof()], list_complete=True)
        health = read_monitoring_state(self.path)['collection']
        self.assertEqual((health['open'], health['blocking'], health['alerting']), (0, 0, 0))
        self.assertEqual(health['coverage'][KIND], dict(complete=2, partial=1, skipped=0, list_complete=True))
        diagnostic = incidents.read_incident(self.path, at=(START + timedelta(hours=2, minutes=5)).isoformat())
        self.assertEqual(diagnostic, incidents.read_incident(self.path, run=third))
        gap, = diagnostic['collection']['gaps']
        self.assertEqual((gap['consecutive'], gap['first_run'], gap['last_run'], gap['recovered_run']),
                         (3, first, third, recovered))
        self.assertEqual(gap['attempts'], 5)
        self.assertEqual(diagnostic['collection']['coverage'][KIND]['partial'], 1)
        self.assertEqual(diagnostic['collection']['alerting'], 1)
        self.assertNotIn(PRIVATE_ID, json.dumps(diagnostic))
        self.assertEqual(incidents.read_incident(self.path, run=recovered)['collection']['gaps'][0]['recovered_run'], recovered)

    def test_closure_requires_observed_item_fields_and_a_complete_list(self):
        self.run_sync(0, gaps=[issue(), issue('', 'calendar_markup_invalid', fields=())])
        self.run_sync(1, proofs=[proof('school_event:other'), proof(fields=['end'])], list_complete=True)
        gap, = collection_gaps.read_open_gaps(self.store.db)
        self.assertEqual((gap['scope'], gap['fields']), ('item', ['end', 'start']))
        self.run_sync(2, proofs=[proof(fields=['end', 'start'])])
        self.assertEqual(collection_gaps.read_open_gaps(self.store.db), [])

    def test_recovered_optional_message_field_can_close_while_another_remains_missing(self):
        def message_gap(field):
            return dict(kind='message', source_id='message:example', code='source_fields_ambiguous',
                        fields=[field], blocking=False)

        self.run_sync(0, gaps=[message_gap('attachment_count')])
        self.run_sync(1, gaps=[message_gap('sender')], proofs=[
            dict(kind='message', source_id='message:example', fields=['attachment_count'])])
        gap, = collection_gaps.read_open_gaps(self.store.db)
        self.assertEqual(gap['fields'], ['sender'])
        recovered, = collection_gaps.read_recent_recoveries(self.store.db)
        self.assertEqual(recovered['fields'], ['attachment_count'])

    def test_skipped_timer_hour_breaks_streak_and_optional_gap_never_pages(self):
        optional = issue('school_event:optional', fields=['end'], blocking=False)
        for hour in (0, 1, 3, 4):
            self.run_sync(hour, gaps=[issue(), optional])
        health = read_monitoring_state(self.path)['collection']
        self.assertEqual((health['open'], health['blocking'], health['alerting']), (2, 1, 0))
        self.run_sync(5, gaps=[issue(), optional])
        self.assertEqual(read_monitoring_state(self.path)['collection']['alerting'], 1)

    def test_run_outages_only_recover_from_explicit_matching_progress(self):
        failed = self.run_sync(0, result='failed', impact=('librus_login', 'delivery'), collect=False)
        self.run_sync(1, result='failed', impact=('librus_login', 'delivery'), collect=False)
        self.assertEqual(read_monitoring_state(self.path)['collection']['alerting'], 0)
        self.run_sync(2, result='failed', impact=('librus_login', 'delivery'), collect=False)
        self.assertEqual(read_monitoring_state(self.path)['collection']['alerting'], 2)
        self.run_sync(3, recovery=('calendar_read',), collect=False)
        self.assertEqual(read_monitoring_state(self.path)['collection']['alerting'], 2)
        login_recovered = self.run_sync(4, result='partial', recovery=('librus_login',), collect=False)
        self.assertEqual(read_monitoring_state(self.path)['collection']['alerting'], 1)
        recovered = self.run_sync(5, recovery=('delivery',), collect=False)
        rows = incidents.read_incident(self.path, run=failed)['collection']['gaps']
        self.assertEqual({row['kind']: row['recovered_run'] for row in rows},
                         {'delivery': recovered, 'librus_login': login_recovered})
        self.assertEqual(read_monitoring_state(self.path)['collection']['alerting'], 0)
        self.assertEqual([row['kind'] for row in collection_gaps.read_recent_recoveries(self.store.db)],
                         ['delivery', 'librus_login'])

    def test_untrusted_code_and_fields_are_excluded_from_all_readers(self):
        run = self.run_sync(0, gaps=[issue(code='private-canary-heading', fields=['start', 'private-canary-title'])])
        report = incidents.read_incident(self.path, run=run)
        protected = json.dumps([report, read_monitoring_state(self.path), collection_gaps.read_open_gaps(self.store.db)])
        self.assertNotIn('private-canary', protected)
        self.assertNotIn(PRIVATE_ID, protected)
        gap, = report['collection']['gaps']
        self.assertEqual((gap['code'], gap['fields']), ('source_collection_failed', ['start']))

    def test_changed_reason_keeps_the_same_record_and_field_history(self):
        first = self.run_sync(0, gaps=[issue(fields=('event_range',))])
        self.run_sync(1, gaps=[issue(code='calendar_date_invalid', fields=('event_range',))])
        third = self.run_sync(2, gaps=[issue(fields=('event_range',))])
        gap, = collection_gaps.read_open_gaps(self.store.db)
        self.assertEqual((gap['attempts'], gap['consecutive'], gap['first_run'], gap['last_run']),
                         (3, 3, first, third))
        self.assertEqual(gap['fields'], ['event_range'])
        self.assertEqual(read_monitoring_state(self.path)['collection']['alerting'], 1)

    def test_large_incident_bounds_evidence_but_preserves_counts(self):
        run = self.run_sync(0, gaps=[issue(f'school_event:synthetic-{index}') for index in range(1100)])
        collection = incidents.read_incident(self.path, run=run)['collection']
        self.assertEqual((collection['open'], collection['blocking']), (1100, 1100))
        self.assertTrue(collection['gaps'])
        self.assertEqual(collection['omitted_count'], 1100 - len(collection['gaps']))
        self.assertLessEqual(len(json.dumps(collection, separators=(',', ':')).encode()), 8192)

    def test_history_expires_after_ninety_days_without_erasing_open_gaps(self):
        old = self.run_sync(0, gaps=[issue(), issue('school_event:other')])
        self.run_sync(1, proofs=[proof('school_event:other')])
        current = START + timedelta(days=91)
        with self.store.db:
            collection_gaps.prune_history(self.store.db, current)
        gaps = collection_gaps.read_open_gaps(self.store.db)
        self.assertEqual(len(gaps), 1)
        self.assertEqual(gaps[0]['first_run'], old)
        self.assertIsNone(incidents.read_incident(self.path, run=old).get('collection'))
        later = self.run_sync(91 * 24)
        self.assertEqual(incidents.read_incident(self.path, run=later)['collection']['open'], 1)
        recovered = self.run_sync(91 * 24 + 1, proofs=[proof()])
        gap, = incidents.read_incident(self.path, run=recovered)['collection']['gaps']
        self.assertEqual((gap['last_run'], gap['recovered_run']), (old, recovered))

    def test_private_panel_links_to_known_source_while_report_keeps_its_identity_private(self):
        with self.store.db:
            self.store.db.execute("""INSERT INTO sources(id,kind,upstream_id,learner_id,payload,content_hash,status,fetched_at)
                VALUES (?,?,?,?,'{}','hash','pending',?)""", (PRIVATE_ID, KIND, 'body', 'learner', START.isoformat()))
        run = self.run_sync(0, gaps=[issue()])
        panel, = self.store.collection_gap_history()['open']
        self.assertEqual(panel['source_id'], PRIVATE_ID)
        self.assertNotIn('source_digest', panel)
        self.assertNotIn(PRIVATE_ID, json.dumps(incidents.read_incident(self.path, run=run)))

    def test_runs_with_equal_timestamps_are_reported_in_attempt_order(self):
        first = self.run_sync(0, gaps=[issue()])
        second = self.run_sync(0, gaps=[issue('school_event:another')])
        self.assertEqual(incidents.read_incident(self.path, run=first)['collection']['open'], 1)
        self.assertEqual(incidents.read_incident(self.path, run=second)['collection']['open'], 2)

    def test_legacy_readers_do_not_initialize_tables(self):
        run = self.store.start_sync_run()
        self.store.finish_sync_run(run, 'ok')
        with sqlite3.connect(self.path) as db:
            names = [name for name, in db.execute("SELECT name FROM sqlite_master WHERE name LIKE 'collection_%' AND type='table'")]
            for name in names:
                db.execute('DROP TABLE ' + name)
        before = self.path.read_bytes()
        self.assertIsNone(read_monitoring_state(self.path)['collection'])
        self.assertIsNone(incidents.read_incident(self.path, run=run).get('collection'))
        self.assertEqual(self.path.read_bytes(), before)
