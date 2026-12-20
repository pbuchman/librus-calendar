"""Public agenda behavior against a real temporary store."""
from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest

from app.agenda_view import case_detail, decision_target, read_agenda
from app.core import AppStore, WARSAW, decision_open
from scripts.ui_fixture import DEMO_NOW, seed_store
from test_agenda import NOW
from test_support import TEST_CONFIG


class AgendaViewTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'demo.sqlite3'
        self.store = AppStore(self.path, config=TEST_CONFIG)
        self.addCleanup(lambda: self.store.close())

    def demo(self):
        self.store.close()
        self.store = seed_store(self.path.with_name('fixture.sqlite3'))

    def view(self, at=NOW):
        before = self.store.db.total_changes
        result = read_agenda(self.store, at=at)
        self.assertEqual(before, self.store.db.total_changes)
        return result

    def event(self, eid, start, end, *, pid=None, state='active', updated=NOW):
        field = 'date' if len(start) == 10 else 'dateTime'
        entry = dict(id=eid, summary='Szkolny termin', start={field: start}, end={field: end})
        with self.store.db:
            self.store.db.execute('INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?)',
                                  (eid, self.store.calendar_id, 'origin', pid or eid,
                                   json.dumps(entry), 'fp', 'test-marker', updated.isoformat(), state))

    def review(self, mid, day='2030-03-07'):
        self.store.save_message(dict(id=mid, subject='Koło muzyczne', text='Próba zespołu.'))
        proposal, = self.store.save_proposals(mid, [dict(kind='create', title='Próba zespołu',
                                                   start=day, all_day=True, needs_review=True)], NOW)
        return proposal['id']

    def test_grouped_is_not_missing(self):
        self.demo()
        view = self.view(DEMO_NOW)
        self.assertEqual(len(view['decisions']), 4)
        group, = self.store.list_proposal_groups(current=DEMO_NOW)
        options = [m['id'] for m in group['members'] if m['eligible']]
        self.assertEqual(len(options), 2)
        targets = [decision_target(view, aid, 2) for aid in options]
        self.assertEqual(targets[0], targets[1])
        self.assertIsNotNone(targets[0])
        pids = [self.review(mid) for mid in ('choir-a', 'choir-b')]
        view = self.view(DEMO_NOW)
        self.assertNotEqual(*[decision_target(view, pid, 2) for pid in pids])
        last = view['decisions'][-1]
        self.assertEqual(decision_target(view, last['action_ids'][0], 2), (4, last['anchor']))
        self.store.resolve_proposal_group(group['id'], 'select', options[0], group['revision'], DEMO_NOW)
        with self.store.db:
            self.store.db.execute("UPDATE proposals SET status='review' WHERE id=?", (options[0],))
        view = self.view(DEMO_NOW)
        self.assertIsNotNone(decision_target(view, options[0], 2))
        self.assertIsNone(decision_target(view, options[1], 2))
        self.assertNotIn(options[1], [entry['id'] for entry in view['upcoming']])

    def test_broken_reference_is_visible(self):
        pid = self.review('unmatched')
        with self.store.db:
            self.store.db.execute('DELETE FROM proposals WHERE id=?', (pid,))
        view = self.view()
        self.assertIsNone(decision_target(view, pid, 10))
        self.assertEqual(case_detail(view, pid)['delivery'], 'missing')
        self.assertIn(pid, [issue['id'] for issue in view['issues']])
        self.assertFalse(self.store.pending_operations())

    def test_earliest_not_in_recent_hundred(self):
        old = self.review('origin', '2030-03-02')
        self.event('nearest', '2030-03-02', '2030-03-03', pid=old)
        new = self.review('correction', '2030-03-08')
        with self.store.db:
            db = self.store.db
            db.execute("UPDATE proposals SET status='superseded' WHERE id=?", (old,))
            db.execute("UPDATE proposals SET payload=json_set(payload,'$.canonical_action_id',?,"
                       "'$.kind','update','$.event_id','nearest') WHERE id=?", (old, new))
            db.execute("DELETE FROM canonical_actions WHERE id=?", (new,))
            db.execute('UPDATE canonical_actions SET proposal_id=? WHERE id=?', (new, old))
        for index in range(101):
            self.event(f'later-{index:03}', '2031-01-01', '2031-01-02', updated=NOW + timedelta(days=1))
        self.assertNotIn('nearest', [e['id'] for e in self.store.list_events()])
        view = self.view()
        self.assertEqual(len(view['upcoming']), 102)
        self.assertEqual(view['upcoming'][0]['event_id'], 'nearest')
        self.assertEqual(view['upcoming'][-1]['event_id'], 'later-100')
        case = case_detail(view, old)
        self.assertEqual(case['current']['start'], '2030-03-02')
        self.assertEqual(case['proposed']['start'], '2030-03-08')
        self.assertIn('start', case['changes'])
        self.assertEqual(len(view['decisions']), 1)
        after_original = self.view(NOW + timedelta(days=4))
        self.assertTrue(case_detail(after_original, old)['past'])
        self.assertIsNotNone(decision_target(after_original, old, 2))
        self.assertIsNone(decision_target(self.view(NOW + timedelta(days=8)), old, 2))

    def test_versioned_sources_both_ways(self):
        self.demo()
        view = self.view(DEMO_NOW)
        trip, = view['by_source']['message:demo-trip']
        self.assertEqual(len(case_detail(view, trip)['sources']), 3)
        for link in case_detail(view, trip)['sources']:
            self.assertIn(trip, view['by_source'][link['id']])
        self.assertEqual(len(view['by_source']['message:demo-training-series']), 2)
        self.store.save_message(dict(id='demo-trip', subject='Inna wersja', text='Nowy tekst'))
        with self.store.db:
            self.store.db.execute("UPDATE sources SET status='retained' WHERE kind='school_event'")
        case = case_detail(self.view(DEMO_NOW), trip)
        old = next(s for s in case['sources'] if s['kind'] == 'message')
        self.assertFalse(old['version_matches'])
        self.assertNotIn('Nowy tekst', str(case['evidence']))
        expired = next(s for s in case['sources'] if s['kind'] == 'school_event')
        self.assertFalse(expired['text'])

    def test_deadline_boundary_and_multiday_exclusive_end(self):
        self.demo()
        at = datetime(2030, 3, 7, 10, 0, tzinfo=WARSAW)
        with self.store.db:
            self.store.db.execute("UPDATE proposals SET payload=json_set(payload,'$.due_at',?) "
                                  "WHERE message_id='demo-consent'", (at.isoformat(),))
        self.event('spans', '2030-03-05', '2030-03-08')
        self.event('ended', '2030-03-05', '2030-03-07')
        self.event('cancelled', '2030-04-01', '2030-04-02', state='cancelled')
        for delta, expected in [(-1, True), (0, True), (1, False)]:
            view = self.view(at + timedelta(seconds=delta))
            ids = [entry['event_id'] for entry in view['upcoming']]
            self.assertEqual(ids[0], 'spans')
            self.assertNotIn('ended', ids)
            self.assertNotIn('cancelled', ids)
            self.assertEqual('demo-event-demo-consent' in ids, expected)
            self.assertIn('ended', [entry['event_id'] for entry in view['past']])

    def test_only_actionable_future_cards(self):
        first = self.review('blank')
        second = self.review('due')
        with self.store.db:
            self.store.db.execute("UPDATE proposals SET payload=json_set(payload,'$.start',null) WHERE id=?", (first,))
        self.assertIsNotNone(decision_target(self.view(), second, 2))
        view = self.view(NOW + timedelta(days=20))
        self.assertEqual([r['id'] for r in view['undated']], [first])
        self.assertTrue(case_detail(view, second)['past'])
        self.assertIn(second, [r['id'] for r in view['past']])
        self.assertIn(first, [r['id'] for r in view['issues']])
        self.assertIsNone(decision_target(view, first, 2))
        self.assertIsNone(decision_target(view, second, 2))
        self.assertEqual(view['decisions'], [])

    def test_decision_cutoffs_follow_proposed_start_and_deadline(self):
        cutoff = datetime(2030, 3, 7, 10, tzinfo=WARSAW)
        timed = dict(start=cutoff.isoformat(), end=(cutoff + timedelta(hours=1)).isoformat(), all_day=False)
        deadline = dict(start='2030-03-07', all_day=True, due_at=cutoff.isoformat())
        all_day = dict(start='2030-03-07', end='2030-03-09', all_day=True)
        for item, boundary in ((timed, cutoff), (deadline, cutoff), (all_day, cutoff.replace(hour=0) + timedelta(days=1))):
            with self.subTest(item=item):
                self.assertTrue(decision_open(item, boundary - timedelta(seconds=1)))
                self.assertFalse(decision_open(item, boundary))
                self.assertFalse(decision_open(dict(item, start=None, due_at=None), boundary))

    def test_message_order_does_not_follow_fetch_clock(self):
        for mid, sent in (('first', '2030-03-02T12:00:00+01:00'), ('last', '2030-03-01T12:00:00+01:00')):
            self.store.save_message(dict(id=mid, sent_at=sent, text='Fikcyjna wiadomość'))
        self.store.save_message(dict(id='last', sent_at=sent, text='Fikcyjna wiadomość'))
        view = self.view()
        self.assertEqual([s['upstream_id'] for s in view['messages']], ['first', 'last'])
        self.assertEqual(view['sources'], view['messages'])

    def test_registered_target_is_not_the_observed_calendar_snapshot(self):
        from test_core import message, proposal
        from test_write_reviews import Calendar
        self.store.save_message(message())
        p, = self.store.save_proposals('1', [proposal(start='2030-03-12', all_day=True)], NOW)
        op, = self.store.queue_operations(NOW)
        self.store.set_writes_paused(False)
        self.assertTrue(self.store.claim_operation(op['operation_id'], expected_operation=op))
        self.assertEqual(self.view()['by_action'][p['id']]['delivery'], 'unknown')
        result = Calendar().execute(op)
        self.assertEqual(result['status'], 'review')
        self.store.record_result(op['operation_id'], result)
        case = self.view()['by_action'][p['id']]
        self.assertEqual(case['delivery'], 'conflict')
        self.assertEqual(case['current']['title'], 'Tytuł rodzica')
        self.assertNotEqual(case['proposed']['title'], case['current']['title'])
        self.assertIn('title', case['changes'])

    def test_earlier_decision_remains_history_for_a_new_proposal(self):
        old = self.review('original')
        self.store.resolve_proposal(old, 'ignore')
        new = self.review('replacement')
        with self.store.db as db:
            db.execute("UPDATE proposals SET payload=json_set(payload,'$.canonical_action_id',?) WHERE id=?",
                       (old, new))
            db.execute('DELETE FROM canonical_actions WHERE id=?', (new,))
            db.execute("UPDATE canonical_actions SET proposal_id=?,status='review' WHERE id=?", (new, old))
        view = self.view()
        case = view['by_action'][old]
        self.assertEqual(case['decision'], 'ignore')
        self.assertEqual(case['history'][0]['decision'], 'ignore')
        self.assertEqual(case['history'][0]['sources'][0]['id'], 'message:original')
        self.assertIsNone(case['current'])
        self.assertEqual(case['delivery'], 'review')
        self.assertEqual(view['by_source']['message:replacement'], [old])
        self.assertEqual(view['by_source']['message:original'], [old])

    def test_expired_option_and_cancelled_entry_are_never_upcoming(self):
        self.demo()
        group, = self.store.list_proposal_groups(current=DEMO_NOW)
        old = group['members'][0]
        view = self.view(DEMO_NOW)
        self.assertEqual(view['by_action'][old['id']]['delivery'], 'ignored')
        self.assertIn(old['id'], [case['id'] for case in view['past']])
        self.assertIsNone(decision_target(view, old['id'], 5))
