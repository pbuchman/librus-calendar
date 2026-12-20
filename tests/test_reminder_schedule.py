from datetime import date, datetime, timedelta, timezone
import unittest

from app.core import WARSAW
from app.reminder_schedule import all_day_alarm, native_minutes


def at(day, hour, minute=0, *, month=2, year=2031):
    return datetime(year, month, day, hour, minute, tzinfo=WARSAW)


class ReminderScheduleTests(unittest.TestCase):
    def test_late_all_day_alarm(self):
        day = date(2031, 2, 12)
        self.assertEqual(all_day_alarm(day, at(11, 12)), ('native', at(11, 18)))
        self.assertEqual(all_day_alarm(day, at(11, 18)), ('native', at(11, 18, 5)))
        self.assertEqual(all_day_alarm(day, at(12, 10)), ('summary', at(12, 10, 5)))

    def test_quiet_hours_use_the_rounded_alarm_time(self):
        day = date(2031, 2, 12)
        for now, expected in (
            (at(11, 23, 4), ('native', at(11, 23, 9))),
            (at(11, 23, 4).replace(second=1), ('summary', at(12, 6))),
            (at(11, 23, 5), ('summary', at(12, 6))),
            (at(11, 23, 10), ('summary', at(12, 6))),
            (at(12, 5, 54), ('summary', at(12, 6))),
            (at(12, 5, 55), ('summary', at(12, 6))),
            (at(12, 5, 55).replace(microsecond=1), ('summary', at(12, 6, 1))),
            (at(12, 6), ('summary', at(12, 6, 5))),
        ):
            with self.subTest(now=now):
                self.assertEqual(all_day_alarm(day, now.astimezone(timezone.utc)), expected)

    def test_quiet_hours_cannot_defer_to_or_past_the_deadline(self):
        day = date(2031, 2, 12)
        now = at(11, 23, 5)
        for due in (at(12, 5, 59), at(12, 6)):
            with self.subTest(due=due):
                self.assertEqual(all_day_alarm(day, now, due_at=due), ('no_window', None))
        self.assertEqual(all_day_alarm(day, now, due_at=at(12, 6, 1)), ('summary', at(12, 6)))
        self.assertEqual(all_day_alarm(day, at(12, 23, 5)), ('no_window', None))

    def test_both_clock_changes_count_elapsed_minutes(self):
        for day, offset in ((date(2031, 3, 30), 2), (date(2031, 10, 26), 1)):
            with self.subTest(day=day):
                now = at(day.day - 1, 23, 5, month=day.month)
                mode, alarm = all_day_alarm(day, now)
                self.assertEqual(mode, 'summary')
                self.assertEqual(alarm, at(day.day, 6, month=day.month))
                self.assertEqual(alarm.utcoffset(), timedelta(hours=offset))
        for day, earlier, minutes in (
            (date(2031, 3, 31), at(30, 1, month=3), 1320),
            (date(2031, 10, 27), at(26, 1, month=10), 1440),
        ):
            with self.subTest(day=day):
                self.assertEqual(native_minutes(day, earlier), minutes)


class DurableReminderTests(unittest.TestCase):
    def setUp(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from app.evaluation_state import Workspace, create_run

        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        home = Path(temporary.name).resolve()
        workspace = Workspace(home / 'evaluation', home / 'live' / 'state.sqlite3')
        self.run = create_run(workspace, {'dataset_id': 'a' * 64, 'start': '2031-02-11', 'end': '2031-02-13'}, 'A')
        self.owner = self.run.owner()
        self.owner.__enter__()
        self.addCleanup(self.owner.__exit__, None, None, None)
        self.now = at(12, 5)
        self.summary_title = '🔔 Librus — sprawdź kalendarz'

    def apply(self, store, calendar, summaries=False):
        for operation in store.pending_operations(summaries=summaries):
            oid = operation['operation_id']
            self.assertTrue(store.claim_operation(oid, operation, current=self.now))
            result = calendar.execute(operation)
            self.assertEqual(store.record_result(oid, result), 'applied', result)

    def test_guarded_rollout_preserves_a_live_preview_alarm_only_until_expiry(self):
        from app.evaluation_state import simulated_time
        from test_core import message, proposal
        with self.run.store() as store, simulated_time(at(11, 20)):
            store.save_message(message('evening'))
            store.save_proposals('evening', [proposal(
                title='Przygotuj podpis', start='2031-02-12', all_day=True, temporal_kind='reminder',
            )], at(11, 20))
            store.set_setting('migration_until', '2031-08-31')
            initial, = store.queue_operations(at(11, 20), direct_calendar=True)
            self.assertEqual(initial['alarm_at'], at(11, 20, 5).isoformat())
            store.queue_operations(at(11, 20, 2), direct_calendar=True)
            self.assertEqual(store.pending_operations(), [initial])
            store.queue_operations(at(11, 20, 5), direct_calendar=True)
            self.assertEqual(store.pending_operations()[0]['alarm_at'], at(11, 20, 10).isoformat())
            store.set_setting('migration_until', '')
            store.queue_operations(at(11, 20, 7), direct_calendar=True)
            self.assertEqual(store.pending_operations()[0]['alarm_at'], at(11, 20, 12).isoformat())

    def test_rollout_still_honors_approved_native_reminder_before_quiet_time(self):
        from app.evaluation_state import simulated_time
        from test_core import message, proposal
        with self.run.store() as store, simulated_time(at(11, 23, 4)):
            store.save_message(message('late'))
            store.save_proposals('late', [proposal(
                title='Sprawdź ubiór', start='2031-02-12', all_day=True, temporal_kind='reminder',
            )], at(11, 23, 4))
            store.set_setting('migration_until', '2031-08-31')
            initial, = store.queue_operations(at(11, 23, 4), direct_calendar=True)
            self.assertEqual(initial['alarm_at'], at(11, 23, 9).isoformat())
            store.queue_operations(at(11, 23, 6), direct_calendar=True)
            self.assertEqual(store.pending_operations(), [initial])

    def test_evening_syncs_set_native_alarms_before_quiet_hours(self):
        from app.evaluation_calendar import VirtualCalendar
        from app.evaluation_state import simulated_time
        from test_core import message, proposal

        with self.run.store() as store:
            calendar = VirtualCalendar(store)
            for day, hour, minutes in ((11, 22, 115), (12, 23, 55)):
                self.now = at(day, hour)
                with self.subTest(hour=hour), simulated_time(self.now):
                    mid = str(hour)
                    store.save_message(message(mid))
                    store.save_proposals(mid, [proposal(
                        title=f'Przygotuj rzecz {hour}', start=date(2031, 2, day + 1).isoformat(), all_day=True,
                        temporal_kind='reminder',
                    )], self.now)
                    main, = store.queue_operations(self.now, direct_calendar=True, synchronization_id=mid)
                    self.assertEqual(main['alarm_mode'], 'native')
                    self.assertEqual(main['alarm_at'], at(day, hour, 5).isoformat())
                    self.apply(store, calendar)
                    event = calendar.read_event(main['planned_event_id'])
                    self.assertEqual(event['reminders']['overrides'], [{'method': 'popup', 'minutes': minutes}])
                    self.assertEqual(store.queue_alarm_summary(self.now), [])

    def test_alarm_restart_and_withdrawal(self):
        from app.evaluation_calendar import VirtualCalendar
        from app.evaluation_state import simulated_time
        from test_core import message, proposal

        with simulated_time(self.now):
            with self.run.store() as store:
                calendar = VirtualCalendar(store)
                for index in range(3):
                    mid = str(index)
                    store.save_message(message(mid))
                    item = store.save_proposals(mid, [proposal(
                        title=f'Przygotuj rzecz {index}', start='2031-02-12', all_day=True,
                        temporal_kind='reminder')], self.now)[0]
                    store.resolve_proposal(item['id'], 'approve', current=self.now)
                self.assertEqual(len(store.queue_operations(self.now, direct_calendar=True)), 3)
                self.apply(store, calendar)
                entries = [event for event in store.list_events() if event['snapshot']['summary'] != self.summary_title]
                self.assertEqual(len(entries), 3)
                self.assertTrue(all(not event['snapshot']['reminders']['overrides'] for event in entries))

            with self.run.store() as store:
                calendar = VirtualCalendar(store)
                observed = calendar.read_events({event['id']: {} for event in store.list_events()})
                self.assertEqual(len(store.queue_alarm_summary(self.now, observed=observed)), 1)
                self.apply(store, calendar, summaries=True)
                self.assertEqual(len(calendar.history()), 4)
                summary = next(event for event in store.list_events() if event['snapshot']['summary'] == self.summary_title)
                self.assertEqual(summary['snapshot']['reminders']['overrides'], [{'method': 'popup', 'minutes': 0}])
                self.assertEqual(summary['snapshot']['start']['dateTime'], at(12, 6).isoformat())
                self.assertEqual(summary['snapshot']['transparency'], 'transparent')
                self.assertEqual(summary['snapshot']['visibility'], 'private')

            with self.run.store() as store:
                calendar = VirtualCalendar(store)
                observed = calendar.read_events({event['id']: {} for event in store.list_events()})
                self.assertEqual(store.queue_alarm_summary(self.now, observed=observed), [])
                self.assertEqual(len(calendar.history()), 4)
                for index, event in enumerate(entries):
                    mid = 'withdraw-' + str(index)
                    store.save_message(message(mid))
                    item = store.save_proposals(mid, [proposal(
                        kind='update', event_id=event['id'], school_cancelled=True,
                        title='Przygotowanie odwołane', start='2031-02-12', all_day=True,
                        temporal_kind='reminder')], self.now)[0]
                    store.resolve_proposal(item['id'], 'approve', current=self.now)
                    self.assertEqual(len(store.queue_operations(self.now, direct_calendar=True)), 1)
                    self.apply(store, calendar)
                    observed = calendar.read_events({row['id']: {} for row in store.list_events()})
                    self.assertEqual(len(store.queue_alarm_summary(self.now, observed=observed)), int(index == 2))
                self.apply(store, calendar, summaries=True)
                stopped = calendar.read_event(summary['id'])
                self.assertEqual(stopped['reminders']['overrides'], [])
                self.assertEqual(len(store.list_events()), 4)

    def test_alarm_does_not_feed_planner(self):
        from app.agenda import _agenda
        from app.evaluation_calendar import VirtualCalendar
        from app.evaluation_state import simulated_time
        from test_core import message, proposal

        with simulated_time(self.now), self.run.store() as store:
            calendar = VirtualCalendar(store)
            store.save_message(message())
            store.save_proposals('1', [proposal(
                start='2031-02-12', all_day=True, temporal_kind='reminder'
            )], self.now)
            store.queue_operations(self.now, direct_calendar=True)
            self.apply(store, calendar)
            store.queue_alarm_summary(self.now)
            self.apply(store, calendar, summaries=True)
            tables = {name: store.db.execute('SELECT * FROM ' + name).fetchall() for name in
                      ('canonical_actions', 'proposals', 'events', 'action_sources', 'canonical_decisions', 'decision_intents')}
            observed = calendar.read_events({event['id']: {} for event in store.list_events()})
            entries = _agenda(tables, observed, store.config.calendar_owner)
            self.assertEqual(sum(len(entry['calendar']) for entry in entries), 1)
            self.assertNotIn(self.summary_title, str(entries))

    def test_expired_deadline_and_manual_changes_do_not_schedule_summary(self):
        from app.evaluation_calendar import VirtualCalendar
        from app.evaluation_state import simulated_time
        from test_core import message, proposal

        with simulated_time(self.now), self.run.store() as store:
            calendar = VirtualCalendar(store)
            store.save_message(message())
            store.save_proposals('1', [proposal(
                start='2031-02-12', all_day=True, temporal_kind='deadline', due_at=at(12, 5, 30).isoformat()
            )], self.now)
            expired, = store.queue_operations(self.now, direct_calendar=True)
            self.assertEqual(expired['alarm_mode'], 'no_window')
            self.apply(store, calendar)
            self.assertEqual(store.db.execute('SELECT last_error FROM operations').fetchone()[0], 'no_window')
            store.save_message(message('2'))
            item, = store.save_proposals('2', [proposal(
                start='2031-02-12', all_day=True, temporal_kind='reminder'
            )], self.now)
            store.resolve_proposal(item['id'], 'approve', current=self.now)
            pending, = store.queue_operations(self.now, direct_calendar=True)
            self.assertTrue(store.claim_operation(pending['operation_id'], pending, current=self.now))
            store.record_result(pending['operation_id'], {'status': 'unknown', 'error': 'synthetic timeout'})
            self.assertEqual(store.queue_alarm_summary(self.now), [])
            receipt = calendar.execute(pending)
            store.record_result(pending['operation_id'], receipt)
            observed = calendar.read_events({event['id']: {} for event in store.list_events()})
            observed[receipt['event_id']]['reminders'] = {'useDefault': True}
            self.assertEqual(store.queue_alarm_summary(self.now, observed=observed), [])

    def test_explicit_restoration_recovers_only_the_owned_alarm(self):
        from app.evaluation_calendar import VirtualCalendar
        from app.evaluation_state import simulated_time
        from test_core import message, proposal

        self.now = at(11, 12)
        with simulated_time(self.now), self.run.store() as store:
            calendar = VirtualCalendar(store)
            start = dict(start='2031-02-12', all_day=True, temporal_kind='reminder')
            store.save_message(message())
            store.save_proposals('1', [proposal(**start)], self.now)
            store.queue_operations(self.now, direct_calendar=True)
            self.apply(store, calendar)
            eid, = [event['id'] for event in store.list_events()]
            for mid, patch in (('2', {'school_cancelled': True}), ('3', {})):
                store.save_message(message(mid))
                store.save_proposals(mid, [proposal(kind='update', event_id=eid, **start, **patch)], self.now)
                store.queue_operations(self.now, direct_calendar=True)
                self.apply(store, calendar)
                overrides = calendar.read_event(eid)['reminders']['overrides']
                self.assertEqual(overrides, [] if patch else [{'method': 'popup', 'minutes': 360}])

    def test_google_rest_preserves_summary_and_recovers_by_marker(self):
        from app.evaluation_calendar import VirtualCalendar
        from app.evaluation_state import simulated_time
        from app.google_calendar import GoogleCalendarWriter
        from test_core import message, proposal
        from test_google_calendar import CALENDAR, OWNER, TOKEN, Wire, resource

        with simulated_time(self.now), self.run.store() as store:
            calendar = VirtualCalendar(store)
            store.save_message(message())
            store.save_proposals('1', [proposal(
                start='2031-02-12', all_day=True, temporal_kind='reminder'
            )], self.now)
            store.queue_operations(self.now, direct_calendar=True)
            self.apply(store, calendar)
            store.queue_alarm_summary(self.now)
            virtual, = store.pending_operations(summaries=True)
            self.apply(store, calendar, summaries=True)
            expected = calendar.read_event(virtual['planned_event_id'])
            wire = Wire()
            wire.probe[1]['timeZone'] = 'Europe/Warsaw'

            def insert(_method, _path, _query, data):
                wire.events[data['id']] = resource(data['id'], data)
                return 200, {'id': data['id']}

            wire.on_write = insert
            writer = GoogleCalendarWriter(CALENDAR, OWNER, lambda: TOKEN, transport=wire.send)
            real = dict(virtual, calendar_id=CALENDAR)
            result = writer.apply(real)
            self.assertEqual(result['status'], 'applied', result)
            for key in ('start', 'end', 'reminders', 'transparency', 'visibility'):
                self.assertEqual(result['snapshot'][key], expected[key])
            self.assertTrue(writer.reconcile(real)['reconciled'])
            self.assertEqual(len(wire.writes), 1)

    def test_google_checks_native_alarm_against_current_time_and_calendar_zone(self):
        from app.evaluation_state import simulated_time
        from app.google_calendar import GoogleCalendarWriter
        from test_core import message, proposal
        from test_google_calendar import CALENDAR, OWNER, TOKEN, Wire, resource

        now = at(11, 18)
        with simulated_time(now), self.run.store() as store:
            store.save_message(message())
            store.save_proposals('1', [proposal(
                start='2031-02-12', all_day=True, temporal_kind='reminder'
            )], now)
            simulated, = store.queue_operations(now, direct_calendar=True)
        self.assertEqual(simulated['event']['reminders']['overrides'], [{'method': 'popup', 'minutes': 355}])
        operation = dict(simulated, calendar_id=CALENDAR)
        wire = Wire()
        with simulated_time(now):
            writer = GoogleCalendarWriter(CALENDAR, OWNER, lambda: TOKEN, transport=wire.send)
            self.assertEqual(writer.apply(operation)['error'], 'calendar_binding_unverified')
            self.assertEqual(wire.writes, [])
        wire.probe[1]['timeZone'] = 'Europe/Warsaw'
        with simulated_time(at(11, 18, 5)):
            self.assertEqual(writer.apply(operation)['error'], 'alarm_time_elapsed')
            self.assertEqual(wire.writes, [])

        def insert(_method, _path, _query, data):
            wire.events[data['id']] = resource(data['id'], data)
            return 200, {'id': data['id']}

        wire.on_write = insert
        with simulated_time(at(11, 18, 4)):
            self.assertEqual(writer.apply(operation)['status'], 'applied')
            self.assertEqual(len(wire.writes), 1)

    def test_expired_unwritten_summary_sets_no_window_on_confirmed_entry(self):
        from app.evaluation_calendar import VirtualCalendar
        from app.evaluation_state import simulated_time
        from test_core import message, proposal

        with simulated_time(self.now), self.run.store() as store:
            calendar = VirtualCalendar(store)
            store.save_message(message())
            store.save_proposals('1', [proposal(
                start='2031-02-12', all_day=True, temporal_kind='deadline', due_at=at(12, 7, 10).isoformat()
            )], self.now)
            main, = store.queue_operations(self.now, direct_calendar=True)
            self.assertEqual(main['alarm_mode'], 'summary')
            self.apply(store, calendar)
        with simulated_time(at(12, 7, 10)), self.run.store() as store:
            self.assertEqual(store.queue_alarm_summary(at(12, 7, 10)), [])
            self.assertEqual(store.db.execute('SELECT last_error FROM operations WHERE id=?',
                                              (main['operation_id'],)).fetchone()[0], 'no_window')

    def test_shortened_deadline_silences_only_an_obsolete_summary(self):
        from app.evaluation_calendar import VirtualCalendar
        from app.evaluation_state import simulated_time
        from test_core import message, proposal

        with self.run.store() as store:
            calendar = VirtualCalendar(store)
            for keep_other, preserve_manual in ((False, False), (True, False), (False, True)):
                key = f'{keep_other}-{preserve_manual}'
                self.now = at(12, 5)
                with self.subTest(keep_other=keep_other, preserve_manual=preserve_manual), simulated_time(self.now):
                    for index in range(1 + keep_other):
                        mid = f'{key}-{index}'
                        store.save_message(message(mid))
                        item, = store.save_proposals(mid, [proposal(
                            title=f'Zadanie {key} {index}', start='2031-02-12', all_day=True,
                            temporal_kind='deadline', due_at=at(12, 8).isoformat()
                        )], self.now)
                        store.resolve_proposal(item['id'], 'approve', current=self.now)
                    main = store.queue_operations(self.now, direct_calendar=True, synchronization_id=key)
                    self.apply(store, calendar)
                    target = main[0]['planned_event_id']
                    summary_oid, = store.queue_alarm_summary(self.now)
                    summary, = store.pending_operations(summaries=True)
                    self.apply(store, calendar, summaries=True)
                    summary_eid = summary['planned_event_id']
                    self.assertEqual(summary['alarm_at'], at(12, 6).isoformat())

                self.now = at(12, 5, 10)
                with self.subTest(correction=key), simulated_time(self.now):
                    mid = f'{key}-correction'
                    store.save_message(message(mid))
                    item, = store.save_proposals(mid, [proposal(
                        kind='update', event_id=target, start='2031-02-12', all_day=True,
                        temporal_kind='deadline', due_at=at(12, 5, 55).isoformat(), needs_review=True,
                    )], self.now)
                    store.resolve_proposal(item['id'], 'approve', current=self.now)
                    correction, = store.queue_operations(self.now, direct_calendar=True, synchronization_id=mid)
                    self.assertEqual(correction['alarm_mode'], 'no_window')
                    self.assertEqual(correction['alarm_due_at'], at(12, 5, 55).isoformat())
                    self.apply(store, calendar)
                    if preserve_manual:
                        observed = calendar.read_events({event['id']: {} for event in store.list_events()})
                        observed[summary_eid]['reminders'] = {'useDefault': True}
                    else:
                        observed = None
                    expected = int(not keep_other and not preserve_manual)
                    self.assertEqual(len(store.queue_alarm_summary(self.now, observed=observed)), expected, summary_oid)
                    self.apply(store, calendar, summaries=True)
                    self.assertEqual(len(calendar.read_event(summary_eid)['reminders']['overrides']), 1 - expected)

    def test_correction_keeps_valid_imminent_summary_when_a_new_alarm_cannot_fit(self):
        from app.evaluation_calendar import VirtualCalendar
        from app.evaluation_state import simulated_time
        from test_core import message, proposal

        with self.run.store() as store:
            calendar = VirtualCalendar(store)
            with simulated_time(self.now):
                store.save_message(message())
                store.save_proposals('1', [proposal(
                    start='2031-02-12', all_day=True, temporal_kind='deadline', due_at=at(12, 8).isoformat()
                )], self.now)
                original, = store.queue_operations(self.now, direct_calendar=True)
                self.apply(store, calendar)
                store.queue_alarm_summary(self.now)
                summary, = store.pending_operations(summaries=True)
                self.apply(store, calendar, summaries=True)
            self.now = at(12, 5, 58)
            with simulated_time(self.now):
                store.save_message(message('2'))
                item, = store.save_proposals('2', [proposal(
                    kind='update', event_id=original['planned_event_id'], start='2031-02-12', all_day=True,
                    temporal_kind='deadline', due_at=at(12, 6, 1).isoformat(), needs_review=True,
                )], self.now)
                store.resolve_proposal(item['id'], 'approve', current=self.now)
                correction, = store.queue_operations(self.now, direct_calendar=True)
                self.assertEqual(correction['alarm_mode'], 'summary')
                self.assertEqual(correction['alarm_at'], at(12, 6).isoformat())
                self.apply(store, calendar)
                self.assertEqual(store.queue_alarm_summary(self.now), [])
                self.assertEqual(calendar.read_event(summary['planned_event_id'])['reminders']['overrides'],
                                 [{'method': 'popup', 'minutes': 0}])

    def test_extended_deadline_reenables_owned_summary_without_creating_an_event(self):
        from app.evaluation_calendar import VirtualCalendar
        from app.evaluation_state import simulated_time
        from test_core import message, proposal

        with self.run.store() as store:
            calendar = VirtualCalendar(store)
            with simulated_time(self.now):
                store.save_message(message())
                store.save_proposals('1', [proposal(
                    start='2031-02-12', all_day=True, temporal_kind='deadline', due_at=at(12, 8).isoformat()
                )], self.now)
                original, = store.queue_operations(self.now, direct_calendar=True)
                self.apply(store, calendar)
                store.queue_alarm_summary(self.now)
                summary, = store.pending_operations(summaries=True)
                self.apply(store, calendar, summaries=True)
            eid = summary['planned_event_id']
            for mid, minute, due, enabled in (
                ('2', 10, at(12, 5, 55), False), ('3', 20, at(12, 8), True), ('4', 30, at(12, 5, 55), False),
            ):
                self.now = at(12, 5, minute)
                with self.subTest(due=due), simulated_time(self.now):
                    store.save_message(message(mid))
                    item, = store.save_proposals(mid, [proposal(
                        kind='update', event_id=original['planned_event_id'], start='2031-02-12', all_day=True,
                        temporal_kind='deadline', due_at=due.isoformat(), needs_review=True,
                    )], self.now)
                    store.resolve_proposal(item['id'], 'approve', current=self.now)
                    store.queue_operations(self.now, direct_calendar=True)
                    self.apply(store, calendar)
                    self.assertEqual(len(store.queue_alarm_summary(self.now)), 1)
                    self.apply(store, calendar, summaries=True)
                    self.assertEqual(calendar.read_event(eid)['reminders']['overrides'],
                                     [{'method': 'popup', 'minutes': 0}] if enabled else [])
                    self.assertEqual(len(store.list_events()), 2)
