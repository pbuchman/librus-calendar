import hashlib
import logging
from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime
from unittest.mock import patch
import unittest
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from app.web import create_app
import test_google_oauth as oauth_fixture
from test_google_oauth import CLIENT_SECRET, ACCESS, REFRESH, OWNER, EMAIL, TARGET, ORIGIN, SCOPES
from test_web import FakeStore
from test_support import TEST_CONFIG


class GooglePickerWebTests(unittest.TestCase):
    def setUp(self):
        # Reuse the synthetic provider and filesystem fixtures without importing its test cases.
        self.oauth_fixture = oauth_fixture.OAuthTests()
        self.oauth_fixture.setUp()
        self.addCleanup(self.oauth_fixture.doCleanups)
        self.store = FakeStore()
        self.sync = []
        self.app = create_app(self.store, lambda: self.sync.append('request'), config=TEST_CONFIG,
                              owner=OWNER, hosts={urlsplit(ORIGIN).netloc},
                              trusted_serve=lambda request: request.client.port == 1234,
                              google_integration=self.oauth_fixture.grants)
        self.client = TestClient(self.app, base_url=ORIGIN, client=('127.0.0.1',1234),
                                 headers={'Tailscale-User-Login':OWNER})
        origin_key = hashlib.sha256(urlsplit(ORIGIN).netloc.encode()).hexdigest()[:16]
        self.csrf_name = '__Host-librus_csrf_' + origin_key
        self.oidc_name = self.oauth_fixture.grants.session_cookie

    def page(self, location='/'):
        response = self.client.get(location)
        self.assertEqual(response.status_code,200)
        return response

    def post(self,path,data=None,origin=ORIGIN):
        return self.client.post(path,data={'csrf':self.client.cookies[self.csrf_name],**(data or {})},
                                headers={'origin':origin}, follow_redirects=False)

    def test_status_refresh_does_not_open_oauth_or_read_google(self):
        with patch.object(self.oauth_fixture.grants, 'panel', side_effect=AssertionError('status only')):
            response = self.page('/activity/summary')
        self.assertEqual(response.headers['cache-control'], 'no-store')
        self.assertNotIn('form', response.text)
        self.assertFalse(self.oauth_fixture.calls)
        self.assertFalse(self.sync)
        self.assertNotIn('class="environment"', self.page().text)
        self.assertIn('tabindex="-1" aria-labelledby="google-calendar-title"', self.page().text)

    def test_google_settings_are_reachable_from_state_without_loading_oauth_in_preview(self):
        destination = '/activity?settings=google#google-calendar'
        with (patch.object(self.store, 'latest_agenda_plan', return_value=None, create=True),
              patch.object(self.oauth_fixture.grants, 'panel', side_effect=AssertionError('preview is read-only'))):
            preview = self.page('/preview').text
        self.assertIn(f'id="menu-google" class="app-tab" href="{destination}"', preview)
        self.assertNotIn('id="google-calendar"', preview)
        target = self.page(destination).text
        self.assertIn(f'id="menu-google" class="app-tab" href="{destination}" aria-current="page"', target)
        self.assertIn('id="settings" class="settings" open', target)
        self.assertIn('id="google-calendar"', target)
        self.assertFalse(self.oauth_fixture.calls)
        self.assertFalse(self.sync)

    def start_callback(self):
        home = self.page()
        self.assertIn('Połącz Google',home.text)
        self.assertIn('https://accounts.google.com',home.headers['content-security-policy'])
        response = self.post('/integrations/google/start')
        self.assertEqual(response.status_code,303)
        cookie = response.headers['set-cookie']
        self.assertIn('HttpOnly',cookie)
        self.assertIn('Secure',cookie)
        self.assertIn('SameSite=lax',cookie)
        self.assertIn(self.oidc_name,cookie)
        self.assertNotIn('Domain=',cookie)
        query=parse_qs(urlsplit(response.headers['location']).query)
        self.oauth_fixture.claims['nonce']=query['nonce'][0]
        return query['state'][0]

    def callback(self,state,code='synthetic-code'):
        return self.client.get('/integrations/google/callback',params={'state':state,'code':code},
                               follow_redirects=False)

    def test_pinned_picker_and_normal_app_use_verified_tailscale_unix_authority(self):
        import os
        from pathlib import Path
        import tempfile

        from app.dev_socket import is_unix_request, mark_unix_requests, unix_listener

        active = True
        app = create_app(self.store, lambda: self.sync.append('request'), config=TEST_CONFIG,
                         owner=OWNER, hosts={urlsplit(ORIGIN).netloc},
                         trusted_serve=lambda request: active and is_unix_request(request),
                         google_integration=self.oauth_fixture.grants, dev_unix_transport=True)
        headers = {'Host': 'localhost', 'X-Forwarded-Proto': 'https',
                   'X-Forwarded-Host': urlsplit(ORIGIN).netloc, 'Tailscale-User-Login': OWNER}
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / 'private'
            directory.mkdir(mode=0o700)
            path = directory / 'web.sock'
            with unix_listener(path, os.geteuid()) as (_, identity):
                marked = mark_unix_requests(app, path, os.geteuid(), identity)

                async def emulate_uds_asgi(scope, receive, send):
                    await marked({**scope, 'client': None}, receive, send)

                with TestClient(emulate_uds_asgi, base_url=ORIGIN, headers=headers) as client:
                    self.client = client
                    self.assertIn('class="environment">DEV</strong>', self.page().text)
                    state = self.start_callback()
                    self.assertEqual(self.callback(state).status_code, 303)
                    self.assertIn('Wybierz kalendarz', self.page().text)
                    browser = client.cookies[self.oidc_name]
                    choice = self.oauth_fixture.grants.panel(OWNER, browser).calendars[0].choice
                    self.assertEqual(self.post('/integrations/google/preview', {'calendar': choice}).status_code, 303)
                    confirmation = self.oauth_fixture.grants.panel(OWNER, browser).confirmation
                    self.assertEqual(self.post('/integrations/google/confirm', {'confirmation': confirmation}).status_code, 303)
                    self.assertEqual(self.oauth_fixture.binding.calendar_id, TARGET)
                    self.assertEqual(client.get('/api/events').json(), [])
                    self.assertEqual(self.post('/sync', origin='https://localhost').status_code, 403)
                    self.assertEqual(self.post('/sync').status_code, 303)
                    self.assertEqual(self.sync, ['request'])
                    self.assertEqual(self.post('/writes', {'paused': 'false'}).status_code, 303)
                    self.assertFalse(self.store.paused)
                    calls = list(self.oauth_fixture.calls)
                    active = False
                    self.assertEqual(self.callback(state).status_code, 403)
                    self.assertEqual(self.oauth_fixture.calls, calls)
                    active = True
                    for changed in ({'Host': urlsplit(ORIGIN).netloc}, {'X-Forwarded-Host': 'other.example.test'},
                                    {'Tailscale-Funnel-Request': 'true'}, {'Tailscale-User-Login': 'guest@example.test'}):
                        self.assertEqual(client.get('/', headers=changed).status_code, 403)
                with TestClient(marked, base_url=ORIGIN, headers=headers) as tcp:
                    self.assertEqual(tcp.get('/').status_code, 403)

    def test_same_hostname_port_has_own_cookies_and_hourly_schedule(self):
        primary = self.page()
        self.assertIn('Co pełną godzinę', primary.text)
        self.assertIn('Secure', primary.headers['set-cookie'])
        first_csrf = self.client.cookies[self.csrf_name]
        other_origin = ORIGIN.replace(':8446', ':8445')
        fixture = self.oauth_fixture
        other_google = oauth_fixture.GoogleOAuth(
            replace(fixture.settings, redirect_uri=other_origin + '/integrations/google/callback'),
            read_binding=lambda: None, commit_binding=fixture.commit,
        )
        self.assertNotEqual(other_google.session_cookie, self.oidc_name)
        with patch.dict('os.environ', {'LIBRUS_SYNC_MINUTE': '15'}):
            other_app = create_app(self.store, lambda: None, config=TEST_CONFIG, owner=OWNER,
                                   hosts={urlsplit(other_origin).netloc}, trusted_serve=lambda request: True,
                                   google_integration=other_google, now=lambda: datetime.fromisoformat('2030-01-03T10:16:00+01:00'))
        with TestClient(other_app, base_url=other_origin, client=('127.0.0.1', 1234),
                        cookies=self.client.cookies, headers={'Tailscale-User-Login': OWNER}) as other:
            page = other.get('/')
            self.assertIn('Co godzinę o :15', page.text)
            self.assertIn('03.01.2030, 11:15', page.text)
            self.assertNotIn(self.csrf_name, page.headers['set-cookie'])
            self.assertEqual(other.cookies[self.csrf_name], first_csrf)
            rejected = other.post('/integrations/google/start', data={'csrf': first_csrf},
                                  headers={'origin': other_origin})
            self.assertEqual(rejected.status_code, 403)

    def test_write_resume_delegates_to_instance_guard(self):
        from app.config import ConfigurationError

        allowed = False
        checks = []

        def resume():
            checks.append(allowed)
            if not allowed:
                raise ConfigurationError('synthetic_invalid_provider_profile')
            self.store.set_writes_paused(False)

        app = create_app(self.store, config=TEST_CONFIG, owner=OWNER, hosts={urlsplit(ORIGIN).netloc},
                         trusted_serve=lambda request: True, resume_writes=resume)
        with TestClient(app, base_url=ORIGIN, client=('127.0.0.1', 1234),
                        headers={'Tailscale-User-Login': OWNER}) as self.client:
            self.page()
            denied = self.post('/writes', {'paused': 'false'})
            self.assertEqual(denied.status_code, 409)
            self.assertNotIn('synthetic_invalid_provider_profile', denied.text)
            self.assertTrue(self.store.paused)
            allowed = True
            self.assertEqual(self.post('/writes', {'paused': 'false'}).status_code, 303)
            self.assertFalse(self.store.paused)
            self.assertEqual(self.post('/writes', {'paused': 'true'}).status_code, 303)
            self.assertTrue(self.store.paused)
        self.assertEqual(checks, [False, True])

    def test_owner_only_no_login_csrf_bypass_or_prod_fallback(self):
        self.page()
        self.assertEqual(self.post('/integrations/google/start',origin='https://evil.example.test').status_code,403)
        self.assertEqual(self.client.post('/integrations/google/start',data={},headers={'origin':ORIGIN}).status_code,403)
        spoof = TestClient(self.app,base_url=ORIGIN,client=('127.0.0.1',9999),
                           headers={'Tailscale-User-Login':OWNER})
        self.assertEqual(spoof.get('/').status_code,403)
        with TestClient(self.app, base_url=ORIGIN, client=('127.0.0.1', 1234),
                        headers={'Tailscale-User-Login':'different@example.test'}) as nonowner:
            self.assertEqual(nonowner.get('/').status_code,403)
            self.assertEqual(nonowner.get('/integrations/google/callback').status_code,403)
        duplicate = [('Tailscale-User-Login',OWNER), ('Tailscale-User-Login',OWNER)]
        with TestClient(self.app,base_url=ORIGIN,client=('127.0.0.1',1234)) as client:
            self.assertEqual(client.get('/',headers=duplicate).status_code,403)
            client.headers['Tailscale-User-Login']=OWNER
            self.assertEqual(client.get('/',headers={'Host':'evil.example.test'}).status_code,403)
        self.assertEqual(self.post('/sync').status_code,503)
        self.assertFalse(self.store.requested)
        self.assertEqual(self.sync,[])
        with self.assertRaisesRegex(ValueError, 'unix_web_requires'):
            create_app(self.store, config=TEST_CONFIG, dev_unix_transport=True)
        self.assertEqual(self.oauth_fixture.calls,[])

    def test_connected_only_by_confirm_and_never_renders_secrets(self):
        self.oauth_fixture.selected.pop('summaryOverride',None)
        self.oauth_fixture.selected['summary'] = '<script>fake name</script>'
        state=self.start_callback()
        redirect=self.callback(state)
        self.assertEqual(redirect.status_code,303)
        self.assertEqual(redirect.headers['referrer-policy'],'no-referrer')
        self.assertNotIn(state,redirect.headers['location'])
        self.assertNotIn('synthetic-code',redirect.headers['location'])
        self.assertIsNone(self.oauth_fixture.binding)
        self.assertEqual(self.sync,[])
        html=self.page(redirect.headers['location']).text
        self.assertIn('Wybierz kalendarz',html)
        self.assertIn('&lt;script&gt;fake name&lt;/script&gt;',html)
        self.assertNotIn('<script>fake name</script>',html)
        self.assertNotIn('not approved',html)
        browser=self.client.cookies[self.oidc_name]
        choice=self.oauth_fixture.grants.panel(OWNER,browser).calendars[0].choice
        self.assertEqual(self.post('/integrations/google/preview',{'calendar':TARGET}).status_code,303)
        self.assertIsNone(self.oauth_fixture.binding)
        self.assertEqual(self.post('/integrations/google/preview',{'calendar':choice}).status_code,303)
        review=self.page().text
        self.assertIn('Potwierdź ten kalendarz',review)
        preview=self.oauth_fixture.grants.panel(OWNER,browser)
        self.assertEqual(self.post('/integrations/google/confirm',{'confirmation':preview.confirmation}).status_code,303)
        self.assertEqual(self.oauth_fixture.binding.calendar_id,TARGET)
        self.assertEqual(self.sync,[])
        connected=self.page().text
        self.assertIn('Połączony',connected)
        self.assertIn(EMAIL,connected)
        for text in (html,review,connected,self.client.get('/api/status').text):
            for secret in (CLIENT_SECRET, ACCESS, REFRESH, 'synthetic-code', 'signed-synthetic', state):
                self.assertNotIn(secret,text)
        self.assertEqual(self.post('/sync').status_code,303)
        self.assertEqual(self.sync,['request'])

    def test_denied_and_cancelled_picker_leave_calendar_unbound(self):
        state = self.start_callback()
        refusal = self.client.get('/integrations/google/callback', params={'state': state, 'error': 'access_denied'},
                                  follow_redirects=False)
        self.assertEqual(refusal.status_code, 303)
        failed = self.page(refusal.headers['location'])
        self.assertIn('Nie udało się dokończyć połączenia', failed.text)
        self.assertNotIn('access_denied', failed.text)
        self.assertFalse(self.oauth_fixture.calls)
        self.assertIsNone(self.oauth_fixture.binding)
        state = self.start_callback()
        self.assertEqual(self.callback(state).status_code, 303)
        choosing = self.page()
        self.assertIn('Wybierz kalendarz', choosing.text)
        self.assertIn('id="calendar-hint"', choosing.text)
        browser = self.client.cookies[self.oidc_name]
        choice = self.oauth_fixture.grants.panel(OWNER, browser).calendars[0].choice
        self.assertEqual(self.post('/integrations/google/cancel', origin='http://localhost').status_code, 403)
        self.assertEqual(self.post('/integrations/google/cancel').status_code, 303)
        self.assertEqual(self.oauth_fixture.grants.panel(OWNER, browser).status, 'unconnected')
        self.assertEqual(self.post('/integrations/google/preview', {'calendar': choice}).status_code, 303)
        self.assertNotIn('Potwierdź ten kalendarz', self.page().text)
        self.assertIsNone(self.oauth_fixture.binding)
        self.assertFalse(self.sync)

    def test_callback_upstream_error_and_duplicate_parameters_sanitized(self):
        state=self.start_callback()
        duplicate=self.client.get('/integrations/google/callback',
                                  params=[('state',state),('state',state),('code','fake')],follow_redirects=False)
        self.assertEqual(duplicate.status_code,303)
        self.assertEqual(self.oauth_fixture.calls,[])
        def fail(*args,**kwargs):
            raise RuntimeError(CLIENT_SECRET+' error in GOOGLE_TOKEN')
        self.oauth_fixture.grants.transport=fail
        with self.assertNoLogs('app.google_oauth',level=logging.DEBUG):
            response=self.callback(state)
        self.assertEqual(response.status_code,303)
        self.assertNotIn(CLIENT_SECRET,response.text+str(response.headers))
        self.assertEqual(self.page(response.headers['location']).status_code,200)
        self.assertIsNone(self.oauth_fixture.binding)


    def test_writer_ui_rejects_confirmation_and_busy_confirmation_has_retry_copy(self):
        fixture = self.oauth_fixture
        fixture.settings = replace(fixture.settings, allowed_calendar_id=None)
        fixture.scope = ' '.join(sorted(SCOPES))
        fixture.grants = fixture.make_grants()
        app = create_app(self.store, lambda: None, config=TEST_CONFIG, owner=OWNER,
                         hosts={urlsplit(ORIGIN).netloc}, trusted_serve=lambda request: True,
                         google_integration=fixture.grants)
        self.client = TestClient(app, base_url=ORIGIN, client=('127.0.0.1', 1234),
                                 headers={'Tailscale-User-Login': OWNER})
        for role in ('writer','owner'):
            with self.subTest(role=role):
                self.oauth_fixture.selected['accessRole']=role
                state=self.start_callback()
                self.callback(state)
                browser=self.client.cookies[self.oidc_name]
                calendars = fixture.grants.panel(OWNER, browser).calendars
                choice = next(item.choice for item in calendars if item.calendar_id == TARGET)
                self.post('/integrations/google/preview',{'calendar':choice})
                preview=self.oauth_fixture.grants.panel(OWNER,browser)
                if role=='writer':
                    text=self.page().text
                    self.assertIn('Kalendarz współdzielony',text)
                    self.assertNotIn('Potwierdź ten kalendarz',text)
                    self.assertEqual(self.post('/integrations/google/cancel').status_code,303)
                else:
                    self.oauth_fixture.grants.confirmation_lease=lambda: nullcontext(False)
                    response=self.post('/integrations/google/confirm',{'confirmation':preview.confirmation})
                    self.assertIn('notice=google_busy',response.headers['location'])
                    self.assertIn('Trwa synchronizacja',self.page(response.headers['location']).text)
                self.assertIsNone(self.oauth_fixture.binding)
