"""Grouped offers remain complete and their decisions use the protected endpoint."""
import unittest
from copy import deepcopy
from fastapi.testclient import TestClient
from test_support import TEST_CONFIG
from test_web import FakeStore
from test_review_forms import ProposalInputs
from app.web import create_app


class OfferStore(FakeStore):
    def __init__(self):
        super().__init__()
        self.group = dict(id='offer1', message_id='m1', status='open', revision=1, stale=False, created_at='2026-10-08T08:00:00+00:00',
                          selected_proposal_id=None, source_evidence='Wybierz jeden termin', members=[
            dict(id=f'option{index}', message_id='m1', title='Szkolenie demo', status='review',
                 start=f'2030-03-{day}T10:00:00+01:00', end=f'2030-03-{day}T12:00:00+01:00',
                 all_day=False, description=f'Sala {index}', source_quote='Wybierz jeden termin',
                 eligible=index != 0, ineligible_reason='past' if index == 0 else '')
            for index, day in enumerate(('05', '09', '12'))])
    def status(self):
        return {**super().status(), 'proposals_review': 1 + sum(item['status'] == 'review' for item in self.group['members'])}
    def list_proposal_groups(self, **kwargs):
        return [deepcopy(self.group)]
    def get_proposal(self, key):
        return next((item for item in self.group['members'] if item['id'] == key), None) or super().get_proposal(key)
    def get_proposal_group(self, key, **kwargs):
        return deepcopy(self.group) if key == 'offer1' else None
    def get_proposal_group_for_proposal(self, key, **kwargs):
        return deepcopy(self.group) if any(item['id'] == key for item in self.group['members']) else None
    def resolve_proposal_group(self, key, decision, proposal_id=None, expected_revision=None, **kwargs):
        if key != self.group['id'] or expected_revision != self.group['revision'] or self.group['status'] != 'open':
            raise ValueError('Changed group')
        if decision == 'select':
            option = next((item for item in self.group['members'] if item['id'] == proposal_id), None)
            if not option or not option['eligible']:
                raise ValueError('Unavailable option')
            for item in self.group['members']:
                item['status'] = 'ignored'
            self.group.update(status='selected', selected_proposal_id=proposal_id)
            option['status'] = 'pending'
        else:
            self.group['status'] = 'rejected'
            for item in self.group['members']:
                item['status'] = 'ignored'


class OfferWebTests(unittest.TestCase):
    def setUp(self):
        self.store = OfferStore()
        self.client = TestClient(create_app(self.store, lambda: None, config=TEST_CONFIG, allow_local=True),
                                 base_url='http://testserver', client=('127.0.0.1', 1234))
    def submit(self, data, **kwargs):
        self.client.get('/')
        return self.client.post('/api/proposal-groups/offer1/decision',
                                data={'csrf': self.client.cookies['librus_csrf'], 'expected_revision': '1', **data},
                                headers={'origin': 'http://testserver'}, follow_redirects=False, **kwargs)
    def test_groups_are_complete_independent_of_legacy_proposal_limit_and_no_default(self):
        noise = [dict(id=f'noise{i}', message_id='m1', title='Other', status='ignored') for i in range(100)]
        standalone = self.store.list_proposals()
        self.store.list_proposals = lambda limit=100, **kwargs: (noise + standalone)[:limit]
        page = self.client.get('/review').text
        self.assertEqual(page.count('data-offer-id='), 1)
        self.assertEqual(page.count('type="radio"'), 2)
        self.assertNotRegex(page, r'type="radio"[^>]+checked')
        self.assertNotIn('value="option0"', page)
        self.assertNotIn('Termin minął', page)
        self.assertIn('Sala 2', page)
        self.assertIn('<span class="app-nav-count" aria-hidden="true">2</span>', page)
        self.assertIn('<span class="visually-hidden">do podjęcia 2</span>', page)
        self.assertIn('action="/proposals/p1"', page)
        self.assertEqual(len(self.client.get('/api/proposals').json()), 100)
        self.assertEqual(len(self.client.get('/api/proposal-groups').json()[0]['members']), 3)
        self.assertIn('data-offer-id=', self.client.get('/messages/m1').text)
    def test_selection_is_required_past_is_rejected_and_selection_closes_other_options(self):
        self.assertEqual(self.submit({'decision':'select'}).status_code, 400)
        self.assertEqual(self.submit({'decision':'select','proposal_id':'option0'}).status_code, 409)
        self.assertEqual(self.submit({'decision':'select','proposal_id':'option1'}).status_code, 303)
        self.assertEqual(self.submit({'decision':'select','proposal_id':'option1'}).status_code, 409)
        self.assertNotIn('data-offer-id=', self.client.get('/review').text)
        page = self.client.get('/messages/m1').text
        self.assertIn('Wybrano termin', page)
        self.assertIn('Niewybrany — zamknięty', page)
        self.assertIn('Czeka na zapis', page)
        self.assertNotIn('type="radio"', page)
        self.assertNotIn('Dodaj wybrany termin', page)
    def test_selected_term_requiring_review_is_visible_and_actionable_beyond_legacy_limit(self):
        self.assertEqual(self.submit({'decision':'select','proposal_id':'option1'}).status_code, 303)
        self.store.group['members'][1]['status'] = 'review'
        self.store.list_proposals = lambda **kwargs: [dict(id=f'noise{i}', message_id='m1', title='Other', status='ignored') for i in range(100)]
        status = self.store.status()
        self.store.status = lambda: {**status, 'proposals_review': 1}
        page = self.client.get('/review').text
        self.assertIn('<span class="app-nav-count" aria-hidden="true">1</span>', page)
        self.assertIn('<span class="visually-hidden">do podjęcia 1</span>', page)
        self.assertIn('Wybrany termin wymaga sprawdzenia', page)
        self.assertIn('action="/proposals/option1"', page)
        self.assertNotIn('action="/proposals/option0"', page)
        self.assertNotIn('action="/proposals/option2"', page)
        self.assertNotIn('Brak otwartych decyzji', page)
        self.assertNotIn('type="radio"', page)
        token = self.client.cookies['librus_csrf']
        fields = ProposalInputs('/proposals/option1', page).fields
        result = self.client.post('/proposals/option1', data={**fields, 'csrf':token, 'action':'approve'},
                                  headers={'origin':'http://testserver'}, follow_redirects=False)
        self.assertEqual(result.status_code, 303)
        key, action, changes = self.store.decisions[0]
        self.assertEqual((key, action), ('option1', 'approve'))
        self.assertEqual(changes['start'], self.store.group['members'][1]['start'])

    def test_selected_pending_term_remains_closed_and_absent_from_review(self):
        self.assertEqual(self.submit({'decision':'select','proposal_id':'option1'}).status_code, 303)
        self.store.list_proposals = lambda **kwargs: []
        status = self.store.status()
        self.store.status = lambda: {**status, 'proposals_review': 0}
        page = self.client.get('/review').text
        decision_nav = page.split('id="menu-review"', 1)[1].split('</a>', 1)[0]
        self.assertIn('<span class="app-nav-label">Decyzje</span>', decision_nav)
        self.assertNotIn('class="app-nav-count"', decision_nav)
        self.assertNotIn('do podjęcia', decision_nav)
        self.assertIn('Brak otwartych decyzji', page)
        self.assertNotIn('action="/proposals/option1"', page)
        self.assertNotIn('Wybrany termin wymaga sprawdzenia', page)

    def test_ambiguous_replacement_has_explanation_and_reject_but_no_approval(self):
        replacement = dict(id='replacement', message_id='m1', kind='create', title='Nowa propozycja',
                           status='review', start='2030-03-09T10:00:00+01:00', end=None,
                           description='Sala C', source_quote='Wybierz jeden termin', review_reason='',
                           blocked_by_group_decision='old-offer')
        self.store.list_proposals = lambda **kwargs: [replacement]
        self.store.list_proposal_groups = lambda **kwargs: []
        page = self.client.get('/review').text
        self.assertIn('wymaga ręcznego sprawdzenia po wcześniejszej decyzji', page)
        self.assertIn('Sala C', page)
        self.assertIn('09.03.2030, 10:00', page)
        self.assertNotIn('value="approve"', page)
        self.assertNotIn('name="edit_dates"', page)
        self.assertIn('>Nie, pomiń</button>', page)
        token = self.client.cookies['librus_csrf']
        fields = ProposalInputs('/proposals/replacement', page).fields
        result = self.client.post('/proposals/replacement', data={**fields, 'csrf':token, 'action':'reject'},
                                  headers={'origin':'http://testserver'}, follow_redirects=False)
        self.assertEqual(result.status_code, 303)
        self.assertEqual(self.store.decisions, [('replacement', 'ignore', {})])

    def test_reject_whole_offer_requires_no_selection_and_returns_to_message(self):
        result = self.submit({'decision':'reject','return_to':'message'})
        self.assertEqual(result.status_code, 303)
        self.assertEqual(result.headers['location'], '/messages/m1?notice=resolved')
        page = self.client.get('/messages/m1').text
        self.assertIn('Odrzucono całą ofertę', page)
        self.assertNotIn('type="radio"', page)
    def test_group_decision_requires_origin_csrf_and_current_revision(self):
        endpoint = '/api/proposal-groups/offer1/decision'
        self.assertEqual(self.client.post(endpoint, data={'decision':'reject'}).status_code, 403)
        self.client.get('/')
        data = {'decision':'reject', 'csrf':self.client.cookies['librus_csrf'], 'expected_revision':'1'}
        self.assertEqual(self.client.post(endpoint,data=data,headers={'origin':'http://evil.test'}).status_code, 403)
        self.assertEqual(self.submit({'decision':'reject','expected_revision':'0'}).status_code, 409)
        self.assertEqual(self.submit({'decision':['select', 'reject']}).status_code, 400)
        self.assertEqual(self.submit({'decision':'select','proposal_id':['option1','option2']}).status_code, 400)
        self.assertEqual(self.submit({'decision':'reject','expected_revision':'bad'}).status_code, 400)
        self.assertEqual(self.store.group['status'], 'open')
    def test_no_eligible_dates_preserves_source_history_without_offer_card(self):
        for member in self.store.group['members']:
            member.update(eligible=False, ineligible_reason='past')
        page = self.client.get('/review').text
        self.assertNotIn('data-offer-id=', page)
        self.assertNotIn('>Odrzuć całą ofertę</button>', page)
        self.assertIn('Termin minął', self.client.get('/messages/m1').text)
        self.assertEqual(self.submit({'decision':'reject'}).status_code, 409)

    def test_stale_group_form_shows_saved_selection_and_link_to_complete_offer(self):
        self.assertEqual(self.submit({'decision':'select', 'proposal_id':'option1'}).status_code, 303)
        retry = self.submit({'decision':'select', 'proposal_id':'option2'})
        self.assertEqual(retry.status_code, 409)
        self.assertIn('Wybrano termin', retry.text)
        self.assertIn('09.03.2030, 10:00', retry.text)
        self.assertIn('href="/messages/m1#detail">Sprawdź aktualny stan oferty', retry.text)
        self.assertEqual(self.store.group['selected_proposal_id'], 'option1')

    def test_stale_rejected_offer_does_not_invite_a_second_choice(self):
        self.assertEqual(self.submit({'decision':'reject'}).status_code, 303)
        retry = self.submit({'decision':'select', 'proposal_id':'option1'})
        self.assertEqual(retry.status_code, 409)
        self.assertIn('Odrzucono całą ofertę', retry.text)
        self.assertNotIn('type="radio"', retry.text)
        self.assertIsNone(self.store.group['selected_proposal_id'])

    def test_offer_buttons_are_named_for_their_specific_card(self):
        review = self.client.get('/review').text
        self.assertIn('aria-label="Dodaj wybrany termin, Szkolenie demo, pozycja ', review)
        self.assertIn('aria-label="Odrzuć całą ofertę, Szkolenie demo, pozycja ', review)

    def test_stale_offer_has_no_decision_controls(self):
        self.store.group['stale'] = True
        page = self.client.get('/review').text
        self.assertNotIn('Dodaj wybrany termin', page)
        self.assertNotIn('>Odrzuć całą ofertę</button>', page)
        self.assertIn('wymaga ponownej analizy', page)


if __name__ == '__main__':
    unittest.main()


class OfferClockWebTests(unittest.TestCase):
    def test_eligibility_decision_and_redirect_use_application_clock(self):
        from pathlib import Path
        import tempfile
        from app.core import AppStore
        from test_offer_groups import MESSAGE, NOW, option

        with tempfile.TemporaryDirectory() as temp:
            store = AppStore(Path(temp) / 'fixture.sqlite3', config=TEST_CONFIG)
            self.addCleanup(store.close)
            store.save_message(MESSAGE)
            store.save_proposals(MESSAGE['id'], [option(), option('2030-03-12T16:00:00+01:00')], NOW)
            group, = store.list_proposal_groups(current=NOW)
            application = create_app(store, lambda: None, config=TEST_CONFIG, now=lambda: NOW)
            origin = 'https://' + TEST_CONFIG.allowed_hosts[0]
            with TestClient(application, base_url=origin, client=('127.0.0.1', 1234),
                            headers={'Tailscale-User-Login': TEST_CONFIG.tailscale_owner}) as client:
                case, = client.get('/api/proposal-groups').json()
                self.assertTrue(all(option['eligible'] for option in case['members']))
                review = client.get('/review').text
                self.assertNotIn('Termin minął', review)
                chosen = case['members'][0]['id']
                response = client.post('/api/proposal-groups/' + group['id'] + '/decision',
                    data={'csrf': client.cookies['__Host-librus_csrf'], 'decision': 'select',
                          'proposal_id': chosen, 'expected_revision': str(group['revision']), 'return_to': 'message'},
                    headers={'origin': origin}, follow_redirects=False)
                self.assertEqual(response.status_code, 303)
                self.assertIn('/messages/' + MESSAGE['id'], response.headers['location'])
                self.assertEqual(store.get_proposal_group(group['id'], current=NOW)['selected_proposal_id'], chosen)
