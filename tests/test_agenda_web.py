"""Fictional read-only navigation and activity endpoints on the production store."""
import base64
from contextlib import closing
import hashlib
from datetime import timedelta
from html.parser import HTMLParser
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from app.agenda_view import read_agenda
from app.web import create_app
from scripts.ui_fixture import DEMO_CONFIG, DEMO_NOW, seed_store


class Markup(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.nodes = []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        self.nodes.append((tag, dict(attrs)))

    def attrs(self, name):
        return [attrs for tag, attrs in self.nodes if name in attrs]

    def href(self, name, value):
        return next(a['href'] for tag, a in self.nodes if tag == 'a' and a.get(name) == value)


class AgendaWebTests(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.store = self.enterContext(closing(seed_store(Path(directory) / 'fixture.sqlite3')))
        self.sync = Mock(side_effect=AssertionError('read must never trigger sync'))
        self.app = create_app(self.store, self.sync, config=DEMO_CONFIG, demo_mode=True, now=lambda: DEMO_NOW)
        self.client = self.enterContext(TestClient(self.app, client=('127.0.0.1', 1357)))
        self.enterContext(patch('requests.sessions.Session.request', side_effect=AssertionError('offline only')))

    def page(self, path):
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200, path)
        self.assertNotIn('None', response.text)
        return Markup(response.text)

    def test_primary_destinations_and_child_tabs_follow_the_page(self):
        action_url = self.page('/').attrs('data-open-action')[0]['href']
        examples = [
            ('/', 'agenda', None),
            ('/events?history=1', 'agenda', None),
            (action_url, 'agenda', None),
            ('/review', 'review', None),
            ('/sources/message:demo-bulletin', 'sources', 'tab-sources'),
            ('/messages/demo-bulletin', 'sources', 'menu-messages'),
            ('/activity', 'state', 'menu-activity'),
            ('/preview', 'state', 'menu-preview'),
            ('/activity?settings=diagnostics#diagnostics', 'state', 'menu-diagnostics'),
        ]
        for path, destination, tab in examples:
            with self.subTest(path=path):
                page = self.page(path)
                self.assertEqual(page.attrs('data-destination')[0]['data-destination'], destination)
                links = page.attrs('href')
                primary = [a for a in links if a.get('class') == 'app-nav-item']
                self.assertEqual([a['href'] for a in primary], ['/', '/review', '/sources', '/activity'])
                self.assertEqual([a['id'] for a in primary if a.get('aria-current') == 'location'],
                                 ['menu-' + destination])
                active_tabs = [a['id'] for a in links if a.get('class') == 'app-tab' and a.get('aria-current') == 'page']
                self.assertEqual(active_tabs, [tab] if tab else [])
                by_id = {node['id']: node for node in page.attrs('id')}
                self.assertIn('sync-summary', by_id)
                self.assertIn('settings', by_id)
                self.assertNotIn('menu-google', by_id)
                self.assertNotIn('menu-evaluation', by_id)
                if path == '/preview':
                    self.assertNotIn('write-control', by_id)
                    self.assertEqual(by_id['settings-controls']['href'], '/activity?settings=sync#sync-control')
                else:
                    self.assertIn('write-control', by_id)
                if tab == 'menu-diagnostics':
                    self.assertIn('open', by_id['settings'])
        total = len(read_agenda(self.store, at=DEMO_NOW)['decisions'])
        self.assertGreater(total, 0)
        self.assertIn(f'class="app-nav-count" aria-hidden="true">{total}</span>', self.client.get('/review').text)
        self.sync.assert_not_called()

    def test_decision_links_and_resets_identify_the_same_card_as_approval(self):
        page = self.page('/review')
        names = [a.get('aria-label') for a in page.attrs('data-proposal-id')]
        self.assertTrue(names)
        self.assertEqual(len(set(names)), len(names))
        labels = [a['aria-label'] for a in page.attrs('aria-label')]
        for name in names:
            self.assertRegex(name, r'.+, \d\d\.\d\d\.\d{4}, .+, pozycja \d+$')
            for label in ('Szczegóły sprawy', 'Przywróć wartości', 'Tak, dodaj', 'Nie, pomiń'):
                self.assertIn(f'{label}, {name}', labels)

    def test_sync_describes_read_and_calendar_effects_before_submission(self):
        for paused in (True, False):
            self.store.set_writes_paused(paused)
            with self.subTest(paused=paused):
                section = self.client.get('/').text.split('id="sync-control"', 1)[1].split('</section>', 1)[0]
                before, button = section.split('<button', 1)
                self.assertIn('pobiera dane z Librusa', before)
                self.assertIn('oznaczyć wiadomości jako przeczytane', before)
                self.assertIn('zapisy do kalendarza są wstrzymane' if paused else 'oczekujące zmiany w kalendarzu',
                              before.lower())
                self.assertIn('aria-describedby="sync-effect"', button)
                self.assertIn('id="sync-effect"', before)
        self.sync.assert_not_called()

    def test_paused_decisions_keep_their_actions_and_explain_deferred_writes_locally(self):
        self.store.set_writes_paused(True)
        html = self.client.get('/review').text
        confirmations = {('action', 'approve'), ('action', 'confirm_cancel'), ('decision', 'select')}
        buttons = [attrs for tag, attrs in Markup(html).nodes
                   if tag == 'button' and (attrs.get('name'), attrs.get('value')) in confirmations]
        self.assertTrue(buttons)
        for attrs in buttons:
            self.assertNotIn('disabled', attrs)
            self.assertIn('aria-describedby', attrs)
            target = 'id="' + attrs['aria-describedby'] + '"'
            self.assertEqual(html.count(target), 1)
            tip = html.split(target, 1)[1].split('</p>', 1)[0]
            self.assertIn('Zachowamy decyzję', tip)
            self.assertIn('po wznowieniu zapisów', tip)
        self.sync.assert_not_called()

    def test_summary_keeps_the_live_schedule_distinct_from_snapshot_duration(self):
        for path in ('/', '/preview'):
            with self.subTest(path=path):
                page = self.client.get(path).text
                header = page.split('class="freshness"', 1)[1].split('</div>', 1)[0]
                self.assertIn('Ostatni pełny sukces', header)
                self.assertNotIn('Czas trwania', header)
                self.assertIn('Czas trwania ostatniej próby', page)
                self.assertIn('<time datetime="PT12S">12 s</time>', page)
                self.assertIn('Dane techniczne z', page)
                self.assertIn('id="next-planned"', page)
        summary = self.page('/activity/summary').attrs('data-next-planned')[0]
        self.assertTrue(summary['data-next-planned'])
        self.assertNotIn('attempt-duration', {a['id'] for a in self.page('/activity/summary').attrs('id')})

    def test_summary_uses_an_accessible_short_time_in_the_normal_state(self):
        response = self.client.get('/activity/summary')
        self.assertIn('title="06.03.2030, 10:15"><span aria-hidden="true">10:15</span>'
                      '<span class="visually-hidden">06.03.2030, 10:15</span></time>', response.text)
        self.store.set_writes_paused(True)
        response = self.client.get('/activity/summary')
        self.assertIn('Zapisy do kalendarza są wstrzymane', response.text)
        self.assertIn('>06.03.2030, 10:15</time>', response.text)

    def test_source_outage_and_recovery_explain_next_steps_before_any_error_code(self):
        from scripts.agenda_fixture import fixed_time

        for recovered in (False, True):
            with fixed_time(DEMO_NOW - timedelta(minutes=1 if recovered else 2)):
                self.store.finish_sync_run(self.store.start_sync_run(), 'ok' if recovered else 'failed',
                                           None if recovered else 'invalid_credentials',
                                           collection_close={'recovery' if recovered else 'impact': 'librus_login'})
            for path in ('/sources', '/sources/message:demo-bulletin', '/sources?offset=50'):
                with self.subTest(path=path, recovered=recovered):
                    html = self.client.get(path).text.split('<h3>Dostęp do Librusa</h3>', 1)[1].split('</article>', 1)[0]
                    self.assertIn('Odzyskano dostęp' if recovered else 'Nie udało się zalogować', html)
                    visible, technical = html.split('<details', 1)
                    self.assertIn('06.03.2030, 10:1' + ('4' if recovered else '3'), visible)
                    self.assertIn('Nie musisz' if recovered else 'Sprawdź', visible)
                    self.assertNotIn('invalid_credentials', visible)
                    self.assertIn('invalid_credentials', technical)
                    self.assertNotIn(' open', technical.split('>', 1)[0])

    def test_home_source_decision_round_trip(self):
        view = read_agenda(self.store, at=DEMO_NOW)
        entries = view['upcoming'][:6]
        self.assertEqual(len(entries), 6)
        expected = {}
        with self.store.db as db:
            for index, entry in enumerate(entries):
                kind = 'school_event' if index < 5 else 'announcement'
                sid = f'{kind}:extra-{index}'
                db.execute("""INSERT INTO sources(id,kind,upstream_id,learner_id,payload,content_hash,
                            status,published_at,fetched_at)
                            VALUES (?,?,?,'demo','{"title":"Próba","text":"Sześć prób"}','fixture',
                                    'analyzed',?,?)""",
                           (sid, kind, str(index), DEMO_NOW.isoformat(), DEMO_NOW.isoformat()))
                db.execute("INSERT INTO action_sources VALUES (?,?,'fixture','Sześć prób','origin',?)",
                           (entry['id'], sid, DEMO_NOW.isoformat()))
                expected[entry['id']] = sid
        before = self.store.db.total_changes
        home = self.page('/')
        self.assertEqual([a['data-open-action'] for a in home.attrs('data-open-action')][:6], list(expected))
        self.assertEqual(len(self.page('/events').attrs('data-open-action')), len(view['upcoming']))
        cards = {a['id'] for a in self.page('/review').attrs('id')}
        for aid, sid in expected.items():
            with self.subTest(sid=sid):
                detail_url = home.href('data-open-action', aid)
                case = self.page(detail_url)
                link = case.href('data-open-source', sid)
                selected = self.page(link)
                self.assertEqual(selected.attrs('data-selected-source')[0]['data-selected-source'], sid)
                self.assertEqual(urlsplit(selected.attrs('data-back-action')[0]['href']).path, urlsplit(detail_url).path)
                self.assertIn(aid, [a['data-open-action'] for a in selected.attrs('data-open-action')])
                if aid in view['positions']:
                    target = urlsplit(case.href('data-decision', aid))
                    self.assertEqual(target.path, '/review')
                    self.assertIn(target.fragment, cards)
        self.assertEqual(self.store.db.total_changes, before)

    def test_intentionally_empty_and_retained(self):
        self.store.save_message(dict(id='attachment', subject='Brak treści', text='   ', attachment_count=1))
        self.store.save_message(dict(id='short', subject='Bez treści', text=''))
        self.store.save_message(dict(id='unavailable', subject='Brak pobrania', partial_fields=['text']))
        self.store.fail_message('unavailable', 'fetch', 'fetch_failed')
        self.store.save_message(dict(id='old', subject='Stara treść', text='<script>private</script>'))
        with self.store.db as db:
            db.execute("UPDATE sources SET status='retained' WHERE upstream_id='old'")
        for mid, message in [('attachment', 'Załącznik nieanalizowany'), ('short', 'Brak treści'),
                             ('unavailable', 'Treść niedostępna.'), ('old', 'Treść usunięto po okresie przechowywania')]:
            with self.subTest(mid=mid):
                html = self.client.get('/messages/' + mid).text
                self.assertIn(message, html)
                self.assertNotIn('<blockquote></blockquote>', html)
                self.assertNotIn('<script>private</script>', html)
                if mid == 'old':
                    self.assertNotIn('private&lt;', html)
        self.assertEqual(len(self.page('/messages').attrs('data-message-row')), 12)

    def test_equal_timeline_bins_include_gaps_and_the_last_real_run(self):
        home = self.page('/')
        slots = home.attrs('data-attempts')
        self.assertEqual([int(slot['data-attempts']) for slot in slots], [0] * 23 + [1])
        self.assertIn('run_id=', slots[-1]['href'])
        self.assertIn('Pełny sukces', slots[-1]['aria-label'])
        self.assertNotIn('href', slots[0])
        self.assertNotIn(' — do 18:00</a>', self.client.get('/').text)

    def test_metric_names_distinguish_source_zeros_and_incomplete_coverage(self):
        with self.store.db as db:
            db.execute("UPDATE activity_coverage SET since=? WHERE metric='sources'",
                       ('2030-03-06T07:00:00+00:00',))
        stats = self.page('/activity').attrs('data-metric')
        names = {a['data-metric']: a.get('aria-label', '') for a in stats}
        self.assertEqual(len(set(names.values())), len(stats))
        for kind, category in [('announcement', 'Ogłoszenia'), ('message', 'Wiadomości'),
                               ('school_event', 'Terminarz'), ('substitution', 'Zastępstwa')]:
            for suffix, label in [('new', 'Nowe'), ('changed', 'Zmienione'), ('processed', 'Przetworzone')]:
                name = names[kind + '_' + suffix]
                self.assertTrue(name.startswith(label), name)
                self.assertIn(category, name)
                self.assertIn('24 godziny', name)
                if suffix == 'changed':
                    self.assertRegex(name, r'\b0\b')
                    self.assertIn('Dane od 06.03.2030, 08:00', name)
        self.assertIn('Wpisy w kalendarzu', names['update'])

    def test_mixed_timeline_slot_links_from_latest_success_to_its_problem_and_back(self):
        from scripts.agenda_fixture import fixed_time

        # The earlier error is outside the last 30-hour slot. The newest problem in it
        # is a partial result, followed by the successful demo attempt.
        for hours, result in [(31, 'failed'), (24, 'failed'), (22, 'ok'), (19, 'interrupted'),
                              (12, 'partial'), (1, 'ok')]:
            with fixed_time(DEMO_NOW - timedelta(hours=hours)):
                rid = self.store.start_sync_run()
                self.store.finish_sync_run(rid, result)
                if result == 'partial':
                    expected = rid
        before = self.store.db.total_changes
        slots = self.page('/activity?period=30d').attrs('data-attempts')
        latest = slots[-1]
        self.assertEqual(latest['data-attempts'], '6')
        self.assertIn('Wystąpił problem', latest['aria-label'])
        self.assertIn('Pełny sukces', latest['aria-label'])
        page = self.client.get(latest['href']).text
        self.assertIn('Wykrzyknik', page)
        self.assertIn('Pełny sukces od', page)
        problem, = Markup(page).attrs('data-slot-problem')
        query = parse_qs(urlsplit(latest['href']).query)
        self.assertEqual(parse_qs(urlsplit(problem['href']).query), dict(query, run_id=[expected]))
        self.assertEqual(urlsplit(problem['href']).fragment, 'run')
        detail = self.client.get(problem['href']).text
        self.assertIn('Częściowo wykonano od', detail)
        back, = Markup(detail).attrs('data-slot-latest')
        self.assertEqual(back['href'], latest['href'])
        self.assertNotIn('data-slot-problem', detail)
        self.assertEqual(self.store.db.total_changes, before)

    def test_agenda_script_is_pinned(self):
        from app.web import agenda_integrity

        def digest(path):
            asset = self.client.get(path)
            self.assertEqual(asset.status_code, 200)
            return 'sha256-' + base64.b64encode(hashlib.sha256(asset.content).digest()).decode('ascii')

        agenda = '/static/agenda.js'
        position = '/static/review-position.js'
        self.assertEqual(digest(agenda), agenda_integrity())
        for path in ('/', '/activity', '/review', '/review?offset=100', '/sources', '/messages', '/preview'):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                scripts = [a for tag, a in Markup(response.text).nodes if tag == 'script']
                expected = [position, agenda] if urlsplit(path).path == '/review' else [agenda]
                self.assertEqual([s['src'] for s in scripts], expected)
                self.assertEqual([s['integrity'] for s in scripts], [digest(url) for url in expected])
                self.assertEqual([s for s in scripts if 'defer' in s], [scripts[-1]])
                self.assertTrue(all('async' not in s and 'type' not in s for s in scripts))
                self.assertEqual(response.text.count('<script'), len(expected))
                head = response.text.split('</head>')[0]
                self.assertEqual(len(re.findall(r'<script [^>]+></script>', head)), len(expected))
                self.assertNotRegex(response.text, r'(?i)\son[a-z]+\s*=')
                csp = response.headers['content-security-policy']
                scripts_allowed = [d.strip() for d in csp.split(';') if d.strip().startswith('script-src')]
                hashes = ' '.join(f"'{s['integrity']}'" for s in scripts)
                self.assertEqual(scripts_allowed, [f'script-src {hashes}'])
                self.assertNotIn('unsafe-', csp)
        for path in ('/activity/summary', '/static/style.css', '/static/agenda.js', '/static/review-position.js',
                     '/api/events',
                     '/does-not-exist', '/sources/unknown'):
            self.assertIn("script-src 'none';", self.client.get(path).headers['content-security-policy'])

    def test_legacy_message_added_does_not_imply_a_calendar_action(self):
        for path in ('/messages/demo-bulletin', '/sources/message:demo-bulletin'):
            with self.subTest(path=path):
                detail = self.client.get(path).text.split('id="detail"', 1)[1].split('</article>', 1)[0]
                self.assertIn('<strong>Przetworzono bez działania</strong>', detail)
                self.assertNotIn('<strong>Dodano</strong>', detail)

    def test_failed_preview_is_never_shown_as_a_sync_attempt(self):
        from app.core import AppStore
        from scripts.agenda_fixture import fixed_time

        directory = self.enterContext(TemporaryDirectory())
        store = self.enterContext(closing(AppStore(Path(directory) / 'sync.db', config=DEMO_CONFIG)))
        app = create_app(store, self.sync, config=DEMO_CONFIG, demo_mode=True, now=lambda: DEMO_NOW)
        client = self.enterContext(TestClient(app, client=('127.0.0.1', 1357)))

        def attempt(minutes, preview, result, error, seconds):
            start = DEMO_NOW - timedelta(minutes=minutes)
            with fixed_time(start):
                rid = store.start_sync_run(preview=preview)
            with fixed_time(start + timedelta(seconds=seconds)):
                store.finish_sync_run(rid, result, error)

        attempt(5, True, 'failed', 'login_failed', 3)
        initial = client.get('/').text
        with self.subTest(case='only preview'):
            self.assertIn('Brak pełnej synchronizacji', initial)
            self.assertNotIn('Ostatnie sprawdzenie nie powiodło się', initial)
            self.assertIn('id="attempt-duration" hidden', initial)
            self.assertNotIn('datetime="PT3S"', initial)
        attempt(4, False, 'ok', None, 42)
        attempt(3, True, 'failed', 'login_failed', 3)
        settings = client.get('/').text.split('class="service-data"', 1)[1].split('</section>', 1)[0]
        self.assertIn('id="diagnostic-attempt-result">Pełny sukces', settings)
        self.assertIn('id="diagnostic-attempt-at">06.03.2030, 10:11', settings)
        self.assertIn('<time datetime="PT42S">42 s</time>', settings)
        for path in ('/activity/summary', '/'):
            response = client.get(path)
            with self.subTest(path=path):
                self.assertEqual(response.status_code, 200)
                self.assertIn('Ostatni pełny sukces', response.text)
                self.assertNotIn('Ostatnie sprawdzenie nie powiodło się', response.text)
                self.assertNotIn('login_failed', response.text)
                self.assertNotIn('datetime="PT3S"', response.text)

        attempt(2, False, 'failed', 'login_failed', 8)
        attempt(1, True, 'dry_run', None, 2)
        live = client.get('/activity/summary').text
        self.assertIn('Ostatnie sprawdzenie nie powiodło się', live)
        self.assertNotIn('login_failed', live)
        failed = client.get('/').text
        self.assertIn('id="diagnostic-attempt-result">Błąd', failed)
        self.assertIn('id="diagnostic-attempt-at">06.03.2030, 10:13', failed)
        self.assertIn('<time datetime="PT8S">8 s</time>', failed)
        self.assertIn('id="diagnostic-attempt-error" class="error">login_failed', failed)
        self.sync.assert_not_called()

    def test_period_members_and_scope(self):
        before = self.store.db.total_changes
        at = (DEMO_NOW - timedelta(seconds=1)).isoformat()
        page = self.client.get('/activity', params=dict(period='7d', metric='ok'))
        self.assertEqual(page.status_code, 200)
        self.assertEqual(len(Markup(page.text).attrs('data-run-row')), 1)
        self.assertIn('period=7d', page.text)
        earlier = self.client.get('/activity', params=dict(period='7d', at=at, metric='ok'))
        self.assertEqual(len(Markup(earlier.text).attrs('data-run-row')), 0)
        summary = self.client.get('/activity/summary')
        self.assertEqual(summary.status_code, 200)
        self.assertEqual(summary.headers['cache-control'], 'no-store')
        self.assertNotIn('<form', summary.text)
        self.assertNotIn('<script', summary.text)
        self.assertEqual(len(Markup(summary.text).attrs('data-as-of')), 1)
        self.assertEqual(self.client.get('/activity/summary', headers={'host': 'external.test'}).status_code, 403)
        self.assertEqual(self.store.db.total_changes, before)
        self.sync.assert_not_called()
        for params in (dict(period='42h'), dict(metric='cookie'), dict(at='2030-03-01'),
                       dict(at='3000-03-01T10:00:00Z'), dict(run_id='https://other.test')):
            self.assertIn(self.client.get('/activity', params=params).status_code, (400, 422))

    def test_filters_offsets_and_technical_routes(self):
        from app.source_store import source_identity
        sid = source_identity('school_event', 'demo-trip-calendar', 'demo-learner')
        with self.store.db as db:
            db.execute("UPDATE messages SET id=? WHERE id='demo-bulletin'", (sid,))
        self.assertEqual(self.page('/messages/' + sid).attrs('data-selected-source')[0]['data-selected-source'], sid)
        rows = self.page('/sources?kind=school_event').attrs('data-source-row')
        self.assertGreater(len(rows), 0)
        self.assertTrue(all('kind=school_event' in row['href'] and 'offset=0' in row['href'] for row in rows))
        for query in ('offset=-1', 'offset=18446744073709551616', 'kind=fake', 'kind=message&kind=school_event'):
            self.assertIn(self.client.get('/sources?' + query).status_code, (400, 422))
        returned = self.client.get('/sources/' + sid, params={'return_to': 'https://other.test/review'})
        self.assertNotIn('other.test', returned.text)
