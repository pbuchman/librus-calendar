"""The public demo must remain deterministic and isolated from real accounts."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from scripts.ui_fixture import CALENDAR_EVENTS, DEMO_LABEL, DEMO_NOW, make_demo_app, seed_store
from scripts.render_demo import calendar_illustration


class DemoTests(unittest.TestCase):
    def test_fixture_never_loads_home_config_or_initializes_real_clients(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict('os.environ', {'LIBRUS_CONFIG_FILE': '/missing/private-config.json',
                                          'LIBRUS_CALENDAR_ID': 'must-not-use@example.test'}), \
                 patch('pathlib.Path.home', side_effect=AssertionError('Home access forbidden')), \
                 patch('app.config.load_config', side_effect=AssertionError('Config discovery forbidden')), \
                 patch('legacy_codex_runtime.CodexRuntime', side_effect=AssertionError('No runtime allowed')), \
                 patch('app.librus_client.LibrusClient', side_effect=AssertionError('No Librus allowed')), \
                 patch('requests.sessions.Session.request', side_effect=AssertionError('No external requests')):
                store = seed_store(Path(directory)/'state.sqlite3')
                try:
                    client = TestClient(make_demo_app(store), client=('127.0.0.1', 50000))
                    page = client.get('/')
                    self.assertEqual(page.status_code, 200)
                    self.assertIn(DEMO_LABEL, page.text)
                    self.assertIn('calendar@example.test', page.text)
                    self.assertIn('06.03.2030, 11:00', page.text)
                    self.assertNotIn('must-not-use', page.text)
                    self.assertEqual(store.status()['events'], len(CALENDAR_EVENTS))
                    self.assertGreaterEqual(store.status()['proposals_review'], 3)
                    csrf = client.cookies.get('librus_csrf')
                    result = client.post('/sync', data={'csrf': csrf}, headers={'origin': 'http://testserver'})
                    self.assertEqual(result.status_code, 200)
                    self.assertIn('Zlecono sprawdzenie', result.text)
                    self.assertEqual(len(store.list_events()), 3)
                finally:
                    store.close()

    def test_synthetic_snapshots_repeat_and_unapproved_activity_is_absent(self):
        with tempfile.TemporaryDirectory() as one, tempfile.TemporaryDirectory() as two:
            first, second = seed_store(Path(one)/'state.sqlite3'), seed_store(Path(two)/'state.sqlite3')
            try:
                self.assertEqual(first.list_messages(), second.list_messages())
                self.assertEqual(first.list_proposals(), second.list_proposals())
                self.assertEqual(first.list_events(), second.list_events())
                self.assertEqual(first.status(), second.status())
                for event in first.list_events():
                    self.assertNotEqual(event['message_id'], 'demo-robotics')
                    self.assertIn('Synchronizacja rozpoczęta: 06.03.2030 10:15:00', event['snapshot']['description'])
                extra = next(p for p in first.list_proposals() if p['message_id'] == 'demo-robotics')
                self.assertEqual(extra['status'], 'review')
                self.assertFalse(extra['user_approved'])
            finally:
                first.close()
                second.close()

    def test_alternative_offer_is_one_card_and_recurring_series_stays_independent(self):
        with tempfile.TemporaryDirectory() as directory:
            store = seed_store(Path(directory)/'state.sqlite3')
            try:
                groups = store.list_proposal_groups(current=DEMO_NOW)
                self.assertEqual(len(groups), 1)
                self.assertEqual(groups[0]['message_id'], 'demo-training-choice')
                self.assertEqual(len(groups[0]['members']), 3)
                self.assertEqual(sum(member['eligible'] for member in groups[0]['members']), 2)
                client = TestClient(make_demo_app(store), client=('127.0.0.1', 50000))
                page = client.get('/review').text
                self.assertEqual(page.count('data-offer-id='), 1)
                self.assertEqual(page.count('type="radio"'), 2)
                self.assertNotIn('type="radio" name="proposal_id" checked', page)
                self.assertNotIn('Termin minął', page)
                self.assertIn('Sala C', page)
                self.assertIn('Przykładowa 8', page)
                series = [item for item in store.list_proposals() if item['message_id'] == 'demo-training-series']
                self.assertEqual(len(series), 2)
                self.assertTrue(all('/proposals/' + item['id'] in page for item in series))
                history = client.get('/messages/demo-training-choice').text
                self.assertIn('data-offer-id=', history)
                self.assertIn('Termin minął', history)
            finally:
                store.close()

    def test_source_demo_shows_all_outcomes_and_is_read_only(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch('requests.sessions.Session.request',side_effect=AssertionError('No external requests')):
                store=seed_store(Path(directory)/'state.sqlite3')
                try:
                    client=TestClient(make_demo_app(store),client=('127.0.0.1',50000))
                    sources=client.get('/sources')
                    self.assertEqual(sources.status_code,200)
                    for label in ('Dodano','Powiązano','Uzupełniono','Do sprawdzenia','Pominięto','Analiza niepełna','Załącznik nieanalizowany'):
                        self.assertIn(label,sources.text)
                    preview=client.get('/preview').text
                    self.assertIn('Opcjonalne przypomnienie',preview)
                    self.assertIn('Powiązano',preview)
                    self.assertIn('Pominięto',preview)
                    self.assertIn('Zachowano wcześniejsze odrzucenie',preview)
                    self.assertNotIn('/actions/demo-virtual-optional',preview)
                    self.assertNotIn('<form',preview)
                    self.assertEqual(client.get('/api/agenda').json()['preview']['status'],'preview')
                    self.assertIn('Ostatnie pobranie źródeł',preview)
                    self.assertNotIn('Proponowana zmiana wobec obecnego działania',preview)
                    item=next(i for i in store.list_sources() if i['outcome']=='linked')
                    self.assertEqual(client.get('/sources/'+item['id']).status_code,200)
                    action=client.get('/actions/'+item['action_ids'][0])
                    self.assertEqual(action.status_code,200)
                    self.assertIn('Wszystkie źródła działania',action.text)
                    self.assertEqual(len(store.list_events()),len(CALENDAR_EVENTS))
                finally: store.close()

    def test_calendar_is_explicit_illustration_from_same_fixture(self):
        illustration = calendar_illustration()
        self.assertIn(DEMO_LABEL, illustration)
        self.assertIn('Not an app calendar feature or a Google Calendar screenshot.', illustration)
        for event in CALENDAR_EVENTS:
            self.assertIn(event['title'], illustration)
        self.assertNotIn('[Librus] Dodatkowe warsztaty robotyki', illustration)
        self.assertEqual(DEMO_NOW.year, 2030)


class AcceptanceDemoTests(unittest.TestCase):
    def fixture(self, scenario):
        from contextlib import closing
        directory = self.enterContext(tempfile.TemporaryDirectory())
        store = self.enterContext(closing(seed_store(Path(directory) / 'temporary.sqlite3', scenario=scenario)))
        app = make_demo_app(store, scenario=scenario)
        client = self.enterContext(TestClient(app, client=('127.0.0.1', 50000)))
        self.assertEqual(client.get('/').status_code, 200)
        return store, client

    def post(self, client, path, **values):
        return client.post(path, data={'csrf': client.cookies['librus_csrf'], **values},
                           headers={'origin': 'http://testserver'}, follow_redirects=False)

    def test_fixture_is_offline_and_repeatable(self):
        from app.agenda_view import read_agenda
        blocked = []
        for target in ('app.config.load_config', 'app.web.load_config', 'pathlib.Path.home',
                       'legacy_codex_runtime.CodexRuntime', 'app.librus_client.LibrusClient',
                       'app.google_calendar.GoogleCalendarReader', 'app.google_calendar.GoogleCalendarWriter',
                       'requests.sessions.Session.request'):
            blocked.append(self.enterContext(patch(target, side_effect=AssertionError(target))))
        snapshots = []
        for _ in range(2):
            store, client = self.fixture('audit')
            from scripts.agenda_fixture import scenario_time
            view = read_agenda(store, at=scenario_time('audit'))
            source_counts = [sum(s['kind'] == k for s in view['sources'])
                             for k in ('message', 'announcement', 'school_event', 'substitution')]
            self.assertEqual(source_counts, [15, 14, 13, 10])
            self.assertEqual(len(store.list_sources()), 52)
            self.assertIn('Treść niedostępna.', client.get('/messages/audit-9').text)
            self.assertEqual(len(view['decisions']), 3)
            self.assertEqual(len(view['positions']), 4)
            self.assertEqual(len(view['undated']), 1)
            self.assertEqual(view['issues'], view['undated'])
            self.assertEqual(len(store.list_events()), 6)
            self.assertTrue({'confirmed', 'pending', 'conflict', 'unknown', 'offer', 'review'} <=
                            {item['delivery'] for item in view['upcoming']})
            self.assertTrue(any(len(item['sources']) == 3 for item in view['upcoming']))
            self.assertTrue(any(len(s['action_ids']) == 2 for s in view['messages']))
            self.assertTrue(any(item['automatic'] for item in view['upcoming']))
            self.assertEqual(client.get('/sources?offset=50').text.count('data-source-row='), 2)
            snapshots.append([(c['id'], c['start'], c['delivery']) for c in view['upcoming']])
        self.assertEqual(*snapshots)
        self.assertEqual([call for target in blocked for call in target.mock_calls], [])

    def test_renderer_refuses_an_occupied_port_before_starting_a_server_or_browser(self):
        import socket
        from scripts.render_demo import main
        with socket.create_server(('127.0.0.1', 0)) as listener, tempfile.TemporaryDirectory() as directory:
            port = listener.getsockname()[1]
            with patch('sys.argv', ['render_demo.py', '--port', str(port), '--output', directory,
                                    '--qa-output', directory]), patch('subprocess.Popen') as child:
                with self.assertRaisesRegex(RuntimeError, 'port'):
                    main()
                child.assert_not_called()

    def test_demo_clock_writes_utc_in_the_normal_store_format(self):
        from datetime import timezone, timedelta
        from scripts.agenda_fixture import scenario_time
        _, client = self.fixture('audit')
        stamp = scenario_time('audit').astimezone(timezone.utc)
        self.assertEqual(client.app.state.demo_time(), stamp.isoformat())
        self.assertEqual(self.post(client, '/sync').status_code, 303)
        self.assertEqual(client.app.state.demo_time(), (stamp + timedelta(seconds=1)).isoformat())

    def test_rejecting_selected_option_after_conflict_keeps_offer_closed(self):
        from scripts.agenda_fixture import scenario_time
        from test_review_forms import ProposalInputs

        store, client = self.fixture('failure')
        now = scenario_time('failure')
        offer, = store.list_proposal_groups(message_id='offer-0', current=now)
        chosen, other = offer['members']
        selection = f"/api/proposal-groups/{offer['id']}/decision"
        values = dict(decision='select', proposal_id=chosen['id'], expected_revision=offer['revision'])
        self.assertEqual(self.post(client, selection, **values).status_code, 303)
        self.assertEqual(self.post(client, '/sync').status_code, 303)
        endpoint = '/proposals/' + chosen['id']
        fields = ProposalInputs(endpoint, client.get('/review').text).fields
        self.assertEqual(self.post(client, endpoint, action='reject', **fields).status_code, 303)
        self.assertTrue(store.get_proposal(chosen['id'])['user_rejected'])

        detail = client.get('/actions/' + chosen['canonical_action_id']).text
        self.assertIn('Zachowana decyzja rodzica: odrzucono', detail)
        self.assertNotIn('Zachowana decyzja rodzica: wybrano termin', detail)
        message = client.get('/messages/offer-0').text
        self.assertIn('Odrzucono wybrany termin', message)
        self.assertIn('Niewybrany — zamknięty', message)
        self.assertNotIn('Wybrany · ignored', message)
        self.assertNotIn('type="radio"', message)
        replay = self.post(client, selection, **values)
        self.assertEqual(replay.status_code, 409)
        self.assertIn('Odrzucono wybrany termin', replay.text)
        self.assertNotIn(endpoint, client.get('/review').text)

        self.assertEqual(self.post(client, '/sync').status_code, 303)
        closed = store.get_proposal_group(offer['id'], current=now)
        self.assertEqual(closed['selected_proposal_id'], chosen['id'])
        self.assertTrue(all(not member['eligible'] for member in closed['members']))
        self.assertEqual(store.get_proposal(other['id'])['status'], 'ignored')
        self.assertFalse(store.pending_operations())
        self.assertFalse(any(e['proposal_id'] in (chosen['id'], other['id']) for e in store.list_events()))
        self.assertEqual(store.db.execute('SELECT attempts FROM operations WHERE proposal_id=?',
                                          (chosen['id'],)).fetchone()[0], 1)

    def test_offer_conflict_describes_only_the_chosen_option_on_both_paths(self):
        from scripts.agenda_fixture import scenario_time
        from test_review_forms import ProposalInputs

        now = scenario_time('failure')
        for outcome in ('approve', 'reject'):
            with self.subTest(outcome=outcome):
                store, client = self.fixture('failure')
                group, = store.list_proposal_groups(message_id='offer-0', current=now)
                other, chosen = group['members']
                self.assertEqual(self.post(client, f"/api/proposal-groups/{group['id']}/decision",
                                           decision='select', proposal_id=chosen['id'],
                                           expected_revision=group['revision']).status_code, 303)
                self.assertEqual(self.post(client, '/sync').status_code, 303)
                action = '/actions/' + chosen['canonical_action_id']
                review = client.get('/review').text
                card = review.split('data-proposal-id="' + chosen['id'] + '"', 1)[1].split('</article>', 1)[0]
                detail = client.get(action).text
                for markup in (detail, card):
                    self.assertIn('Pozostałe opcje są zamknięte', markup)
                    self.assertIn('Odrzucenie dotyczy tylko wybranego terminu', markup)
                    self.assertIn('Brak wiarygodnego wpisu do porównania', markup)
                    self.assertIn('23.03.2030, 16:00', markup)
                    self.assertNotIn('Wpis różni się od propozycji', markup)
                    self.assertIn('Pierwotne uzasadnienie oferty', markup)
                self.assertIn('>Odrzuć wybrany termin</button>', card)
                self.assertNotIn('type="radio"', card)
                endpoint = '/proposals/' + chosen['id']
                fields = ProposalInputs(endpoint, review).fields
                self.assertEqual(self.post(client, endpoint, action=outcome, **fields).status_code, 303)
                for _ in range(2):
                    self.assertEqual(self.post(client, '/sync').status_code, 303)
                final = store.get_proposal_group(group['id'], current=now)
                self.assertTrue(all(not item['eligible'] for item in final['members']))
                self.assertEqual(final['selected_proposal_id'], chosen['id'])
                self.assertEqual(store.get_proposal(other['id'])['status'], 'ignored')
                self.assertNotIn(endpoint, client.get('/review').text)
                self.assertNotIn('Odrzucenie dotyczy', client.get(action).text)
                affected = [e['proposal_id'] for e in store.list_events()
                            if e['proposal_id'] in (chosen['id'], other['id'])]
                self.assertEqual(affected, [chosen['id']] if outcome == 'approve' else [])

    def test_fixture_replay_cannot_duplicate_effect(self):
        from app.review_form import form_values, revision_for
        store, client = self.fixture('failure')
        proposals = [p for p in store.list_proposals('review') if p['message_id'] == 'demo-decision']
        self.assertEqual(len(proposals), 1)
        proposal = store.review_snapshot(proposals[0]['id'])
        fields = {k: v for k, v in form_values(proposal).items() if v}
        if fields.get('all_day'):
            fields['all_day'] = 'true'
        fields.update(expected_revision=revision_for(proposal), action='approve')
        path = '/proposals/' + proposal['id']
        self.assertEqual(self.post(client, path, **fields).status_code, 303)
        self.assertEqual(self.post(client, path, **fields).status_code, 409)
        for _ in range(2):
            self.assertEqual(self.post(client, '/sync').status_code, 303)
            self.assertEqual(client.get('/').status_code, 200)
        effects = store.db.execute("""SELECT f.kind FROM activity_facts f JOIN operations o ON f.related=o.id
                                   WHERE o.proposal_id=? AND f.kind='create'""", (proposal['id'],)).fetchall()
        self.assertEqual(len(effects), 1)
        self.assertEqual(sum(e['proposal_id'] == proposal['id'] for e in store.list_events()), 1)
        self.assertEqual(self.post(client, path, **fields).status_code, 409)

    def test_freshness_never_cries_missing_before_the_planned_minute_has_passed(self):
        store, client = self.fixture('empty')
        summary = client.get('/activity/summary')
        self.assertNotIn('Brak potwierdzenia planowego uruchomienia', summary.text)
        self.assertIn('Ostatni pełny sukces', summary.text)
        self.assertEqual(store.status()['writes_paused'], False)

    def test_archive_and_current_explanations_are_separate(self):
        from app.agenda_view import read_agenda
        from scripts.agenda_fixture import scenario_time
        audit, client = self.fixture('audit')
        view = read_agenda(audit, at=scenario_time('audit'))
        automatic = next(item for item in view['upcoming'] if item['automatic'])
        detail = client.get('/actions/' + automatic['id']).text
        self.assertNotIn('Automatic acceptance', detail)
        self.assertNotIn('Liczba przykładów', detail)
        self.assertNotIn('Zachowana decyzja rodzica', detail)
        store, failure = self.fixture('failure')
        changed, = [case for case in read_agenda(store, at=scenario_time('failure'))['upcoming']
                    if case['title'].endswith('Wycieczka klasy')]
        response = failure.get('/actions/' + changed['id'])
        self.assertIn('Poprzednie wersje', response.text)
        self.assertIn('odrzucono', response.text)
        self.assertIn('Poprzednia treść jest niedostępna.', response.text)
        self.assertIn('Organizator potwierdził wycieczkę w nowym terminie.', response.text)
        self.assertEqual(len(changed['history']), 1)

    def test_offers_open_the_matching_message_detail(self):
        from app.panel import link
        from test_agenda_web import Markup

        for scenario, count in [('audit', 1), ('default', 1), ('failure', 2)]:
            with self.subTest(scenario=scenario):
                _, client = self.fixture(scenario)
                response = client.get('/review')
                groups = [card['group'] for card in response.context['cards'] if card['type'] == 'group']
                hrefs = [a['href'] for a in Markup(response.text).attrs('href')
                         if a.get('id', '').startswith('message-')]
                self.assertEqual(len(hrefs), count)
                self.assertEqual(hrefs, [link('/messages', g['message_id'], anchor='detail') for g in groups])
                for group, href in zip(groups, hrefs):
                    detail, = Markup(client.get(href).text).attrs('data-selected-source')
                    self.assertEqual((detail['id'], detail['tabindex']), ('detail', '-1'))
                    self.assertEqual(detail['data-selected-source'], 'message:' + group['message_id'])

    def test_blocked_offer_opens_the_message_detail_too(self):
        from app.panel import link
        from test_agenda_web import Markup

        _, client = self.fixture('audit')
        response = client.get('/review')
        message = response.context['view']['groups'][0]['message_id']
        cards = response.context['cards']
        cards[0]['proposal'].update(blocked_offer=True, blocked_offer_message_id=message)
        page = Markup(response.template.render(response.context))
        self.assertEqual([a['href'] for a in page.attrs('href') if a.get('id', '').startswith('blocked-')],
                         [link('/messages', message, anchor='detail')])

    def test_related_case_names_distinguish_even_coincident_dates(self):
        from app.panel import when_label
        from test_agenda_web import Markup

        _, client = self.fixture('audit')
        for path in ('/messages/audit-2', '/sources/message%3Aaudit-2?kind=message'):
            response = client.get(path)
            source = response.context['selected_source']
            first, second = source['cases']
            self.assertNotEqual(first['id'], second['id'])
            for other in (second, dict(first, id=second['id'])):
                with self.subTest(path=path, coincident=first['start'] == other['start']):
                    changed = dict(source, cases=[first, other])
                    html = response.template.render(dict(response.context, selected_source=changed))
                    links = Markup(html).attrs('data-open-action')
                    self.assertEqual([a.get('aria-label') for a in links],
                                     [f'Próba chóru, {when_label(case)}, pozycja {i}'
                                      for i, case in enumerate(changed['cases'], 1)])

    def test_preview_case_names_follow_the_shown_item_including_cancellation(self):
        from test_agenda_web import Markup

        _, client = self.fixture('failure')
        response = client.get('/preview')
        plan = response.context['agenda_preview']
        items = list(plan['planned_items'])
        self.assertEqual(items[1]['change'], 'cancel')
        items[1] = dict(items[1], action={'title': 'Niewłaściwe dane propozycji'})
        items.append(dict(items[1], current=None))
        html = response.template.render(dict(response.context, agenda_preview=dict(plan, planned_items=items)))
        names = [a.get('aria-label') for a in Markup(html).attrs('href')
                 if a.get('id', '').startswith('preview-case-')]
        self.assertEqual(names[:3], [f'Otwórz powiązaną sprawę, {title}, pozycja {i}'
                                     for i, title in enumerate(['Wycieczka klasy', '📅 Próba zespołu', 'Turniej'], 1)])
        self.assertEqual(names[-1], f'Otwórz powiązaną sprawę, Proponowane odwołanie, pozycja {len(items)}')

    def test_panel_links_have_unique_return_targets(self):
        from test_agenda_web import Markup

        for scenario in ('audit', 'empty', 'history', 'failure', 'default'):
            _, client = self.fixture(scenario)
            paths = ['/', '/?history=1', '/review', '/messages', '/sources', '/preview',
                     '/activity?metric=attempts', '/activity?metric=message_new']
            if scenario == 'audit':
                paths.extend(['/messages/audit-5', '/sources/message%3Aaudit-5?kind=message'])
                paths.extend(a['href'] for a in Markup(client.get('/').text).attrs('data-open-action'))
                # The same fact can appear under the selected run and again in the result list.
                facts = Markup(client.get('/activity?metric=message_new').text)
                paths.append(next(a['href'] for a in facts.attrs('href')
                                  if 'metric=message_new' in a['href'] and 'run_id=' in a['href']))
            for path in paths:
                with self.subTest(scenario=scenario, path=path):
                    response = client.get(path)
                    self.assertEqual(response.status_code, 200)
                    page = Markup(response.text)
                    ids = [a['id'] for a in page.attrs('id')]
                    self.assertEqual(len(ids), len(set(ids)))
                    links = [a for tag, a in page.nodes if tag == 'a' and 'href' in a]
                    self.assertTrue(links)
                    self.assertTrue(all(a.get('id') for a in links))

    def test_evidence_link_belongs_to_a_case_and_source_even_after_reordering(self):
        from test_agenda_web import Markup

        _, client = self.fixture('audit')
        actions = Markup(client.get('/messages/audit-5').text).attrs('data-open-action')
        self.assertEqual(len(actions), 2)

        def targets(html):
            return {a['data-open-source']: a.get('id') for a in Markup(html).attrs('data-open-source')}

        shared = set()
        for action in actions:
            page = client.get(action['href'])
            original = targets(page.text)
            self.assertGreater(len(original), 1)
            self.assertTrue(all(original.values()))
            shared.add(original['message:audit-5'])
            case = page.context['case']
            moved = dict(case, sources=list(reversed(case['sources'])))
            self.assertEqual(targets(page.template.render(dict(page.context, case=moved))), original)
        self.assertEqual(len(shared), 2)

    def test_preview_return_targets_distinguish_even_identical_saved_items(self):
        from test_agenda_web import Markup

        store, client = self.fixture('failure')
        plan = store.latest_agenda_plan(preview=True)
        item = next(i for i in plan['payload']['items'] if i['operation'] == 'ignore')
        plan['payload']['items'].append(item.copy())
        with patch.object(store, 'latest_agenda_plan', return_value=plan):
            page = Markup(client.get('/preview').text)
            sources = [a for a in page.attrs('href') if a['href'].startswith('/sources/')]
            self.assertGreater(len(sources), len({a['href'] for a in sources}))
            self.assertTrue(all(a.get('id') for a in sources))
            self.assertEqual(len({a['id'] for a in sources}), len(sources))

    def test_run_links_survive_new_attempts_and_a_moving_clock(self):
        from test_agenda_web import Markup
        from urllib.parse import parse_qs, urlsplit

        _, client = self.fixture('empty')

        def runs():
            page = Markup(client.get('/activity?period=24h&metric=attempts').text)
            return {parse_qs(urlsplit(a['href']).query)['run_id'][0]: a
                    for a in page.attrs('href') if 'run_id=' in a['href'] and 'data-attempts' not in a}

        before = runs()
        self.assertEqual(len(before), 24)
        self.assertEqual(self.post(client, '/sync').status_code, 303)
        after = runs()
        self.assertEqual(list(after)[1:], list(before))
        for key, link in before.items():
            self.assertNotEqual(after[key]['href'], link['href'])
            self.assertTrue(link.get('id'))
            self.assertEqual(after[key]['id'], link['id'])

    def test_review_detail_links_stay_unique_when_the_queue_shifts(self):
        from test_agenda_web import Markup
        from test_review_forms import ProposalInputs

        _, client = self.fixture('history')

        def details(html):
            return [a for tag, a in Markup(html).nodes if tag == 'a'
                    and a.get('aria-label', '').startswith('Szczegóły sprawy, Spotkanie koła, ')]

        html = client.get('/review').text
        before = details(html)
        self.assertEqual(len(before), 100)
        first = Markup(html).attrs('data-proposal-id')[0]
        endpoint = '/proposals/' + first['data-proposal-id']
        fields = ProposalInputs(endpoint, html).fields
        self.assertEqual(self.post(client, endpoint, action='reject', **fields).status_code, 303)
        after = details(client.get('/review').text)
        self.assertEqual(len(after), 100)
        self.assertEqual([a['href'] for a in before[1:]], [a['href'] for a in after[:-1]])
        all_links = before + [after[-1]]
        self.assertTrue(all(a.get('id') for a in all_links))
        self.assertEqual(len({a['id'] for a in all_links}), 101)
        self.assertEqual([a['id'] for a in before[1:]], [a['id'] for a in after[:-1]])

    def test_history_and_empty_have_independent_windows(self):
        from app.activity_view import activity_view
        from app.agenda_view import read_agenda
        from app.web import REVIEW_PAGE_SIZE
        store, client = self.fixture('history')
        from scripts.agenda_fixture import scenario_time
        now = scenario_time('history')
        view = read_agenda(store, at=now)
        self.assertGreater(len(store.list_events(limit=500)), 100)
        self.assertGreater(len(view['decisions']), REVIEW_PAGE_SIZE)
        self.assertIn('data-proposal-id=', client.get('/review?offset=100').text)
        activity = activity_view(store, at=now, period='24h', sync_minute=15)
        self.assertEqual([activity['counts'][k] for k in ('ok', 'message_new', 'message_processed',
                          'announcement_new', 'create', 'update')], [24, 3, 3, 1, 2, 1])
        self.assertEqual(len([r for r in activity['runs'] if not r['facts']]), 22)
        self.assertEqual(activity['timer'], 'unconfirmed')
        self.assertEqual(activity['last_attempt']['trigger'], 'manual')
        self.assertFalse(activity['freshness']['stale'])
        self.assertEqual(len(activity['runs']), 24)
        empty, other = self.fixture('empty')
        self.assertIn('Brak nadchodzących terminów', other.get('/').text)
        self.assertIn('Nie ma jeszcze zapisanego podglądu', other.get('/preview').text)
        self.assertEqual(empty.status()['events'], 0)
        self.assertEqual(empty.status()['messages'], 0)


if __name__ == '__main__':
    unittest.main()
