"""Decision forms use exact revisions, local civil times and the normal store transaction."""
from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.core import AppStore
from app.web import create_app
from test_agenda_web import Markup
from test_core import NOW, message, proposal
from test_review_forms import ProposalInputs
from test_support import TEST_CONFIG


class ReviewSubmissionTests(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.store = self.enterContext(closing(AppStore(Path(directory) / 'fixture.sqlite3', config=TEST_CONFIG)))
        self.client = self.enterContext(TestClient(
            create_app(self.store, lambda: None, allow_local=True, config=TEST_CONFIG, now=lambda: NOW),
            client=('127.0.0.1', 1234)))

    def prepare(self, mid='1', **fields):
        self.store.save_message(message(mid))
        item, = self.store.save_proposals(mid, [proposal(needs_review=True, **fields)], NOW)
        self.pid = item['id']
        self.path = '/proposals/' + self.pid
        self.page = self.client.get('/review').text
        self.data = ProposalInputs(self.path, self.page).fields
        self.assertTrue(self.data.get('csrf'))
        return item

    def post(self, action='approve', origin='http://testserver', **changes):
        return self.client.post(self.path, data={**self.data, 'action': action, **changes},
                                headers={'origin': origin}, follow_redirects=False)

    def counts(self):
        return [self.store.db.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0]
                for table in ('decision_intents', 'preference_examples', 'operations')]

    def test_missing_start_is_a_data_issue_without_a_decision(self):
        from app.review_form import revision_for

        self.store.save_message(message('1'))
        item, = self.store.save_proposals('1', [proposal(needs_review=True, start=None)], NOW)
        self.pid = item['id']
        self.path = '/proposals/' + self.pid
        page = self.client.get('/review').text
        self.assertNotIn('action="' + self.path + '"', page)
        self.assertIn('id="issues"', page)
        self.data = dict(csrf=self.client.cookies['librus_csrf'],
                         expected_revision=revision_for(self.store.review_snapshot(self.pid)))
        self.assertEqual(self.post(action='reject').status_code, 409)
        self.assertEqual(self.counts(), [0, 0, 0])
        self.assertEqual(self.store.get_proposal(self.pid)['status'], 'review')

    def test_validation_return_contains_only_public_field_keys_and_a_stable_anchor(self):
        self.prepare(end='2030-11-10T11:30:00+01:00')
        original = Markup(self.page)
        self.assertFalse(original.attrs('data-review-offset'))
        anchor, = [a['id'] for a in original.attrs('data-proposal-id')]
        self.assertRegex(anchor, r'^decision-proposal-[a-f0-9]{24}$')
        # The queue determines the page, even when a previously open form
        # came from a different offset. The attempted values stay on the 422.
        result = self.post(title='Tytuł roboczy', offset='100', start='', start_time='po południu')
        self.assertEqual(result.status_code, 422)
        script, = Markup(result.text).attrs('data-review-offset')
        self.assertEqual(script['data-review-offset'], '0')
        self.assertEqual(json.loads(script['data-validation']), {
            'id': anchor, 'fields': {'start': 'MISSING_DAY', 'start_time': 'TIME_FORMAT'}})
        self.assertIn('value="Tytuł roboczy"', result.text)
        self.assertNotIn('Tytuł roboczy', self.client.get('/review').text)
        self.assertEqual(self.counts(), [0, 0, 0])
        self.assertEqual(self.store.get_proposal(self.pid)['status'], 'review')

    def test_exact_time_and_invalid_range(self):
        self.prepare(end='2030-11-10T11:30:00+01:00')
        for invalid in (dict(title='   '), dict(title='Ż' * 301), dict(start='2030-02-31'),
                        dict(start=''), dict(start='2030-11-11'), dict(end_time='07:30'),
                        dict(start='2030-03-31', start_time='02:15'),
                        dict(start='2030-10-27', start_time='02:30'),
                        dict(start_time='45:10'), dict(start_time='07:05+02:00'),
                        dict(title=['jeden', 'dwa']), dict(end_time=['10:10', '10:20'])):
            with self.subTest(invalid=invalid):
                response = self.post(**{'title': 'Żółta łódź', **invalid})
                self.assertEqual(response.status_code, 422)
                self.assertIn('aria-invalid="true"', response.text)
                if 'title' not in invalid:
                    self.assertIn('value="Żółta łódź"', response.text)
        self.assertEqual(self.counts(), [0, 0, 0])
        title = 'Ż' * 300
        self.assertEqual(self.post(start_time='08:45', end_time='10:30', title=title).status_code, 303)
        p = self.store.get_proposal(self.pid)
        self.assertEqual(p['start'], '2030-11-10T08:45:00+01:00')
        self.assertEqual(p['end'], '2030-11-10T10:30:00+01:00')
        self.assertEqual(p['title'], '[Librus] ' + title)
        op, = self.store.queue_operations(NOW)
        self.assertEqual(op['event']['summary'], p['title'])

    def test_all_day_end_is_inclusive_only_on_the_form(self):
        self.prepare(start='2030-12-31', end='2031-01-02', all_day=True)
        self.assertEqual(self.data['end'], '2031-01-01')
        self.assertEqual(self.post(end='2030-12-30').status_code, 422)
        self.assertEqual(self.post(end='2031-01-02').status_code, 303)
        self.assertEqual(self.store.get_proposal(self.pid)['end'], '2031-01-03')
        op, = self.store.queue_operations(NOW)
        self.assertEqual(op['event']['end'], {'date': '2031-01-03'})

    def test_old_form_cannot_approve_new_revision(self):
        self.prepare()
        self.assertEqual(self.post().status_code, 303)
        counts = self.counts()
        self.assertEqual(counts[0], 1)
        replay = self.post()
        self.assertEqual(replay.status_code, 409)
        self.assertIn('Aktualny stan', replay.text)
        self.prepare('2')
        self.store.save_message(message('2', text='Nowe miejsce i godzina'))
        self.assertEqual(self.post().status_code, 409)
        self.assertEqual(self.counts(), counts)
        self.assertEqual(self.store.db.execute(
            "SELECT COUNT(*) FROM activity_facts WHERE kind='human_decision'").fetchone()[0], 1)

    def test_change_between_validation_and_write_is_seen_inside_transaction(self):
        self.prepare()
        commit = self.store.resolve_proposal

        def concurrent_change(*args, **kwargs):
            with self.store.db as db:
                db.execute("UPDATE sources SET deleted=1 WHERE kind='message'")
            return commit(*args, **kwargs)

        with patch.object(self.store, 'resolve_proposal', side_effect=concurrent_change):
            self.assertEqual(self.post().status_code, 409)
        self.assertEqual(self.counts(), [0, 0, 0])
        self.assertEqual(self.store.get_proposal(self.pid)['status'], 'review')

    def test_revision_cannot_move_to_a_different_action(self):
        self.prepare()
        with self.store.db as db:
            db.execute("UPDATE canonical_actions SET proposal_id='other' WHERE id=?", (self.pid,))
        self.assertEqual(self.post(action='reject').status_code, 409)
        self.assertEqual(self.counts(), [0, 0, 0])

    def test_revision_origin_csrf_and_unique_action_are_required(self):
        self.prepare()
        self.assertEqual(self.post(origin='http://invalid.test').status_code, 403)
        self.assertEqual(self.post(csrf='invalid').status_code, 403)
        self.assertEqual(self.post(action=['approve', 'reject']).status_code, 400)
        self.assertEqual(self.post(expected_revision=['one', 'two']).status_code, 400)
        self.data.pop('expected_revision', None)
        self.assertEqual(self.post().status_code, 400)
        self.assertEqual(self.counts(), [0, 0, 0])

    def test_past_approval_does_not_record_a_silent_dismissal(self):
        self.prepare(start='2030-11-10', all_day=True)
        self.assertEqual(self.post(start='2025-12-31', end='2025-12-31').status_code, 422)
        self.assertEqual(self.counts(), [0, 0, 0])

    def test_secondary_evidence_change_blocks_whole_offer(self):
        from app.agenda import assemble_agenda_snapshot, materialize_plan
        from test_agenda import LEARNER, action, item, plan
        self.store.ingest_sources({'learner': LEARNER, 'sources': [
            dict(kind=kind, upstream_id=kind, learner_id=LEARNER['id'], title='Próba chóru',
                 sender='Szkoła', published_at=NOW.isoformat(), text='Terminy do wyboru.', metadata={})
            for kind in ('announcement', 'school_event')]}, NOW)
        snapshot = assemble_agenda_snapshot(self.store, {}, current=NOW, owner_email=TEST_CONFIG.calendar_owner)
        options = [item(snapshot, 'review', review_change='create', new_offer_key='dates',
                        action=dict(action(), temporal_kind='event', start=day, activity_scope='extracurricular'))
                   for day in ('2030-03-12', '2030-03-13')]
        materialize_plan(self.store, snapshot, plan(snapshot, options), {}, current=NOW)
        group, = self.store.list_proposal_groups(current=NOW)
        self.assertFalse(group['stale'])
        self.client.get('/review')
        with self.store.db as db:
            db.execute("UPDATE sources SET deleted=1 WHERE id<>?", (group['message_id'],))
        data = dict(csrf=self.client.cookies['librus_csrf'], decision='select',
                    proposal_id=group['members'][0]['id'], expected_revision=group['revision'])
        response = self.client.post('/api/proposal-groups/' + group['id'] + '/decision',
                                    data=data, headers={'origin': 'http://testserver'}, follow_redirects=False)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.counts(), [0, 0, 0])
        self.assertEqual(self.store.get_proposal_group(group['id'], current=NOW)['status'], 'open')
