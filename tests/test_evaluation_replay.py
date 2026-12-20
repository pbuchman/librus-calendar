"""Chronological replay on a fictional school with external networking disabled."""
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.core import WARSAW, digest
from app.evaluation_calendar import VirtualCalendar
from app.evaluation_choices import _choice_fact
from app.evaluation_history import Archive
from app.evaluation_replay import replay, UncertainDispatch
from app.evaluation_state import Workspace, create_run, simulated_time
from app.planner import PlannerIdentity, PlannerOutput
from test_agenda import item, action
from test_evaluation_history import LEARNER, source

START = datetime(2030, 3, 6, tzinfo=WARSAW)
END = START + timedelta(days=2)


def wire_plan(snapshot, tasks):
    """Use ordinary factual outputs in the provider's wire shape."""
    items = []
    for task in tasks:
        body = {key: task[key] for key in ('operation', 'action_id', 'reason', 'day_evidence')}
        body['sources'] = [ref['source_id'] for ref in task['sources']]
        action = task['action']
        body['action'] = ({key: action[key] for key in ('title', 'description', 'start', 'end', 'all_day',
                          'temporal_kind', 'due_at', 'optional')} | {'school_cancelled': False}) if action else None
        items.append(body)
    return {'decision_reason': 'Wspólny plan agendy.', 'items': items}


class Fiction:
    policy_fingerprint = 'fiction'

    def __init__(self, choose=lambda s: [item(s)], model='demo'):
        self.identity = PlannerIdentity('fixture', 'local', model, 'high', 'v1', 'v1', 'v1')
        self.choose = choose
        self.calls = []
        self.projection = self

    def __call__(self, snapshot):
        self.snapshot = deepcopy(snapshot)
        return snapshot, lambda p: p

    def wire_hash(self, request):
        return digest(asdict(request))

    def plan(self, request):
        self.calls.append((self.snapshot, request.prompt))
        tasks = self.choose(self.snapshot)
        return PlannerOutput(wire_plan(self.snapshot, tasks), self.wire_hash(request), len(request.prompt), 1, 23, 12, 0.1)


class ReplayTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        self.ws = Workspace(home / 'history', home / 'live' / 'app.sqlite3')
        self.archive = Archive(self.ws, learner=LEARNER)
        blocked = patch('socket.socket.connect', side_effect=AssertionError('no network'))
        blocked.start()
        self.addCleanup(blocked.stop)

    def put(self, hour, text='Szkolna próba', kind='announcement', **options):
        instant = START + timedelta(hours=hour)
        self.archive.capture_version(source(kind, text=text, published_at=START.isoformat(),
                                            original_proven=False, **options), instant)

    def play(self, model=None, manifest=None, profile='A'):
        model, manifest = model or Fiction(), manifest or self.archive.freeze(START, END)
        run = create_run(self.ws, manifest, profile)
        result = replay(run, manifest, model, VirtualCalendar, simulated_time)
        self.assertEqual(result['status'], 'complete')
        return run, model

    def rows(self, run, kind):
        with run.transaction(readonly=True) as db:
            return [json.loads(r[0]) for r in db.execute(
                "SELECT result FROM steps WHERE kind=? ORDER BY instant,id", (kind,))]

    def history(self, run):
        with run.owner(), run.store() as store:
            return VirtualCalendar(store).history()

    def test_e05_future_source_rating_and_reference_never_enter_earlier_input(self):
        self.put(0.5)
        first, engine = self.play()
        self.assertEqual(first.read()['ticks'], 48)
        self.assertEqual(len(engine.calls), 1)
        self.put(25.5, 'JUTRO')
        manifest = self.archive.freeze(START, END, reference_id='PROD_IGNORED')
        second, other = self.play(Fiction(lambda s: [item(s, 'ignore', action=None)]), manifest)
        self.assertEqual(engine.calls[0][1], other.calls[0][1])
        self.assertNotIn('JUTRO', other.calls[0][1])
        self.assertNotIn('PROD_IGNORED', str(other.calls))
        self.assertEqual(len(other.calls), 2)
        self.assertEqual(len(self.history(first)), 1)
        self.assertEqual(self.history(second), [])

    def test_e06_two_sources_one_state_date_update_and_rejected_change(self):
        self.put(0.25)
        self.put(0.75, kind='school_event')
        self.put(1.25, 'Zmiana daty')
        self.put(2.25, 'Odwołanie')
        self.put(3.25)
        def select(s):
            if not s['agenda']:
                return [item(s)]
            aid = s['agenda'][0]['id']
            if any(row['text'] == 'Zmiana daty' for row in s['sources']):
                return [item(s, 'update', action_id=aid, action=dict(action(), start='2030-03-14'))]
            if any(row['text'] == 'Odwołanie' for row in s['sources']):
                return [item(s, 'review', review_change='update', action_id=aid, action=None)]
            return [item(s, 'ignore', action=None)]
        first, model = self.play(Fiction(select))
        self.assertEqual(len(model.calls[0][0]['sources']), 2)
        self.assertEqual(len(model.calls), 4)
        history = self.history(first)
        self.assertEqual([x['action'] for x in history], ['create', 'update'])
        self.assertEqual(len({x['event_id'] for x in history}), 1)
        self.assertEqual(history[-1]['snapshot']['start']['date'], '2030-03-14')
        self.assertEqual(len(self.rows(first, 'hour')), 48)
        with first.owner(), first.store() as store:
            row = store.db.execute("SELECT * FROM proposals WHERE status='review'").fetchone()
            fact = _choice_fact(row, store._proposal(row), 'ignore',
                                (START + timedelta(minutes=217)).isoformat())
        repeated, engine = self.play(Fiction(select), self.archive.freeze(START, END, choices=[fact]))
        self.assertEqual(self.rows(repeated, 'choice')[0]['effect'], 'applied')
        self.assertEqual([x['action'] for x in self.history(repeated)], ['create', 'update'])
        self.assertEqual(len(engine.calls), 4)

    def test_e07_before_answer_match_new_ids_manual_time_and_missing_revision(self):
        self.put(0.5)
        task = dict(action(), all_day=False, temporal_kind='event', start='2030-03-12T16:00:00+01:00',
                    end='2030-03-12T17:00:00+01:00')
        def choose(s):
            if s['agenda']:
                return [item(s, 'link', action_id=s['agenda'][0]['id'], action=None)]
            return [item(s, 'review', review_change='create', action=task)]
        first, _ = self.play(Fiction(choose))
        with first.owner(), first.store() as store:
            row = store.db.execute('SELECT * FROM proposals').fetchone()
            edited = dict(store._proposal(row), start='2030-03-12T17:30:00+01:00',
                          end='2030-03-12T18:30:00+01:00')
            historic = dict(row, id='historical-id')
            choice = _choice_fact(historic, edited, 'approve', (START+timedelta(minutes=88)).isoformat())
        unknown = dict(choice, key=digest('unknown'), verified=False, stamp=(START+timedelta(minutes=95)).isoformat())
        manifest = self.archive.freeze(START, END, choices=[choice, unknown])
        run, model = self.play(Fiction(choose, 'alternative'), manifest, 'B')
        self.assertNotIn('17:30', model.calls[0][1])
        self.assertTrue(all('preferences' not in snapshot for snapshot, _ in model.calls))
        forecasts = self.rows(run, 'prediction')
        self.assertEqual([f['status'] for f in forecasts], ['matched', 'missing_revision'])
        self.assertEqual(forecasts[0]['recommendation'], 'review')
        self.assertNotIn('17:30', str(forecasts[0]))
        self.assertEqual(self.rows(run, 'choice')[0]['effect'], 'applied')
        self.assertIn('17:30', self.history(run)[0]['snapshot']['start']['dateTime'])

    def test_e07_no_omission_before_replayed_source_but_missing_output_afterwards(self):
        self.put(0.5)
        first, _ = self.play(Fiction(lambda s: [item(s, 'review', review_change='create')]))
        with first.owner(), first.store() as store:
            row = store.db.execute("SELECT * FROM proposals").fetchone()
            proposal = store._proposal(row)
        from app.evaluation_compare import _preferences
        for offset, expected_status, omissions in ((45, 'source_unavailable', 0), (89, 'missing', 1)):
            choice = _choice_fact(row, proposal, 'approve', (START+timedelta(minutes=offset)).isoformat())
            frozen = self.archive.freeze(START, END, choices=[choice])
            empty, _ = self.play(Fiction(lambda s: [item(s, 'ignore', action=None)]), frozen)
            prediction, = self.rows(empty, 'prediction')
            self.assertEqual(prediction['status'], expected_status)
            score = _preferences([dict(choice, **prediction)])
            self.assertEqual(score['omissions']['count'], omissions)
            self.assertEqual(score['coverage']['denominator'], 1)

    def test_near_match_keeps_the_unmatched_review_unmodified(self):
        self.put(0.5)
        def review(snapshot, title):
            return [item(snapshot, 'review', review_change='create', action=dict(action(), title=title))]
        older, _ = self.play(Fiction(lambda snapshot: review(snapshot, 'Przynieść papier')))
        with older.owner(), older.store() as store:
            row = store.db.execute('SELECT * FROM proposals').fetchone()
            fact = _choice_fact(row, store._proposal(row), 'ignore', (START+timedelta(minutes=88)).isoformat())
        manifest = self.archive.freeze(START, END, choices=[fact])
        run, _ = self.play(Fiction(lambda snapshot: review(snapshot, '🎒 Przynieść papier')), manifest)
        self.assertEqual(self.rows(run, 'prediction')[0]['status'], 'missing')
        self.assertEqual(self.rows(run, 'choice')[0]['effect'], 'not_applied')
        with run.owner(), run.store() as store:
            proposal, = store.list_proposals()
            self.assertEqual(proposal['status'], 'review')
            self.assertFalse(proposal['user_rejected'])
        self.assertEqual(self.history(run), [])

    def test_e11_interruption_after_confirmation_reuses_answer_once(self):
        self.put(0.5)
        m = self.archive.freeze(START, END)
        run, model = create_run(self.ws, m, 'A'), Fiction()
        with patch('app.agenda.materialize_plan', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                replay(run, m, model, VirtualCalendar, simulated_time)
        # no send until the first observed source
        if not model.calls:
            from app.agenda import materialize_plan
            def fault(*args, **kwargs):
                if model.calls:
                    raise KeyboardInterrupt
                return materialize_plan(*args, **kwargs)
            with patch('app.agenda.materialize_plan', side_effect=fault):
                with self.assertRaises(KeyboardInterrupt):
                    replay(run, m, model, VirtualCalendar, simulated_time)
        self.assertEqual(run.read()['status'], 'interrupted')
        self.assertEqual(len(model.calls), 1)
        for _ in range(2):
            replay(run, m, model, VirtualCalendar, simulated_time)
        self.assertEqual(len(model.calls), 1)
        self.assertEqual(len(self.history(run)), 1)
        self.assertTrue(self.rows(run, 'model')[0]['reused'])

    def test_e11_interruption_unknown_dispatch_is_not_replayed(self):
        self.put(0.5)
        m = self.archive.freeze(START, END)
        run = create_run(self.ws, m, 'A')
        def dropped(_):
            raise TimeoutError('synthetic')
        model = Fiction(dropped)
        for _ in range(2):
            with self.assertRaises(UncertainDispatch):
                replay(run, m, model, VirtualCalendar, simulated_time)
        self.assertEqual(len(model.calls), 1)
        self.assertEqual(run.read()['status'], 'uncertain')

    def test_e07_decision_tie_does_not_disclose_answer_or_guess_order(self):
        self.put(0.5)
        tie = dict(actor='human', verified=True, key=digest('tie'),
                   stamp=(START+timedelta(hours=1)).isoformat(), decision='ignore')
        run, engine = self.play(Fiction(), self.archive.freeze(START, END, choices=[tie]))
        self.assertEqual(self.rows(run, 'prediction')[0]['status'], 'uncertain_order')
        self.assertEqual(self.rows(run, 'choice')[0]['effect'], 'not_applied')
        self.assertNotIn('preferences', engine.calls[0][0])

    def test_e11_interrupted_virtual_write_recovers_receipt_without_second_calendar_or_model(self):
        self.put(0.5)
        dataset = self.archive.freeze(START, END)
        run, model = create_run(self.ws, dataset, 'A'), Fiction()
        with patch('app.core.AppStore.record_result', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                replay(run, dataset, model)
        self.assertEqual(len(self.history(run)), 1)
        replay(run, dataset, model)
        self.assertEqual(len(model.calls), 1)
        self.assertEqual(len(self.history(run)), 1)
        self.assertEqual(run.read()['ticks'], 48)

    def test_e05_wall_clock_and_labels_do_not_affect_replay_or_last_decision(self):
        self.put(0.5)
        def select(s):
            return [item(s, 'review', review_change='create')]
        run, model = self.play(Fiction(select))
        with run.owner(), run.store() as store:
            row = store.db.execute("SELECT * FROM proposals").fetchone()
            fact = _choice_fact(row, store._proposal(row), 'ignore', (END - timedelta(seconds=1)).isoformat())
        dataset = self.archive.freeze(START, END, choices=[fact])
        class ChangedDate(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2044, 12, 31, tzinfo=tz)
        with patch('app.core.datetime', ChangedDate), patch('app.agenda.datetime', ChangedDate):
            new, trial = self.play(Fiction(select), dataset)
        self.assertEqual(model.calls[0][1], trial.calls[0][1])
        self.assertEqual(len(trial.calls), 1)
        self.assertEqual(self.rows(new, 'choice')[0]['effect'], 'applied')
        with new.owner(), new.store() as store:
            self.assertTrue(store.get_proposal(fact['id'])['user_rejected'])

    def test_interruption_after_historical_choice_does_not_repeat_the_click(self):
        from app.evaluation_replay import _save

        self.put(0.5)
        def review(snapshot):
            return [item(snapshot, 'review', review_change='create')]
        older, _ = self.play(Fiction(review))
        with older.owner(), older.store() as store:
            row = store.db.execute('SELECT * FROM proposals').fetchone()
            fact = _choice_fact(row, store._proposal(row), 'ignore', (END-timedelta(seconds=1)).isoformat())
        manifest = self.archive.freeze(START, END, choices=[fact])
        run, model = create_run(self.ws, manifest, 'A'), Fiction(review)

        def interrupted(db, key, stamp, kind, value, **kw):
            if kind == 'choice':
                raise KeyboardInterrupt
            return _save(db, key, stamp, kind, value, **kw)

        with patch('app.evaluation_replay._save', side_effect=interrupted), self.assertRaises(KeyboardInterrupt):
            replay(run, manifest, model)
        self.assertEqual(run.read()['status'], 'interrupted')
        self.assertEqual(self.rows(run, 'choice'), [])
        self.assertEqual(replay(run, manifest, model)['status'], 'complete')
        self.assertEqual(self.rows(run, 'choice')[0]['effect'], 'applied')
        with run.owner(), run.store() as store:
            self.assertEqual(store.db.execute("SELECT count(*) FROM activity_facts WHERE kind='human_decision'").fetchone()[0], 1)
        self.assertEqual(len(model.calls), 1)

    def test_e11_interruption_after_claim_before_local_calendar(self):
        self.put(0.5)
        dataset = self.archive.freeze(START, END)
        run, model = create_run(self.ws, dataset, 'A'), Fiction()
        with patch.object(VirtualCalendar, 'execute', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                replay(run, dataset, model)
        self.assertEqual(len(self.history(run)), 0)
        replay(run, dataset, model)
        self.assertEqual(len(model.calls), 1)
        self.assertEqual(len(self.history(run)), 1)
