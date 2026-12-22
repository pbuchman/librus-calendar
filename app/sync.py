"""Bounded inbox reconciliation, durable analysis queue, and guarded execution."""
from datetime import datetime, timedelta
from contextlib import contextmanager
import fcntl
import json
import os
import signal
import sqlite3
import threading
import time
from pathlib import Path
from .core import AppStore, WARSAW, analysis_metadata, as_datetime, digest, utcnow
from . import activity, incidents
from .health_state import ERROR_CODES, error_code, collection_attempt
from .runtime_contract import observe_calendar_failure

DISCOVERY_CURSOR_VERSION = '3'


def safe_error(error):
    # Errors may contain URLs or private API bodies: record type only.
    return type(error).__name__ + ': operation failed; private response omitted.'


class SyncInterrupted(BaseException):
    def __init__(self, code):
        self.code = code


@contextmanager
def execution_deadline(seconds):
    """CLI workers record systemd termination and a whole-run 45 minute timeout."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    previous = {sig: signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGALRM)}
    previous_timer = signal.getitimer(signal.ITIMER_REAL)
    started = time.monotonic()
    def interrupted(signum, frame):
        raise SyncInterrupted('sync_timeout' if signum == signal.SIGALRM else 'sync_interrupted')
    try:
        for sig in previous:
            signal.signal(sig, interrupted)
        signal.setitimer(signal.ITIMER_REAL, seconds)
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        for sig, handler in previous.items():
            signal.signal(sig, handler)
        if previous_timer[0]:
            signal.setitimer(signal.ITIMER_REAL, max(0.001, previous_timer[0] - (time.monotonic() - started)), previous_timer[1])


@contextmanager
def sync_lock(state_path):
    """The same nonblocking lock protects sync and explicit cached reanalysis."""
    fd = os.open(Path(state_path).parent/'sync.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        os.fchmod(fd, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True
    finally:
        os.close(fd)


def reanalyze_cached(state_path, message_ids, *, apply=False, runtime_factory=None, current=None, config=None):
    """CLI entry: lock before opening/migrating state or initializing a runtime."""
    state_path = Path(state_path).expanduser()
    with sync_lock(state_path) as acquired:
        if not acquired:
            return {'status': 'already_running', 'calendar_writes': 0}
        if not state_path.is_file():
            raise FileNotFoundError('Cached state is required.')
        store = AppStore(state_path, config=config)
        try:
            return SyncController(store, runtime_factory=runtime_factory)._reanalyze_locked(message_ids, apply=apply, current=current)
        finally:
            store.close()


class SyncController:
    def __init__(self, store, client=None, runtime=None, max_messages=100, history_days=30,
                 *, client_factory=None, runtime_factory=None, timeout_seconds=45*60, failure_observer=None):
        self.store, self.client, self.runtime = store, client, runtime
        self.client_factory, self.runtime_factory = client_factory, runtime_factory
        self.failure_observer = failure_observer
        self.timeout_seconds = min(max(float(timeout_seconds), 0.01), 45*60)
        self.max_messages = min(max(int(max_messages), 1), 100)
        self.collect_through = self.migration_plan = None
        self.history_days = min(max(int(history_days), 1), 30)

    def _stage(self, stage):
        self.stage = stage
        self.store.sync_stage(self.run_id, stage)
        if stage != 'complete':
            incidents.checkpoint('sync', stage)

    def _record_attempt(self, item):
        self.store.record_sync_diagnostic(self.run_id, dict(item, phase=self.stage))
        code = item.get('error_code')
        if item['state'] in ('failed', 'interrupted') and code:
            counts = {k: item[k] for k in ('attempt_number', 'logical_call_index', 'batch_index') if k in item}
            decision = 'retry' if item.get('retry_decision') == 'retry' else 'rejected'
            record = incidents.observe if code == 'calendar_event_not_found' else incidents.emit
            record('sync', self.stage, code, decision, **counts)
        elif item.get('recovered'):
            incidents.observe('sync', self.stage, 'retry_succeeded', 'recovered',
                              logical_call_index=item['logical_call_index'], attempt_number=item['attempt_number'])

    def _in_window(self, value, cutoff):
        if not value:
            return True
        try:
            return as_datetime(value) >= cutoff
        except (ValueError, TypeError):
            # Unknown dates must not silently disappear; analysis will resolve ambiguity.
            return True

    def _discover_messages(self, cutoff, result):
        from .librus_client import DiscoveryParsingError

        page_size = min(10, self.max_messages)
        if (self.store._setting('discovery_cursor_version') != DISCOVERY_CURSOR_VERSION
                or self.store._setting('discovery_page_size') != str(page_size)):
            # Old page cursors and completion markers did not prove every
            # position was visited. Page numbers also depend on page size.
            with self.store.lock, self.store.db:
                self.store.db.execute("""DELETE FROM settings WHERE key IN (
                    'discovery_initialized_at', 'discovery_page_prefix', 'discovery_preceding_page')""")
                self.store.db.executemany('INSERT OR REPLACE INTO settings VALUES (?,?)',
                    (('discovery_cursor_version', DISCOVERY_CURSOR_VERSION), ('discovery_page_size', str(page_size)),
                     ('discovery_page', '1'), ('discovery_page_offset', '0'), ('discovery_retry_turn', 'retry')))

        page = int(self.store._setting('discovery_page'))
        offset = int(self.store._setting('discovery_page_offset'))
        prefix = self.store._setting('discovery_page_prefix', '')
        preceding = self.store._setting('discovery_preceding_page', '').split()
        retry_turn = self.max_messages > 1 or self.store._setting('discovery_retry_turn') == 'retry'
        retry_limit = min(20, max(1, self.max_messages // 3))
        selected = self.store.retry_message_ids(retry_limit) if retry_turn else []
        next_turn = 'scan' if self.max_messages == 1 and selected else 'retry'
        seen = set(selected)
        snippets_by_id = {}
        finished = list_failed = list_degraded = boundary_lost = False

        def get_page(number):
            nonlocal list_failed, list_degraded
            incidents.checkpoint('sync', 'message_page')
            try:
                with collection_attempt(self._record_attempt, source_kind='message', collection_step='message_list'):
                    snippets, total = self.client.messages(limit=page_size, page=number)
                    if not isinstance(snippets, list) or len(snippets) > page_size:
                        actual = 'not_array' if not isinstance(snippets, list) else 'above_limit'
                        incidents.emit('source', 'message_discovery', 'message_page_shape', 'abort_page',
                                       expected='array_of_objects', actual=actual, limit=page_size)
                        raise DiscoveryParsingError('Unexpected inbox page schema.')
            except Exception as error:
                if self.failure_observer is not None:
                    self.failure_observer(error, stage='discovery')
                result.update(status='partial', error_code=error_code(error, 'discovery'), error_stage='discovery')
                incidents.emit('sync', 'message_page', result['error_code'], 'rejected', page=number, limit=page_size, offset=offset)
                self.message_gaps.append(dict(kind='message', source_id='', code=result['error_code'],
                                              fields=[], blocking=True))
                list_failed = True
                return None, None
            incidents.observe('sync', 'message_page', 'page_observed', 'continue',
                              page=number, limit=page_size, offset=offset, returned=len(snippets))
            result['listed'] += len(snippets)
            checked = []
            for snippet in snippets:
                identity = snippet_id(snippet)
                if not identity:
                    list_degraded = True
                    incidents.emit('source', 'message_discovery', 'message_identity_missing', 'skip_row',
                                   expected='stable_identity', actual='missing_identity')
                    result['fetch_failures'] += 1
                    result.update(error_code='fetch_failed', error_stage='discovery')
                    gap = dict(kind='message', source_id='', code='message_identity_missing', fields=['id'], blocking=True)
                    if gap not in self.message_gaps:
                        self.message_gaps.append(gap)
                    checked.append(None)  # Keep the raw list offset for cursor anchors.
                else:
                    send_date = snippet.get('sendDate')
                    checked.append(dict(snippet, messageId=identity, sendDate=send_date if isinstance(send_date, str) else None))
            return checked, total

        def note(snippet):
            try:
                message_id = self.store.note_discovered(snippet)
            except ValueError:
                incidents.emit('source', 'message_discovery', 'message_identity_missing', 'skip_row',
                               expected='stable_identity', actual='missing_identity')
                result['fetch_failures'] += 1
                self.message_gaps.append(dict(kind='message', source_id='', code='message_identity_missing',
                                              fields=['id'], blocking=True))
                result.update(error_code='fetch_failed', error_stage='discovery')
                return None
            snippets_by_id[message_id] = snippet
            return message_id

        def snippet_id(snippet):
            if not isinstance(snippet, dict):
                return ''
            identity = snippet.get('messageId', snippet.get('id'))
            return str(identity).strip() if type(identity) in (str, int) else ''

        head, head_total = None, None
        recent = []
        if page > 1 or len(selected) == self.max_messages:
            # Observe the head even at limit one. Unfetched head items enter
            # the durable retry queue. Keep a detail slot for the history
            # cursor whenever retries have not already used this run's slot.
            head, head_total = get_page(1)
            recent.extend(head or ())
        if preceding and page > 1 and not list_failed and len(selected) < self.max_messages:
            previous, _ = (head, head_total) if page == 2 else get_page(page - 1)
            if previous is not None:
                current_boundary = [digest(snippet_id(snippet)) for snippet in previous]
                if current_boundary != preceding:
                    # A deletion can shift unread items back across the cursor.
                    # With no shared ID, the old page number cannot anchor a resume.
                    known = set(preceding)
                    if known.isdisjoint(current_boundary):
                        incidents.observe('sync', 'message_scan', 'page_boundary_changed', 'restart_scan',
                                          page=page, expected_count=len(preceding), observed_count=len(current_boundary))
                        page, offset, prefix, preceding = 1, 0, '', []
                        boundary_lost = True
                    else:
                        recent.extend(snippet for snippet, identity in zip(previous, current_boundary) if identity not in known)
                        preceding = current_boundary
        recent_ids = {note(snippet) for snippet in recent if snippet and self._in_window(snippet.get('sendDate'), cutoff)}
        recent_ids.discard(None)
        refresh_slots = min(max(1, self.max_messages // 5), max(0, self.max_messages - len(selected) - 1))
        refresh = sorted(recent_ids - seen, key=lambda mid: (self.store.get_message(mid)['fetched_at'] or '', mid))
        selected.extend(refresh[:refresh_slots])
        seen.update(selected)

        # Bound list requests even if the provider repeats previously seen IDs.
        for _ in range(self.max_messages // page_size + 2):
            if list_failed or len(selected) == self.max_messages:
                break
            snippets, total = (head, head_total) if page == 1 and head is not None else get_page(page)
            if list_failed:
                break
            ids = [snippet_id(snippet) for snippet in snippets]
            if offset and (offset > len(snippets) or digest(ids[:offset]) != prefix):
                # A shifted page can put unseen messages before the old offset.
                incidents.observe('sync', 'message_scan', 'page_prefix_changed', 'restart_page',
                                  page=page, offset=offset, returned=len(snippets))
                offset = 0
            eligible = [bool(snippet and self._in_window(snippet.get('sendDate'), cutoff)) for snippet in snippets]
            while offset < len(snippets):
                if eligible[offset]:
                    snippet = snippets[offset]
                    message_id = ids[offset]
                    if message_id not in seen:
                        if len(selected) == self.max_messages:
                            break
                        if note(snippet) is not None:
                            selected.append(message_id)
                            seen.add(message_id)
                    else:
                        snippets_by_id[message_id] = snippet
                offset += 1
            if offset < len(snippets):
                prefix = digest(ids[:offset])
                break
            if ((not any(eligible) and all(snippets)) or len(snippets) < page_size
                    or (type(total) is int and page * page_size >= total)):
                page, offset, prefix, preceding, finished = 1, 0, '', [], True
                break
            page, offset, prefix, preceding = page + 1, 0, '', [digest(message_id) for message_id in ids]

        with self.store.lock, self.store.db:
            if boundary_lost:
                self.store.db.execute("DELETE FROM settings WHERE key='discovery_initialized_at'")
            self.store.db.executemany('INSERT OR REPLACE INTO settings VALUES (?,?)',
                (('discovery_page', str(page)), ('discovery_page_offset', str(offset)),
                 ('discovery_page_prefix', prefix), ('discovery_preceding_page', ' '.join(preceding)),
                 ('discovery_retry_turn', next_turn)))
        incidents.observe('sync', 'message_scan', 'scan_complete' if finished else 'scan_budget' if not list_failed else 'discovery_failed',
                          'continue', page=page, offset=offset, selected=len(selected))
        return selected, snippets_by_id, finished, list_failed or list_degraded

    def _source_collection(self, current):
        """Collect only; all three channels feed the one agenda task."""
        batch = None
        previous_sink = getattr(self.client, 'collection_diagnostic_sink', None)
        previous_private_sink = getattr(self.client, 'private_form_diagnostic_sink', None)
        try:
            from .calendar_form_diagnostics import PrivateFormCapture
            self.client.private_form_diagnostic_sink = PrivateFormCapture(self.store.path)
            self.client.collection_diagnostic_sink = self._record_attempt if getattr(self, 'run_id', None) else previous_sink
            if self.collect_through:
                from .future_migration import collect
                batch = collect(self.client, current, self.collect_through)
            else:
                batch = self.client.collect_sources(current=current, past_days=30, future_days=60)
            return self.store.ingest_sources(batch, current)
        except Exception as error:
            if self.failure_observer is not None:
                self.failure_observer(error, stage='collection')
            stamp = utcnow()
            from .source_store import KINDS
            from .health_state import SOURCE_ERROR_CODES
            failures = batch.get('kind_errors', {}) if isinstance(batch, dict) else {}
            code = getattr(error, 'code', None)
            fallback = code if isinstance(code, str) and code in SOURCE_ERROR_CODES else 'source_collection_failed'
            incidents.emit('sync', 'analysis', fallback, 'rejected')
            safe = {kind: value for kind, value in failures.items()
                    if kind in KINDS and isinstance(value, str) and value in SOURCE_ERROR_CODES} if isinstance(failures, dict) else {}
            with self.store.lock, self.store.db:
                self.store.db.execute("INSERT OR REPLACE INTO settings VALUES ('source_learner_verified','false')")
                for kind in KINDS - {'message'}:
                    self.store.db.execute('INSERT INTO source_health VALUES (?,?,NULL,?,?,0) ON CONFLICT(kind) DO UPDATE SET last_attempt_at=excluded.last_attempt_at,last_result=excluded.last_result,last_error=excluded.last_error,learner_verified=0',
                        (kind, stamp, 'failed', safe.get(kind, fallback)))
                for key, value in (('source_last_collection_at', stamp), ('source_last_collection_result', 'failed'), ('source_last_error', next(iter(safe.values()), fallback))):
                    self.store.db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)', (key, value))
            kinds = sorted(KINDS - {'message'})
            return {'status': 'partial', 'failures': 1,
                    'coverage': {kind: dict(complete=0, partial=0, skipped=0, list_complete=False) for kind in kinds},
                    'gaps': [dict(kind=kind, source_id='', code=safe.get(kind, fallback), fields=[], blocking=True)
                             for kind in kinds]}
        finally:
            self.client.collection_diagnostic_sink = previous_sink
            self.client.private_form_diagnostic_sink = previous_private_sink

    def reanalyze(self, message_ids, *, apply=False, current=None):
        return self._reanalyze_locked(message_ids, apply=apply, current=current)

    def _reanalyze_locked(self, message_ids, *, apply=False, current=None):
        return {'status': 'refused', 'calendar_writes': 0,
                'error_code': 'agenda_whole_snapshot_required',
                'messages': [{'message_id': str(mid), 'status': 'refused',
                              'reason': 'Use the complete agenda preview; cached subset analysis is retired.'} for mid in message_ids]}

    def run(self, dry_run=False, current=None, *, scheduled=False, trigger='unknown'):
        current = current or datetime.now(WARSAW)
        lock_path = self.store.path.parent/'sync.lock'
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        os.fchmod(fd, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return {'status': 'already_running'}
            if self.collect_through and (dry_run or scheduled or
                    bool(self.store.status()['writes_paused']) != (self.migration_plan is None)):
                raise ValueError('Invalid write state for migration')
            if self.collect_through:
                from .future_migration import validate_horizon
                validate_horizon(current, self.collect_through)
                if self.migration_plan is None:
                    self.store.set_setting('migration_until', self.collect_through.isoformat())
                elif self.store._setting('migration_until') != self.collect_through.isoformat():
                    raise ValueError('Missing paused migration collection')
            elif not dry_run and self.store._setting('migration_until'):
                raise ValueError('Complete the guarded migration before ordinary sync')
            self.run_id = self.store.start_sync_run(trigger=trigger, preview=dry_run)
            self.stage = 'starting'
            started = time.monotonic()
            self._run_deadline = started + self.timeout_seconds
            with (incidents.recording(self.store, self.run_id, lambda: self.stage),
                  activity.run_context(self.run_id, preview=dry_run)):
                return self._run_locked(dry_run, current, started, scheduled)
        finally:
            os.close(fd)

    def _run_locked(self, dry_run, current, started, scheduled):
        result = {'status': 'ok', 'listed': 0, 'fetched': 0, 'changed': 0, 'fetch_failures': 0,
                  'analyzed': 0, 'analysis_failures': 0, 'operations_applied': 0, 'operations_review': 0,
                  'operations_unknown': 0, 'dry_run': bool(dry_run), 'calendar_writes': 0}
        self.recovery = set()
        self.impact = set()
        self.collection = None
        try:
            with execution_deadline(self.timeout_seconds):
                incidents.checkpoint('sync', 'recovery' if not dry_run else 'starting')
                if not dry_run:
                    self.store.recover_interrupted()
                if not dry_run and self.client_factory is not None:
                    self._stage('credentials')
                    self.client = self.client_factory(self._stage)
                if not dry_run:
                    self.recovery.add('librus_login')
                    self._collect(current, result)
                self._stage('runtime')
                if self.runtime_factory is not None:
                    self.runtime = self.runtime_factory()
                reset_batch_retry = getattr(self.runtime, 'reset_batch_retry_budget', None)
                if reset_batch_retry is not None:
                    reset_batch_retry(deadline=self._run_deadline)
                self.runtime.invocation_sink = self._record_attempt
                self._stage('calendar_probe')
                self.runtime.probe_attempt_sink = lambda attempt: self.store.record_probe_attempt(self.run_id, attempt)
                probe = self.runtime.probe()
                if not isinstance(probe, dict) or probe.get('calendar_id') != self.store.calendar_id or probe.get('access_role') not in ('owner', 'writer'):
                    raise ValueError('Calendar write access was not verified.')
                self.calendar_zone = probe.get('time_zone')
                self._run(dry_run, current, result)
                from .data_admin import prune_state
                if not dry_run:
                    incidents.checkpoint('sync', 'retention')
                    if getattr(self.store, 'evaluation_workspace', None) is not None:
                        from .evaluation_history import capture_before_retention
                        result['archive'] = capture_before_retention(self.store, current)
                    result['retention'] = prune_state(self.store, days=self.history_days, apply=True, current=current)
                    if self.migration_plan is not None and result['status'] == 'ok':
                        from .future_migration import complete
                        complete(self.store, self.migration_plan)
        except SyncInterrupted as error:
            if self.failure_observer is not None:
                self.failure_observer(error)
            result.update(status='interrupted', error_code=error.code, error_stage=self.stage)
            if not dry_run:
                self.store.recover_interrupted()
        except (KeyboardInterrupt, SystemExit) as error:
            if self.failure_observer is not None:
                self.failure_observer(error)
            result.update(status='interrupted', error_code='sync_interrupted', error_stage=self.stage)
            if not dry_run:
                self.store.recover_interrupted()
        except Exception as error:
            if self.failure_observer is not None:
                self.failure_observer(error)
            result.update(status='failed', error_code=error_code(error, self.stage), error_stage=self.stage)
            if not dry_run:
                self.store.recover_interrupted()
        if not dry_run and result['status'] in ('failed', 'interrupted'):
            outage = {'credentials': 'librus_login', 'login': 'librus_login', 'runtime': 'calendar_read',
                      'calendar_probe': 'calendar_read', 'reconcile': 'calendar_read', 'write': 'delivery',
                      'queue': 'delivery', 'analysis': 'librus_read' if self.collection is None else 'planner'}.get(self.stage)
            if outage:
                self.impact.add(outage)
        if result.get('error_stage'):
            # The stored run stage follows the reported error, while the incident
            # checkpoint keeps the last actual operation.
            self.stage = result.pop('error_stage')
            self.store.sync_stage(self.run_id, self.stage)
        elif result['status'] in ('ok', 'paused', 'dry_run'):
            self._stage('complete')
        if result['status'] in ('failed', 'partial', 'interrupted'):
            code = result.get('error_code') or 'operation_failed'
            incidents.emit('sync', self.stage, code, 'stopped')
        self.store.finish_sync_run(self.run_id, result['status'], result.get('error_code'), time.monotonic() - started,
                                   collection_close=None if dry_run else dict(current=current, scheduled=scheduled,
                                   impact=tuple(sorted(self.impact)), recovery=tuple(sorted(self.recovery))))
        result['run_id'] = self.run_id
        result['state'] = self.store.status()
        result['state'].pop('calendar_id', None)
        return result

    def _collect(self, current, result):
        from .collection_gaps import record_collection
        from .source_store import source_identity

        self._stage('analysis')
        sources = self._source_collection(current)
        result['sources'] = {key: sources[key] for key in ('status', 'collected', 'changed', 'failures', 'coverage')
                             if key in sources}
        self.collection = {key: sources[key] for key in ('gaps', 'coverage', 'gap_proofs') if key in sources}
        with self.store.lock, self.store.db:
            record_collection(self.store.db, self.run_id, self.collection, current=current)
        if self.store._setting('source_learner_verified') != 'true':
            self.impact.add('librus_read')
            result.update(status='partial', error_code='agenda_learner_unverified', error_stage='analysis')
            return
        self.recovery.add('librus_read')
        self.message_gaps = []
        message_proofs = []
        message_partial = 0
        cutoff = current - timedelta(days=self.history_days)
        self._stage('discovery')
        selected, snippets_by_id, finished, list_failed = self._discover_messages(cutoff, result)
        self._stage('fetch')
        from .source_incidents import source_step
        unread_probe = None
        for message_id in selected:
            try:
                with collection_attempt(self._record_attempt, source_kind='message', collection_step='message_body'):
                    with source_step('message_body', 'continue_fetch'):
                        data = self.client.message(message_id)
                        returned_id = str(data.get('id') or data.get('message_id') or '')
                        if returned_id != message_id:
                            raise ValueError('Message body identity was not verified.')
                    incidents.checkpoint('source', 'message_ingest')
                    try:
                        changed = self.store.save_message(data)
                    except Exception as error:
                        incidents.emit('source', 'message_ingest', 'message_ingest_failed', 'continue_fetch',
                                       actual='sqlite_error' if isinstance(error, sqlite3.Error) else 'other')
                        raise
                result['fetched'] += 1
                result['changed'] += int(changed)
                partial_fields = data.get('partial_fields', [])
                sid = source_identity('message', message_id)
                if partial_fields:
                    message_partial += 1
                    self.message_gaps.append(dict(kind='message', source_id=sid, code='source_fields_ambiguous',
                                                  fields=partial_fields, blocking=False))
                message_proofs.append(dict(kind='message', source_id=sid,
                    fields=sorted({'title', 'sender', 'published_at', 'text', 'attachment_count'} - set(partial_fields))
                    if partial_fields else None))
                snippet = snippets_by_id.get(message_id)
                if unread_probe is None and snippet is not None and not snippet.get('readDate'):
                    unread_probe = {'message_id': message_id, 'before_read_date': snippet.get('readDate'), 'detail_read_date': data.get('read_date_returned')}
            except Exception as error:
                if self.failure_observer is not None:
                    self.failure_observer(error, stage='fetch')
                self.store.fail_message(message_id, 'fetch', safe_error(error))
                result['fetch_failures'] += 1
                code = error_code(error, 'fetch')
                self.message_gaps.append(dict(kind='message', source_id=source_identity('message', message_id),
                                              code=code, fields=['text'], blocking=True))
                result.update(error_code=code, error_stage='fetch')
        if unread_probe:
            # Observe the normal read's effect without changing the server read state.
            try:
                with collection_attempt(self._record_attempt, source_kind='message', collection_step='message_observation'):
                    with source_step('message_observation', 'unverified'):
                        after = self.client.message(unread_probe['message_id'])
                unread_probe['after_read_date'] = after.get('read_date_returned')
                unread_probe['observation'] = 'unread_before_read_after' if unread_probe['after_read_date'] else 'no_read_date_observed'
                self.store.set_setting('read_marking_observation', json.dumps(unread_probe))
                result['read_marking_observation'] = unread_probe['observation']
            except Exception:
                result['read_marking_observation'] = 'unverified_after_fetch_error'
        else:
            result['read_marking_observation'] = 'unverified_no_unread_message_observed'
        stamp = utcnow()
        retry_pending = bool(self.store.retry_message_ids(1))
        list_complete = finished and not list_failed
        with self.store.lock, self.store.db:
            if list_complete:
                self.store.db.execute("INSERT OR REPLACE INTO settings VALUES ('discovery_initialized_at',?)", (stamp,))
            elif result['changed'] or retry_pending:
                self.store.db.execute("DELETE FROM settings WHERE key='discovery_initialized_at'")
            discovery_incomplete = not self.store._setting('discovery_initialized_at')
            message_fetch_complete = not (list_failed or result['fetch_failures'] or message_partial or retry_pending or discovery_incomplete)
            if not message_fetch_complete and not result.get('error_code'):
                if message_partial and list_complete and not retry_pending:
                    result.update(error_code='agenda_collection_incomplete', error_stage='fetch')
                else:
                    result.update(error_code='discovery_incomplete', error_stage='discovery')
            self.store.db.execute('INSERT INTO source_health VALUES (?,?,?,?,?,?) ON CONFLICT(kind) DO UPDATE SET last_attempt_at=excluded.last_attempt_at,last_successful_fetch=COALESCE(excluded.last_successful_fetch,source_health.last_successful_fetch),last_result=excluded.last_result,last_error=excluded.last_error,learner_verified=excluded.learner_verified',
                ('message',stamp,stamp if message_fetch_complete else None,'ok' if message_fetch_complete else 'partial',None if message_fetch_complete else 'source_collection_incomplete',int(self.store._setting('source_learner_verified')=='true')))
            if not message_fetch_complete and not list_failed and not self.message_gaps:
                self.message_gaps.append(dict(kind='message', source_id='', code='discovery_incomplete',
                                              fields=[], blocking=False))
            self.store.db.executemany('INSERT OR REPLACE INTO settings VALUES (?,?)',
                (('message_collection_observed_ids', json.dumps([proof['source_id'] for proof in message_proofs])),
                 ('message_collection_gaps', json.dumps(self.message_gaps))))
            self.collection = {
                'gaps': [*sources.get('gaps', []), *self.message_gaps],
                'gap_proofs': [*sources.get('gap_proofs', []), *message_proofs],
                'coverage': {**sources.get('coverage', {}), 'message': {
                    'complete': result['fetched'] - message_partial, 'partial': message_partial, 'skipped': result['fetch_failures'],
                    'list_complete': list_complete}},
            }
            record_collection(self.store.db, self.run_id, self.collection, current=current)
        if not message_fetch_complete or sources['status'] != 'ok':
            result.update(status='partial', error_code=result.get('error_code') or 'agenda_collection_incomplete',
                          error_stage=result.get('error_stage') or 'analysis')

    def _run(self, dry_run, current, result):
        from .agenda import AgendaPlanner, read_calendar, agenda_summary
        from .planner_incidents import execution_status, incident_error_code, operation_action
        planner = AgendaPlanner(self.store, self.runtime, provider=getattr(self.runtime, 'planner', None),
                                projection=getattr(self.runtime, 'planner_projection', None))
        if dry_run:
            self._stage('analysis')
            result.update(status='dry_run', agenda=agenda_summary(planner.run(current, preview=True)))
            return

        def record(operation, outcome, position, **kwargs):
            try:
                status = self.store.record_result(operation['operation_id'], outcome, incident_position=position, **kwargs)
                if status == 'applied' and operation.get('alarm_mode') == 'no_window':
                    issue = operation.get('alarm_issue', 'no_window')
                    alarms = result.setdefault('alarm_issues', {})
                    alarms[issue] = alarms.get(issue, 0) + 1
                return status
            except Exception as error:
                incidents.emit('planner', 'journal', 'commit_failed', 'failed', action=operation_action(operation),
                               position=position, error_code=incident_error_code(error))
                raise

        def dispatch(operation, position, mode, fallback):
            # An adapter invocation can do read-only checks and return without
            # dispatching a write. Wire-level evidence belongs to the runtime.
            fields = dict(action=operation_action(operation), position=position, dispatch_mode=mode)
            incidents.checkpoint('planner', 'dispatch')
            def observe(error):
                if self.failure_observer is not None:
                    self.failure_observer(error, stage='reconcile' if mode == 'read_only' else 'write')

            try:
                reconcile = getattr(self.runtime, 'reconcile', None)
                with observe_calendar_failure(observe):
                    outcome = (reconcile(operation) if mode == 'read_only' and reconcile is not None
                               else self.runtime.execute(operation))
            except Exception as error:
                observe(error)
                incidents.emit('planner', 'dispatch', 'runtime_exception', 'unknown',
                               error_code=incident_error_code(error), **fields)
                return {'status': 'unknown', 'error': fallback}
            incidents.observe('planner', 'dispatch', 'runtime_returned', 'returned',
                              runtime_status=execution_status(outcome), **fields)
            return outcome

        # Unknown writes are resolved read-only before planning or dispatching new writes. A
        # recovered own success may advance the existing baseline safely.
        self._stage('reconcile')
        calendar = read_calendar(self.store, self.runtime)
        self.recovery.add('calendar_read')
        incidents.checkpoint('planner', 'reconcile')
        if getattr(self.runtime, 'direct_calendar', False):
            self.store.hold_legacy_attempts()
        unknown = self.store.reconcile_operations(self.max_messages)
        delivery_settled = False
        incidents.observe('planner', 'reconcile', 'unknown_selected', 'selected',
                          operation_count=len(unknown), limit=self.max_messages)
        for position, operation in enumerate(unknown, 1):
            outcome = dispatch(operation, position, 'read_only', 'Reconciliation failed; no new write permitted.')
            status = record(operation, outcome, position, agenda_calendar=calendar, current=current)
            delivery_settled |= status == 'applied'
        self._stage('analysis')
        try:
            result['agenda'] = agenda_summary(planner.run(current))
            result['analyzed'] = int(result['agenda']['model_calls'])
            self.recovery.add('planner')
            self._qualify_collection_gaps(current)
        except Exception as error:
            if self.failure_observer is not None:
                self.failure_observer(error)
            if error_code(error, 'analysis') != 'agenda_learner_unverified':
                self.impact.add('calendar_read' if planner.phase in ('calendar_snapshot', 'calendar_recheck') else 'planner')
            result.update(status='partial', analysis_failures=1,
                          error_code=error_code(error, 'analysis'), error_stage='analysis')
            return result
        self._stage('queue')
        incidents.checkpoint('planner', 'queue')
        try:
            direct = getattr(self.runtime, 'direct_calendar', False)
            queued = (self.store.queue_operations(as_datetime(utcnow()), direct_calendar=True,
                                                  synchronization_id=self.run_id, calendar_zone=self.calendar_zone)
                      if direct else self.store.queue_operations(current))
        except Exception as error:
            incidents.emit('planner', 'queue', 'queue_failed', 'failed', error_code=incident_error_code(error))
            raise
        incidents.observe('planner', 'queue', 'queue_committed', 'committed', queued_count=len(queued))
        if not dry_run:
            if not self.store.status()['writes_paused']:
                self._stage('write')
                pending = self.store.pending_operations(self.max_messages, summaries=False)
                incidents.observe('planner', 'queue', 'pending_selected', 'selected',
                                  operation_count=len(pending), limit=self.max_messages)

                if self.migration_plan is not None:
                    from .future_migration import verify, observed_targets
                    def validate(operation, prior):
                        verify(self.migration_plan, [operation], self.store.calendar_id,
                               {operation.get('event_id'): prior}, datetime.now(WARSAW),
                               self.collect_through, self.store.config.calendar_owner, delivering=True)

                    verify(self.migration_plan, pending, self.store.calendar_id, observed_targets(self.runtime, pending),
                           datetime.now(WARSAW), self.collect_through, self.store.config.calendar_owner)
                    self.runtime.writer.before_mutation = validate

                def eligible_operations():
                    yield from pending
                    if direct and self.migration_plan is None:
                        self.store.queue_alarm_summary(as_datetime(utcnow()), observed=planner.calendar)
                        yield from self.store.pending_operations(self.max_messages, summaries=True)

                for position, operation in enumerate(eligible_operations(), 1):
                    action_name = operation.get('action')
                    prior = operation.get('prior_snapshot') or {}
                    direct = getattr(self.runtime, 'direct_calendar', False)
                    hydrate = (action_name == 'cancel' and prior.get('_content_pruned') or
                        direct and action_name in ('update', 'cancel')
                        and (prior.get('_content_pruned') or not {'status', 'visibility', 'organizer'} <= prior.keys()))
                    if hydrate:
                        from .runtime_contract import event_fingerprint
                        incidents.checkpoint('planner', 'cancel_preflight')
                        preflight_step = 'read'
                        try:
                            snapshot = self.runtime.read_event(operation['event_id'], operation['prior_snapshot'])
                            preflight_step = 'fingerprint'
                            fingerprint = event_fingerprint(snapshot, self.store.config.calendar_owner)
                            if fingerprint != operation.get('expected_fingerprint'):
                                incidents.observe('planner', 'cancel_preflight', 'baseline_changed', 'review',
                                                  action=action_name, position=position)
                                preflight_step = 'review_commit'
                                record(operation, {'status': 'review', 'error': 'manual_edit_conflict',
                                    'event_id': snapshot.get('id'), 'snapshot': snapshot,
                                    'fingerprint': fingerprint}, position)
                                result['operations_review'] += 1
                                continue
                            preflight_step = 'hydrate'
                            operation = self.store.hydrate_owned_operation(operation['operation_id'], snapshot, action=action_name)
                        except Exception as error:
                            incidents.emit('planner', 'cancel_preflight', 'baseline_unverified', 'blocked',
                                           action=action_name, position=position, error_code=incident_error_code(error),
                                           preflight_step=preflight_step)
                            record(operation, {'status': 'failed', 'error': 'Owned event baseline could not be verified; no write attempted.'}, position)
                            self.impact.add('calendar_read' if preflight_step == 'read' else 'delivery')
                            continue
                        incidents.observe('planner', 'cancel_preflight', 'baseline_hydrated', 'ready',
                                          action=action_name, position=position)
                    if self.migration_plan is not None:
                        verify(self.migration_plan, [operation], self.store.calendar_id,
                               observed_targets(self.runtime, [operation]), datetime.now(WARSAW),
                               self.collect_through, self.store.config.calendar_owner, delivering=True)
                    if not self.store.claim_operation(operation['operation_id'], expected_operation=operation,
                                                      incident_position=position):
                        continue
                    outcome = dispatch(operation, position, 'write_intent', 'Execution interrupted; reconcile before retry.')
                    status = record(operation, outcome, position, agenda_calendar=planner.calendar, current=current)
                    if isinstance(outcome, dict) and status in ('failed', 'unknown') and outcome.get('error') in ERROR_CODES:
                        result.update(error_code=outcome['error'], error_stage='write')
                    if status == 'failed':
                        self.impact.add('delivery')
                        if result.get('error_stage') != 'write':
                            result.update(error_code='operations_pending', error_stage='write')
                    elif status == 'applied':
                        delivery_settled = True
                    if status in ('applied','review','unknown'):
                        result['operations_' + status] += 1
                    result['calendar_writes'] += int(status == 'applied' and not outcome.get('reconciled', False))
            else:
                incidents.observe('planner', 'queue', 'writes_paused', 'skipped')
        if result['fetch_failures'] or result['analysis_failures']:
            result['status'] = 'partial'
        state = self.store.status()
        if delivery_settled and not (state['operations_pending'] or state['operations_unknown']):
            self.recovery.add('delivery')
        if result['status'] == 'ok' and state['messages_pending']:
            result.update(status='partial', error_code='messages_pending', error_stage='analysis')
        if state['operations_unknown']:
            result.update(status='partial', error_code=result.get('error_code', 'operations_unknown'), error_stage=result.get('error_stage', 'reconcile'))
        if not state['writes_paused']:
            if state['operations_pending']:
                result.update(status='partial', error_code=result.get('error_code', 'operations_pending'),
                              error_stage=result.get('error_stage', 'write'))
        elif result['status'] == 'ok':
            result['status'] = 'paused'
        return result

    def _qualify_collection_gaps(self, current):
        """Keep a partial row visible without paging for a supported day-only action."""
        from .agenda_incremental import processed_version, source_version
        from .collection_gaps import record_collection
        from .source_store import supports_partial_day

        if not self.collection:
            return
        learner = json.loads(self.store._setting('source_learner_context', '{}'))
        observed = set(json.loads(self.store._setting('source_collection_observed_ids', '[]')))
        qualified = set()
        with self.store.lock, self.store.db:
            for gap in self.collection.get('gaps', []):
                sid = gap['source_id']
                if gap['kind'] != 'school_event' or sid not in observed or not gap['blocking'] or sid in qualified:
                    continue
                row = self.store.db.execute("""SELECT s.version,a.payload FROM agenda_processed_sources s
                    JOIN agenda_plans a ON a.id=s.plan_id WHERE s.source_id=? AND a.status='applied'""", (sid,)).fetchone()
                source = self.store.get_source(sid)
                if (row and source and gap['fields'] and set(gap['fields']) <= set(source['metadata'].get('partial_fields', []))
                        and processed_version(row) == source_version(source) and any(
                            supports_partial_day(source, item, learner) for item in json.loads(row['payload']).get('items', []))):
                    qualified.add(sid)
            if qualified:
                self.collection['gaps'] = [dict(gap, blocking=False) if gap['source_id'] in qualified else gap
                                           for gap in self.collection['gaps']]
                record_collection(self.store.db, self.run_id, self.collection, current=current)
