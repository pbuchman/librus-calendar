"""Owner-only reads and versioned, isolated ratings on a synthetic server."""
import re
import tempfile
import unittest
from pathlib import Path
from datetime import datetime
from fastapi.testclient import TestClient

from app.config import ConfigurationError
from app.evaluation_choices import ChoiceStream
from app.evaluation_compare import Labels
from app.web import create_app
from scripts.ui_fixture import make_demo_app, seed_store

ROOT = '/evaluation'
RESULT = ROOT + '/' + '3'*32


class PanelTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()

    def panel(self, scenario='evaluation'):
        store = seed_store(self.root / (scenario + '.sqlite3'), scenario)
        self.addCleanup(store.close)
        app = make_demo_app(store, scenario=scenario)
        client = TestClient(app, client=('127.0.0.1', 45300), follow_redirects=False)
        self.addCleanup(client.close)
        return store, client

    def test_e15_unavailable_in_normal_app_or_foreign_session_and_no_start(self):
        store, client = self.panel('empty')
        self.assertNotIn('menu-evaluation', client.get('/activity').text)
        self.assertEqual(404, client.get(ROOT).status_code)
        self.assertEqual(404, client.get(RESULT).status_code)
        store, client = self.panel()
        self.assertNotIn('menu-evaluation', client.get('/').text)
        self.assertIn('menu-evaluation', client.get('/activity').text)
        self.assertEqual(403, client.get(RESULT, headers={'tailscale-user-login':'someone'}).status_code)
        self.assertNotIn('name="run"', client.get(ROOT).text)
        self.assertIn('Symulacja', client.get(ROOT).text)
        self.assertEqual(404, client.get(ROOT + '/start').status_code)
        self.assertEqual(404, client.get(RESULT + '/resume').status_code)
        with self.assertRaises(ConfigurationError):
            create_app(store, config=store.config, allow_local=True, evaluation=object())

    def test_e16_no_results_running_and_interrupted_are_read_only(self):
        _, client = self.panel('evaluation-empty')
        self.assertIn('Nie ma jeszcze', client.get(ROOT).text)
        _, client = self.panel()
        for digit, phrase in [('1','W toku'), ('2','Przerwano'), ('4','Brak pełnej historii')]:
            url = ROOT + '/' + digit*32
            result = client.get(url)
            self.assertIn(phrase, result.text)
            self.assertEqual(200, result.status_code)
            self.assertIn('Szczegóły kosztu', result.text)
            self.assertIn('01.03.2030', result.text)
            self.assertIn('szacunek', result.text)
            self.assertIn('no-store', result.headers['cache-control'])
            self.assertEqual(result.text, client.get(url).text)
            if digit == '2':
                self.assertIn('Wznów', result.text)
                self.assertIn('Codex', result.text)
        self.assertIsNone(client.get(RESULT).headers.get('refresh'))

    def test_e16_daily_inspector_preserves_dst_and_never_issues_a_request(self):
        from app.panel import evaluation_hours
        _, client = self.panel()
        self.assertIn('Sprawdź godzinę',client.get(RESULT).text)
        for day in ['2030-03-13','2030-02-28','not-a-date','2030-03-02&day=2030-03-04']:
            self.assertEqual(400,client.get(RESULT+'?day='+day).status_code,day)
        url=RESULT+'?filter=B&day=2030-03-02'
        result=client.get(url)
        self.assertEqual(result.status_code,200)
        self.assertEqual(result.text.count('class="eval-hour"'),24)
        self.assertIn('09:00 CET',result.text)
        self.assertIn('Zapis prognozy',result.text)
        self.assertIn('zbiórka pod zegarem',result.text)
        self.assertIn('0.003075 USD',result.text)
        self.assertIn('Zmiana w kalendarzu',result.text)
        self.assertEqual(result.text,client.get(url).text)
        bare=dict(results={},manifest=dict(versions=[]))
        autumn=evaluation_hours(bare,'2026-10-25')
        self.assertEqual([row['time'] for row in autumn[2:4]],['02:00 CEST','02:00 CET'])
        self.assertEqual(len(autumn),25)
        self.assertEqual(len(evaluation_hours(bare,'2027-03-28')),23)

    def test_e17_filter_exact_source_prediction_before_choice_and_history(self):
        _, client = self.panel()
        listing = client.get(RESULT + '?filter=B')
        self.assertEqual(200, listing.status_code)
        self.assertIn('Odniesienie: PROD', listing.text)
        link = re.search(r'href="(/evaluation/[a-f0-9]+/cases/[a-f0-9]+\?filter=B)"', listing.text)[1]
        detail = client.get(link)
        self.assertIn('Wersja źródła', detail.text)
        self.assertIn('zbiórka pod zegarem', detail.text)
        self.assertNotIn('<script>fikcja</script>', detail.text)
        self.assertLess(detail.text.index('Prognoza przed decyzją'), detail.text.index('Decyzja właściciela'))
        self.assertIn('Historia zmian', detail.text)
        self.assertIn(RESULT + '?filter=B#case-', detail.text)
        self.assertEqual(400, client.get(RESULT + '?filter=other').status_code)
        self.assertEqual(404, client.get(RESULT + '/cases/' + 'f'*64).status_code)

    def test_e18_label_csrf_stale_revision_correction_and_no_active_decision(self):
        store, client = self.panel()
        def counts():
            return [store.db.execute('SELECT count(*) FROM '+table).fetchone()[0]
                    for table in ('proposals','events','operations','activity_facts')]
        initial = counts()
        result = client.get(RESULT)
        url = re.search(r'href="(/evaluation/[a-f0-9]+/cases/[a-f0-9]+)\?', result.text)[1]
        detail = client.get(url)
        token = re.search(r'name="csrf" value="([^"]+)"', detail.text)[1]
        post = url + '/label?filter=all'
        form = dict(csrf=token, expected_revision='0', selection='B')
        headers = {'origin':'http://testserver'}
        self.assertEqual(403, client.post(post, data=form).status_code)
        self.assertEqual(403, client.post(post, data=form | {'csrf':'bad'}, headers=headers).status_code)
        self.assertEqual(400, client.post(post, data=form | {'selection':'URL'}, headers=headers).status_code)
        self.assertEqual(303, client.post(post, data=form, headers=headers).status_code)
        self.assertEqual(409, client.post(post, data=form, headers=headers).status_code)
        self.assertEqual(303, client.post(post, data=form | {'expected_revision':'1','selection':'none'},
                                          headers=headers).status_code)
        labels = Labels(store.evaluation_workspace).history()
        self.assertEqual([x['revision'] for x in labels], [1,2])
        self.assertEqual('B', labels[0]['expected']['selected'])
        self.assertEqual('none', labels[1]['expected']['kind'])
        self.assertIn('Wersja oceny: 2', client.get(url).text)
        self.assertIn('0/1', client.get(RESULT).text)
        self.assertEqual(initial, counts())

    def test_e18_reject_offer_and_proposal_with_optional_reason_only_on_dev(self):
        from datetime import timedelta
        from scripts.agenda_fixture import scenario_time

        _, other = self.panel('audit')
        self.assertNotIn('name="decline_reason"', other.get('/review').text)
        store, client = self.panel()
        now = scenario_time('evaluation')
        text = 'Dobrowolne spotkanie koła filmowego.'
        store.save_message(dict(id='fictional-film-club', text=text, sent_at=now.isoformat()))
        store.save_proposals('fictional-film-club', [
            dict(title='Koło filmowe', start=(now + timedelta(days=1)).isoformat(),
                 activity_scope='extracurricular', needs_review=True, source_quote=text)],
            current=now)
        for index, reason in enumerate(('exception','')):
            form = client.get('/review').text
            choices = re.findall(r'<form [^>]+action="(/(?:api/proposal-groups|proposals)/[^"]+)"[^>]*>(.*?)</form>', form, re.S)
            action, block = next(row for row in choices if row[0].startswith('/api/') == (index==0)
                                 and (index == 0 or store.get_proposal(row[0].split('/')[-1])['kind']=='create'))
            self.assertIn('name="decline_reason"', block)
            fields = dict(re.findall(r'name="(csrf|expected_revision)" value="([^"]+)"', block))
            fields['decision' if index==0 else 'action']='reject'
            fields['decline_reason']=reason
            result = client.post(action, data=fields, headers={'origin':'http://testserver'})
            self.assertEqual(303, result.status_code)
        facts = ChoiceStream(store.db).choices_until(datetime.fromisoformat('2031-01-01T10:00:00+01:00'))
        self.assertEqual(sorted(x['reason'] or '' for x in facts), ['', 'exception'])
        self.assertEqual([], Labels(store.evaluation_workspace).history())

    def test_e15_offline_production_profile_and_bound_private_dev_share_no_routes(self):
        from app.panel import EvaluationPanel
        from types import SimpleNamespace
        from unittest.mock import patch
        from dataclasses import replace
        store, _ = self.panel()
        host = 'calendar.example.invalid'
        owner = 'owner@example.invalid'
        config = replace(store.config, state_path=store.path, allowed_hosts=(host,), tailscale_owner=owner,
                         allow_local=False)
        settings = dict(config=config, trusted_serve=lambda request:True, dev_unix_transport=True)
        headers = {'tailscale-user-login':owner, 'host':host}
        def client(app):
            c = TestClient(app, client=('127.0.0.1',45450), base_url='https://'+host, headers=headers)
            self.addCleanup(c.close)
            return c
        scope = SimpleNamespace(is_dev=True, config=config)
        panel = EvaluationPanel(scope, store.evaluation_workspace)
        with patch('app.web.is_unix_request',return_value=True), patch('app.web.unix_serve_authority',return_value=host):
            prod = create_app(store, **settings)
            self.assertFalse(any(route.path.startswith('/evaluation') for route in prod.routes))
            self.assertEqual(404, client(prod).get(ROOT).status_code)
            self.assertNotIn('menu-evaluation', client(prod).get('/activity').text)
            dev = client(create_app(store, evaluation=panel, **settings))
            with patch('app.evaluation_profiles.live_binding',return_value=object()):
                self.assertEqual(200, dev.get(ROOT).status_code)
                self.assertIn('menu-evaluation', dev.get('/activity').text)
                self.assertEqual(403, dev.get(ROOT, headers={'tailscale-user-login':'other'}).status_code)
            with patch('app.evaluation_profiles.live_binding',side_effect=ConfigurationError('lost')):
                self.assertEqual(404, dev.get(ROOT).status_code)
                self.assertNotIn('menu-evaluation', dev.get('/activity').text)

    def test_e18_manual_rating_clock_and_history_are_private_and_bound_to_existing_source(self):
        store, client = self.panel()
        url = re.search(r'href="(/evaluation/[a-f0-9]+/cases/[a-f0-9]+)\?', client.get(RESULT).text)[1]
        csrf = re.search(r'name="csrf" value="([^"]+)"', client.get(url).text)[1]
        form = dict(csrf=csrf, expected_revision='0', selection='manual', title='Zajęcia w ogrodzie',
                    state='active', start='2030-10-27T02:25', end='2030-10-27T03:30')
        def send(**fields):
            return client.post(url + '/label', data=form | fields, headers={'origin':'http://testserver'})
        self.assertEqual(400, send().status_code)
        self.assertEqual(400, send(start='2030-03-31T02:30').status_code)
        self.assertEqual(303, send(start='2030-10-27T01:15').status_code)
        labels = Labels(store.evaluation_workspace).history()
        self.assertEqual(len(labels),1)
        self.assertEqual(labels[0]['expected']['event']['sources'][0][0], 'demo-school-message-30')
        self.assertEqual(303, send(selection='insufficient_evidence', expected_revision='1').status_code)
        self.assertIn('Za mało dowodów', client.get(url).text)
        self.assertIn('Zwrócony model:', client.get(RESULT).text)

    def test_e19_rated_case_returns_to_next_pending_and_shows_owner_only_disagreement(self):
        _, client = self.panel()
        listing = client.get(RESULT + '?filter=pending').text
        links = re.findall(r'id="comparison-link-([a-f0-9]{64})" href="([^"]+)"',listing)
        key, url = links[0]
        other = links[1][0]
        token = re.search(r'name="csrf" value="([^"]+)"',client.get(url).text)[1]
        rated = client.post(url.split('?')[0]+'/label?filter=pending',
                            data={'selection':'none','expected_revision':'0','csrf':token},
                            headers={'origin':'http://testserver'})
        self.assertEqual(303,rated.status_code)
        after = client.get(rated.headers['location']).text
        self.assertIn('?filter=pending#case-'+other,after)
        self.assertNotIn('?filter=pending#case-'+key,after)
        pending = client.get(RESULT+'?filter=pending').text
        self.assertNotIn('id="case-'+key+'"',pending)
        actual = client.get(RESULT+'?filter=A').text
        self.assertIn('id="case-'+key+'"',actual)
        self.assertIn('Według oceny: Dodatkowy wpis',actual)
        self.assertIn('bez kontekstu sprzed',actual)

    def test_e19_case_links_survive_browser_history_and_all_sections_have_focus_targets(self):
        _, client = self.panel()
        listing = client.get(RESULT + '?filter=B').text
        links = re.findall(r'id="comparison-link-([a-f0-9]{64})" href="([^"]+)"', listing)
        self.assertEqual(len(links), 2)
        self.assertEqual(len(set(links)), 2)
        for key, link in links:
            self.assertTrue(link.endswith('/' + key + '?filter=B'))
            detail = client.get(link).text
            for section in ('source-evidence','forecast','timeline','rating'):
                self.assertIn('href="#' + section + '"', detail)
                self.assertRegex(detail, r'id="' + section + r'"[^>]* tabindex="-1"')
            self.assertIn('?filter=B#case-' + key, detail)
            self.assertGreaterEqual(detail.count('class="eval-column"'), 3)

    def test_e16_exact_gap_bounds_and_unknown_publication_do_not_look_like_empty_days(self):
        _, client = self.panel()
        result = client.get(ROOT + '/' + '4'*32)
        self.assertEqual(200, result.status_code)
        self.assertIn('Brak daty publikacji', result.text)
        self.assertIn('01.03.2030, 00:00', result.text)
        self.assertIn('02.03.2030, 10:27:04', result.text)
        self.assertNotIn('unknown_publication', result.text)
        from app.panel import _gap_time
        self.assertEqual('25.10.2026, 02:27:04.25 CEST', _gap_time('2026-10-25T00:27:04.250000Z'))
        self.assertEqual('25.10.2026, 02:27:04 CET', _gap_time('2026-10-25T01:27:04Z'))

    def test_e16_ordinary_dev_denial_shown_only_for_latest_real_attempt_and_known_code(self):
        import json
        store, client = self.panel()
        def add(i, state, code):
            with store.db:
                store.db.execute("INSERT INTO agenda_plans VALUES (?,?,?,?,?,?,?)",
                    ('demo-'+str(i), 'mock', '{}', json.dumps({'provider_denial':code}), state,
                     f'2030-12-29T1{i}:00:00+00:00', 'analysis_failed'))
        add(1,'failed','planner_project_spend_limit_exceeded')
        add(2,'preview_failed','MUST_NOT_COPY')
        result = client.get(ROOT).text
        self.assertIn('Ostatnia próba planowania w zwykłym DEV', result)
        self.assertIn('limit wydatków projektu', result)
        self.assertNotIn('MUST_NOT_COPY', result)
        self.assertNotIn('Ostatnia próba planowania w zwykłym DEV', client.get(RESULT).text)
        add(3,'failed','MUST_NOT_COPY')
        self.assertNotIn('MUST_NOT_COPY',client.get(ROOT).text)
        add(4,'applied','planner_project_spend_limit_exceeded')
        self.assertNotIn('Ostatnia próba planowania w zwykłym DEV',client.get(ROOT).text)
