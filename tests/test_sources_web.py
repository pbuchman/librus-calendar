"""Read-only source navigation remains private, escaped and separate from decisions."""
import re
import unittest

from test_web import FakeStore
from test_support import TEST_CONFIG, calendar_comparison_rows
from app.web import create_app
from app.source_preview import SOURCE_PREVIEW_PLANNER_VERSION
from fastapi.testclient import TestClient


class SourceStore(FakeStore):
    def __init__(self):
        super().__init__()
        self.items = [dict(id=f's{i}', kind='announcement' if i % 2 else 'school_event',
            title=f'Źródło {i}', sender='Nauczyciel demo', text='<script>private</script>',
            published_at='2030-03-06T09:00:00+01:00', metadata={'attachment_count': 1},
            content_hash='current-hash', status='analyzed', outcome='linked', reason='Powiązano ten sam obowiązek.', action_ids=['a1']) for i in range(102)]
    def collection_gap_history(self):
        return {'open': [], 'recovered': []}

    def list_sources(self, limit=100, offset=0, kind=None, status=None):
        rows = [i for i in self.items if (kind is None or i['kind'] == kind) and (status is None or i['status'] == status)]
        return rows[offset:offset+limit]
    def get_source(self, key):
        return next((i for i in self.items if i['id'] == key), None)
    def get_action(self, key):
        if key == 'a2':
            return dict(id='a2',proposal_id='p2',status='applied',payload={'title':'Istniejące spotkanie','confidence':'high','activity_scope':'school','start':'2030-03-08T10:00:00+01:00'},source_links=[],decision={'proposal':{'user_approved':True}},event_ids=['event-demo'])
        if key != 'a1': return None
        return dict(id='a1', proposal_id='p1', status='review', payload={'title':'Wspólne działanie','confidence':'high','optional':True},
            source_links=[{'source_id':'s0','source_quote':'Literalny cytat','relation':'origin'},
                          {'source_id':'s1','source_quote':'Drugi cytat','relation':'enriched'}], decision={'action':'reject'},event_ids=[])
    def list_source_previews(self, limit=100, offset=0, status=None):
        planned={'id':'virtual-demo','payload':{'title':'Fikcyjny podgląd','confidence':'low','activity_scope':'school','optional':True},'decision':None}
        linked=self.get_action('a2')
        rejected=self.get_action('a1')
        changed={**linked,'payload':{**linked['payload'],'start':'2030-03-09T11:00:00+01:00'}}
        outcomes=[{'action_id':'virtual-demo','outcome':'added','reason':'Nowe planowane działanie','action':planned},
                  {'action_id':'a2','outcome':'linked','reason':'Ten sam obowiązek','action':linked},
                  {'action_id':'a1','outcome':'ignored','reason':'Zachowano wcześniejsze odrzucenie','action':rejected},
                  {'action_id':'a2','outcome':'review','reason':'Nowy termin wymaga sprawdzenia','action':changed}]
        return [dict(id='preview',source_id='s1',source_hash='current-hash',status='ready',planner_version=SOURCE_PREVIEW_PLANNER_VERSION,outcomes=outcomes,
            proposals=[dict(title='Nieaktualny wynik ekstrakcji')])][offset:offset+limit]

    def latest_agenda_plan(self, preview=False):
        if not preview:
            return None
        return dict(id='whole-plan',status='preview',created_at='2030-03-06T10:00:00+01:00',error_code=None,
                    metadata={'source_collection_at':'2030-03-05T10:00:00+01:00'},
                    payload={'decision_reason':'Jeden plan <script>plan</script>', 'items':[
                        {'operation':'create','action_id':None,'action':{'title':'Fikcyjny podgląd','start':'2030-03-11','optional':True},
                         'reason':'Nowa czynność <script>private</script>','sources':[{'source_id':'s0'},{'source_id':'s1'}]},
                        {'operation':'update','action_id':'a2','action':{'title':'Istniejące spotkanie','start':'2030-03-09T11:00:00+01:00'},
                         'reason':'Nowy termin wymaga sprawdzenia','sources':[{'source_id':'s1'}]}]})
    def agenda_status(self):
        return {'engine':'simple-agenda','latest_plan':None,'latest_preview':{'status':'preview'}}


class SourcesWebTests(unittest.TestCase):
    def setUp(self):
        self.store = SourceStore()
        self.app = create_app(self.store, lambda:None, config=TEST_CONFIG, owner='owner@example.test',hosts={'home.test:8445'})
        self.client = TestClient(self.app,base_url='https://home.test:8445',client=('127.0.0.1',1234))
        self.client.headers['Tailscale-User-Login']='owner@example.test'
    def test_missing_time_shows_its_last_confirmed_range_as_historical(self):
        self.store.items[0]['metadata']['last_confirmed'] = {'event_range': {
            'value': ['2031-02-04T10:00:00+01:00','2031-02-04T11:00:00+01:00'],
            'observed_at': '2031-02-02T10:00:00+01:00'}}
        page = self.client.get('/sources/s0').text
        self.assertIn('Ostatnie potwierdzone godziny', page)
        self.assertIn('Obecny odczyt nie potwierdził tych godzin', page)

    def test_partial_coverage_and_scoped_recovery_are_visible(self):
        from test_agenda_web import Markup

        status = self.store.status()
        status['collection'] = {'open': 1, 'coverage': {'school_event': {
            'complete': 9, 'partial': 1, 'skipped': 0, 'list_complete': False}}}
        self.store.status = lambda: status
        observed = dict(kind='school_event', source_id='s0', code='calendar_detail_markup_invalid',
                        fields=['time'], attempts=5, blocking=True, alerting=True,
                        first_at='2031-02-04T05:00:00+00:00', last_at='2031-02-04T09:00:00+00:00')
        self.store.collection_gap_history = lambda: {
            'open': [observed], 'recovered': [dict(observed, recovered_at='2031-02-05T05:00:00+00:00')]}
        page = self.client.get('/sources').text
        for visible in ('Pełne: 9', 'Częściowe: 1', 'Liczba pozostałych pozycji nieznana',
                        'Liczba prób: 5', 'Otwórz źródło', 'Ostatnio odzyskane', 'calendar_detail_markup_invalid'):
            self.assertIn(visible, page)
        links = [a.get('id') for a in Markup(page).attrs('href') if a['href'] == '/sources/s0']
        self.assertEqual(len(links), 2)
        self.assertTrue(all(links))
        self.assertNotEqual(links[0], links[1])

    def test_source_pagination_and_filters_are_bounded(self):
        result = self.client.get('/api/sources?limit=100').json()
        self.assertEqual(len(result['items']),100)
        self.assertEqual(result['next_offset'],100)
        result = self.client.get('/api/sources?limit=100&offset=100').json()
        self.assertEqual(len(result['items']),2)
        self.assertIsNone(result['next_offset'])
        self.assertTrue(all(i['kind']=='school_event' for i in self.client.get('/api/sources?kind=school_calendar').json()['items']))
        for query in ('limit=0','limit=101','offset=-1','kind=secret'):
            self.assertIn(self.client.get('/api/sources?'+query).status_code,(400,422))
    def test_source_detail_and_action_show_provenance_without_new_decision_path(self):
        page = self.client.get('/sources/s1')
        self.assertEqual(page.status_code,200)
        self.assertIn('&lt;script&gt;private',page.text)
        self.assertIn('Powiązano ten sam obowiązek.',page.text)
        self.assertNotIn('Podgląd gotowy',page.text)
        self.assertIn('Załącznik nieanalizowany',page.text)
        self.assertIn('/actions/a1',page.text)
        action = self.client.get('/actions/a1')
        self.assertIn('Wszystkie źródła działania',action.text)
        self.assertIn('Opcjonalne przypomnienie',action.text)
        self.assertIn('Literalny cytat',action.text)
        self.assertIn('Pewność: wysoka',action.text)
        self.assertIn('Źródło pierwotne',action.text)
        self.assertIn('Zachowana decyzja rodzica: odrzucono',action.text)
        self.assertIn('/sources/s0',action.text)
        self.assertIn('/sources/s1',action.text)
        self.assertNotIn('action="/proposals/',action.text)
        self.assertEqual(len(self.client.get('/api/actions/a1').json()['sources']),2)
        self.assertEqual(self.client.get('/actions/absent').status_code,404)
    def test_preview_has_no_activation_or_approval_control(self):
        page = self.client.get('/preview')
        self.assertEqual(page.status_code,200)
        self.assertIn('Podgląd — bez zapisu do kalendarza',page.text)
        self.assertIn('Fikcyjny podgląd',page.text)
        self.assertIn('Opcjonalne przypomnienie',page.text)
        self.assertNotIn('Zatwierdź termin',page.text)
        self.assertNotIn('<form',page.text)
        self.assertIn('nie potwierdza obecnej aktualności',page.text)
        self.assertIn('05.03.2030, 10:00',page.text)
        self.assertIn('Proponowana zmiana wobec obecnego działania',page.text)
        self.assertIn('09.03.2030, 11:00',page.text)
        self.assertIn('/actions/a2',page.text)
        self.assertIn('/sources/s0',page.text)
        self.assertIn('/sources/s1',page.text)
        self.assertIn('&lt;script&gt;plan',page.text)
        self.assertNotIn('<script>',page.text)
        self.assertEqual(self.store.decisions,[])
        history=self.client.get('/api/source-previews').json()
        self.assertTrue(history['historical'])
        self.assertEqual(history['engine'],'legacy-source-planner')
        self.assertEqual(self.client.get('/api/agenda').json()['engine'],'simple-agenda')

    def test_legacy_preview_does_not_override_current_source_failure(self):
        self.store.items[1].update(status='failed',outcome='analysis_incomplete',reason='Current failure')
        page=self.client.get('/sources/s1').text
        self.assertIn('Analiza niepełna',page)
        self.assertIn('Current failure',page)
        self.assertNotIn('Podgląd gotowy',page)

    def test_failed_whole_agenda_preview_hides_older_success(self):
        original=self.store.latest_agenda_plan
        self.store.latest_agenda_plan=lambda **kw:{**original(**kw),'status':'preview_failed','error_code':'agenda_context_overflow'}
        page=self.client.get('/preview').text
        self.assertIn('agenda_context_overflow',page)
        self.assertIn('Wcześniejszy wynik nie jest bieżącym podglądem',page)
        self.assertNotIn('Fikcyjny podgląd',page)

    def test_unknown_presentation_values_are_not_exposed_as_internal_enums(self):
        original=self.store.get_action
        def unknown_action(key):
            action=original(key)
            if action and key == 'a1':
                action['payload']['confidence']='internal_confidence'
                action['status']='internal_status'
                action['source_links'][0]['relation']='internal_relation'
                action['decision']={'action':'internal_decision'}
            return action
        self.store.get_action=unknown_action
        page=self.client.get('/actions/a1')
        self.assertEqual(page.status_code,200)
        self.assertIn('Pewność: nieznana',page.text)
        self.assertIn('Powiązanie źródłowe',page.text)
        self.assertIn('Zachowana decyzja rodzica: zapisana',page.text)
        self.assertNotIn('internal_',page.text)

    def test_changed_offer_membership_has_no_standalone_approval(self):
        proposal=self.store.list_proposals()[0]
        proposal.update(kind='create',blocked_by_offer_group='original-group',alternative_group='new-option')
        self.store.list_proposals=lambda **kwargs:[proposal]
        self.store.list_proposal_groups=lambda **kw:[dict(id='original-group', status='rejected',
            message_id='original-offer-message', members=[], selected_proposal_id=None, stale=False)]
        page=self.client.get('/review')
        self.assertEqual(page.status_code,200)
        self.assertIn('Nie można zatwierdzić jej osobno',page.text)
        self.assertIn('/messages/original-offer-message',page.text)
        self.assertNotIn('value="approve"',page.text)
        self.assertIn('value="reject"',page.text)
        proposal.pop('blocked_by_offer_group')
        orphan=self.client.get('/review')
        self.assertEqual(orphan.status_code,200)
        self.assertNotIn('value="approve"',orphan.text)

    def test_agenda_review_shows_all_sources_and_cached_existing_to_proposed_values(self):
        original=self.store.get_action
        def proposed_action(key):
            item=original(key)
            if item and key == 'a1':
                item['payload']={'title':'Proponowany tytuł <script>unsafe</script>','start':'2030-03-09T11:00:00+01:00'}
            return item
        self.store.get_action=proposed_action
        proposal=dict(id='review-update',message_id='m1',canonical_action_id='a1',event_id='existing-event',
                      kind='update',title='Proponowany tytuł <script>unsafe</script>',status='review',
                      review_reason='Nowy termin wymaga zgody.',source_quote='Pierwszy cytat',
                      start='2030-03-09T11:00:00+01:00',end='2030-03-09T12:00:00+01:00',all_day=False,
                      agenda_sources=[{'source_id':'s2'}])
        self.store.list_proposals=lambda **kwargs:[proposal]
        self.store.list_events=lambda:[{'id':'existing-event','snapshot':{'summary':'Zatwierdzony tytuł',
            'start':{'dateTime':'2030-03-08T10:00:00+01:00'},'end':{'dateTime':'2030-03-08T11:00:00+01:00'}}}]
        page=self.client.get('/review').text
        self.assertIn('/actions/a1',page)
        for sid in ('s0','s1','s2'):
            self.assertIn('/sources/'+sid,page)
        def assert_closed_snapshot_after_changes(html):
            snapshot = re.search(r'(<details\b[^>]*class="calendar-snapshot"[^>]*>)(.*?)</details>', html, re.DOTALL)
            self.assertIsNotNone(snapshot)
            self.assertNotRegex(snapshot[1], r'\sopen(?=[\s=>])')
            self.assertIn('class="comparison-records"', snapshot[2])
            self.assertEqual(html.count('class="comparison-records"'), 1)
            comparisons = html.index('<dl class="comparison-values">')
            self.assertLess(html.index('</dl>', comparisons), snapshot.start())
            self.assertLess(snapshot.end(), html.index('class="decision-form"'))

        updated = dict(calendar_comparison_rows(page))
        self.assertEqual(updated['Tytuł'], 'Zatwierdzony tytuł → Proponowany tytuł <script>unsafe</script>')
        self.assertEqual(updated['Początek'], '08.03.2030, 10:00 → 09.03.2030, 11:00')
        assert_closed_snapshot_after_changes(page)
        self.assertIn('ostatnim zapisanym odczytem kalendarza',page)
        self.assertNotIn('<script>',page)
        self.assertIn('value="approve"',page)
        self.assertIn('name="csrf"',page)
        detail = self.client.get('/actions/a1').text
        self.assertIn('class="comparison-records"', detail)
        self.assertNotIn('class="calendar-snapshot"', detail)
        proposal['kind']='cancel'
        cancel=self.client.get('/review').text
        self.assertIn('Obecny zapis → po potwierdzeniu odwołania',cancel)
        cancelled = dict(calendar_comparison_rows(cancel))
        self.assertEqual(cancelled['Tytuł'], 'Zatwierdzony tytuł → brak')
        self.assertEqual(cancelled['Początek'], '08.03.2030, 10:00 → brak')
        assert_closed_snapshot_after_changes(cancel)
        self.assertIn('value="confirm_cancel"',cancel)
        self.assertNotIn('value="approve"',cancel)
        self.store.list_events=lambda:[]
        missing=self.client.get('/review').text
        self.assertNotIn('value="confirm_cancel"',missing)
        self.assertNotIn('class="calendar-snapshot"', missing)
        self.assertIn('id="issues"',missing)
        detail=self.client.get('/actions/a1').text
        self.assertIn('Brak zapisanego stanu wpisu do porównania',detail)
        self.assertEqual(calendar_comparison_rows(detail), [])

    def test_new_endpoints_require_owner(self):
        self.client.headers.pop('Tailscale-User-Login')
        for path in ('/sources','/preview','/api/sources','/api/actions/a1','/api/source-previews','/api/agenda'):
            self.assertEqual(self.client.get(path).status_code,403)

if __name__ == '__main__': unittest.main()
