import base64
from contextlib import closing, contextmanager, nullcontext
from dataclasses import replace
import hashlib
import json
import os
import time
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from app.google_oauth import (
    AUTH_URL, CALENDAR_LIST_URL, CERTS_URL, OWNED_EVENT_SCOPES, PICKER_SCOPES, SCOPES, TOKEN_URL, GoogleBinding, GoogleOAuth,
    GoogleOAuthError, GoogleOAuthSettings,
)

CLIENT_SECRET = 'synthetic-client-secret'
ACCESS = 'synthetic-access-token'
REFRESH = 'synthetic-refresh-token'
OWNER = 'librus-owner@example.test'
EMAIL = 'calendar-test@example.test'
TARGET = 'approved-test@calendar.example.test'
ORIGIN = 'https://private-dev.example.test:8446'


class OAuthTests(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.root = Path(self.home.name) / 'google-tokens'
        self.root.mkdir(mode=0o700)
        self.now = 1800000000
        self.settings = GoogleOAuthSettings(
            client_id='test.apps.googleusercontent.com', client_secret=CLIENT_SECRET,
            redirect_uri=ORIGIN + '/integrations/google/callback', token_directory=self.root,
            tailnet_owner=OWNER, expected_account_email=EMAIL, allowed_calendar_id=TARGET,
        )
        self.binding = None
        self.calls = []
        self.scope = ' '.join(sorted(OWNED_EVENT_SCOPES))
        self.selected = dict(id=TARGET, summary='Fikcyjny kalendarz', accessRole='owner', dataOwner=EMAIL)
        self.claims = dict(iss='https://accounts.google.com', aud=self.settings.client_id,
                           exp=self.now+60, sub='verified-sub', email=EMAIL, email_verified=True)
        self.grants = self.make_grants()

    def make_grants(self):
        return GoogleOAuth(
            self.settings, read_binding=lambda: self.binding, commit_binding=self.commit,
            authorize_binding=lambda candidate, expected: True, transport=self.transport,
            verify_id_token=lambda value, audience: self.claims, clock=lambda: self.now,
        )

    def commit(self, candidate, expected):
        if self.binding != expected:
            return False
        self.binding = candidate
        return True

    def transport(self, method, url, *, data=None, params=None, headers=None):
        self.calls.append((method,url,data,params,headers))
        if url == TOKEN_URL:
            if data['grant_type'] == 'refresh_token':
                return 200, dict(access_token=ACCESS, expires_in=1800, token_type='Bearer', scope=self.scope)
            return 200, dict(access_token=ACCESS, refresh_token=REFRESH, id_token='signed-synthetic',
                             expires_in=1800, token_type='Bearer', scope=self.scope)
        if url == CALENDAR_LIST_URL:
            if params.get('pageToken'):
                return 200, dict(items=[self.selected])
            return 200, dict(items=[
                dict(id='reader@example.test', summary='not visible', accessRole='reader'),
                dict(id='other@example.test', summary='not approved', accessRole='owner'),
            ], nextPageToken='synthetic-page2')
        if url.startswith(CALENDAR_LIST_URL + '/'):
            return 200, self.selected
        self.fail('unexpected transport URL')

    def start(self):
        url = self.grants.start(OWNER, 'browser')
        query = parse_qs(urlsplit(url).query)
        self.claims['nonce'] = query['nonce'][0]
        self.assertTrue(url.startswith(AUTH_URL+'?'))
        self.assertEqual(query['code_challenge_method'], ['S256'])
        self.assertEqual(query['access_type'], ['offline'])
        self.assertNotIn(CLIENT_SECRET, url)
        self.expected_challenge = query['code_challenge'][0]
        return query['state'][0]

    def callback(self):
        self.grants.callback(OWNER, 'browser', self.start(), 'one-time-code')

    def full(self, *, bound=False):
        self.callback()
        exchange = next(call[2] for call in reversed(self.calls) if call[1] == TOKEN_URL)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(exchange['code_verifier'].encode()).digest()).decode()
        self.assertEqual(self.expected_challenge,challenge.rstrip('='))
        view = self.grants.panel(OWNER, 'browser')
        self.assertEqual(view.status, 'choose')
        if self.settings.allowed_calendar_id:
            self.assertEqual([x.calendar_id for x in view.calendars], [TARGET])
        self.assertNotIn(REFRESH, repr(view))
        self.assertEqual(len(list(self.root.iterdir())), int(bound))
        selected = next(item for item in view.calendars if item.calendar_id == TARGET)
        preview = self.grants.preview(OWNER, 'browser', selected.choice)
        self.assertEqual(preview.status, 'preview')
        if not bound:
            self.assertIsNone(self.binding)
        self.assertNotIn(ACCESS, repr(preview))
        return preview

    def test_pin_limits_consent_and_grant_refresh(self):
        location = self.grants.start(OWNER, 'browser')
        query = parse_qs(urlsplit(location).query)
        self.assertEqual(set(query['scope'][0].split()), OWNED_EVENT_SCOPES)
        for scopes in (SCOPES, PICKER_SCOPES):
            with self.subTest(scopes=scopes):
                self.scope = ' '.join(sorted(scopes))
                with self.assertRaisesRegex(GoogleOAuthError, 'google_scope_mismatch'):
                    self.callback()
        self.assertTrue(all(call[1] == TOKEN_URL for call in self.calls))
        self.scope = ' '.join(sorted(OWNED_EVENT_SCOPES))
        bound = self.grants.confirm(OWNER, 'browser', self.full().confirmation)
        self.assertEqual(self.grants.require_verified_for_writes(), bound)

        self.binding = replace(bound, calendar_id='other@example.test')
        calls = list(self.calls)
        with self.assertRaisesRegex(GoogleOAuthError, 'google_binding_unavailable'):
            self.grants.token_supplier(self.binding)()
        self.assertEqual(self.calls, calls)

        self.binding = bound
        self.scope = ' '.join(sorted(SCOPES))
        with self.assertRaisesRegex(GoogleOAuthError, 'google_scope_mismatch'):
            self.grants.token_supplier(bound)()
        self.scope = ' '.join(sorted(OWNED_EVENT_SCOPES))
        self.assertEqual(self.grants.token_supplier(bound)(), ACCESS)

    def test_confirmation_must_remain_current_through_final_probe(self):
        preview = self.full()
        original = self.grants.transport

        def expire(*args, **kwargs):
            result = original(*args, **kwargs)
            self.now += 1000
            return result

        self.grants.transport = expire
        with self.assertRaisesRegex(GoogleOAuthError, 'google_binding_not_confirmed'):
            self.grants.confirm(OWNER, 'browser', preview.confirmation)
        self.assertIsNone(self.binding)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_reconciles_exceptional_sqlite_commits(self):
        from app.config import AppConfig
        from app.core import AppStore
        from app.google_binding import GoogleBindingState

        for phase in ('before', 'after', 'read_unavailable'):
            with self.subTest(phase=phase), tempfile.TemporaryDirectory(dir=self.home.name) as temp:
                root = Path(temp)
                self.root = root / 'tokens'
                self.root.mkdir(mode=0o700)
                with closing(AppStore(root / 'state.sqlite3', config=AppConfig())) as store:
                    gateway = GoogleBindingState(store, GoogleBinding, allow_first=True)
                    failed = False

                    def read_binding():
                        if phase == 'read_unavailable' and failed:
                            raise OSError('synthetic unavailable binding')
                        return gateway.read()

                    def commit(candidate, expected, **kwargs):
                        nonlocal failed
                        failed = True
                        if phase == 'after':
                            self.assertTrue(gateway.commit(candidate, expected, **kwargs))
                        raise OSError('synthetic commit failure')

                    self.grants = GoogleOAuth(replace(self.settings, token_directory=self.root),
                        read_binding=read_binding, commit_binding=commit, authorize_binding=gateway.authorize,
                        confirmation_lease=lambda: nullcontext(True), transport=self.transport,
                        verify_id_token=lambda value, aud: self.claims, clock=lambda: self.now)
                    preview = self.full()
                    with self.assertRaisesRegex(GoogleOAuthError, '^google_binding_commit_uncertain$'):
                        self.grants.confirm(OWNER, 'browser', preview.confirmation)
                    self.assertFalse(store.db.in_transaction)
                    bound = gateway.read()
                    self.assertEqual(bound is not None, phase == 'after')
                    grants = list(self.root.iterdir())
                    self.assertEqual(len(grants), int(phase != 'before'))
                    if bound is not None:
                        self.assertEqual(grants[0].name, bound.generation + '.json')
                        self.assertEqual(self.grants.load_active_grant(), bound)

    def test_pin_rejects_account_email_calendar_id_and_provider_primary_flag(self):
        self.settings = replace(self.settings, allowed_calendar_id=EMAIL.upper())
        with self.assertRaisesRegex(GoogleOAuthError, 'google_config_invalid'):
            self.make_grants()
        self.settings = replace(self.settings, allowed_calendar_id=TARGET)
        self.grants = self.make_grants()
        self.selected['primary'] = True
        self.callback()
        self.assertEqual(self.grants.panel(OWNER, 'browser').calendars, ())
        del self.selected['primary']
        preview = self.full()
        self.selected['primary'] = True
        with self.assertRaisesRegex(GoogleOAuthError, 'google_calendar_rights_changed'):
            self.grants.confirm(OWNER, 'browser', preview.confirmation)
        fields = [params['fields'] for _, url, _, params, _ in self.calls if url.startswith(CALENDAR_LIST_URL)]
        self.assertTrue(all('primary' in projection for projection in fields))
        self.assertIsNone(self.binding)

    def test_failed_cas_withdraws_only_new_grant(self):
        preview = self.full()
        other = self.root / ('c' * 32 + '.json')
        other.write_bytes(b'other generation')
        self.grants.commit_binding = lambda *_args, **_kwargs: False
        with self.assertRaisesRegex(GoogleOAuthError, 'google_binding_changed'):
            self.grants.confirm(OWNER, 'browser', preview.confirmation)
        self.assertIsNone(self.binding)
        self.assertEqual(list(self.root.iterdir()), [other])
        self.assertEqual(other.read_bytes(), b'other generation')

    def test_cleanup_preserves_unknown_same_name_successor(self):
        preview = self.full()
        renamed = self.root / 'moved-aside'
        successor = None

        def contested(candidate, *_args, **_kwargs):
            nonlocal successor
            successor = self.root / (candidate.generation + '.json')
            successor.rename(renamed)
            successor.write_bytes(b'unknown successor')
            return False

        self.grants.commit_binding = contested
        with self.assertRaisesRegex(GoogleOAuthError, 'google_binding_changed'):
            self.grants.confirm(OWNER, 'browser', preview.confirmation)
        self.assertEqual(successor.read_bytes(), b'unknown successor')
        self.assertTrue(renamed.is_file())
        self.assertIsNone(self.binding)

    def test_select_preview_fresh_read_single_cas_and_worker_supply(self):
        preview = self.full()
        self.grants.confirm(OWNER, 'browser', preview.confirmation)
        bound = self.grants.load_active_grant()
        self.assertEqual((bound.sub, bound.owner_email, bound.calendar_id), ('verified-sub', EMAIL, TARGET))
        self.assertEqual(self.grants.panel(OWNER, 'browser').status, 'connected')
        self.assertEqual(sum(url.startswith(CALENDAR_LIST_URL+'/') for _,url,*_ in self.calls), 2)
        token_file = self.root / (bound.generation + '.json')
        self.assertEqual(token_file.stat().st_mode & 0o777, 0o600)
        self.assertIn(REFRESH, token_file.read_text())
        self.assertNotIn(ACCESS, token_file.read_text())
        self.assertEqual(self.grants.token_supplier(bound)(), ACCESS)
        self.binding = GoogleBinding(bound.sub, bound.owner_email, bound.calendar_id, 'a'*32)
        with self.assertRaises(GoogleOAuthError):
            self.grants.token_supplier(bound)()

    def test_wrong_state_browser_owner_expiry_and_replay_never_exchange(self):
        state = self.start()
        for owner,browser,value in [
            ('wrong@example.test','browser',state), (OWNER,'other',state), (OWNER,'browser','wrong')
        ]:
            with self.assertRaises(GoogleOAuthError):
                self.grants.callback(owner,browser,value,'one-time-code')
        self.assertEqual(self.calls,[])
        self.grants.callback(OWNER,'browser',state,'one-time-code')
        with self.assertRaises(GoogleOAuthError):
            self.grants.callback(OWNER,'browser',state,'one-time-code')
        state = self.start()
        self.now += 1000
        with self.assertRaises(GoogleOAuthError):
            self.grants.callback(OWNER,'browser',state,'one-time-code')
        self.assertEqual(sum(url==TOKEN_URL for _,url,*_ in self.calls),1)

    def test_wrong_verified_account_nonce_and_partial_scope_never_query_calendars(self):
        for fault in ('email','nonce','scope','unverified','expiry','audience','issuer'):
            with self.subTest(fault=fault):
                state = self.start()
                saved_claims,saved_scope = self.claims.copy(),self.scope
                if fault=='email': self.claims['email']='wrong@example.test'
                if fault=='nonce': self.claims['nonce']='different'
                if fault=='scope': self.scope='openid email'
                if fault=='unverified': self.claims['email_verified']=False
                if fault=='expiry': self.claims['exp']=self.now-1
                if fault=='audience': self.claims['aud']='wrong'
                if fault=='issuer': self.claims['iss']='https://example.test'
                try:
                    with self.assertRaises(GoogleOAuthError):
                        self.grants.callback(OWNER,'browser',state,'one-time-code')
                finally:
                    self.claims,self.scope=saved_claims,saved_scope
        self.assertTrue(all(call[1]==TOKEN_URL for call in self.calls))
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertIsNone(self.binding)

    def test_submitted_id_cannot_be_chosen_and_lost_role_blocks_confirmation(self):
        self.callback()
        with self.assertRaises(GoogleOAuthError):
            self.grants.preview(OWNER,'browser',TARGET)
        calendar=self.grants.panel(OWNER,'browser').calendars[0]
        preview=self.grants.preview(OWNER,'browser',calendar.choice)
        self.selected={**self.selected,'accessRole':'writerWithoutPrivateAccess'}
        with self.assertRaises(GoogleOAuthError):
            self.grants.confirm(OWNER,'browser',preview.confirmation)
        self.assertIsNone(self.binding)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_unprotected_directory_fails_before_network(self):
        os.chmod(self.root,0o755)
        with self.assertRaises(GoogleOAuthError):
            self.grants.start(OWNER,'browser')
        self.assertEqual(self.calls, [])

    def test_history_gate_and_stale_preview_cannot_replace_binding(self):
        preview=self.full()
        self.binding=GoogleBinding('other-sub',EMAIL,TARGET,'f'*32)
        with self.assertRaises(GoogleOAuthError):
            self.grants.confirm(OWNER,'browser',preview.confirmation)
        self.assertEqual(self.binding.sub,'other-sub')
        self.assertEqual(list(self.root.iterdir()), [])

    def test_worker_refuses_symlink_mismatched_metadata_or_broad_grant_mode(self):
        preview=self.full()
        self.grants.confirm(OWNER,'browser',preview.confirmation)
        bound=self.grants.load_active_grant()
        token_file=self.root/(bound.generation+'.json')
        token_file.chmod(0o644)
        with self.assertRaises(GoogleOAuthError):
            self.grants.token_supplier(bound)()
        token_file.chmod(0o600)
        elsewhere=self.root/'different.json'
        token_file.rename(elsewhere)
        token_file.symlink_to(elsewhere)
        with self.assertRaises(GoogleOAuthError):
            self.grants.load_active_grant()
        self.assertEqual(sum(call[1]==TOKEN_URL for call in self.calls),1)

    def test_pinned_verifier_uses_public_certificate_and_rejects_other_signature(self):
        from google.auth import crypt, jwt
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa

        key_id='offline-test-key'
        private=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        bad_signer=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        def signer(key):
            return crypt.RSASigner.from_string(key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
            ),key_id)
        certificate=private.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        ).decode()
        self.grants.transport=lambda method,url,**kwargs: (
            (200,{key_id:certificate}) if (method,url)==('GET',CERTS_URL) else self.fail('unexpected cert host')
        )
        now=int(time.time())
        payload={'sub':'synthetic-sub','aud':self.settings.client_id,'exp':now+60,'iat':now-1}
        good=jwt.encode(signer(private),payload).decode()
        wrong=jwt.encode(signer(bad_signer),payload).decode()
        self.assertEqual(self.grants._verify_signed_token(good,self.settings.client_id),payload)
        with self.assertRaises(ValueError):
            self.grants._verify_signed_token(wrong,self.settings.client_id)
        with self.assertRaises(ValueError):
            self.grants._verify_signed_token(good,'wrong-audience')


    def test_writer_and_another_data_owner_are_visible_but_cannot_bind(self):
        self.settings = replace(self.settings, allowed_calendar_id=None)
        self.scope = ' '.join(sorted(SCOPES))
        self.grants = self.make_grants()
        for role, data_owner in (('writer',EMAIL), ('owner','different@example.test')):
            with self.subTest(role=role,data_owner=data_owner):
                self.selected={**self.selected,'accessRole':role,'dataOwner':data_owner}
                preview=self.full()
                self.assertEqual(preview.selected.role,role)
                self.assertFalse(preview.can_confirm)
                with self.assertRaises(GoogleOAuthError):
                    self.grants.confirm(OWNER,'browser',preview.confirmation)
                self.assertIsNone(self.binding)
                self.assertEqual(list(self.root.iterdir()),[])

    def test_confirmation_nonblocking_lease_covers_probe_grant_and_cas(self):
        preview=self.full()
        inside=False
        allow=False
        observed=[]
        transport=self.grants.transport
        @contextmanager
        def lease():
            nonlocal inside
            inside=allow
            try:
                yield allow
            finally:
                inside=False
        def google(method,url,**kwargs):
            if url.startswith(CALENDAR_LIST_URL+'/'):
                self.assertTrue(inside)
                self.assertEqual(list(self.root.iterdir()),[])
                observed.append('probe')
            return transport(method,url,**kwargs)
        def commit(candidate,expected,*,lease_held=False):
            self.assertTrue(lease_held and inside)
            self.assertTrue((self.root/(candidate.generation+'.json')).is_file())
            observed.append('commit')
            return self.commit(candidate,expected)
        self.grants.confirmation_lease=lease
        self.grants.commit_binding=commit
        self.grants.transport=google
        with self.assertRaisesRegex(GoogleOAuthError,'google_confirmation_busy'):
            self.grants.confirm(OWNER,'browser',preview.confirmation)
        self.assertEqual(observed,[])
        self.assertEqual(list(self.root.iterdir()),[])
        allow=True
        self.grants.confirm(OWNER,'browser',preview.confirmation)
        self.assertEqual(observed,['probe','commit'])
        binding=self.grants.load_active_grant()
        self.assertEqual((binding.access_role,binding.data_owner),('owner',EMAIL))

    def test_pinned_secondary_requires_explicit_account_ownership(self):
        self.selected.pop('dataOwner')
        preview = self.full()
        self.assertFalse(preview.can_confirm)
        with self.assertRaises(GoogleOAuthError):
            self.grants.confirm(OWNER, 'browser', preview.confirmation)
        self.assertIsNone(self.binding)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_reconnect_requires_same_reported_data_owner_and_preserves_generation(self):
        preview=self.full()
        self.grants.confirm(OWNER,'browser',preview.confirmation)
        original=self.grants.load_active_grant()
        self.selected.pop('dataOwner')
        preview=self.full(bound=True)
        self.assertFalse(preview.can_confirm)
        with self.assertRaises(GoogleOAuthError):
            self.grants.confirm(OWNER,'browser',preview.confirmation)
        self.assertEqual(self.grants.load_active_grant(),original)
        self.assertEqual(len(list(self.root.iterdir())),1)
