from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest import TestCase
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from app.agenda_view import decision_target, read_agenda
from app.core import AppStore, WARSAW
from app.web import create_app
from scripts.ui_fixture import DEMO_CONFIG
from test_review_forms import ProposalInputs


START = datetime(2030, 3, 10, 10, tzinfo=WARSAW)
NOW = START - timedelta(hours=1)


class DecisionExpiryTests(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.store = self.enterContext(closing(AppStore(Path(directory) / 'fiction.sqlite', config=DEMO_CONFIG)))
        self.now = NOW
        self.store.save_message(dict(id='fiction', subject='Próba', text='Próba zespołu w dwóch terminach.'))

    def client(self, store=None):
        sync = Mock(side_effect=AssertionError('Decisions must not send anything to the school.'))
        app = create_app(store or self.store, sync, config=DEMO_CONFIG, demo_mode=True, now=lambda: self.now)
        return self.enterContext(TestClient(app, client=('127.0.0.1', 1234)))

    def proposals(self, *items):
        return self.store.save_proposals('fiction', [
            {**dict(title='Próba zespołu', start=START.isoformat(), activity_scope='extracurricular',
                    source_quote='Próba zespołu w dwóch terminach.'), **item}
            for item in items], self.now)

    def submit(self, client, endpoint, data):
        return client.post(endpoint, data={**data, 'csrf': client.cookies['librus_csrf']},
                           headers={'origin': 'http://testserver'}, follow_redirects=False)

    def test_decision_race_and_expiry(self):
        item, = self.proposals({})
        endpoint = '/proposals/' + item['id']
        other_store = self.enterContext(closing(AppStore(self.store.path, config=DEMO_CONFIG)))
        yes, no = self.client(), self.client(other_store)
        yes_fields = ProposalInputs(endpoint, yes.get('/review').text).fields
        no_fields = ProposalInputs(endpoint, no.get('/review').text).fields
        self.assertTrue(yes_fields)
        self.assertEqual(yes_fields['expected_revision'], no_fields['expected_revision'])

        self.now = START
        at_start = read_agenda(self.store, at=self.now)
        self.assertEqual(at_start['decisions'], [])
        self.assertTrue(at_start['by_action'][item['id']]['ongoing'])
        for client, fields, action in ((yes, yes_fields, 'approve'), (no, no_fields, 'reject')):
            result = self.submit(client, endpoint, {**fields, 'action': action})
            self.assertEqual(result.status_code, 409)
            self.assertNotIn('action="' + endpoint + '"', result.text)
        self.assertEqual(self.store.get_proposal(item['id'])['status'], 'review')
        self.assertEqual(self.store.db.execute('SELECT count(*) FROM decision_intents').fetchone()[0], 0)
        self.assertEqual(self.store.queue_operations(self.now), [])

        self.now = NOW
        with self.store.db:
            self.store.db.execute("UPDATE proposals SET payload=json_set(payload,'$.title','Próba chóru') WHERE id=?",
                                  (item['id'],))
        for client, fields, action in ((yes, yes_fields, 'approve'), (no, no_fields, 'reject')):
            self.assertEqual(self.submit(client, endpoint, {**fields, 'action': action}).status_code, 409)

        yes_fields = ProposalInputs(endpoint, yes.get('/review').text).fields
        no_fields = ProposalInputs(endpoint, no.get('/review').text).fields
        barrier = Barrier(2)

        def choose(client, fields, action):
            barrier.wait(timeout=5)
            return self.submit(client, endpoint, {**fields, 'action': action}).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            success = pool.submit(choose, yes, yes_fields, 'approve')
            decline = pool.submit(choose, no, no_fields, 'reject')
            self.assertEqual(sorted([success.result(), decline.result()]), [303, 409])
        self.assertEqual(self.store.db.execute('SELECT count(*) FROM decision_intents').fetchone()[0], 1)
        self.assertLessEqual(len(self.store.queue_operations(self.now)), 1)
        self.assertNotIn('action="' + endpoint + '"', yes.get('/review').text)
        self.assertEqual(self.submit(no, endpoint, {**no_fields, 'action': 'reject'}).status_code, 409)
        self.assertEqual(self.store.db.execute('SELECT count(*) FROM decision_intents').fetchone()[0], 1)
        self.assertEqual(self.store.db.execute(
            "SELECT count(*) FROM activity_facts WHERE kind='human_decision'").fetchone()[0], 1)
        with closing(AppStore(self.store.path, config=DEMO_CONFIG)) as reopened:
            self.assertEqual(read_agenda(reopened, at=self.now)['decisions'], [])

    def test_time_is_read_under_the_write_reservation(self):
        item, = self.proposals({})

        def clock():
            self.assertTrue(self.store.db.in_transaction)
            return START.isoformat()

        with patch('app.core.utcnow', side_effect=clock):
            with self.assertRaisesRegex(ValueError, 'no current future decision'):
                self.store.resolve_proposal(item['id'], 'ignore')
        self.assertEqual(self.store.get_proposal(item['id'])['status'], 'review')

    def test_edit_cannot_move_a_future_proposal_into_an_ongoing_interval(self):
        item, = self.proposals({})
        endpoint = '/proposals/' + item['id']
        client = self.client()
        fields = ProposalInputs(endpoint, client.get('/review').text).fields
        response = self.submit(client, endpoint, {**fields, 'action': 'approve', 'start_time': '08:00'})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.store.get_proposal(item['id'])['status'], 'review')
        self.assertEqual(self.store.queue_operations(self.now), [])

    def test_cancellation_cutoff_uses_the_owned_target(self):
        later = START + timedelta(days=2)
        snapshot = dict(summary='Próba zespołu', start={'dateTime': START.isoformat()},
                        end={'dateTime': (START + timedelta(hours=1)).isoformat()})
        with self.store.db:
            self.store.db.execute('INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?)',
                                  ('trip', self.store.calendar_id, 'fiction', 'journal-owner', json.dumps(snapshot),
                                   'test-fingerprint', 'test-marker', NOW.isoformat(), 'active'))
        item, = self.proposals(dict(kind='cancel', event_id='trip', start=later.isoformat()))
        endpoint = '/proposals/' + item['id']
        client = self.client()
        fields = ProposalInputs(endpoint, client.get('/review').text).fields
        self.assertTrue(fields['expected_revision'])
        self.now = START
        self.assertNotIn('action="' + endpoint + '"', client.get('/review').text)
        result = self.submit(client, endpoint, {**fields, 'action': 'confirm_cancel'})
        self.assertEqual(result.status_code, 409)
        self.assertEqual(self.store.get_proposal(item['id'])['status'], 'review')

    def test_mixed_group_has_only_future_options(self):
        metadata = dict(alternative_group='one-rehearsal',
                        alternative_group_evidence='Próba zespołu w dwóch terminach.')
        self.proposals(metadata, {**metadata, 'start': (START + timedelta(days=1)).isoformat()})
        group, = self.store.list_proposal_groups(current=self.now)
        first, last = group['members']
        self.now = START
        view = read_agenda(self.store, at=self.now)
        card, = view['decisions']
        self.assertEqual([opt['id'] for opt in card['group']['members']], [last['id']])
        self.assertIsNone(decision_target(view, first['id'], 2))
        self.assertIsNotNone(decision_target(view, last['id'], 2))
        self.assertEqual(len(view['groups'][0]['members']), 2)

        self.now = START + timedelta(days=1)
        view = read_agenda(self.store, at=self.now)
        self.assertEqual(view['decisions'], [])
        self.assertIsNone(decision_target(view, last['id'], 2))
        client = self.client()
        self.assertNotIn('data-offer-id=', client.get('/review').text)
        endpoint = '/api/proposal-groups/' + group['id'] + '/decision'
        for data in ({'decision': 'reject'}, {'decision': 'select', 'proposal_id': last['id']}):
            response = self.submit(client, endpoint, {**data, 'expected_revision': group['revision']})
            self.assertEqual(response.status_code, 409)
        self.assertEqual(self.store.get_proposal_group(group['id'])['status'], 'open')
        self.assertEqual(self.store.db.execute('SELECT count(*) FROM decision_intents').fetchone()[0], 0)
