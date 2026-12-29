"""Optional, bounded delivery of structural failure metadata."""
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import re
import sqlite3
import subprocess
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import httpx

from .config import ConfigurationError
from .google_oauth import GoogleOAuthError
from .health_state import ERROR_CODES, STAGES
from .incidents import _release
from .protected_files import read_protected_bytes
from .responses_planner import strict_json
from .runtime_contract import RuntimeFailure
from .sentry_details import describe, failure_facts
from .sentry_sync import sync_facts


LOG = logging.getLogger(__name__)
APP_DIRECTORY = Path(__file__).parent
BACKLOG_CODES = {'discovery_incomplete', 'messages_pending', 'operations_pending'}
OAUTH_FAILURES = {
    'google_grant_not_saved': 'grant_save',
    'google_private_grant_directory_required': 'grant_save',
    'google_binding_commit_uncertain': 'binding_commit',
}
SAFE_CODES = ERROR_CODES | OAUTH_FAILURES.keys() | {'unhandled_exception', 'sync_launch_failed'}
SAFE_STAGES = STAGES | set(OAUTH_FAILURES.values()) | {'request', 'launch', 'configuration', 'state_open', 'worker'}
SAFE_EXCEPTIONS = {
    ConfigurationError, GoogleOAuthError, RuntimeFailure,
    AttributeError, ConnectionError, FileNotFoundError, InterruptedError, KeyboardInterrupt,
    KeyError, OSError, PermissionError, RuntimeError, SystemExit, TimeoutError, TypeError, ValueError,
    sqlite3.DatabaseError, sqlite3.IntegrityError, sqlite3.OperationalError,
    subprocess.CalledProcessError, subprocess.SubprocessError, subprocess.TimeoutExpired,
}


def load_reporter(directory):
    """Leave the installation running even if optional configuration is unsafe."""
    path = directory / 'sentrybox.json'
    try:
        path.lstat()
        settings = strict_json(read_protected_bytes(path, 4096))
        if (not isinstance(settings, dict) or set(settings) != {'dsn', 'environment'}
                or settings['environment'] not in ('staging', 'prod')):
            raise ValueError()
        dsn = settings['dsn']
        if not isinstance(dsn, str) or not re.fullmatch(r'[!-~]{1,2048}', dsn) or '?' in dsn or '#' in dsn:
            raise ValueError()
        url = urlsplit(dsn)
        key, marker, authority = url.netloc.partition('@')
        destination = re.fullmatch(r'((?:/[A-Za-z0-9_-]+)*)/([1-9][0-9]{0,19})', url.path)
        if (url.scheme != 'https' or not marker or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', key)
                or not re.fullmatch(r'(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:]+\])(?::[0-9]+)?', authority)
                or url.port == 0 or destination is None):
            raise ValueError()
        prefix, project = destination.groups()
        endpoint = urlunsplit((url.scheme, authority, f'{prefix}/api/{project}/envelope/', '', ''))
        return Reporter(endpoint, key, settings['environment'])
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError):
        LOG.warning('sentrybox_configuration_unavailable')
        return None


def _exception(error):
    frames = []
    trace = error.__traceback__
    while trace is not None:
        frame = trace.tb_frame
        filename = frame.f_code.co_filename
        if (filename == frame.f_globals.get('__file__') and frame.f_globals.get('__package__') == 'app'
                and Path(filename).parent == APP_DIRECTORY
                and re.fullmatch(r'[a-z][a-z0-9_]*\.py', Path(filename).name)):
            frames.append({'filename': 'app/' + Path(filename).name, 'lineno': trace.tb_lineno, 'in_app': True})
        trace = trace.tb_next
    kind = type(error)
    details = {'type': kind.__name__ if kind in SAFE_EXCEPTIONS else 'Exception'}
    if frames:
        details['stacktrace'] = {'frames': frames[-8:]}
    return details


def _wire(value):
    return json.dumps(value, ensure_ascii=True, separators=(',', ':')).encode('ascii')


class Reporter:
    def __init__(self, endpoint, key, environment):
        self._endpoint = endpoint
        self._auth = f'Sentry sentry_version=7, sentry_key={key}'
        self._environment = environment
        self._failures = {}

    def observe_sync_failure(self, error, *, stage=None):
        # The worker may hold the sync lock here. Retain structural detail only.
        try:
            # Handled failures historically have no exception. Adding a type
            # would split their existing issue groups in SentryBox.
            key = stage
            if stage == 'write':
                code = getattr(error, 'code', None)
                if code in ERROR_CODES:
                    key = ('write', code)
                elif isinstance(error, RuntimeFailure) and not error.possible_write:
                    key = ('write', 'operation_failed')
                else:
                    key = ('write', 'operations_unknown')
            self._failures[key] = (_exception(error) if stage is None else None, failure_facts(error))
        except Exception:
            LOG.warning('sentrybox_diagnostic_unavailable')

    def _sync_details(self, code, stage):
        # A nonfatal fetch or write can precede a different terminal failure.
        failures, self._failures = self._failures, {}
        if None in failures:
            return failures[None]
        if code == 'operations_unknown':
            return failures.get(('write', code)) or failures.get('reconcile', (None, {}))
        if stage == 'write':
            return failures.get(('write', code), (None, {}))
        if code == 'agenda_learner_unverified':
            return failures.get('collection', (None, {'learner_verified': False}))
        return failures.get(stage, (None, {}))

    def capture(self, component, code, *, stage, route=None, error=None, run_id=None,
                result=None, collection=None, impact=()):
        try:
            if component not in ('web', 'api', 'sync') or code not in SAFE_CODES or stage not in SAFE_STAGES:
                return
            event_id = uuid4().hex
            tags = {'component': component, 'code': code, 'stage': stage}
            if route is not None:
                tags['route'] = route  # Trusted route declarations only.
            # Keep grouping independent of counts, guidance, and per-run identifiers.
            fingerprint = ['librus-calendar', *tags.values()]
            details, facts = None, {}
            if error is not None:
                details, facts = _exception(error), failure_facts(error)
            elif component == 'sync':
                details, facts = self._sync_details(code, stage)
            if result is not None:
                facts = {**facts, **sync_facts(result, collection, impact=impact)}
            if component == 'sync' and code == 'login_failed':
                cause = facts.get('transport_cause') or facts.get('reason', 'unexpected_failure')
                fingerprint.extend((facts.get('login_operation', 'unknown'), cause))
            else:
                facts.pop('login_operation', None)
                facts.pop('transport_cause', None)
            title, message = describe(code, tags, facts)
            # Keep high-cardinality counts in the message, outside search facets.
            for key in ('status', 'impact', 'reason', 'http_status', 'login_operation', 'transport_cause',
                        'provider', 'provider_reason',
                        'calendar_operation', 'calendar_cause', 'calendar_timeout_phase',
                        'calendar_retry_timeout_phase', 'calendar_retry_outcome', 'authorization_reason', 'budget_scope'):
                if key in facts:
                    tag = 'calendar_access_reason' if key == 'authorization_reason' else key
                    tags[tag] = str(facts[key])
            event = {'event_id': event_id, 'timestamp': datetime.now(timezone.utc).isoformat(),
                     'platform': 'python', 'level': 'error', 'title': title, 'message': message, 'release': _release(),
                     'environment': self._environment, 'server_name': f'librus-{component}', 'tags': tags,
                     'fingerprint': fingerprint}
            if details is not None:
                event['exception'] = {'values': [{**details, 'value': title}]}
            if isinstance(run_id, str) and re.fullmatch(r'[0-9a-f]{32}', run_id):
                event['extra'] = {'request_id': run_id}
            body = _wire(event)
            envelope = b'\n'.join((_wire({'event_id': event_id}), _wire({'type': 'event', 'length': len(body)}), body, b''))
            headers = {'Content-Type': 'application/x-sentry-envelope', 'X-Sentry-Auth': self._auth}
            with httpx.Client(timeout=2, follow_redirects=False, trust_env=False) as client:
                with client.stream('POST', self._endpoint, headers=headers, content=envelope) as response:
                    if not response.is_success:
                        LOG.warning('sentrybox_delivery_unavailable')
        except Exception:
            LOG.warning('sentrybox_delivery_unavailable')

    def capture_sync(self, result, *, stage=None, impacted=False, collection=None, impact=()):
        status = result.get('status')
        if status not in ('failed', 'interrupted', 'partial'):
            return
        code = result.get('error_code')
        if not isinstance(code, str):
            code = 'operation_failed'
        if status == 'partial' and code in BACKLOG_CODES:
            # A backlog code may mask a concurrent failure, including when a
            # write remains unverified or a failed delivery stays pending.
            state = result.get('state') or {}
            coverage = (state.get('collection') or {}).get('coverage') or {}
            if result.get('operations_unknown') or state.get('operations_unknown'):
                code, stage = 'operations_unknown', 'reconcile'
            elif result.get('analysis_failures'):
                code, stage = 'analysis_failed', 'analysis'
            elif result.get('fetch_failures'):
                code, stage = 'fetch_failed', 'fetch'
            elif (coverage.get('message') or {}).get('partial'):
                code, stage = 'agenda_collection_incomplete', 'fetch'
            elif (result.get('sources') or {}).get('status') == 'partial':
                code, stage = 'agenda_collection_incomplete', 'analysis'
            elif impacted or impact:
                code, stage = 'operation_failed', 'write'
            else:
                return
        self.capture('sync', code if code in ERROR_CODES else 'operation_failed',
                     stage=stage or 'worker', run_id=result.get('run_id'),
                     result=result, collection=collection, impact=impact)
