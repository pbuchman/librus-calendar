"""Read-only health export for Netdata. Never imports credentials or calls remote APIs."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from .config import ConfigurationError, load_config
from .health_state import CODEX_TIMEOUT_COUNTS, SOURCE_ERROR_CODES, ERROR_CODES, STAGES, COMPLETED_SYNC_RESULTS
from datetime import datetime, timezone
from urllib.request import HTTPRedirectHandler, Request, build_opener

DEFAULT_DB = Path('~/.local/share/librus-calendar/state.sqlite3').expanduser()
DEFAULT_OUTPUT = Path('/var/lib/librus-monitor/status.json')
SYNC_TIMER_MAINTENANCE_UNIT = 'librus-sync-timer-maintenance.service'
SYNC_TIMER_MAINTENANCE_SECONDS = 15 * 60
TIME_FIELDS = ('initialized_at', 'last_attempt_at', 'last_successful_sync', 'running_since',
               'writes_paused_since', 'oldest_pending_at', 'last_backup_success_at', 'last_backup_attempt_at')
COUNT_FIELDS = ('consecutive_failures', 'messages_pending', 'operations_pending', 'operations_unknown', 'review_count')
RESULTS = {'idle', 'running', 'ok', 'partial', 'failed', 'interrupted', 'paused', 'dry_run'}
BACKUP_RESULTS = {'idle', 'running', 'ok', 'failed', None}
PROBE_RESULTS = {'running', 'ok', 'failed', 'interrupted'}
PROBE_COUNTS = ('calendar_probe_retries_24h', 'calendar_probe_recoveries_24h')


def utc_now():
    return datetime.now(timezone.utc)


def timestamp(value, now):
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError('invalid timestamp')
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.tzinfo is None or (parsed - now).total_seconds() > 5:
        raise ValueError('invalid timestamp')
    return parsed.astimezone(timezone.utc).isoformat()


def sanitize_state(state, now):
    """Only a closed set of aggregate fields can leave the private database."""
    if state.get('schema_version') != 1:
        raise ValueError('invalid state version')
    clean = {}
    for name in TIME_FIELDS:
        clean[name] = timestamp(state[name], now)
    if clean['initialized_at'] is None:
        raise ValueError('missing initialization')
    for name in COUNT_FIELDS:
        value = state[name]
        if type(value) is not int or value < 0:
            raise ValueError('invalid count')
        clean[name] = value
    if type(state['writes_paused']) is not bool:
        raise ValueError('invalid pause')
    clean['writes_paused'] = state['writes_paused']
    for name, allowed in (('last_result', RESULTS), ('last_backup_result', BACKUP_RESULTS)):
        value = state[name]
        if value not in allowed:
            raise ValueError('invalid result')
        clean[name] = value
    for name in ('last_stage', 'last_error_code'):
        value = state[name]
        if value is not None and (not isinstance(value, str) or not re.fullmatch(r'[a-z][a-z0-9_]{0,63}', value)):
            raise ValueError('invalid technical code')
        clean[name] = value
    for name, allowed in (('last_completed_result', COMPLETED_SYNC_RESULTS),
                          ('last_completed_stage', STAGES), ('last_completed_error_code', ERROR_CODES)):
        value = state.get(name)
        if value is not None and (not isinstance(value, str) or value not in allowed):
            raise ValueError('invalid completed sync metadata')
        clean[name] = value
    duration = state['last_duration_seconds']
    if duration is not None and (type(duration) not in (int, float) or not 0 <= duration <= 31536000):
        raise ValueError('invalid duration')
    clean['last_duration_seconds'] = duration
    result = state.get('calendar_probe_result')
    if result is not None and (not isinstance(result, str) or result not in PROBE_RESULTS):
        raise ValueError('invalid probe result')
    clean['calendar_probe_result'] = result
    attempts = state.get('calendar_probe_attempts')
    if attempts is not None and (type(attempts) is not int or attempts not in (1, 2)):
        raise ValueError('invalid probe attempts')
    clean['calendar_probe_attempts'] = attempts
    recovered = state.get('calendar_probe_recovered')
    if recovered is not None and type(recovered) is not bool:
        raise ValueError('invalid probe recovery')
    clean['calendar_probe_recovered'] = recovered
    for name in (*PROBE_COUNTS, *CODEX_TIMEOUT_COUNTS):
        value = state.get(name)
        if value is not None and (type(value) is not int or not 0 <= value <= 10**12):
            raise ValueError('invalid optional count')
        clean[name] = value
    clean['sources'] = sanitize_source_health(state.get('sources'), now)
    collection = state.get('collection')
    if collection is not None:
        if not isinstance(collection, dict):
            raise ValueError('invalid collection health')
        counts = {key: collection.get(key) for key in ('open', 'blocking', 'alerting')}
        if (any(type(count) is not int for count in counts.values())
                or not 0 <= counts['alerting'] <= counts['blocking'] <= counts['open'] <= 10**12):
            raise ValueError('invalid gap counts')
        oldest = timestamp(collection.get('oldest_open_at'), now)
        if bool(counts['open']) != bool(oldest):
            raise ValueError('invalid gap age')
        clean['collection'] = {**counts, 'oldest_open_at': oldest}
    clean['agenda'] = sanitize_agenda_health(state.get('agenda'), now)
    return clean


def sanitize_agenda_health(agenda, now):
    if agenda is None:
        return None
    if not isinstance(agenda, dict) or agenda.get('engine') != 'simple-agenda':
        raise ValueError('invalid agenda engine')
    clean = {'engine': 'simple-agenda'}
    for name, allowed in (('latest_plan', {'applied', 'failed'}),
                          ('latest_preview', {'preview', 'preview_failed'})):
        value = agenda.get(name)
        if value is None:
            clean[name] = None
            continue
        if not isinstance(value, dict) or value.get('status') not in allowed:
            raise ValueError('invalid agenda status')
        code = value.get('error_code')
        if code is not None and code not in ERROR_CODES:
            raise ValueError('invalid agenda code')
        clean[name] = {'status': value['status'], 'created_at': timestamp(value.get('created_at'), now),
                       'error_code': code}
    return clean


def sanitize_source_health(sources, now):
    """Closed aggregate extension: unknown legacy data stays unknown."""
    if sources is None:
        return None
    if not isinstance(sources, dict) or sources.get('mode') not in {'off', 'preview', 'active'}:
        raise ValueError('invalid source mode')
    kinds = sources.get('kinds')
    expected = {'message', 'announcement', 'school_event', 'substitution'}
    if not isinstance(kinds, dict) or set(kinds) != expected:
        raise ValueError('invalid source kinds')
    clean = {'mode': sources['mode'], 'kinds': {}}
    if sources.get('engine') == 'simple-agenda':
        clean['engine'] = 'simple-agenda'
    count = sources.get('preview_count')
    if type(count) is not int or not 0 <= count <= 10**12:
        raise ValueError('invalid preview count')
    clean['preview_count'] = count
    for kind in sorted(expected):
        item = kinds[kind]
        if not isinstance(item, dict) or item.get('mode') not in {'off', 'preview', 'active'}:
            raise ValueError('invalid source mode')
        record = {'mode': item['mode'], 'last_successful_fetch': timestamp(item.get('last_successful_fetch'), now)}
        for field in ('pending', 'failed', 'links'):
            value = item.get(field)
            if type(value) is not int or not 0 <= value <= 10**12:
                raise ValueError('invalid source count')
            record[field] = value
        ready = item.get('preview_ready')
        if ready is not None and (type(ready) is not int or not 0 <= ready <= 10**12):
            raise ValueError('invalid preview ready count')
        record['preview_ready'] = ready
        result = item.get('last_result')
        if result is not None and result not in {'ok', 'partial', 'failed', 'running', 'unsupported', 'off'}:
            raise ValueError('invalid source result')
        record['last_result'] = result
        code = item.get('last_error')
        if code is not None and (not isinstance(code, str) or code not in SOURCE_ERROR_CODES):
            raise ValueError('invalid source code')
        record['last_error'] = code
        clean['kinds'][kind] = record
    return clean


def unit_state(unit):
    args = ['systemctl', '--user', 'show', unit]
    properties = 'LoadState,ActiveState,SubState,UnitFileState,Result,ExecMainStatus'
    if unit == SYNC_TIMER_MAINTENANCE_UNIT:
        args.append('--timestamp=unix')
        properties += ',Transient,ActiveEnterTimestamp,ActiveEnterTimestampMonotonic'
    try:
        result = subprocess.run([*args, '--property=' + properties],
            timeout=5, check=True, capture_output=True, text=True)
        values = dict(line.split('=', 1) for line in result.stdout.splitlines() if '=' in line)
        if values.get('LoadState') != 'loaded':
            return None
        return values
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def web_available(config=None):
    config = config if config is not None else load_config()
    try:
        config.require_web()
    except ConfigurationError:
        return False
    request = Request(config.monitor_url, headers={
        'Host': config.allowed_hosts[0],
        'Tailscale-User-Login': config.tailscale_owner,
        'Accept': 'application/json'})
    try:
        # No redirects or proxy environment: this probe must remain on loopback.
        from urllib.request import ProxyHandler
        with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=5) as response:
            payload = response.read(65537)
            return response.status == 200 and len(payload) <= 65536 and isinstance(json.loads(payload), dict)
    except (OSError, ValueError):
        return False


def timer_available(state):
    return bool(state and state.get('ActiveState') == 'active'
                and state.get('UnitFileState') in {'enabled', 'enabled-runtime'})


def sync_timer_maintenance(timer, now):
    if timer is None or timer.get('ActiveState') != 'inactive':
        return None
    maintenance = unit_state(SYNC_TIMER_MAINTENANCE_UNIT)
    if (not maintenance or maintenance.get('ActiveState') != 'active'
            or maintenance.get('SubState') != 'running' or maintenance.get('Transient') != 'yes'):
        return None
    started = maintenance.get('ActiveEnterTimestamp', '')
    if not started.startswith('@'):
        return None
    try:
        started_at = int(started[1:])
        started_monotonic_us = int(maintenance.get('ActiveEnterTimestampMonotonic', ''))
    except ValueError:
        return None
    if not 0 <= now.timestamp() - started_at < SYNC_TIMER_MAINTENANCE_SECONDS or started_monotonic_us <= 0:
        return None
    return {'started_at': started_at, 'started_monotonic_us': started_monotonic_us}


def collect_snapshot(database=None, now=None, reader=None, *, config=None):
    config = config if config is not None else load_config()
    database = database if database is not None else config.state_path
    now = now or utc_now()
    if reader is None:
        from app.health_state import read_monitoring_state
        reader = read_monitoring_state
    snapshot = {'schema_version': 1, 'generated_at': now.isoformat(), 'db_ok': False,
                'backup_enabled': config.backup_enabled}
    try:
        snapshot['state'] = sanitize_state(reader(database, now=now), now)
        snapshot['db_ok'] = True
    except Exception:
        # A sanitized source failure is observable; exception messages may contain private data.
        snapshot['state'] = None
    timer = unit_state('librus-sync.timer')
    snapshot['sync_timer_ok'] = timer_available(timer)
    maintenance = sync_timer_maintenance(timer, now)
    if maintenance is not None:
        snapshot['sync_timer_maintenance'] = maintenance
    snapshot['backup_timer_ok'] = not config.backup_enabled or timer_available(unit_state('librus-backup.timer'))
    sync = unit_state('librus-sync.service')
    backup = unit_state('librus-backup.service') if config.backup_enabled else None
    snapshot['sync_unit_ok'] = sync is not None
    snapshot['sync_running'] = bool(sync and (sync.get('ActiveState') == 'activating'
        or (sync.get('ActiveState') == 'active' and sync.get('SubState') == 'running')))
    snapshot['sync_failed'] = bool(sync and (sync.get('ActiveState') == 'failed'
        or sync.get('Result', 'success') != 'success'
        or sync.get('ExecMainStatus', '0') != '0'))
    snapshot['sync_timeout'] = bool(sync and sync.get('Result') in {'timeout', 'watchdog', 'signal', 'core-dump'})
    snapshot['backup_failed'] = bool(config.backup_enabled and (backup is None or backup.get('ActiveState') == 'failed'
        or backup.get('Result', 'success') != 'success'
        or backup.get('ExecMainStatus', '0') != '0'))
    snapshot['web_ok'] = web_available(config)
    return snapshot


def atomic_write(snapshot, destination=DEFAULT_OUTPUT):
    destination = Path(destination)
    # Installer owns directory creation, ownership and netdata group access.
    descriptor = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    temporary = None
    try:
        info = os.fstat(descriptor)
        if info.st_uid != os.getuid() or info.st_mode & 0o007:
            raise PermissionError('unsafe monitor directory')
        fd, temporary = tempfile.mkstemp(prefix='.status-', dir=destination.parent)
        with os.fdopen(fd, 'w') as handle:
            os.fchmod(handle.fileno(), 0o640)
            json.dump(snapshot, handle, separators=(',', ':'), allow_nan=False)
            handle.write('\n')
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, destination)
        temporary = None
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
        if temporary is not None:
            os.unlink(temporary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    try:
        config = load_config()
        snapshot = collect_snapshot(args.database, config=config)
        atomic_write(snapshot, args.output or config.monitor_output)
    except Exception:
        print('Librus monitoring export failed; inspect local service state.')
        return 1
    return 0 if snapshot['db_ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
