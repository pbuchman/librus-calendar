"""One-time rollout checks on fictional dates."""
from datetime import date, datetime
from unittest import TestCase
from app.core import WARSAW
from app.future_migration import future, preview, verify

NOW = datetime(2031, 3, 5, 12, tzinfo=WARSAW)
END = date(2031, 8, 31)


def create():
    return dict(operation_id='op', calendar_id='calendar', action='create',
                source_ids=['source'], event_id=None, planned_event_id='target',
                event={'summary': 'School', 'start': {'date':'2031-03-08'}, 'end': {'date':'2031-03-09'}})


class MigrationTests(TestCase):
    def test_strict_warsaw_cutoff(self):
        for start in ['2031-03-05', '2031-03-05T11:00:00Z','2031-03-05T12:05:00',
                      '2031-03-04','2031-09-01']:
            self.assertFalse(future(start, NOW, END))
        for start in ['2031-03-05T11:00:01Z','2031-03-06','2031-08-31']:
            self.assertTrue(future(start, NOW, END))

    def test_bound_and_idempotent(self):
        op = create()
        p = preview([op], 'calendar', {}, NOW, END)
        verify(p,[op], 'calendar', {}, NOW, END)
        verify(p,[], 'calendar', {}, NOW, END)
        for change in (dict(action='cancel'), dict(calendar_id='another'), dict(source_ids=[]),
                       dict(event=dict(op['event'],summary='Edited')), dict(operation_id='other')):
            with self.assertRaises(ValueError):
                verify(p,[dict(op, **change)], 'calendar', {}, NOW, END)
        with self.assertRaises(ValueError):
            preview([op,op], 'calendar', {}, NOW, END)

    def test_update_requires_unchanged_owned_future_and_no_guests(self):
        from app.runtime_contract import event_fingerprint
        op=create()
        marker='librus-calendar:'+'a'*32
        event=dict(op['event'],id='target',description=marker,status='confirmed',etag='"one"')
        op.update(action='update',event_id='target',expected_fingerprint=event_fingerprint(event),
                  marker=marker,prior_marker=marker)
        p=preview([op],'calendar',{'target':event},NOW,END)
        for delta in [dict(start={'date':'2031-03-05'}),dict(etag='"two"'),dict(status='cancelled'),
                      dict(recurringEventId='r'),dict(attendees=[{'email':'a@example.org'}]),
                      dict(description='manual'),dict(id='other')]:
            with self.assertRaises(ValueError):
                verify(p,[op],'calendar',{'target':dict(event,**delta)},NOW,END)
        with self.assertRaises(ValueError):
            preview([op],'calendar',{},NOW,END)

    def test_pruned_projection_binds_exact_hydrated_write_without_mutating_preview(self):
        from app.runtime_contract import event_fingerprint
        marker = 'librus-calendar:' + 'b' * 32
        op = create()
        prior = dict(op['event'], id='target', description='Human note ' + marker, visibility='private',
                     organizer={'self': True}, status='confirmed', etag='"v1"', reminders={'useDefault': True})
        op.update(action='update', event_id='target', expected_fingerprint=event_fingerprint(prior),
                  marker=marker, prior_marker=marker, preserve_description=True, prior_snapshot={'_content_pruned': True})
        op['event']['description'] = marker
        observed = {'target':prior}
        plan = preview([op], 'calendar', observed, NOW, END)
        self.assertEqual(op['event']['description'], marker)
        full = dict(op, prior_snapshot=prior, prior_fingerprint=op['expected_fingerprint'],
                    event=dict(op['event'], description=prior['description'], reminders=prior['reminders']))
        verify(plan, [full], 'calendar', observed, NOW, END, delivering=True)
        with self.assertRaises(ValueError):
            verify(plan, [op], 'calendar', observed, NOW, END, delivering=True)
        with self.assertRaises(ValueError):
            verify(plan, [dict(full, event=dict(full['event'], description=marker))], 'calendar', observed, NOW, END)

    def test_partial_delivery_keeps_normal_sync_fenced(self):
        import sqlite3
        from threading import RLock
        from types import SimpleNamespace
        from app.future_migration import complete
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.executescript("""CREATE TABLE operations (id, status);
            CREATE TABLE settings (key, value);
            INSERT INTO settings VALUES ('migration_until', '2031-08-31');
            INSERT INTO operations VALUES ('op','pending');""")
        store = SimpleNamespace(lock=RLock(), db=db)
        plan = preview([create()], 'calendar', {}, NOW, END)
        for status in ('pending', 'unknown', 'review'):
            with db:
                db.execute("UPDATE operations SET status=?", (status,))
            with self.assertRaises(ValueError):
                complete(store, plan)
            self.assertTrue(db.execute('SELECT 1 FROM settings').fetchone())
        db.execute("UPDATE operations SET status='applied'")
        complete(store, plan)
        self.assertIsNone(db.execute('SELECT 1 FROM settings').fetchone())

    def test_bounded_inclusive_collection(self):
        from unittest.mock import Mock
        from app.future_migration import collect
        client = Mock()
        collect(client, NOW, END)
        first, stop = client.history_sources.call_args.args
        self.assertEqual((first.date(), stop.date()), (date(2031, 2, 3), date(2031, 9, 1)))
        with self.assertRaises(ValueError):
            collect(client, NOW, date(2032, 9, 1))
        self.assertEqual(client.history_sources.call_count, 1)
