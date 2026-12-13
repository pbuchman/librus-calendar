"""Fictional read-only navigation and activity endpoints on the production store."""
import base64
from contextlib import closing
import hashlib
from datetime import timedelta
from html.parser import HTMLParser
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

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

    def test_agenda_script_is_pinned(self):
        from app.web import agenda_integrity

        asset = self.client.get('/static/agenda.js')
        self.assertEqual(asset.status_code, 200)
        digest = 'sha256-' + base64.b64encode(hashlib.sha256(asset.content).digest()).decode('ascii')
        for path in ('/', '/activity', '/review', '/sources', '/messages', '/preview'):
            with self.subTest(path=path):
                response = self.client.get(path)
                scripts = [a for tag, a in Markup(response.text).nodes if tag == 'script']
                self.assertEqual(len(scripts), 1)
                integrity = scripts[0]['integrity']
                self.assertEqual(integrity, agenda_integrity())
                self.assertEqual(integrity, digest)
                self.assertEqual(scripts[0]['src'], '/static/agenda.js')
                self.assertIn('defer', scripts[0])
                self.assertRegex(response.text, r'<script [^>]+></script>')
                self.assertNotRegex(response.text, r'(?i)\son[a-z]+\s*=')
                csp = response.headers['content-security-policy']
                self.assertIn(f"script-src '{integrity}';", csp)
                self.assertNotIn('unsafe-', csp)
        for path in ('/activity/summary', '/static/style.css', '/static/agenda.js', '/api/events',
                     '/does-not-exist', '/sources/unknown'):
            self.assertIn("script-src 'none';", self.client.get(path).headers['content-security-policy'])

    def test_legacy_message_added_does_not_imply_a_calendar_action(self):
        for path in ('/messages/demo-bulletin', '/sources/message:demo-bulletin'):
            with self.subTest(path=path):
                text = self.client.get(path).text
                self.assertIn('<h3>Przetworzono bez działania</h3>', text)
                self.assertNotIn('<h3>Dodano</h3>', text)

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
            self.assertNotIn('Czas: 3 s', initial)
        attempt(4, False, 'ok', None, 42)
        attempt(3, True, 'failed', 'login_failed', 3)
        for path in ('/activity/summary', '/'):
            response = client.get(path)
            with self.subTest(path=path):
                self.assertEqual(response.status_code, 200)
                self.assertIn('Ostatni pełny sukces', response.text)
                self.assertNotIn('Ostatnie sprawdzenie nie powiodło się', response.text)
                self.assertIn('42 s', response.text)
                self.assertNotIn('login_failed', response.text)
                self.assertNotIn('Czas: 3 s', response.text)
        settings = response.text.split('class="service-data"', 1)[1].split('</section>', 1)[0]
        self.assertIn('Pełny sukces', settings)
        self.assertIn('Czas: 42 s', settings)

        attempt(2, False, 'failed', 'login_failed', 8)
        attempt(1, True, 'dry_run', None, 2)
        self.assertIn('Ostatnie sprawdzenie nie powiodło się', client.get('/activity/summary').text)
        failed = client.get('/').text
        self.assertIn('Czas: 8 s', failed)
        self.assertIn('login_failed', failed)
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
