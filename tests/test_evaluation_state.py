"""Offline evaluation; the active fixture is never a simulation target."""
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch

from app.config import AppConfig
from app.core import AppStore, WARSAW, utcnow
from app.evaluation_calendar import VirtualCalendar
from app.evaluation_state import (Workspace, create_run, resume_run, hour_ticks, period,
                                  simulated_time, RunBusy, IsolationError)
from app.google_calendar import deterministic_event_id
from app.runtime_contract import event_fingerprint


class StateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        self.active = home / 'live' / 'state.sqlite3'
        self.config = AppConfig(state_path=self.active)
        app = AppStore(config=self.config)
        app.set_setting('sentinel', 'unchanged')
        self.app = app
        self.addCleanup(app.close)
        self.before = self.active.read_bytes()
        self.workspace = Workspace(home / 'evaluation', self.active)
        self.manifest = {'dataset_id': 'a' * 64, 'start': '2026-10-17', 'end': '2026-12-16'}

    def tearDown(self):
        self.assertEqual(self.active.read_bytes(), self.before)

    def test_e01_two_blank_runs_then_resume_with_rollback_and_single_owner(self):
        with patch('app.google_calendar.GoogleCalendarWriter.__init__', side_effect=AssertionError) as google, \
             patch('app.core.AppStore.request_sync', side_effect=AssertionError) as notification, \
             patch('app.core.AppStore.queue_operations', side_effect=AssertionError) as queue:
            first = create_run(self.workspace, self.manifest, 'A')
            second = create_run(self.workspace, self.manifest, 'B')
            self.assertNotEqual(first.run_id, second.run_id)
            with first.owner(), first.store() as store:
                self.assertEqual(store.list_events(), [])
                self.assertIsNone(store._setting('sentinel'))
                store.set_setting('example', 'A')
                with self.assertRaises(RunBusy), first.owner():
                    self.fail('double owner')
                with self.assertRaises(RuntimeError), first.transaction() as db:
                    db.execute("UPDATE run SET status='complete'")
                    raise RuntimeError('interrupted write')
                self.assertEqual(first.read()['status'], 'ready')
                simulated = store.path
            with self.assertRaises(ValueError):
                AppStore(simulated, config=self.config)
            with second.owner(), second.store() as other:
                self.assertIsNone(other._setting('example'))
            resumed = resume_run(self.workspace, first.run_id)
            with resumed.owner(), resumed.store() as existing:
                self.assertEqual(existing._setting('example'), 'A')
            self.assertEqual((google.call_count, queue.call_count, notification.call_count), (0, 0, 0))

    def test_e01_rejects_live_directory_file_symlink_hardlink_and_foreign_db(self):
        alias = self.workspace.root.parent / 'alias'
        alias.symlink_to(self.active.parent)
        for path in (self.active, self.active.parent, alias, alias / 'state.sqlite3'):
            with self.subTest(path=path), self.assertRaises(IsolationError):
                create_run(Workspace(path, self.active), self.manifest, 'A')
        for kind in ('sym', 'hard', 'unmarked'):
            run = create_run(self.workspace, self.manifest, 'B')
            if kind == 'sym':
                run.state_path.symlink_to(self.active)
            elif kind == 'hard':
                os.link(self.active, run.state_path)
            else:
                AppStore(run.state_path, config=AppConfig(state_path=run.state_path)).close()
            with self.subTest(kind=kind), self.assertRaises(IsolationError), run.owner(), run.store():
                self.fail('live state opened')
        with self.assertRaises(IsolationError):
            resume_run(self.workspace, '../live')

    def test_e01_foreign_connection_and_transaction_without_owner_are_refused(self):
        with self.assertRaises(IsolationError):
            VirtualCalendar(self.app)
        run = create_run(self.workspace, self.manifest, 'A')
        with self.assertRaises(RunBusy), run.transaction():
            self.fail('mutation without ownership')
        with run.owner(), run.transaction() as db:
            db.execute("UPDATE run SET status='running'")
            self.assertEqual(run.read()['status'], 'ready')
        self.assertEqual(run.read()['status'], 'running')
        self.assertFalse(hasattr(self.workspace, 'active'))

    def test_e01_virtual_calendar_readback_duplicate_stale_edit_and_cancellation(self):
        run = create_run(self.workspace, self.manifest, 'A')
        with run.owner(), run.store() as store:
            cal = VirtualCalendar(store)
            oid = 'fictional123'
            eid = deterministic_event_id(oid)
            marker = 'librus-calendar:' + oid
            op = dict(action='create', operation_id=oid, calendar_id=store.calendar_id,
                      planned_event_id=eid, marker=marker, event=dict(description=marker,
                      summary='Lekcja', start={'date': '2026-12-21'}, end={'date': '2026-12-22'}))
            one = cal.execute(op)
            self.assertEqual(one['status'], 'applied')
            self.assertEqual(cal.read_events({eid: None})[eid], one['snapshot'])
            self.assertTrue(cal.reconcile(op)['reconciled'])
            self.assertEqual(cal.execute(op)['event_id'], eid)
            self.assertEqual(len(cal.history()), 1)
            change = dict(op, action='update', operation_id='change123', event_id=eid,
                          expected_fingerprint=one['fingerprint'], event={**op['event'], 'summary': 'Nowa lekcja'})
            self.assertEqual(cal.execute(change)['status'], 'applied')
            self.assertEqual(cal.execute(dict(change, operation_id='stale123'))['status'], 'review')
            cancel = dict(change, action='cancel', operation_id='cancel123',
                          expected_fingerprint=event_fingerprint(cal.read_event(eid)))
            self.assertEqual(cal.execute(cancel)['status'], 'review')
            self.assertEqual(cal.execute(dict(cancel, deletion_approved=True))['status'], 'applied')
            self.assertEqual(cal.read_event(eid)['status'], 'cancelled')
            self.assertEqual([e['action'] for e in cal.history()], ['create', 'update', 'cancel'])

    def test_e02_real_hours_both_folds_and_boundary_reporting(self):
        now = datetime(2026, 12, 16, 11, 45, tzinfo=WARSAW)
        span = period(now, last_days=60)
        self.assertEqual(span, period(now, start=date(2026, 10, 17), end=now.date()))
        ticks = list(hour_ticks(span.start, span.end))
        self.assertEqual(len(ticks), 1441)
        self.assertEqual(len({t.timestamp() for t in ticks}), 1441)
        self.assertEqual([t.fold for t in ticks if t.strftime('%m-%d %H') == '10-25 02'], [0, 1])
        spring = datetime(2026, 3, 29, tzinfo=WARSAW)
        self.assertEqual(len(list(hour_ticks(spring, spring + timedelta(days=1)))), 23)
        clipped = period(now, start=date(2026, 8, 1))
        self.assertEqual(clipped.start.date(), date(2026, 9, 1))
        self.assertEqual(clipped.requested_start, date(2026, 8, 1))
        for kw in (dict(last_days=0), dict(start=now.date()), dict(start=date(2026, 7, 1),
                   end=date(2026, 8, 1)), dict(last_days=1, start=now.date())):
            with self.assertRaises(ValueError):
                period(now, **kw)
        with simulated_time(ticks[4]):
            self.assertEqual(datetime.fromisoformat(utcnow()), ticks[4].astimezone(timezone.utc))
