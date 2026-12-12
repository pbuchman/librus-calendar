"""Private Google account and Calendar binding; never calls an Events endpoint."""
from __future__ import annotations

import base64
from contextlib import nullcontext
import hashlib
import hmac
import json
import os
import re
import secrets
import stat
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

CALLBACK_PATH = '/integrations/google/callback'
AUTH_URL = 'https://accounts.google.com/o/oauth2/v2/auth'
TOKEN_URL = 'https://oauth2.googleapis.com/token'
CERTS_URL = 'https://www.googleapis.com/oauth2/v1/certs'
CALENDAR_LIST_URL = 'https://www.googleapis.com/calendar/v3/' + 'users/me/calendarList'
PICKER_SCOPES = frozenset({'openid', 'email', 'https://www.googleapis.com/auth/calendar.calendarlist.readonly'})
SCOPES = PICKER_SCOPES | {'https://www.googleapis.com/auth/calendar.events'}
OWNED_EVENT_SCOPES = PICKER_SCOPES | {'https://www.googleapis.com/auth/calendar.events.owned'}
ISSUERS = {'accounts.google.com', 'https://accounts.google.com'}
FIELDS = 'id,summary,summaryOverride,timeZone,accessRole,dataOwner,deleted,hidden,primary'
FLOW_LIFETIME = 600
SAFE_GENERATION = re.compile(r'[0-9a-f]{32}\Z')


class GoogleOAuthError(RuntimeError):
    """Only fixed error categories, never upstream response text or credentials."""


@dataclass(frozen=True)
class GoogleOAuthSettings:
    client_id: str = field(repr=False)
    client_secret: str = field(repr=False)
    redirect_uri: str
    token_directory: Path = field(repr=False)
    tailnet_owner: str
    expected_account_email: str
    allowed_calendar_id: str | None = None
    mode: str = 'production'


@dataclass(frozen=True)
class GoogleBinding:
    sub: str
    owner_email: str
    calendar_id: str
    generation: str
    access_role: str = ''
    data_owner: str = ''


@dataclass(frozen=True)
class CalendarChoice:
    choice: str
    calendar_id: str
    name: str
    role: str
    data_owner: str
    timezone: str


@dataclass(frozen=True)
class CalendarPanel:
    status: str
    account_email: str = ''
    calendars: tuple[CalendarChoice, ...] = ()
    selected: CalendarChoice | None = None
    confirmation: str | None = field(default=None, repr=False)
    can_confirm: bool = False
    calendar_id: str = ''


@dataclass
class _Flow:
    owner: str
    deadline: float
    state: str = field(repr=False)
    nonce: str = field(repr=False)
    verifier: str = field(repr=False)


@dataclass
class _Pending:
    owner: str
    deadline: float
    sub: str
    email: str
    issuer: str
    access: str = field(repr=False)
    refresh: str = field(repr=False)
    scopes: frozenset[str]
    choices: dict[str, CalendarChoice]
    baseline: GoogleBinding | None
    preview: CalendarChoice | None = None
    confirmation: str | None = field(default=None, repr=False)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _transport(method, url, *, data=None, params=None, headers=None):
    if params:
        url += '?' + urlencode(params)
    body = urlencode(data).encode('ascii') if data is not None else None
    request = Request(url, method=method, data=body, headers=headers or {})
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    try:
        with opener.open(request, timeout=10) as response:
            result = response.read(2_000_001)
            if len(result) > 2_000_000:
                raise GoogleOAuthError('google_response_invalid')
            return response.status, json.loads(result)
    except HTTPError as error:
        # Never pass URLs, headers, provider error bodies or exception chains to web/logs.
        error.close()
        return error.code, {}
    except (OSError, ValueError):
        raise GoogleOAuthError('google_connection_failed') from None


def _text(value, *, maximum=2048):
    return isinstance(value, str) and 0 < len(value) <= maximum and not any(
        ord(char) < 32 or ord(char) == 127 for char in value
    )


def _safe_id(value):
    return _text(value, maximum=1024) and value == value.strip() and value.lower() != 'primary'


def _scopes(value, expected=SCOPES):
    if not isinstance(value, str):
        raise GoogleOAuthError('google_scope_missing')
    result = frozenset('email' if scope == 'https://www.googleapis.com/auth/userinfo.email' else scope
                       for scope in value.split())
    if result != expected:
        raise GoogleOAuthError('google_scope_mismatch')
    return result


class GoogleOAuth:
    def __init__(self, settings: GoogleOAuthSettings, *, read_binding, commit_binding,
                 authorize_binding=None, confirmation_lease=None, grant_health=None, transport=_transport,
                 verify_id_token=None, clock=time.time):
        self.settings = settings
        self.read_binding = read_binding
        self.commit_binding = commit_binding
        self.authorize_binding = authorize_binding or (lambda candidate, expected: False)
        self.confirmation_lease = confirmation_lease
        self.grant_health = grant_health
        self.transport = transport
        self.verify_id_token = verify_id_token or self._verify_signed_token
        self.clock = clock
        self._lock = threading.RLock()
        self._flows = {}
        self._pending = {}
        self._tokens = {}
        if (
            settings.mode != 'production' or not _text(settings.client_id)
            or not _text(settings.client_secret) or not _text(settings.tailnet_owner)
            or not _text(settings.expected_account_email) or not Path(settings.token_directory).is_absolute()
            or (settings.allowed_calendar_id is not None
                and (not _safe_id(settings.allowed_calendar_id)
                     or settings.allowed_calendar_id.casefold() == settings.expected_account_email.casefold()))
        ):
            raise GoogleOAuthError('google_config_invalid')
        try:
            uri = urlsplit(settings.redirect_uri)
            if (uri.scheme != 'https' or uri.path != CALLBACK_PATH or uri.query or uri.fragment
                    or uri.username is not None or not uri.hostname or uri.hostname in {'localhost', '127.0.0.1', '::1'}
                    or settings.redirect_uri != 'https://' + uri.netloc + CALLBACK_PATH
                    or uri.port == 0):
                raise ValueError
        except ValueError:
            raise GoogleOAuthError('google_callback_invalid') from None
        self.host = uri.netloc
        origin_key = hashlib.sha256(self.host.encode('utf-8')).hexdigest()[:16]
        self.session_cookie = '__Host-librus_google_' + origin_key

    @property
    def requested_scopes(self):
        return OWNED_EVENT_SCOPES if self.settings.allowed_calendar_id is not None else SCOPES

    def _account(self, owner):
        if not isinstance(owner, str) or owner != self.settings.tailnet_owner:
            raise GoogleOAuthError('google_owner_required')

    def _directory(self):
        try:
            path = Path(self.settings.token_directory)
            if path.resolve(strict=True) != path:
                raise OSError
            fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            info = os.fstat(fd)
            if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
                os.close(fd)
                raise OSError
            return fd
        except (OSError, RuntimeError):
            raise GoogleOAuthError('google_private_grant_directory_required') from None

    def _request(self, method, url, **kwargs):
        try:
            status, value = self.transport(method, url, **kwargs)
        except Exception:
            raise GoogleOAuthError('google_connection_failed') from None
        if status != 200 or not isinstance(value, dict):
            raise GoogleOAuthError('google_access_unavailable')
        return value

    def _token_response(self, value):
        access, expires = value.get('access_token'), value.get('expires_in')
        if (not _text(access, maximum=8192) or type(expires) is not int or not 1 <= expires <= 86400
                or str(value.get('token_type', '')).lower() != 'bearer'):
            raise GoogleOAuthError('google_token_invalid')
        return access, expires

    def _verify_signed_token(self, token, audience):
        from google.auth import jwt

        header = jwt.decode_header(token)
        if header.get('alg') != 'RS256' or not _text(header.get('kid'), maximum=128):
            raise GoogleOAuthError('google_identity_invalid')
        certs = self._request('GET', CERTS_URL)
        return jwt.decode(token, certs=certs, audience=audience)

    def _drop_expired(self):
        for entries in (self._flows, self._pending):
            for key, entry in tuple(entries.items()):
                if entry.deadline <= self.clock():
                    del entries[key]

    def start(self, owner, browser):
        self._account(owner)
        if not _text(browser, maximum=128):
            raise GoogleOAuthError('google_browser_session_required')
        fd = self._directory()
        os.close(fd)
        with self._lock:
            self._drop_expired()
            if browser not in self._flows and len(self._flows) >= 16:
                raise GoogleOAuthError('google_too_many_sessions')
            flow = _Flow(owner, self.clock() + FLOW_LIFETIME, secrets.token_urlsafe(32),
                         secrets.token_urlsafe(32), secrets.token_urlsafe(64))
            self._flows[browser] = flow
            self._pending.pop(browser, None)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(flow.verifier.encode('ascii')).digest()).rstrip(b'=')
        return AUTH_URL + '?' + urlencode({
            'client_id': self.settings.client_id, 'redirect_uri': self.settings.redirect_uri,
            'response_type': 'code', 'scope': ' '.join(sorted(self.requested_scopes)), 'access_type': 'offline',
            'prompt': 'consent select_account', 'include_granted_scopes': 'false',
            'state': flow.state, 'nonce': flow.nonce, 'code_challenge': challenge.decode('ascii'),
            'code_challenge_method': 'S256',
        })

    def callback(self, owner, browser, state, code):
        self._account(owner)
        with self._lock:
            self._drop_expired()
            flow = self._flows.get(browser)
            if (not flow or flow.owner != owner or not isinstance(state, str) or not state.isascii()
                    or not hmac.compare_digest(flow.state, state)):
                raise GoogleOAuthError('google_callback_session_invalid')
            del self._flows[browser]
            if not _text(code, maximum=4096):
                raise GoogleOAuthError('google_consent_cancelled')
            fd = self._directory()
            os.close(fd)
            result = self._request('POST', TOKEN_URL, data={
                'code': code, 'grant_type': 'authorization_code', 'redirect_uri': self.settings.redirect_uri,
                'client_id': self.settings.client_id, 'client_secret': self.settings.client_secret,
                'code_verifier': flow.verifier,
            })
            access, expires = self._token_response(result)
            access_deadline = self.clock() + expires
            scopes = _scopes(result.get('scope'), self.requested_scopes)
            refresh, identity_token = result.get('refresh_token'), result.get('id_token')
            if not _text(refresh, maximum=8192) or not _text(identity_token, maximum=32768):
                raise GoogleOAuthError('google_offline_consent_required')
            try:
                claims = self.verify_id_token(identity_token, self.settings.client_id)
            except Exception:
                raise GoogleOAuthError('google_identity_invalid') from None
            if (not isinstance(claims, dict) or claims.get('iss') not in ISSUERS
                    or claims.get('aud') != self.settings.client_id or claims.get('nonce') != flow.nonce
                    or type(claims.get('exp')) is not int or claims['exp'] <= self.clock()
                    or not _text(claims.get('sub'), maximum=255) or claims.get('email_verified') is not True
                    or not _text(claims.get('email'), maximum=254)
                    or claims['email'].casefold() != self.settings.expected_account_email.casefold()):
                raise GoogleOAuthError('google_identity_mismatch')
            baseline = self.read_binding()
            if baseline is not None and baseline.sub != claims['sub']:
                raise GoogleOAuthError('google_identity_mismatch')
            if len(self._pending) >= 16:
                raise GoogleOAuthError('google_too_many_sessions')
            choices = self._calendar_choices(access)
            pending_deadline = min(flow.deadline, access_deadline)
            if self.clock() >= pending_deadline:
                raise GoogleOAuthError('google_callback_session_invalid')
            self._pending[browser] = _Pending(
                owner, pending_deadline, claims['sub'], claims['email'],
                'https://accounts.google.com', access, refresh, scopes, choices, baseline,
            )

    def _permitted_id(self, calendar_id):
        pinned = self.settings.allowed_calendar_id
        return _safe_id(calendar_id) and (pinned is None or calendar_id == pinned)

    def _choice(self, item, choice):
        if not isinstance(item, dict):
            return None
        calendar_id, role = item.get('id'), item.get('accessRole')
        if (not self._permitted_id(calendar_id) or role not in ('owner', 'writer')
                or (self.settings.allowed_calendar_id is not None
                    and (role != 'owner' or item.get('primary', False) is not False))
                or item.get('deleted') is True or item.get('hidden') is True):
            return None
        name = item.get('summaryOverride') or item.get('summary')
        data_owner, timezone = item.get('dataOwner'), item.get('timeZone')
        if data_owner not in ('', None) and not _text(data_owner, maximum=254):
            return None
        return CalendarChoice(
            choice, calendar_id, name if _text(name, maximum=512) else calendar_id,
            role, data_owner if _text(data_owner, maximum=254) else '',
            timezone if _text(timezone, maximum=128) else '',
        )

    def _calendar_choices(self, access):
        choices, ids, tokens = {}, set(), set()
        page = None
        for _ in range(50):
            params = {'maxResults': 250, 'fields': 'nextPageToken,items(' + FIELDS + ')'}
            if page is not None:
                params['pageToken'] = page
            payload = self._request('GET', CALENDAR_LIST_URL, params=params,
                                    headers={'Authorization': 'Bearer ' + access})
            items = payload.get('items', [])
            if not isinstance(items, list):
                raise GoogleOAuthError('google_calendar_list_invalid')
            for item in items:
                choice = self._choice(item, secrets.token_urlsafe(24))
                if choice and choice.calendar_id not in ids:
                    ids.add(choice.calendar_id)
                    choices[choice.choice] = choice
            page = payload.get('nextPageToken')
            if page is None:
                return choices
            if not _text(page) or page in tokens:
                break
            tokens.add(page)
        raise GoogleOAuthError('google_calendar_list_incomplete')

    def _probe(self, pending, selected):
        if not self._permitted_id(selected.calendar_id):
            raise GoogleOAuthError('google_calendar_not_allowed')
        item = self._request('GET', CALENDAR_LIST_URL + '/' + quote(selected.calendar_id, safe=''),
                             params={'fields': FIELDS}, headers={'Authorization': 'Bearer ' + pending.access})
        checked = self._choice(item, selected.choice)
        if (not checked or checked.calendar_id != selected.calendar_id
                or checked.role != selected.role or checked.data_owner != selected.data_owner):
            raise GoogleOAuthError('google_calendar_rights_changed')
        return checked

    def _candidate(self, pending, item, generation=''):
        return GoogleBinding(pending.sub, pending.email, item.calendar_id, generation,
                             item.role, item.data_owner)

    def _allowed_binding(self, pending, selected):
        expected = pending.baseline
        candidate = self._candidate(pending, selected)
        # Ordinary writer access is not proof of equivalent owner-visible reminders.
        return (candidate.access_role == 'owner'
                and ((not candidate.data_owner and self.settings.allowed_calendar_id is None)
                     or candidate.data_owner.casefold() == candidate.owner_email.casefold())
                and self.read_binding() == expected
                and (expected is None or (
                    expected.sub == candidate.sub
                    and expected.owner_email.casefold() == candidate.owner_email.casefold()
                    and expected.calendar_id == candidate.calendar_id
                    and expected.access_role == candidate.access_role
                    and expected.data_owner == candidate.data_owner
                ))
                and bool(self.authorize_binding(candidate, expected)))

    def panel(self, owner, browser):
        self._account(owner)
        with self._lock:
            self._drop_expired()
            pending = self._pending.get(browser)
            if pending is not None and pending.owner == owner:
                if pending.preview:
                    return CalendarPanel('preview', pending.email, selected=pending.preview,
                                         confirmation=pending.confirmation,
                                         can_confirm=self._allowed_binding(pending, pending.preview))
                return CalendarPanel('choose', pending.email, tuple(pending.choices.values()))
            bound = self.read_binding()
            if not bound:
                return CalendarPanel('unconnected')
            try:
                self.load_active_grant()
            except GoogleOAuthError:
                return CalendarPanel('reconnect', bound.owner_email, calendar_id=bound.calendar_id)
            state = 'reconnect' if self.grant_health and self.grant_health(bound) == 'reconnect' else 'connected'
            return CalendarPanel(state, bound.owner_email, calendar_id=bound.calendar_id)

    def preview(self, owner, browser, value):
        self._account(owner)
        with self._lock:
            self._drop_expired()
            pending = self._pending.get(browser)
            item = pending.choices.get(value) if pending and pending.owner == owner else None
            if not item:
                raise GoogleOAuthError('google_use_listed_calendar')
            pending.preview = self._probe(pending, item)
            pending.confirmation = secrets.token_urlsafe(32)
            return self.panel(owner, browser)

    def cancel(self, owner, browser):
        self._account(owner)
        with self._lock:
            self._flows.pop(browser, None)
            self._pending.pop(browser, None)

    def confirm(self, owner, browser, confirmation):
        self._account(owner)
        with self._lock:
            self._drop_expired()
            pending = self._pending.get(browser)
            if (not pending or pending.owner != owner or not pending.preview or not pending.confirmation
                    or not isinstance(confirmation, str) or not confirmation.isascii()
                    or not hmac.compare_digest(pending.confirmation, confirmation)):
                raise GoogleOAuthError('google_binding_not_confirmed')
            # Hold the same nonblocking cross-process lease as the sync writer.
            try:
                lease = self.confirmation_lease() if self.confirmation_lease is not None else nullcontext(True)
                with lease as acquired:
                    if acquired is not True:
                        raise GoogleOAuthError('google_confirmation_busy')
                    if not self._allowed_binding(pending, pending.preview):
                        raise GoogleOAuthError('google_binding_not_confirmed')
                    pending.confirmation = None
                    checked = self._probe(pending, pending.preview)
                    if self.clock() >= pending.deadline:
                        raise GoogleOAuthError('google_binding_not_confirmed')
                    candidate = self._candidate(pending, checked, secrets.token_hex(16))
                    owned = self._publish(candidate, pending)
                    # SQLite CAS rechecks local history eligibility under this lease.
                    lease_state = {'lease_held': True} if self.confirmation_lease is not None else {}
                    try:
                        committed = self.commit_binding(candidate, pending.baseline, **lease_state)
                    except Exception:
                        self._cleanup_uncommitted_grant(candidate, owned)
                        raise GoogleOAuthError('google_binding_commit_uncertain') from None
                    if not committed:
                        self._cleanup_uncommitted_grant(candidate, owned)
                        raise GoogleOAuthError('google_binding_changed')
                    del self._pending[browser]
                    self._tokens.clear()
                    return candidate
            except OSError:
                raise GoogleOAuthError('google_confirmation_busy') from None

    def _cleanup_uncommitted_grant(self, candidate, owned):
        try:
            current = self.read_binding()
            if current is None or (isinstance(current, GoogleBinding) and isinstance(current.generation, str)
                                   and SAFE_GENERATION.fullmatch(current.generation)
                                   and current.generation != candidate.generation):
                fd = self._directory()
                try:
                    self._unlink_owned_grant(fd, candidate.generation + '.json', owned)
                finally:
                    os.close(fd)
        except Exception:
            # Preserve a grant if its SQLite pointer or its inode cannot be verified.
            pass

    @staticmethod
    def _unlink_owned_grant(fd, target, owned):
        try:
            current = os.stat(target, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            return
        if stat.S_ISREG(current.st_mode) and (current.st_dev, current.st_ino) == owned:
            os.unlink(target, dir_fd=fd)
            os.fsync(fd)

    def _publish(self, candidate, pending):
        fd = self._directory()
        stage = '.' + candidate.generation + '.tmp'
        target = candidate.generation + '.json'
        linked = False
        owned = None
        try:
            handle = os.open(stage, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
            try:
                with os.fdopen(handle, 'w', encoding='utf-8') as stream:
                    json.dump({'generation': candidate.generation, 'issuer': pending.issuer,
                               'sub': candidate.sub, 'client_id_sha256': self._fingerprint,
                               'access_role': candidate.access_role, 'data_owner': candidate.data_owner,
                               'scopes': sorted(pending.scopes), 'refresh_token': pending.refresh}, stream)
                    stream.flush()
                    os.fsync(stream.fileno())
                    info = os.fstat(stream.fileno())
                    owned = info.st_dev, info.st_ino
                os.link(stage, target, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
                linked = True
            finally:
                os.unlink(stage, dir_fd=fd)
            os.fsync(fd)
            return owned
        except OSError:
            if linked:
                self._unlink_owned_grant(fd, target, owned)
            raise GoogleOAuthError('google_grant_not_saved') from None
        finally:
            os.close(fd)

    @property
    def _fingerprint(self):
        return hashlib.sha256(self.settings.client_id.encode('utf-8')).hexdigest()

    def _read_secret(self, binding):
        if (not isinstance(binding, GoogleBinding) or not self._permitted_id(binding.calendar_id)
                or not _text(binding.sub, maximum=255) or not _text(binding.owner_email, maximum=254)
                or binding.owner_email.casefold() != self.settings.expected_account_email.casefold()
                or binding.access_role != 'owner' or not isinstance(binding.data_owner, str)
                or (binding.data_owner and (not _text(binding.data_owner, maximum=254)
                                            or binding.data_owner.casefold() != binding.owner_email.casefold()))
                or not isinstance(binding.generation, str) or not SAFE_GENERATION.fullmatch(binding.generation)):
            raise GoogleOAuthError('google_binding_unavailable')
        fd = self._directory()
        try:
            handle = os.open(binding.generation + '.json', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
            with os.fdopen(handle, 'rb') as stream:
                info = os.fstat(stream.fileno())
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                        or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1 or info.st_size > 32768):
                    raise OSError
                value = json.loads(stream.read(32769))
        except (OSError, ValueError):
            raise GoogleOAuthError('google_private_grant_unavailable') from None
        finally:
            os.close(fd)
        if (not isinstance(value, dict) or value.get('generation') != binding.generation
                or value.get('sub') != binding.sub or value.get('issuer') not in ISSUERS
                or value.get('client_id_sha256') != self._fingerprint
                or value.get('access_role') != binding.access_role or value.get('data_owner') != binding.data_owner
                or value.get('scopes') != sorted(self.requested_scopes) or not _text(value.get('refresh_token'), maximum=8192)):
            raise GoogleOAuthError('google_binding_unavailable')
        return value['refresh_token']

    def load_active_grant(self):
        bound = self.read_binding()
        self._read_secret(bound)
        return bound

    def require_verified_for_writes(self):
        binding = self.load_active_grant()
        if self.grant_health is not None and self.grant_health(binding) != 'ready':
            raise GoogleOAuthError('google_calendar_rights_changed')
        return binding

    def token_supplier(self, expected):
        def supply():
            with self._lock:
                if self.read_binding() != expected:
                    raise GoogleOAuthError('google_binding_changed')
                refresh = self._read_secret(expected)
                cached = self._tokens.get(expected.generation)
                if cached and cached[0] > self.clock():
                    return cached[1]
                result = self._request('POST', TOKEN_URL, data={
                    'grant_type': 'refresh_token', 'refresh_token': refresh,
                    'client_id': self.settings.client_id, 'client_secret': self.settings.client_secret,
                })
                access, expires = self._token_response(result)
                if 'scope' in result:
                    _scopes(result['scope'], self.requested_scopes)
                if self.read_binding() != expected:
                    raise GoogleOAuthError('google_binding_changed')
                self._tokens = {expected.generation: (self.clock() + max(0, expires - 60), access)}
                return access
        return supply
