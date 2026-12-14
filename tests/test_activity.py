"""Metadata is committed with its observed change, never inferred from fetch time."""
from datetime import timedelta, timezone
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from app import activity
from app.agenda import materialize_plan
from app.agenda_incremental import assemble_incremental_snapshot, commit_processed_sources, source_version
from app.runtime_contract import RuntimeFailure
from app.cli import sync_trigger
from app.core import AppStore, digest
from app.sync import SyncController
from test_agenda import LEARNER, NOW, action, item, plan
from test_support import TEST_CONFIG, secondary_triggers


class ActivityTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'demo.sqlite3'
        self.stamp = NOW.astimezone(timezone.utc).isoformat()
        clock = patch('app.core.utcnow', return_value=self.stamp)
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.store = AppStore(self.path, config=TEST_CONFIG)
        self.addCleanup(lambda: self.store.close())

    def facts(self, *kinds):
        return [dict(r) for r in self.store.db.execute('SELECT * FROM activity_facts ORDER BY rowid')
                if not kinds or r['kind'] in kinds]

    def announcement(self, text, deleted=False):
        self.store.ingest_sources({'learner': LEARNER, 'sources': [
            dict(kind='announcement', upstream_id='notes', learner_id=LEARNER['id'],
                 title='Materiały', text=text, metadata={}, deleted=deleted)]}, NOW)

    def test_install_twice_preserves_legacy(self):
        self.store.save_message({'id': 'older', 'text': 'Arkusz'})
        with self.store.db:
            for table in ('activity_facts', 'activity_runs', 'activity_coverage'):
                self.store.db.execute('DROP TABLE ' + table)
        self.store.close()
        self.store = AppStore(self.path, config=TEST_CONFIG)
        self.store.save_message({'id': 'older', 'text': 'Arkusz'})
        self.assertEqual(self.facts(), [])
        self.announcement('Konkurs')
        before = self.facts()
        self.clock.return_value = (NOW + timedelta(days=1)).isoformat()
        self.store.close()
        self.store = AppStore(self.path, config=TEST_CONFIG)
        self.assertEqual(self.facts(), before)
        self.assertEqual({r[0] for r in self.store.db.execute('SELECT since FROM activity_coverage')},
                         {self.stamp})

    def test_message_and_announcement_versions(self):
        self.store.note_discovered({'messageId': 'news'})
        run_id = self.store.start_sync_run(trigger='timer')
        with activity.run_context(run_id, preview=False):
            for body in ('Atrament', 'Atrament', 'Papier', 'Atrament'):
                self.store.save_message({'id': 'news', 'text': body})
                self.announcement(body)
            self.announcement('', deleted=True)
        self.assertEqual(len(self.facts()), 6)
        for kind in ('message', 'announcement'):
            rows = [r for r in self.facts() if r['source_kind'] == kind]
            self.assertEqual([r['kind'] for r in rows], ['new', 'changed', 'changed'])
            self.assertEqual({r['run_id'] for r in rows}, {run_id})
            self.assertEqual(rows[0]['version'], rows[-1]['version'])
            self.assertNotEqual(rows[0]['version'], rows[1]['version'])
            self.assertNotIn('Atrament', str(rows))
        self.assertEqual(self.facts()[0]['version'],
                         digest(source_version(self.store.get_source('message:news'))))

    def test_delayed_collection_is_visible_only_after_acceptance(self):
        from app.activity_view import activity_view
        from test_sync import FakeClient, FakeRuntime

        def read(at, metric):
            return activity_view(self.store, at=at, period='24h', sync_minute=15, metric=metric)

        client = FakeClient(count=0)
        controller = SyncController(self.store, client, FakeRuntime(propose=False))
        for index, metric in enumerate(('announcement_new', 'announcement_changed')):
            # Keep the earlier version outside the next 24 h window.
            current = NOW + timedelta(days=2 * index)
            started = current + timedelta(seconds=1)
            during = started + timedelta(minutes=2)
            accepted = started + timedelta(minutes=4)
            self.clock.return_value = started.astimezone(timezone.utc).isoformat()
            prior = []

            def collect(**options):
                prior.append(read(during, metric)['counts'][metric])
                self.clock.return_value = accepted.astimezone(timezone.utc).isoformat()
                return dict(learner=LEARNER, complete_kinds=['announcement', 'school_event', 'substitution'],
                            sources=[dict(kind='announcement', upstream_id='meeting', learner_id=LEARNER['id'],
                                          title='Spotkanie', text=f'Wersja {index}', metadata={})])

            with patch.object(client, 'collect_sources', side_effect=collect), \
                    patch('app.agenda.utcnow', side_effect=self.clock):
                controller.run(current=current, trigger='manual')
            self.assertEqual(prior, [0])
            self.assertEqual(read(during, metric)['counts'][metric], prior[0])
            before = read(current, metric)
            self.assertEqual((before['counts']['attempts'], before['counts'][metric]), (0, 0))
            self.assertFalse(read(accepted - timedelta(microseconds=1), metric)['rows'])
            member, = read(accepted, metric)['rows']
            fact, = member['facts']
            self.assertEqual(fact['stamp'], accepted.astimezone(timezone.utc).isoformat())
            self.assertEqual(fact['run_id'], controller.run_id)
            at_acceptance = activity_view(self.store, at=accepted, period='24h', sync_minute=15,
                                          run_id=controller.run_id)
            self.assertFalse(at_acceptance['selected_run']['expired'])

    def test_preview_rollback_and_expiry(self):
        preview = self.store.start_sync_run(preview=True)
        with self.assertRaises(InterruptedError), activity.run_context(preview, preview=True):
            self.store.save_message({'id': 'preview', 'text': 'Papier'})
            raise InterruptedError()
        with self.assertRaises(ValueError), self.store.db:
            activity.record(self.store.db, kind='new', subject='fictional', key='transaction', stamp=self.stamp)
            raise ValueError()
        self.assertEqual(self.facts(), [])
        self.store.save_message({'id': 'actual', 'text': 'Papier'})
        self.assertIsNone(self.facts()[0]['run_id'])
        with self.store.db:
            self.store.db.execute("INSERT INTO canonical_decisions VALUES ('decision','{}',?)", (self.stamp,))
            self.store.db.execute("INSERT INTO operations VALUES ('uncertain','proposal','{}','unknown',1,NULL,NULL,?,?)",
                                  (self.stamp, self.stamp))
        self.clock.return_value = (NOW.astimezone(timezone.utc) + timedelta(days=90)).isoformat()
        self.store.start_sync_run()
        self.assertEqual(len(self.facts()), 1)
        self.clock.return_value = (NOW.astimezone(timezone.utc) + timedelta(days=90, seconds=1)).isoformat()
        self.store.start_sync_run()
        self.assertEqual(self.facts(), [])
        self.assertFalse(self.store.db.execute('SELECT 1 FROM activity_runs WHERE run_id=?', (preview,)).fetchone())
        self.assertEqual(self.store.status()['operations_unknown'], 1)
        self.assertTrue(self.store.db.execute('SELECT 1 FROM canonical_decisions').fetchone())

    def test_trigger_requires_positive_proof_and_context_is_reset(self):
        self.assertEqual(sync_trigger(True, 'librus-sync.timer'), 'timer')
        with patch('subprocess.check_output', return_value=secondary_triggers('running', 'dead')):
            self.assertEqual(sync_trigger(True, 'librus-calendar-dev-sync.timer'), 'timer')
        with patch('subprocess.check_output', return_value=secondary_triggers('waiting', 'running')):
            self.assertEqual(sync_trigger(True, 'librus-calendar-dev-sync.path'), 'manual')
        self.assertEqual(sync_trigger(True, ''), 'unknown')
        self.assertEqual(sync_trigger(False, 'librus-sync.timer'), 'unknown')
        controller = SyncController(self.store)
        def collect(*_):
            self.store.save_message({'id': 'observed', 'text': 'Arkusz'})
            raise InterruptedError()
        with patch.object(controller, '_run_locked', side_effect=collect), self.assertRaises(InterruptedError):
            controller.run(trigger='manual')
        self.store.save_message({'id': 'independent', 'text': 'Papier'})
        self.assertEqual([r['run_id'] for r in self.facts()], [controller.run_id, None])
        origin = self.store.db.execute('SELECT trigger,preview FROM activity_runs WHERE run_id=?',
                                       (controller.run_id,)).fetchone()
        self.assertEqual(tuple(origin), ('manual', 0))

    def test_only_the_running_secondary_trigger_counts_even_with_stale_activation_details(self):
        for timer, path, old_unit, expected in (
                ('waiting', 'running', 'timer', 'manual'),
                ('running', 'waiting', 'path', 'timer'),
                ('running', 'dead', 'timer', 'timer'),  # persistent catch-up before enabling the path
                ('dead', 'running', 'timer', 'manual'),
                ('running', 'running', 'timer', 'unknown'),
                ('running', 'running', 'path', 'unknown'),
                ('waiting', 'waiting', 'timer', 'unknown'),
                ('dead', 'dead', 'path', 'unknown')):
            for timestamp in ('1', '9999999999999999'):
                with (self.subTest(timer=timer, path=path, old_unit=old_unit, timestamp=timestamp),
                      patch.dict(os.environ, {'TRIGGER_TIMER_REALTIME_USEC': timestamp}),
                      patch('subprocess.check_output', return_value=secondary_triggers(timer, path))):
                    self.assertEqual(sync_trigger(True, 'librus-calendar-dev-sync.' + old_unit), expected)

    def test_unavailable_or_inconsistent_trigger_state_is_not_timer_proof(self):
        good = secondary_triggers('running', 'waiting')
        for reply in ('', good.split('\n\n')[1], good + '\n' + good,
                      good.replace('LoadState=loaded', 'LoadState=loaded\nLoadState=loaded'),
                      good.replace('LoadState=loaded', 'invalid'), good.replace('sync.path', 'sync.socket'),
                      good.replace('sync.service', 'other.service'), good.replace('loaded', 'not-found'),
                      good.replace('ActiveState=active', 'ActiveState=inactive'), good.replace('waiting', 'failed')):
            with self.subTest(reply=reply), patch('subprocess.check_output', return_value=reply):
                self.assertEqual(sync_trigger(True, 'librus-calendar-dev-sync.timer'), 'unknown')
        for error in (OSError(), subprocess.CalledProcessError(1, 'systemctl'),
                      subprocess.TimeoutExpired('systemctl', 2)):
            with self.subTest(failure=type(error)), patch('subprocess.check_output', side_effect=error):
                self.assertEqual(sync_trigger(True, 'librus-calendar-dev-sync.timer'), 'unknown')
        with patch('subprocess.check_output', side_effect=AssertionError('not a secondary scheduled run')):
            self.assertEqual(sync_trigger(True, 'librus-sync.timer'), 'timer')
            self.assertEqual(sync_trigger(True, 'other.timer'), 'unknown')
            self.assertEqual(sync_trigger(False, 'librus-calendar-dev-sync.path'), 'unknown')

    def incremental(self):
        return assemble_incremental_snapshot(self.store, {}, current=NOW,
                                             owner_email=TEST_CONFIG.calendar_owner)

    def test_only_handled_versions_count(self):
        self.store.ingest_sources({'learner': LEARNER, 'sources': [
            dict(kind='school_event', upstream_id='trip', learner_id=LEARNER['id'], title='Wyjazd',
                 text='Szczegóły wkrótce.', metadata={'partial_fields': ['event_range']})]}, NOW)
        self.store.save_message({'id': 'note', 'text': 'Nie ma zmian.'})
        snapshot, contract = self.incremental()
        refs = {s['kind']: {'source_id': s['id'], 'source_hash': s['content_hash']} for s in snapshot['sources']}
        proposal = plan(snapshot, [item(snapshot, 'ignore', action=None, sources=[refs['message']]),
                                   item(snapshot, sources=[refs['school_event']])])
        materialize_plan(self.store, snapshot, proposal, {}, current=NOW, checkpoint=contract, preview=True)
        self.assertEqual(self.facts('processed', 'supports'), [])
        real = materialize_plan(self.store, snapshot, proposal, {}, current=NOW, checkpoint=contract)
        handled, = self.facts('processed')
        self.assertEqual(handled['subject'], 'message:note')
        self.assertEqual(handled['related'], real['plan_id'])
        self.assertEqual(self.facts('supports'), [])
        with self.assertRaises(RuntimeFailure):
            materialize_plan(self.store, snapshot, proposal, {}, current=NOW, checkpoint=contract)
        self.assertEqual(self.facts('processed'), [handled])
        # Context, checkpoint restoration and an old catalog entry do not process new versions.
        with self.store.db:
            self.store.db.execute("UPDATE sources SET status='pending' WHERE kind='message'")
        snapshot, contract = self.incremental()
        self.assertIn('message:note', contract['restorations'])
        with self.store.db:
            commit_processed_sources(self.store, snapshot, contract, 'restore', self.stamp,
                                     deferred_ids={refs['school_event']['source_id']})
        self.assertEqual(self.facts('processed'), [handled])

    def test_human_and_automatic_are_distinct(self):
        evidence = 'Proszę wybrać jeden termin.'
        self.store.save_message({'id': 'offer', 'text': evidence})
        self.store.save_proposals('offer', [
            dict(title='Koło szachowe', start=f'2030-03-{day}', all_day=True, kind='create',
                 activity_scope='extracurricular', alternative_group='club',
                 alternative_group_evidence=evidence, needs_review=True) for day in (12, 13)], NOW)
        group, = self.store.list_proposal_groups(current=NOW)
        chosen = group['members'][0]['id']
        for _ in range(2):
            self.store.resolve_proposal_group(group['id'], 'select', chosen, group['revision'], NOW)
        choice, = self.facts('human_decision')
        self.assertEqual((choice['subject'], choice['related']), (group['id'], 'select'))
        self.assertIsNone(choice['run_id'])
        self.store.save_message({'id': 'review', 'text': 'Decyzja'})
        self.store.save_proposals('review', [dict(action(), needs_review=True, kind='create')], NOW)
        review, = self.store.list_proposals(status='review')
        self.store.resolve_proposal(review['id'], 'ignore', current=NOW)
        self.assertEqual([f['related'] for f in self.facts('human_decision')], ['select', 'ignore'])

    def test_unknown_then_reconciled_once(self):
        self.announcement('Materiały na zajęcia.')
        snapshot, checkpoint = self.incremental()
        result = materialize_plan(self.store, snapshot, plan(snapshot, [item(snapshot)]), {},
                                  current=NOW, checkpoint=checkpoint)
        support, = self.facts('supports')
        self.assertEqual(support['related'], result['items'][0]['action_id'])
        self.assertEqual(support['version'], self.facts('processed')[0]['version'])
        self.store.set_writes_paused(False)
        operation, = self.store.queue_operations(NOW)
        oid = operation['operation_id']
        self.assertTrue(self.store.claim_operation(oid))
        self.store.record_result(oid, {'status': 'unknown'})
        self.assertEqual(self.facts('create', 'human_decision'), [])
        self.store.close()
        self.store = AppStore(self.path, config=TEST_CONFIG)
        recovered, = self.store.reconcile_operations()
        self.assertEqual(recovered['operation_id'], oid)
        readback = (NOW.astimezone(timezone.utc) + timedelta(days=1)).isoformat()
        self.clock.return_value = readback
        proof = dict(status='applied', event_id='fictional-event',
                     snapshot=dict(operation['event'], id='fictional-event'), reconciled=True)
        self.store.record_result(oid, proof)
        self.clock.return_value = (NOW.astimezone(timezone.utc) + timedelta(days=2)).isoformat()
        self.store.record_result(oid, proof)
        effect, = self.facts('create')
        self.assertEqual((effect['stamp'], effect['subject'], effect['related']),
                         (readback, 'fictional-event', oid))
        self.assertEqual(self.facts('human_decision'), [])

    def test_expiry_removes_quotes_then_counters_but_keeps_confirmed_future_choice(self):
        from app.agenda_view import read_agenda
        from app.data_admin import prune_state
        from test_core import QUOTE, message, proposal
        self.store.save_message(message(sent_at=self.stamp))
        choice, = self.store.save_proposals('1', [proposal(needs_review=True)], NOW)
        self.store.resolve_proposal(choice['id'], 'approve', current=NOW)
        self.store.set_writes_paused(False)
        operation, = self.store.queue_operations(NOW)
        oid = operation['operation_id']
        self.assertTrue(self.store.claim_operation(oid))
        self.store.record_result(oid, dict(status='applied', event_id='demo-trip',
                                           snapshot=dict(operation['event'], id='demo-trip')))
        for days, seconds, text, activity_present in ((30, 0, True, True), (30, 1, False, True),
                                                      (90, 0, False, True), (90, 1, False, False)):
            with self.subTest(days=days, seconds=seconds):
                at = NOW.astimezone(timezone.utc) + timedelta(days=days, seconds=seconds)
                self.clock.return_value = at.isoformat()
                prune_state(self.store, apply=True, current=at)
                self.store.start_sync_run()
                self.store.close()
                self.store = AppStore(self.path, config=TEST_CONFIG)
                view = read_agenda(self.store, at=at)
                case, = view['upcoming']
                self.assertEqual(case['delivery'], 'confirmed')
                self.assertEqual(case['decision'], 'approve')
                self.assertEqual(QUOTE in str(view), text)
                self.assertEqual(bool(case['evidence']), text)
                self.assertEqual(len(self.facts('create')), int(activity_present))
                self.assertEqual(len(self.facts('human_decision')), int(activity_present))
                self.assertTrue(self.store.get_proposal(choice['id'])['user_approved'])
                self.assertEqual(len(self.store.list_events()), 1)
                self.assertEqual(self.store.queue_operations(at), [])

    def test_link_records_support_without_new_calendar_effect(self):
        self.announcement('Potrzebne materiały.')
        snapshot, checkpoint = self.incremental()
        first = materialize_plan(self.store, snapshot, plan(snapshot, [item(snapshot)]), {},
                                 current=NOW, checkpoint=checkpoint)
        aid = first['items'][0]['action_id']
        self.store.save_message({'id': 'details', 'text': 'Proszę przynieść kartkę.'})
        snapshot, checkpoint = self.incremental()
        linked = item(snapshot, 'link', action_id=aid, action=None)
        materialize_plan(self.store, snapshot, plan(snapshot, [linked]), {}, current=NOW, checkpoint=checkpoint)
        self.assertIn(('message:details', aid), [(r['subject'], r['related']) for r in self.facts('supports')])
        self.assertEqual(self.facts('create', 'update', 'cancel'), [])

    def test_external_change_is_not_an_applied_update(self):
        from app.runtime_contract import event_fingerprint
        self.announcement('Konkurs')
        snapshot, checkpoint = self.incremental()
        materialize_plan(self.store, snapshot, plan(snapshot, [item(snapshot)]), {},
                         current=NOW, checkpoint=checkpoint)
        self.store.set_writes_paused(False)
        operation, = self.store.queue_operations(NOW)
        original = dict(operation['event'], id='school-trip')
        self.store.record_result(operation['operation_id'], dict(status='applied', event_id=original['id'],
                                 snapshot=original, fingerprint=event_fingerprint(original, TEST_CONFIG.calendar_owner)))
        calendar = {original['id']: dict(original, summary='Zmienione w kalendarzu')}
        snapshot, checkpoint = assemble_incremental_snapshot(self.store, calendar, current=NOW,
                                                              owner_email=TEST_CONFIG.calendar_owner)
        materialize_plan(self.store, snapshot, plan(snapshot, [item(snapshot, 'ignore', action=None)]),
                         calendar, current=NOW, checkpoint=checkpoint)
        self.assertEqual([f['subject'] for f in self.facts('external')], ['school-trip'])
        self.assertEqual(self.facts('update', 'human_decision'), [])
