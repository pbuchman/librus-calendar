"""Fictional UTC windows and their exact, drillable members."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.activity import record, run_context
from app.activity_view import activity_view
from app.core import AppStore
from test_support import TEST_CONFIG


class ActivityViewTests(unittest.TestCase):
    def setUp(self):
        self.at = datetime(2030, 10, 27, 9, 20, tzinfo=timezone.utc)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        with patch('app.core.utcnow', return_value=(self.at - timedelta(days=45)).isoformat()):
            self.store = AppStore(Path(folder.name) / 'state.sqlite3', config=TEST_CONFIG)
        self.addCleanup(self.store.close)
        self.store.set_writes_paused(False)

    def run_at(self, when, result='ok', trigger='timer', *, preview=False):
        with patch('app.core.utcnow', return_value=when.isoformat()):
            rid = self.store.start_sync_run(trigger=trigger, preview=preview)
            if result != 'running':
                self.store.finish_sync_run(rid, result)
        return rid

    def fact(self, when, kind, subject, version='first', source_kind='message', key=None):
        with self.store.db:
            record(self.store.db, kind=kind, subject=subject, stamp=when.isoformat(), version=version,
                   key=key or f'{kind}/{subject}/{version}', source_kind=source_kind)

    def view(self, period='24h', at=None, **fields):
        return activity_view(self.store, at=at or self.at, period=period, sync_minute=15, **fields)

    def test_repeated_content_is_waiting_until_the_latest_observation_was_handled(self):
        for kind, version in [('new', 'a'), ('processed', 'a'), ('changed', 'b'), ('changed', 'a')]:
            self.fact(self.at, kind, 'return', version)
        self.assertEqual(self.view()['counts']['message_waiting'], 1)
        self.fact(self.at, 'processed', 'return', 'a', key='confirmed-again')
        self.assertEqual(self.view()['counts']['message_handled_new'], 1)

    def test_daily_summary_has_exact_members(self):
        for index in range(24):
            stamp = self.at - timedelta(hours=23 - index, minutes=5)
            rid = self.run_at(stamp)
            with run_context(rid, preview=False):
                if index == 1:
                    for mid in ('a', 'b', 'c'):
                        self.fact(stamp, 'new', mid)
                        self.fact(stamp, 'processed', mid)
                    self.fact(stamp, 'new', 'notice', source_kind='announcement')
                    for eid in ('one', 'two', 'two'):
                        self.fact(stamp, 'create', eid, source_kind=None)
                elif index == 12:
                    self.fact(stamp, 'changed', 'b', 'revision')
                    self.fact(stamp, 'processed', 'b', 'revision')
                    self.fact(stamp, 'update', 'one', source_kind=None)
        view = self.view()
        counts = view['counts']
        self.assertEqual([counts[k] for k in ('ok', 'message_new', 'message_processed',
                                              'announcement_new', 'create', 'update')], [24, 3, 3, 1, 2, 1])
        self.assertEqual((counts['message_changed'], counts['message_waiting']), (0, 0))
        self.assertEqual(counts['message_handled_new'], 3)
        self.assertEqual(sum(not run['facts'] for run in view['runs']), 22)
        for metric, count in counts.items():
            rows = self.view(metric=metric)['rows']
            self.assertEqual((len(rows), len({r['id'] for r in rows})), (count, count), metric)
        b = next(r for r in self.view(metric='message_new')['rows'] if r['id'] == 'b')
        self.assertEqual(len(b['facts']), 2)
        self.assertEqual(self.view(at=self.at - timedelta(days=50))['coverage'], 'unknown')

    def test_windows_and_timer_gap(self):
        for index, (period, size) in enumerate((('24h', 24), ('7d', 168), ('30d', 720))):
            self.fact(self.at - timedelta(hours=size), 'create', str(index), source_kind=None)
        self.fact(self.at, 'create', 'now', source_kind=None)
        self.fact(self.at + timedelta(seconds=1), 'create', 'later', source_kind=None)
        for period, count in [('24h', 1), ('7d', 2), ('30d', 3), ('all', 4)]:
            self.assertEqual(self.view(period)['counts']['create'], count)
        for suffix in ('+02:00', '+01:00'):
            self.run_at(datetime.fromisoformat('2030-10-27T02:15:00' + suffix))
        self.run_at(self.at - timedelta(minutes=4), trigger='manual')
        self.run_at(self.at - timedelta(minutes=3), result='dry_run', preview=True)
        self.run_at(self.at - timedelta(minutes=2), result='failed', preview=True)
        v = self.view()
        self.assertEqual(len({row['started_at'] for row in v['runs']}), 3)
        self.assertEqual(v['counts']['attempts'], 3)
        self.assertEqual(v['last_attempt']['trigger'], 'manual')
        self.assertIn('timer_unconfirmed', v['warnings'])
        self.assertEqual(v['next_planned'], '2030-10-27T10:15:00+00:00')
        self.assertEqual(v['counts']['failed'], 0)
        self.run_at(self.at, trigger='timer')
        self.assertNotIn('timer_unconfirmed', self.view()['warnings'])

    def test_secondary_manual_or_ambiguous_launch_does_not_hide_a_missing_timer(self):
        from app.cli import sync_trigger
        from test_support import secondary_triggers

        for offset, states in ((4, ('waiting', 'running')), (3, ('running', 'running'))):
            with patch('subprocess.check_output', return_value=secondary_triggers(*states)):
                origin = sync_trigger(True, 'librus-calendar-dev-sync.timer')
            self.run_at(self.at - timedelta(minutes=offset), trigger=origin)
        view = self.view()
        self.assertIn('timer_unconfirmed', view['warnings'])
        self.assertEqual(view['counts']['ok'], 2)
        self.assertEqual([row['trigger'] for row in view['runs']], ['unknown', 'manual'])
        with patch('subprocess.check_output', return_value=secondary_triggers('running', 'waiting')):
            self.run_at(self.at, trigger=sync_trigger(True, 'librus-calendar-dev-sync.path'))
        self.assertNotIn('timer_unconfirmed', self.view()['warnings'])

    def test_retention_advances_coverage_without_turning_history_into_zero(self):
        rid = self.run_at(self.at)
        with run_context(rid, preview=False):
            self.fact(self.at, 'new', 'notice')
            self.fact(self.at, 'processed', 'notice')
            self.fact(self.at, 'create', 'trip', source_kind=None)
            self.fact(self.at, 'human_decision', 'choice', source_kind='proposal')
        metrics = ('attempts', 'message_new', 'message_processed', 'message_handled_new',
                   'create', 'human_decision')
        before = self.view()
        for metric in metrics:
            self.assertEqual(before['coverage_by_metric'][metric], 'full', metric)
            self.assertEqual(before['counts'][metric], 1, metric)

        self.run_at(self.at + timedelta(days=91))
        boundary = self.at + timedelta(days=1)
        expired = self.view()
        partial = self.view(at=boundary + timedelta(hours=12))
        retained = self.view(at=boundary + timedelta(days=1))
        for metric in metrics:
            self.assertEqual(expired['coverage_by_metric'][metric], 'unknown', metric)
            self.assertEqual(partial['coverage_by_metric'][metric], 'partial', metric)
            self.assertEqual(partial['since'][metric], boundary.isoformat(), metric)
            self.assertEqual(retained['coverage_by_metric'][metric], 'full', metric)
            self.assertEqual(retained['counts'][metric], 0, metric)
        self.assertEqual(expired['timer'], 'unknown')
        self.assertNotIn('timer_unconfirmed', expired['warnings'])

    def test_partial_history_and_late_confirmation_keep_context(self):
        rid = self.run_at(self.at - timedelta(hours=25))
        self.store.db.execute("UPDATE activity_coverage SET since=? WHERE metric='sources'",
                              ((self.at - timedelta(hours=1)).isoformat(),))
        with run_context(rid, preview=False):
            self.fact(self.at, 'create', 'late', source_kind=None)
        self.fact(self.at, 'processed', 'backlog')
        self.fact(self.at, 'new', 'notice')
        self.fact(self.at, 'processed', 'notice')
        self.fact(self.at, 'changed', 'notice', 'next')
        self.fact(self.at, 'changed', 'old')
        counts = self.view()['counts']
        self.assertEqual([counts[k] for k in ('attempts', 'create', 'message_processed',
                                              'message_changed', 'message_waiting')], [0, 1, 2, 1, 1])
        self.assertEqual(self.view(metric='message_new')['coverage'], 'partial')
        self.assertEqual(self.view(metric='create')['coverage'], 'full')
        self.assertTrue(self.view(run_id=rid)['selected_run']['outside'])
        with self.store.db:
            self.store.db.execute('DELETE FROM sync_runs WHERE id=?', (rid,))
        self.assertTrue(self.view(run_id=rid)['selected_run']['expired'])
        self.assertEqual(self.view()['counts']['create'], 1)

    def test_empty_successes_and_expired_content_do_not_invent_changes(self):
        for hour in range(23, -1, -1):
            self.run_at(self.at - timedelta(hours=hour))
        counts = self.view()['counts']
        self.assertEqual((counts['ok'], counts['message_new'], counts['create']), (24, 0, 0))
        before = self.store.db.total_changes
        self.assertEqual(self.view(metric='message_new')['rows'], [])
        self.assertEqual(self.store.db.total_changes, before)
        self.fact(self.at - timedelta(days=31), 'new', 'expired')
        self.assertEqual(self.view('all', metric='message_new')['rows'][0]['id'], 'expired')
        self.assertEqual(self.view('30d', metric='message_new')['rows'], [])

    def test_freshness_is_independent_of_write_pause(self):
        first = self.view()
        self.assertIsNone(first['last_ok'])
        self.assertEqual(first['freshness']['state'], 'never')
        self.assertEqual(first['freshness']['fetch'], 'unknown')
        previous = self.at - timedelta(minutes=90)
        self.run_at(previous)
        self.store.set_writes_paused(True)
        views = [self.view(at=self.at + timedelta(seconds=second)) for second in (0, 1)]
        self.assertEqual([v['freshness']['stale'] for v in views], [False, True])
        self.assertEqual([v['last_ok'] for v in views], [previous.isoformat()] * 2)
        self.assertIn('writes_paused', views[0]['warnings'])
        self.assertNotIn('fetch_disabled', views[0]['warnings'])
        self.run_at(self.at - timedelta(minutes=2), result='failed')
        self.assertIn('failed', self.view()['warnings'])
        self.run_at(self.at)
        recovered = self.view()
        self.assertNotIn('failed', recovered['warnings'])
        self.assertTrue(recovered['freshness']['recovered'])
        self.assertEqual(recovered['last_ok'], self.at.isoformat())
        with patch.object(self.store, 'status', return_value=dict(self.store.status(), fetch_enabled=False)):
            self.assertIn('fetch_disabled', self.view()['warnings'])

    def test_old_unknown_and_running_timers_are_not_fictional_successes(self):
        self.run_at(self.at - timedelta(minutes=4), trigger='unknown')
        self.run_at(self.at - timedelta(minutes=2), trigger='manual', result='running')
        self.assertEqual(self.view()['counts']['running'], 1)
        self.assertEqual(self.view()['timer'], 'unconfirmed')
        self.assertEqual(self.view()['last_ok'], (self.at - timedelta(minutes=4)).isoformat())
        with self.store.db:
            self.store.db.execute("UPDATE activity_coverage SET since=? WHERE metric='origins'",
                                  (self.at.isoformat(),))
        v = self.view()
        self.assertNotIn('timer_unconfirmed', v['warnings'])
        self.assertEqual(v['timer'], 'unknown')
