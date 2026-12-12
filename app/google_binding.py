"""The authoritative SQLite Google grant pointer shared by web and worker."""
from dataclasses import asdict, replace
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
import re

from .config import ConfigurationError
from .responses_planner import canonical, strict_json

SETTING = 'google_grant_binding_v1'
_FIELDS = {'sub', 'owner_email', 'calendar_id', 'generation', 'access_role', 'data_owner'}
PROBE_SETTING = 'google_grant_verification_v1'
_AUTH_FAILURES = {'calendar_authorization_unavailable', 'calendar_binding_unverified', 'calendar_permission_denied'}



def _binding(raw, *, proposed=False):
    if (not isinstance(raw, dict) or set(raw) != _FIELDS
            or any(not isinstance(value, str) or len(value) > 1024 or any(ord(char) < 33 for char in value)
                   for key, value in raw.items() if key not in ('generation', 'data_owner'))
            or not re.fullmatch(r'[^\s@]+@[^\s@]+', raw['owner_email'])
            or not raw['sub'] or not raw['calendar_id'] or raw['calendar_id'].casefold() == 'primary'
            or raw['access_role'] != 'owner' or not isinstance(raw['data_owner'], str)
            or (raw['data_owner'] and raw['data_owner'].casefold() != raw['owner_email'].casefold())
            or (not proposed and not isinstance(raw['generation'], str))):
        raise ConfigurationError('google_binding_invalid')
    if not proposed and not raw['generation']:
        raise ConfigurationError('google_binding_invalid')
    return raw


class GoogleBindingState:
    def __init__(self, store, binding_type, *, allow_first=False, predecessor_sub=None):
        self.store, self.binding_type = store, binding_type
        self.allow_first, self.predecessor_sub = allow_first, predecessor_sub

    def read(self):
        with self.store.lock:
            raw = self.store._setting(SETTING)
            if raw is None:
                return None
            try:
                entry = _binding(strict_json(raw.encode()))
            except (TypeError, ValueError, UnicodeError, AttributeError, RecursionError):
                raise ConfigurationError('google_binding_invalid') from None
            if (self.store._setting('calendar_binding') != entry['calendar_id']
                    or self.store._setting('calendar_owner_binding') != entry['owner_email']):
                raise ConfigurationError('calendar_state_mismatch')
            return self.binding_type(**entry)

    def refresh_store(self):
        binding = self.read()
        if binding:
            if (self.store.config.calendar_id and self.store.config.calendar_id != binding.calendar_id
                    or self.store.config.calendar_owner and self.store.config.calendar_owner != binding.owner_email):
                raise ConfigurationError('calendar_state_mismatch')
            self.store.calendar_id = binding.calendar_id
            self.store.config = replace(self.store.config, calendar_id=binding.calendar_id, calendar_owner=binding.owner_email)
        return binding

    def _permitted(self, candidate, expected):
        item = _binding(asdict(candidate), proposed=True)
        current = self.read()
        if current != expected:
            return False
        state_id = self.store._setting('calendar_binding') or self.store.config.calendar_id
        owner = self.store._setting('calendar_owner_binding') or self.store.config.calendar_owner
        if current is not None:
            compare = asdict(current)
            return all(item[key] == compare[key] for key in ('calendar_id','owner_email','sub','access_role','data_owner'))
        if state_id or owner:
            return bool(state_id and owner and self.predecessor_sub
                        and (state_id, owner, self.predecessor_sub)
                        == (item['calendar_id'], item['owner_email'], item['sub']))
        if not self.allow_first or self.store._setting('writes_paused') != 'true':
            return False
        for table in ('events','operations','metadata_refresh','canonical_actions','canonical_decisions',
                      'decision_intents','agenda_plans','agenda_processed_sources','proposals'):
            if self.store.db.execute('SELECT 1 FROM ' + table + ' LIMIT 1').fetchone():
                return False
        return True

    def authorize(self, candidate, expected):
        with self.store.lock:
            return self._permitted(candidate, expected)

    def commit(self, candidate, expected, *, lease_held=False, admission=None):
        from .sync import sync_lock

        entry = _binding(asdict(candidate))
        # The worker/metadata lease spans claim, every remote preflight, the
        # conditional mutation and result persistence. Join it *before* SQLite;
        # token generation checks alone cannot close the network dispatch race.
        with (nullcontext(True) if lease_held else sync_lock(self.store.path)) as acquired:
            if not acquired:
                return False
            with self.store.lock, self.store.db:
                self.store.db.execute('BEGIN IMMEDIATE')
                if not self._permitted(candidate, expected) or (admission is not None and admission() is not True):
                    return False
                self.store.db.executemany('INSERT OR REPLACE INTO settings VALUES (?,?)', (
                    (SETTING, canonical(entry).decode()), ('calendar_binding', entry['calendar_id']),
                    ('calendar_owner_binding', entry['owner_email'])))
                if admission is not None and admission() is not True:
                    self.store.db.rollback()
                    return False
            self.refresh_store()
            return True

    def store_probe(self, binding, error=None):
        with self.store.lock, self.store.db:
            if self.read() != binding:
                return
            prior = self.probe_status(binding, max_age=None)
            # Never age a revocation result into an apparently connected
            # grant just because the next check hit a transient outage.
            if error is not None and error not in _AUTH_FAILURES and prior == 'reconnect':
                return
            self.store.db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)', (PROBE_SETTING, canonical({
                'generation': binding.generation, 'at': datetime.now(timezone.utc).isoformat(),
                'status': 'ready' if error is None else 'reconnect' if error in _AUTH_FAILURES else 'unverified',
            }).decode()))

    def probe_status(self, binding, *, max_age=timedelta(hours=2)):
        with self.store.lock:
            try:
                raw = strict_json(self.store._setting(PROBE_SETTING, '{}').encode())
                if (set(raw) != {'generation','at','status'} or raw['generation'] != binding.generation
                        or raw['status'] not in {'ready','reconnect','unverified'}):
                    return 'unverified'
                at = datetime.fromisoformat(raw['at'])
                now = datetime.now(timezone.utc)
                if at > now or (raw['status'] != 'reconnect' and max_age is not None and now - at > max_age):
                    return 'unverified'
                return raw['status']
            except (TypeError, ValueError, UnicodeError, AttributeError, RecursionError):
                return 'unverified'
