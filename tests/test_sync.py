from test_support import TEST_CONFIG
import base64
from contextlib import closing, redirect_stdout
from datetime import datetime, timedelta
import fcntl
import io
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.core import AppStore, WARSAW
from app.incidents import read_incident
from app.sync import SyncController, SyncInterrupted
from test_core import NOW, QUOTE, proposal
import test_runtime as runtime_fixtures
from scripts.run_tests import isolated_test_environment
from legacy_codex_runtime import CodexRuntime, RuntimeFailure
import json


class FakeClient:
    def __init__(self, count=1, fail_ids=(), old_after=None):
        self.count = count
        self.fail_ids = set(fail_ids)
        self.old_after = old_after
        self.pages = []
        self.details = []

    def messages(self, limit=10, page=1):
        self.pages.append(page)
        ids = range((page-1)*limit, min(page*limit, self.count))
        return [{'messageId': str(i), 'topic': 'School', 'senderName': 'Teacher', 'readDate': 'already read',
                 'sendDate': '2026-08-01T10:00:00+02:00' if self.old_after is not None and i >= self.old_after else '2026-10-08T10:00:00+02:00'} for i in ids], self.count

    def message(self, mid):
        self.details.append(mid)
        if mid in self.fail_ids:
            raise RuntimeError('Simulated private failure')
        return {'message_id': mid, 'subject': 'School '+mid, 'sender': 'Teacher', 'sent_at': '2026-10-08T10:00:00+02:00', 'text': QUOTE, 'read_date_returned': 'already read'}

    def collect_sources(self, **kwargs):
        return {'learner': {'id': 'fictional-learner', 'class_id': '1x'}, 'sources': [],
                'complete_kinds': ['announcement','school_event','substitution'], 'status':'ok'}


class FakeRuntime:
    def __init__(self, propose=True, fail_analysis=False, outcome='applied'):
        self.propose, self.fail_analysis, self.outcome = propose, fail_analysis, outcome
        self.analyzed = []
        self.executed = []

    def probe(self):
        return {'calendar_id': 'calendar@example.test', 'access_role': 'owner'}

    def analyze(self, message, events):
        self.analyzed.append(message['id'])
        if self.fail_analysis:
            raise RuntimeError('Simulated model failure')
        return [proposal(title='Trip '+message['id'], start='2030-11-10T%02d:00:00+01:00' % (9 + int(message['id']) % 10))] if self.propose else []

    def plan_agenda(self, snapshot):
        from test_agenda import item, plan
        self.agenda_calls = getattr(self, 'agenda_calls', 0) + 1
        result = []
        for source in snapshot['sources']:
            if source['kind'] != 'message' or source['status'] not in ('pending','failed'):
                continue
            message = {'id': source['id'].removeprefix('message:'), 'text': source['text']}
            for raw in self.analyze(message, []):
                projected = {key: raw.get(key) for key in ('title','description','start','end','all_day','temporal_kind','due_at','activity_scope')}
                projected.update(optional=False, temporal_kind=raw.get('temporal_kind', 'event'), activity_scope=raw.get('activity_scope', 'school'))
                result.append(item(snapshot, 'review' if raw.get('needs_review') or raw.get('confidence', 'high') == 'low' or raw.get('activity_scope', 'school') != 'school' else 'create', review_change='create' if raw.get('needs_review') or raw.get('confidence', 'high') == 'low' or raw.get('activity_scope', 'school') != 'school' else None, action=projected, sources=[{'source_id':source['id'],'source_hash':source['content_hash']}]))
        covered = {ref['source_id'] for entry in result for ref in entry['sources']}
        ignored = [{'source_id': source['id'], 'source_hash': source['content_hash']}
                   for source in snapshot['sources'] if source['id'] not in covered]
        if ignored:
            result.append(item(snapshot, 'ignore', action=None, sources=ignored))
        self.last_agenda_metadata = {key: value for key, value in getattr(self, 'last_analysis_metadata', {}).items() if key in ('model','effort','prompt_version')}
        return plan(snapshot, result)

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
        found = next((operation for operation in reversed(self.executed)
                      if eid == 'event-' + operation['message_id']), None)
        if found:
            return {**found['event'], 'id': eid}
        return dict(expected or {}, id=eid)

    def execute(self, op):
        self.executed.append(op)
        return {'status': self.outcome, 'event_id': 'event-'+op['message_id'], 'snapshot': {**op['event'], 'id': 'event-'+op['message_id']}, 'fingerprint': 'fp'}


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = AppStore(Path(self.tmp.name)/'data/state.sqlite3', config=TEST_CONFIG)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_invalid_rollout_does_not_fence_normal_sync_and_valid_fence_survives_resume(self):
        controller = SyncController(self.store, FakeClient(count=0), FakeRuntime(propose=False))
        controller.collect_through = NOW.date()
        with self.assertRaises(ValueError):
            controller.run(current=NOW)
        self.assertIsNone(self.store._setting('migration_until'))
        self.store.set_setting('migration_until', '2031-08-31')
        self.store.set_writes_paused(False)
        controller.collect_through = None
        with self.assertRaisesRegex(ValueError, 'guarded migration'):
            controller.run(current=NOW, scheduled=True)

    def test_pagination_bounded_and_resumes_without_losing_tail(self):
        client, runtime = FakeClient(count=125), FakeRuntime(propose=False)
        result = SyncController(self.store, client, runtime).run(current=NOW)
        self.assertEqual(result['fetched'], 100)
        self.assertEqual(self.store._setting('discovery_page'), '11')
        self.assertLessEqual(len(set(client.details)), 100)
        self.assertIsNone(self.store.get_message('124'))
        result = SyncController(self.store, client, runtime).run(current=NOW)
        self.assertIsNotNone(self.store.get_message('100'))
        self.assertIsNotNone(self.store.get_message('109'))
        self.assertIsNotNone(self.store.get_message('124'))
        self.assertEqual(self.store.status()['messages'], 125)
        self.assertEqual(len(runtime.analyzed), 125)

    def test_inbox_cursor_survives_reopen_until_every_message_is_fetched(self):
        cases = ((1, 25, 30, ()), (5, 25, 7, ()), (11, 25, 5, ()),
                 (98, 99, 4, ()), (100, 175, 4, map(str, range(65, 84))))
        for limit, count, rounds, failures in cases:
            with self.subTest(limit=limit):
                path = self.store.path.parent / str(limit) / 'state.sqlite3'
                client, runtime = FakeClient(count=count, fail_ids=failures), FakeRuntime(propose=False)
                for attempt in range(rounds):
                    client.pages.clear()
                    client.details.clear()
                    store = AppStore(path, config=TEST_CONFIG)
                    try:
                        store.set_writes_paused(False)
                        result = SyncController(store, client, runtime, max_messages=limit).run(current=NOW)
                        saved = {row[0] for row in store.db.execute('SELECT id FROM messages WHERE payload_hash IS NOT NULL')}
                        health, = store.db.execute("SELECT last_result FROM source_health WHERE kind='message'").fetchone()
                        self.assertLessEqual(len(client.details), limit)
                        self.assertLessEqual(len(client.pages), limit // min(10, limit) + 4)
                        if saved == {str(i) for i in range(count)}:
                            self.assertEqual((result['status'], health), ('ok', 'ok'))
                            self.assertIsNotNone(result['state']['last_successful_sync'])
                            if limit == 100:
                                self.assertGreaterEqual(attempt, 1)
                            break
                        self.assertEqual((result['status'], health), ('partial', 'partial'))
                        self.assertIsNone(result['state']['last_successful_sync'])
                    finally:
                        store.close()
                    client.fail_ids.clear()
                else:
                    self.fail(f'Limit {limit} fetched only {len(saved)} of {count} messages')

    def test_legacy_completion_is_invalidated_until_new_scan_reaches_tail(self):
        self.store.set_writes_paused(False)
        self.store.set_setting('discovery_page_size', '5')
        self.store.set_setting('discovery_page', '9')
        self.store.set_setting('discovery_initialized_at', NOW.isoformat())
        client, runtime = FakeClient(count=12), FakeRuntime(propose=False)
        first = SyncController(self.store, client, runtime, max_messages=5).run(current=NOW)
        self.assertEqual(first['status'], 'partial')
        self.assertIsNone(self.store._setting('discovery_initialized_at'))
        self.assertEqual(client.details, list(map(str, range(5))))
        for _ in range(3):
            result = SyncController(self.store, client, runtime, max_messages=5).run(current=NOW)
            if result['status'] == 'ok':
                break
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(self.store.status()['messages'], 12)
        self.assertIsNotNone(self.store._setting('discovery_initialized_at'))

    def test_limit_one_services_both_fresh_discovery_and_history_while_a_retry_fails(self):
        client, runtime = FakeClient(count=5, fail_ids={'0'}), FakeRuntime(propose=False)
        inbox_ids = list(map(str, range(5)))
        fixture, _ = client.messages(limit=1)

        def fetch_page(limit, page):
            subset = inbox_ids[(page - 1) * limit:page * limit]
            return [dict(fixture[0], messageId=mid) for mid in subset], len(inbox_ids)

        client.messages = fetch_page
        controller = SyncController(self.store, client, runtime, max_messages=1)
        controller.run(current=NOW)
        inbox_ids.insert(0, '5')
        for _ in range(12):
            client.details.clear()
            result = controller.run(current=NOW)
            self.assertLessEqual(len(client.details), 1)
            self.assertEqual(result['status'], 'partial')
        self.assertEqual(self.store.get_message('0')['status'], 'fetch_failed')
        saved = {row[0] for row in self.store.db.execute('SELECT id FROM messages WHERE payload_hash IS NOT NULL')}
        self.assertEqual(saved, set(inbox_ids) - {'0'})

    def test_changed_prefix_of_a_partially_consumed_page_is_rechecked(self):
        client, runtime = FakeClient(count=99), FakeRuntime(propose=False)
        original_list = client.messages
        controller = SyncController(self.store, client, runtime, max_messages=98)
        first = controller.run(current=NOW)
        self.assertEqual(first['status'], 'partial')

        def shifted_page(limit, page):
            snippets, total = original_list(limit=limit, page=page)
            if page == 10:
                snippets[1] = dict(snippets[1], messageId='replacement')
            return snippets, total

        client.messages = shifted_page
        self.store.set_writes_paused(False)
        second = controller.run(current=NOW)
        self.assertEqual(second['status'], 'ok')
        for mid in ('98', 'replacement'):
            self.assertTrue(self.store.get_message(mid)['payload_hash'])

    def test_deletion_shifting_an_unread_message_to_the_previous_page_cannot_hide_it(self):
        cases = ((5, 35, 6, 6, {'22'}), (11, 30, 2, 3, {'16'}),
                 (11, 30, 2, 3, set(map(str, range(10, 20)))))
        for limit, count, runs, boundary_page, removed in cases:
            with self.subTest(limit=limit, removed=len(removed)):
                path = self.store.path.parent / f'{limit}-{len(removed)}' / 'state.sqlite3'
                with closing(AppStore(path, config=TEST_CONFIG)) as store:
                    store.set_writes_paused(False)
                    client, runtime = FakeClient(count=count), FakeRuntime(propose=False)
                    inbox_ids = list(map(str, range(count)))
                    fixture, _ = client.messages(limit=1)

                    def fetch_page(limit, page):
                        subset = inbox_ids[(page - 1) * limit:page * limit]
                        return [dict(fixture[0], messageId=mid) for mid in subset], len(inbox_ids)

                    client.messages = fetch_page
                    controller = SyncController(store, client, runtime, max_messages=limit)
                    for _ in range(runs):
                        self.assertEqual(controller.run(current=NOW)['status'], 'partial')
                    self.assertEqual(store._setting('discovery_page'), str(boundary_page))
                    self.assertEqual(store._setting('discovery_page_offset'), '0')
                    unseen = str((boundary_page - 1) * min(10, limit))
                    self.assertIsNone(store.get_message(unseen))
                    inbox_ids = [mid for mid in inbox_ids if mid not in removed]
                    for _ in range(6):
                        client.details.clear()
                        result = controller.run(current=NOW)
                        self.assertLessEqual(len(client.details), limit)
                        if result['status'] == 'ok':
                            saved = {row[0] for row in store.db.execute(
                                'SELECT id FROM messages WHERE payload_hash IS NOT NULL')}
                            self.assertEqual(set(inbox_ids) - saved, set())
                            break
                    else:
                        self.fail('Discovery did not reach the reshuffled final page')

    def test_incomplete_refresh_stays_partial_after_a_changed_head_is_fetched(self):
        self.store.set_writes_paused(False)
        client, runtime = FakeClient(count=250), FakeRuntime(propose=False)
        controller = SyncController(self.store, client, runtime)
        for _ in range(3):
            initial = controller.run(current=NOW)
        self.assertEqual(initial['status'], 'ok')
        original_fetch = client.message

        def updated_body(mid):
            body = original_fetch(mid)
            return dict(body, text=body['text'] + ' Zmiana.') if mid == '0' else body

        client.message = updated_body
        changed = controller.run(current=NOW)
        self.assertEqual((changed['status'], changed['changed']), ('partial', 1))
        incomplete = controller.run(current=NOW)
        self.assertEqual((incomplete['status'], incomplete['changed']), ('partial', 0))
        complete = controller.run(current=NOW)
        self.assertEqual((complete['status'], complete['changed']), ('ok', 0))

    def test_limit_one_cursor_and_page_size_change_fill_history_in_same_run(self):
        client, runtime = FakeClient(count=25), FakeRuntime(propose=False)
        first = SyncController(self.store, client, runtime, max_messages=1).run(current=NOW)
        self.assertEqual(first['fetched'], 1)
        self.assertEqual(self.store._setting('discovery_page'), '2')
        self.assertEqual(self.store._setting('discovery_page_size'), '1')
        # Even an older persisted cursor must not be interpreted under a new size.
        self.store.set_setting('discovery_page', '3')
        client.pages.clear()
        full = SyncController(self.store, client, runtime).run(current=NOW)
        self.assertEqual(full['fetched'], 25)
        self.assertEqual(client.pages, [1, 2, 3])
        self.assertEqual(self.store.status()['messages'], 25)
        self.assertEqual(self.store._setting('discovery_page_size'), '10')
        self.assertEqual(self.store._setting('discovery_page'), '1')

    def test_30day_history_ends_at_old_page(self):
        client, runtime = FakeClient(count=60, old_after=12), FakeRuntime(propose=False)
        result = SyncController(self.store, client, runtime).run(current=NOW)
        self.assertEqual(result['fetched'], 12)
        self.assertEqual(client.pages, [1, 2, 3])
        self.assertIsNone(self.store.get_message('12'))

    def test_per_message_fetch_failure_retry_without_reanalysis_or_duplicate_writes(self):
        client, runtime = FakeClient(count=3, fail_ids={'1'}), FakeRuntime()
        self.store.set_writes_paused(False)
        first = SyncController(self.store, client, runtime).run(current=NOW)
        self.assertEqual(first['fetch_failures'], 1)
        self.assertEqual((first['error_code'], first['state']['last_stage']), ('fetch_failed', 'fetch'))
        self.assertEqual(self.store.get_message('1')['status'], 'fetch_failed')
        self.assertEqual(sorted(runtime.analyzed), ['0', '2'])
        self.assertEqual({op['message_id'] for op in runtime.executed}, {'0', '2'})
        client.fail_ids.clear()
        second = SyncController(self.store, client, runtime).run(current=NOW)
        self.assertEqual(second['fetch_failures'], 0)
        self.assertEqual(sorted(runtime.analyzed), ['0','1','2'])
        self.assertEqual(len(runtime.executed), 3)
        self.assertEqual(self.store.status()['events'], 3)

    def test_bad_inbox_row_keeps_verified_neighbors(self):
        client, runtime = FakeClient(count=2), FakeRuntime()
        list_page = client.messages

        def malformed(*args, **kwargs):
            rows, _ = list_page(*args, **kwargs)
            return [rows[0], 'opaque invalid record', rows[1]], 3

        client.messages = malformed
        self.store.set_writes_paused(False)
        result = SyncController(self.store, client, runtime).run(current=NOW)
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['fetched'], 2)
        self.assertEqual(sorted(runtime.analyzed), ['0', '1'])
        self.assertEqual(result['calendar_writes'], 2)
        coverage = self.store.db.execute('SELECT coverage FROM collection_gap_runs WHERE run_id=?', (result['run_id'],)).fetchone()
        self.assertEqual(json.loads(coverage[0])['message'], dict(complete=2, partial=0, skipped=1, list_complete=False))

    def test_analysis_failure_retries_from_durable_queue(self):
        client, runtime = FakeClient(), FakeRuntime(fail_analysis=True)
        first = SyncController(self.store, client, runtime).run(current=NOW)
        self.assertEqual(first['analysis_failures'], 1)
        self.assertEqual(self.store.get_message('0')['status'], 'analysis_pending')
        self.assertEqual(self.store.agenda_status()['latest_plan']['status'], 'failed')
        runtime.fail_analysis = False
        second = SyncController(self.store, client, runtime).run(current=NOW)
        self.assertEqual(second['analyzed'], 1)
        self.assertEqual(self.store.get_message('0')['status'], 'analyzed')

    def test_successful_empty_plan_persists_current_call_provenance(self):
        runtime = FakeRuntime(propose=False)
        runtime.last_analysis_metadata = {'model':'gpt-6.1-sol','effort':'high','prompt_version':'fictional-shared-plan'}
        result = SyncController(self.store, FakeClient(), runtime).run(current=NOW)
        self.assertEqual(result['analyzed'], 1)
        metadata = self.store.agenda_status()['latest_plan']['metadata']
        self.assertEqual(metadata['model'], 'gpt-6.1-sol')
        self.assertEqual(metadata['effort'], 'high')
        self.assertEqual(metadata['prompt_version'], 'fictional-shared-plan')
        self.assertEqual(self.store.get_message('0')['status'], 'analyzed')
        self.assertEqual(self.store.get_analysis_history('0'), [])  # No second per-message analysis journal.

    def test_dry_run_and_default_pause_skip_all_execution(self):
        client, runtime = FakeClient(), FakeRuntime()
        SyncController(self.store, client, runtime).run(current=NOW)
        self.assertEqual(runtime.executed, [])
        self.store.set_writes_paused(False)
        before = list(self.store.db.execute('SELECT * FROM operations'))
        result = SyncController(self.store, client, runtime).run(dry_run=True, current=NOW)
        self.assertEqual(result['status'], 'dry_run')
        self.assertEqual(runtime.executed, [])
        self.assertEqual(before, list(self.store.db.execute('SELECT * FROM operations')))
        self.assertEqual(len(self.store.pending_operations()), 1)

    def test_unknown_operation_only_reconciles_never_new_create(self):
        client, runtime = FakeClient(), FakeRuntime(outcome='unknown')
        self.store.set_writes_paused(False)
        SyncController(self.store, client, runtime).run(current=NOW)
        self.assertEqual(self.store.status()['operations_unknown'], 1)
        runtime.executed.clear()
        SyncController(self.store, client, runtime).run(current=NOW)
        self.assertEqual(len(runtime.executed), 1)
        self.assertTrue(runtime.executed[0]['reconcile_only'])
        self.assertEqual(self.store.pending_operations(), [])

    def test_empty_inbox_full_success_requires_verified_calendar_probe(self):
        self.store.set_writes_paused(False)
        runtime = FakeRuntime()
        result = SyncController(self.store, FakeClient(count=0), runtime).run(current=NOW)
        self.assertEqual(result['status'], 'ok')
        success = self.store.status()['last_successful_sync']
        self.assertIsNotNone(success)
        runtime.probe = lambda: {'calendar_id': 'wrong', 'access_role': 'owner'}
        failed = SyncController(self.store, FakeClient(count=0), runtime).run(current=NOW)
        self.assertEqual(failed['status'], 'failed')
        self.assertEqual(failed['error_code'], 'calendar_write_access_missing')
        self.assertEqual(failed['state']['last_stage'], 'calendar_probe')
        self.assertEqual(failed['state']['last_successful_sync'], success)

    def test_snapshot_timeout_blocks_planning_then_next_sync_recovers_with_one_retry(self):
        from unittest.mock import Mock
        from app.google_calendar import GoogleCalendarReader, HttpResponse
        from app.instance import BoundRuntime
        from test_google_calendar import CALENDAR, OWNER, TOKEN, resource

        self.store.set_writes_paused(False)
        runtime = FakeRuntime()
        self.assertEqual(SyncController(self.store, FakeClient(), runtime).run(current=NOW)['status'], 'ok')
        # A new source needs a plan. Reconciliation succeeds before the analysis GET times out.
        event = resource('event-0', runtime.executed[0]['event'])
        ok = HttpResponse(200, {}, json.dumps(event).encode())
        timeout = TimeoutError('private-fixture')
        send = Mock(side_effect=[ok, timeout, timeout, ok, timeout, ok, ok])
        bound = BoundRuntime(GoogleCalendarReader(CALENDAR, OWNER, lambda: TOKEN, transport=send))
        runtime.read_events = bound.read_events
        runtime.reset_batch_retry_budget = bound.reset_batch_retry_budget
        controller = SyncController(self.store, FakeClient(count=2), runtime)
        failed = controller.run(current=NOW)
        self.assertEqual((failed['status'], failed['error_code']), ('partial', 'calendar_transport_unavailable'))
        self.assertEqual((send.call_count, runtime.agenda_calls, len(runtime.executed)), (3, 1, 1))
        self.assertEqual(self.store.get_message('1')['status'], 'analysis_pending')
        recovered = controller.run(current=NOW)
        self.assertEqual(recovered['status'], 'ok')
        self.assertEqual((send.call_count, runtime.agenda_calls, len(runtime.executed)), (7, 2, 2))
        for result, decision in ((failed, 'failed'), (recovered, 'recovered')):
            report = read_incident(self.store.path, run=result['run_id'])['report']
            self.assertNotIn('private-fixture', json.dumps(report))
            timeouts = [e for e in report['events'] if e['reason'] == 'read_timeout']
            self.assertEqual([(e['stage'], e['decision']) for e in timeouts], [('analysis', decision)])
            self.assertEqual(timeouts[0]['evidence']['phase'], 'unknown')
            self.assertEqual('retry_phase' in timeouts[0]['evidence'], decision == 'failed')

    def test_wrong_calendar_keeps_verified_source_text_pending_until_recovery(self):
        self.store.set_writes_paused(False)
        client, runtime = FakeClient(), FakeRuntime()
        probe = runtime.probe
        runtime.probe = lambda: {'calendar_id': 'other@example.test', 'access_role': 'owner'}
        original_read = runtime.read_events
        runtime.read_events = lambda _: self.fail('Unverified Calendar must not be read.')
        controller = SyncController(self.store, client, runtime)
        failed = controller.run(current=NOW)
        self.assertEqual(failed['error_code'], 'calendar_write_access_missing')
        self.assertEqual(failed['fetched'], 1)
        self.assertEqual(self.store.get_source('message:0')['text'], QUOTE)
        self.assertEqual(self.store.get_message('0')['status'], 'analysis_pending')
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM agenda_processed_sources').fetchone()[0], 0)
        self.assertEqual(runtime.executed, [])
        runtime.probe, runtime.read_events = probe, original_read
        recovered = controller.run(current=NOW)
        self.assertEqual((recovered['status'], recovered['calendar_writes']), ('ok', 1))
        self.assertEqual(self.store.get_message('0')['status'], 'analyzed')
        self.assertEqual(controller.run(current=NOW)['calendar_writes'], 0)

    def test_review_queue_does_not_prevent_full_success(self):
        self.store.set_writes_paused(False)
        runtime = FakeRuntime()
        runtime.analyze = lambda message, events: [proposal(confidence='low')]
        result = SyncController(self.store, FakeClient(), runtime).run(current=NOW)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['state']['review_count'], 1)
        self.assertEqual(result['state']['operations_pending'], 0)
        self.assertIsNotNone(result['state']['last_successful_sync'])

    def test_dry_run_and_pause_never_advance_last_success(self):
        self.store.set_writes_paused(False)
        SyncController(self.store, FakeClient(count=0), FakeRuntime()).run(current=NOW)
        success = self.store.status()['last_successful_sync']
        result = SyncController(self.store, FakeClient(count=0), FakeRuntime()).run(dry_run=True, current=NOW)
        self.assertEqual(result['status'], 'dry_run')
        self.assertEqual(result['state']['last_successful_sync'], success)
        self.store.set_writes_paused(True)
        result = SyncController(self.store, FakeClient(count=0), FakeRuntime()).run(current=NOW)
        self.assertEqual(result['status'], 'paused')
        self.assertEqual(result['state']['last_successful_sync'], success)

    def test_lock_and_run_record_precede_credentials_and_login(self):
        calls = []
        def initialize(stage):
            state = self.store.status()
            self.assertEqual(state['last_result'], 'running')
            self.assertEqual(state['last_stage'], 'credentials')
            before = list(self.store.db.execute('SELECT * FROM sync_runs'))
            other = SyncController(self.store, client_factory=lambda stage: calls.append('bad')).run()
            self.assertEqual(other['status'], 'already_running')
            self.assertEqual(before, list(self.store.db.execute('SELECT * FROM sync_runs')))
            self.assertEqual(calls, [])
            stage('login')
            raise RuntimeError('dummy-private-password API BODY')
        result = SyncController(self.store, client_factory=initialize, runtime_factory=FakeRuntime).run()
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['error_code'], 'login_failed')
        self.assertEqual(result['state']['last_stage'], 'login')
        self.assertNotIn('PRIVATE', str(result))
        self.assertEqual(result['state']['consecutive_failures'], 1)
        SyncController(self.store, client_factory=initialize, runtime_factory=FakeRuntime).run()
        self.assertEqual(self.store.status()['consecutive_failures'], 2)

    def test_failure_before_credentials_records_attempt(self):
        def initialize(stage):
            raise FileNotFoundError('PRIVATE-FILE')
        result = SyncController(self.store, client_factory=initialize).run()
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['error_code'], 'missing_private_file')
        self.assertIsNotNone(result['state']['last_attempt_at'])
        self.assertIsNone(result['state']['last_successful_sync'])

    def test_discovery_failure_and_model_limit_never_publish_success(self):
        self.store.set_writes_paused(False)
        client = FakeClient()
        def broken_list(**kwargs):
            raise RuntimeError('PRIVATE-API-BODY')
        client.messages = broken_list
        first = SyncController(self.store, client, FakeRuntime()).run(current=NOW)
        self.assertEqual(first['status'], 'partial')
        self.assertEqual(first['error_code'], 'discovery_failed')
        self.assertEqual(first['state']['last_stage'], 'discovery')
        self.assertNotIn('PRIVATE', str(first))
        class ModelLimit(Exception):
            code = 'codex_limit'
        runtime = FakeRuntime()
        def limited_analysis(message, events):
            raise ModelLimit('PRIVATE-MODEL-RESPONSE')
        runtime.analyze = limited_analysis
        second = SyncController(self.store, FakeClient(), runtime).run(current=NOW)
        self.assertEqual(second['status'], 'partial')
        self.assertEqual(second['state']['last_error_code'], 'codex_limit')
        self.assertEqual(second['state']['last_stage'], 'analysis')
        self.assertEqual(second['state']['consecutive_failures'], 2)
        self.assertIsNone(second['state']['last_successful_sync'])

    def test_initial_budget_exhaustion_is_partial_then_known_audit_can_succeed(self):
        self.store.set_writes_paused(False)
        client, runtime = FakeClient(count=125), FakeRuntime(propose=False)
        first = SyncController(self.store, client, runtime).run(current=NOW)
        self.assertEqual(first['status'], 'partial')
        self.assertEqual(first['error_code'], 'discovery_incomplete')
        self.assertIsNone(first['state']['last_successful_sync'])
        second = SyncController(self.store, client, runtime).run(current=NOW)
        self.assertEqual(second['status'], 'ok')
        third = SyncController(self.store, client, runtime).run(current=NOW)
        self.assertEqual(third['status'], 'ok')

    def test_partial_message_title_reports_fetch_gap_after_discovery_completes(self):
        self.store.set_writes_paused(False)
        client = FakeClient(count=0)
        controller = SyncController(self.store, client, FakeRuntime(propose=False), max_messages=1)
        sources = client.collect_sources()
        sources['coverage'] = {kind: dict(complete=0, partial=0, skipped=0, list_complete=True)
                               for kind in sources['complete_kinds']}
        fetch = client.message

        def partial_title(message_id):
            return dict(fetch(message_id), subject='', partial_fields=['title'])

        with patch.object(client, 'collect_sources', return_value=sources), patch.object(client, 'message', partial_title):
            full = controller.run(current=NOW)
            client.count = 2
            incomplete = controller.run(current=NOW)
            settled = controller.run(current=NOW)

        self.assertEqual(full['status'], 'ok')
        self.assertEqual((incomplete['status'], incomplete['error_code'], incomplete['state']['last_stage']),
                         ('partial', 'discovery_incomplete', 'discovery'))
        self.assertEqual(incomplete['state']['collection']['coverage']['message'],
                         dict(complete=0, partial=1, skipped=0, list_complete=False))
        self.assertEqual((settled['status'], settled['error_code'], settled['state']['last_stage']),
                         ('partial', 'agenda_collection_incomplete', 'fetch'))
        self.assertEqual(settled['state']['last_successful_sync'], full['state']['last_successful_sync'])
        collection = settled['state']['collection']
        self.assertEqual((collection['blocking'], collection['alerting']), (0, 0))
        self.assertEqual(collection['coverage']['message'], dict(complete=0, partial=1, skipped=0, list_complete=True))
        incident = read_incident(self.store.path, run=settled['run_id'])
        self.assertEqual({(gap['kind'], gap['code'], tuple(gap['fields'])) for gap in incident['collection']['gaps']},
                         {('message', 'source_fields_ambiguous', ('title',))})

    @isolated_test_environment()
    def test_sync_cli_succeeds_when_missing_topic_replaces_malformed_topic(self):
        from app.cli import main
        from app.librus_client import LibrusClient

        self.store.set_writes_paused(False)
        client = FakeClient()
        detail_client = object.__new__(LibrusClient)
        client.message = detail_client.message
        detail = {'messageId': '0', 'Message': base64.b64encode(QUOTE.encode()).decode(), 'topic': False,
                  'senderName': 'Example Teacher', 'sendDate': '2026-10-08T10:00:00+02:00'}
        response = SimpleNamespace(headers={}, is_redirect=False, status_code=200, json=lambda: {'data': detail})

        with patch.object(detail_client, 'request', return_value=response):
            first = SyncController(self.store, client, FakeRuntime(propose=False)).run(current=NOW)
            self.assertEqual((first['status'], first['error_code'], first['state']['last_stage']),
                             ('partial', 'agenda_collection_incomplete', 'fetch'))
            gap, = read_incident(self.store.path, run=first['run_id'])['collection']['gaps']
            self.assertEqual((gap['kind'], gap['code'], gap['fields']),
                             ('message', 'source_fields_ambiguous', ['title']))
            self.assertEqual(self.store.get_message('0')['text'], QUOTE)

            detail.pop('topic')
            output = io.StringIO()
            with patch('app.sync.datetime', wraps=datetime) as clock, \
                    patch('app.librus_client.load_credentials', return_value={'login': 'synthetic-login', 'password': 'dummy-password'}), \
                    patch('app.librus_client.LibrusClient', return_value=client), \
                    patch('app.instance.build_runtime', return_value=FakeRuntime(propose=False)), \
                    redirect_stdout(output):
                clock.now.return_value = NOW
                code = main(['--state', str(self.store.path), 'sync'], config=TEST_CONFIG)

        result = json.loads(output.getvalue())
        self.assertEqual((code, result['status'], result.get('error_code')), (0, 'ok', None))
        collection = read_incident(self.store.path, run=result['run_id'])['collection']
        self.assertEqual(collection['coverage']['message'], dict(complete=1, partial=0, skipped=0, list_complete=True))
        self.assertEqual(collection['open'], 0)
        recovered, = collection['gaps']
        self.assertEqual((recovered['fields'], recovered['recovered_run']), (['title'], result['run_id']))
        source = self.store.get_source('message:0')
        self.assertEqual((source['title'], source['text']), ('', QUOTE))
        self.assertNotIn('partial_fields', source['metadata'])

    def test_full_snapshot_replaces_per_message_analysis_budget(self):
        self.store.set_writes_paused(False)
        for index in range(3):
            self.store.save_message({'id':str(index),'text':QUOTE})
        runtime = FakeRuntime(propose=False)
        result = SyncController(self.store, FakeClient(count=0), runtime, max_messages=1).run(current=NOW)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['state']['messages_pending'], 0)
        self.assertEqual(runtime.agenda_calls, 1)
        self.assertEqual(len(runtime.analyzed), 3)

    def test_failed_write_and_unknown_write_prevent_success(self):
        self.store.set_writes_paused(False)
        failed = SyncController(self.store, FakeClient(), FakeRuntime(outcome='failed')).run(current=NOW)
        self.assertEqual(failed['status'], 'partial')
        self.assertEqual(failed['error_code'], 'operations_pending')
        self.assertIsNone(failed['state']['last_successful_sync'])
        unknown = SyncController(self.store, FakeClient(), FakeRuntime(outcome='unknown')).run(current=NOW)
        self.assertEqual(unknown['status'], 'partial')
        self.assertEqual(unknown['error_code'], 'operations_unknown')
        self.assertIsNone(unknown['state']['last_successful_sync'])

    def test_whole_run_timeout_and_interrupted_write_are_recorded(self):
        runtime = FakeRuntime()
        runtime.probe = lambda: time.sleep(0.1)
        timed = SyncController(self.store, FakeClient(count=0), runtime, timeout_seconds=0.02).run(current=NOW)
        self.assertEqual(timed['status'], 'interrupted')
        self.assertEqual(timed['error_code'], 'sync_timeout')
        self.assertIsNone(timed['state']['running_since'])
        self.store.set_writes_paused(False)
        runtime = FakeRuntime()
        def interrupted(operation):
            raise SyncInterrupted('sync_interrupted')
        runtime.execute = interrupted
        result = SyncController(self.store, FakeClient(), runtime).run(current=NOW)
        self.assertEqual(result['status'], 'interrupted')
        self.assertEqual(result['state']['operations_unknown'], 1)
        self.assertEqual(self.store.pending_operations(), [])
        self.assertTrue(self.store.reconcile_operations()[0]['reconcile_only'])

    @isolated_test_environment()
    def test_cli_returns_nonzero_for_partial_and_records_login_failure(self):
        from app.cli import main
        from contextlib import redirect_stdout
        self.store.set_writes_paused(False)
        client, runtime = FakeClient(), FakeRuntime(outcome='failed')
        with patch('app.sync.datetime', wraps=datetime) as clock, \
                patch('app.librus_client.load_credentials', return_value={'login': 'synthetic-login', 'password': 'dummy-password'}), \
                patch('app.librus_client.LibrusClient', return_value=client), \
                patch('app.instance.build_runtime', return_value=runtime):
            clock.now.return_value = NOW
            output = io.StringIO()
            with redirect_stdout(output):
                code = main(['--state', str(self.store.path), 'sync'], config=TEST_CONFIG)
            self.assertEqual(code, 1)
            result = json.loads(output.getvalue())
            self.assertEqual((result['status'], result['error_code']), ('partial', 'operations_pending'))
            self.assertEqual(client.details, ['0'])
            self.assertEqual(len(runtime.executed), 1)
            self.assertEqual(runtime.executed[0]['action'], 'create')
            operation, = self.store.db.execute('SELECT status,attempts,result FROM operations').fetchall()
            self.assertEqual((operation['status'], operation['attempts']), ('pending', 1))
            self.assertEqual(json.loads(operation['result'])['status'], 'failed')
            self.assertEqual(result['state']['operations_pending'], 1)
            self.assertNotIn('PRIVATE', output.getvalue())
        with patch('app.librus_client.load_credentials', side_effect=FileNotFoundError('PRIVATE-FILE')), \
                patch('app.instance.build_runtime', return_value=runtime):
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main(['--state', str(self.store.path), 'sync'], config=TEST_CONFIG), 1)
        self.assertEqual(self.store.status()['last_error_code'], 'missing_private_file')


class ProbeAuditSyncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = AppStore(Path(self.tmp.name) / 'state.sqlite3', config=TEST_CONFIG)
        self.store.set_writes_paused(False)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def runtime(self, outputs):
        remaining = iter(outputs)
        self.process_calls = []
        def process(args, prompt, timeout):
            self.process_calls.append(args)
            return next(remaining)
        return CodexRuntime(TEST_CONFIG, run_process=process)

    def test_probe_recovery_is_persisted_before_calendar_read_and_full_success(self):
        runtime = self.runtime([runtime_fixtures.CalendarProbeTests.output(), runtime_fixtures.CalendarProbeTests.output(runtime_fixtures.CalendarProbeTests.call())])
        client = FakeClient(count=0)
        original = runtime.read_events
        def read_events(*args, **kwargs):
            self.assertEqual(client.pages, [1])
            rows = self.store.db.execute('SELECT result,attempt_number FROM calendar_probe_attempts ORDER BY attempt_number').fetchall()
            self.assertEqual([tuple(row) for row in rows], [('failed', 1), ('ok', 2)])
            return original(*args, **kwargs)
        runtime.read_events = read_events
        with patch('legacy_codex_runtime.time.sleep') as sleep:
            result = SyncController(self.store, client, runtime).run(current=NOW)
        self.assertEqual(result['status'], 'ok')
        self.assertIsNotNone(result['state']['last_successful_sync'])
        self.assertEqual(result['state']['calendar_probe_attempts'], 2)
        self.assertTrue(result['state']['calendar_probe_recovered'])
        self.assertEqual(result['state']['calendar_probe_retries_24h'], 1)
        self.assertEqual(result['state']['calendar_probe_recoveries_24h'], 1)
        sleep.assert_called_once_with(5)
        self.assertEqual(len(self.process_calls), 2)

    def test_recovered_probe_with_discovery_failure_is_not_full_success(self):
        import requests
        previous = self.store.start_sync_run()
        self.store.finish_sync_run(previous, 'ok')
        last_success = self.store.status()['last_successful_sync']
        runtime = self.runtime([runtime_fixtures.CalendarProbeTests.output(), runtime_fixtures.CalendarProbeTests.output(runtime_fixtures.CalendarProbeTests.call())])
        client = FakeClient(count=0)
        def failed(*_, **__):
            raise requests.exceptions.Timeout('PRIVATE discovery timeout')
        client.messages = failed
        with patch('legacy_codex_runtime.time.sleep'):
            result = SyncController(self.store, client, runtime).run(current=NOW)
        self.assertEqual((result['status'], result['error_code']), ('partial', 'discovery_timeout'))
        self.assertEqual(result['state']['last_successful_sync'], last_success)
        self.assertEqual(result['state']['consecutive_failures'], 1)
        self.assertEqual(result['state']['calendar_probe_recoveries_24h'], 1)
        self.assertTrue(result['state']['calendar_probe_recovered'])

    def test_failed_probe_and_audit_failure_keep_discovery_and_block_writes(self):
        previous = self.store.start_sync_run()
        self.store.finish_sync_run(previous, 'ok')
        last_success = self.store.status()['last_successful_sync']
        variants = [('count', None), ('start_audit', 1), ('finish_audit', 2)]
        for variant, fail_on in variants:
            client = FakeClient()
            runtime = self.runtime([runtime_fixtures.CalendarProbeTests.output(), runtime_fixtures.CalendarProbeTests.output()])
            persistence_calls = []
            original = self.store.record_probe_attempt
            def persist(run_id, metadata):
                persistence_calls.append(metadata)
                if len(persistence_calls) == fail_on:
                    raise OSError('PRIVATE persistence error')
                return original(run_id, metadata)
            with patch.object(self.store, 'record_probe_attempt', side_effect=persist), patch('legacy_codex_runtime.time.sleep'):
                result = SyncController(self.store, client, runtime).run(current=NOW)
            self.assertEqual(result['status'], 'failed')
            self.assertEqual(result['error_code'], 'unexpected_tool_count' if variant == 'count' else 'calendar_probe_audit_failed')
            self.assertEqual(result['state']['last_successful_sync'], last_success)
            self.assertEqual(client.pages, [1])
            self.assertEqual(client.details, ['0'])
            self.assertEqual(self.store.get_message('0')['status'], 'analysis_pending')
            self.assertFalse(any('.tools.create_event.' in arg for args in self.process_calls for arg in args))
            rows = self.store.db.execute('SELECT * FROM calendar_probe_attempts').fetchall()
            self.assertNotIn('PRIVATE', json.dumps([dict(row) for row in rows]))

    def test_interrupted_probe_records_attempt_and_preserves_last_success(self):
        previous = self.store.start_sync_run()
        self.store.finish_sync_run(previous, 'ok')
        last_success = self.store.status()['last_successful_sync']
        def interrupted(*_):
            raise SyncInterrupted('sync_timeout')
        runtime = CodexRuntime(TEST_CONFIG, run_process=interrupted)
        client = FakeClient()
        result = SyncController(self.store, client, runtime).run(current=NOW)
        self.assertEqual((result['status'], result['error_code']), ('interrupted', 'sync_timeout'))
        self.assertEqual(result['state']['calendar_probe_result'], 'interrupted')
        self.assertEqual(result['state']['last_successful_sync'], last_success)
        self.assertEqual(client.pages, [1])
        self.assertEqual(self.store.get_message('0')['status'], 'analysis_pending')

    def test_discovery_error_categories_have_no_retry_and_no_false_success(self):
        import requests
        from app.librus_client import DiscoveryParsingError
        variants = ((requests.exceptions.Timeout('PRIVATE'), 'discovery_timeout'),
                    (requests.exceptions.HTTPError('PRIVATE'), 'discovery_http_failed'),
                    (requests.exceptions.ConnectionError('PRIVATE'), 'discovery_connection_failed'),
                    (DiscoveryParsingError('PRIVATE'), 'discovery_parsing_failed'),
                    (ValueError('PRIVATE'), 'discovery_parsing_failed'),
                    (RuntimeError('PRIVATE'), 'discovery_failed'))
        for error, expected in variants:
            client = FakeClient(count=0)
            calls = []
            def failed(*args, **kwargs):
                calls.append(True)
                raise error
            client.messages = failed
            result = SyncController(self.store, client, FakeRuntime()).run(current=NOW)
            self.assertEqual((result['status'], result['error_code']), ('partial', expected))
            self.assertEqual(len(calls), 1)
            self.assertIsNone(result['state']['last_successful_sync'])
            self.assertNotIn('PRIVATE', json.dumps(result))

    def test_actual_discovery_json_and_schema_failures_have_safe_parsing_code(self):
        from app.librus_client import LibrusClient, DiscoveryParsingError
        from unittest.mock import Mock
        for response in (Mock(is_redirect=False, status_code=200, json=Mock(side_effect=ValueError('PRIVATE'))),
                         Mock(is_redirect=False, status_code=200, json=Mock(return_value={'data': 'PRIVATE'})),
                         Mock(is_redirect=False, status_code=200, json=Mock(return_value=['PRIVATE']))):
            client = object.__new__(LibrusClient)
            client.request = Mock(return_value=response)
            with self.assertRaises(DiscoveryParsingError) as caught:
                client.messages()
            self.assertEqual(caught.exception.code, 'discovery_parsing_failed')
            self.assertNotIn('PRIVATE', str(caught.exception))
            client.request.assert_called_once()


if __name__ == '__main__':
    unittest.main()
