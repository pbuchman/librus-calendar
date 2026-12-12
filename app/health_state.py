"""Technical health metadata; the public reader never initializes or changes a DB."""
from datetime import datetime, timedelta, timezone
import math
import json
from pathlib import Path
from .source_preview import PREVIEW_RETRY_SETTINGS, current_preview_sql, preview_queue_sql
import sqlite3
import re
import time
from contextlib import contextmanager

RESULTS = frozenset(('idle', 'running', 'ok', 'partial', 'failed', 'interrupted', 'paused', 'dry_run'))
COMPLETED_SYNC_RESULTS = frozenset(('ok', 'partial', 'failed', 'interrupted'))
STAGES = frozenset(('starting', 'credentials', 'login', 'runtime', 'calendar_probe', 'discovery',
                    'fetch', 'analysis', 'queue', 'reconcile', 'write', 'complete'))
ERROR_CODES = frozenset(('configuration_required', 'calendar_configuration_required', 'codex_binary_required', 'operation_failed', 'missing_private_file', 'invalid_credentials', 'account_mismatch',
    'login_failed', 'calendar_write_access_missing', 'discovery_failed', 'fetch_failed', 'analysis_failed',
    'discovery_incomplete', 'messages_pending', 'operations_pending', 'operations_unknown',
    'sync_timeout', 'sync_interrupted', 'worker_interrupted', 'codex_timeout', 'codex_unavailable', 'codex_limit', 'codex_failed',
    'calendar_event_not_found', 'calendar_tool_failed', 'calendar_result_unreadable',
    'analysis_tool_forbidden', 'calendar_event_id_mismatch', 'calendar_event_missing', 'calendar_not_allowed',
    'calendar_search_incomplete', 'deletion_requires_approval', 'event_ownership_missing', 'existing_event_required',
    'invalid_analysis_json', 'invalid_analysis_temporal_fields',
    'invalid_event_boundaries', 'invalid_event_duration', 'invalid_operation_marker',
    'message_too_long', 'operation_not_allowed', 'timezone_required', 'unexpected_tool',
    'unexpected_tool_arguments', 'unexpected_tool_count', 'unsafe_event_boundaries', 'unsafe_event_fields'))
ERROR_CODES |= frozenset(('codex_protocol_invalid', 'calendar_tool_incomplete', 'calendar_probe_audit_failed',
    'codex_permission_denied', 'codex_configuration_failed', 'discovery_timeout', 'discovery_http_failed', 'discovery_connection_failed', 'discovery_parsing_failed'))
ERROR_CODES |= frozenset(('agenda_collection_incomplete', 'agenda_context_overflow', 'agenda_snapshot_overflow',
    'agenda_snapshot_invalid', 'agenda_learner_unverified', 'agenda_learner_mismatch',
    'agenda_calendar_snapshot_incomplete', 'agenda_calendar_snapshot_invalid', 'agenda_plan_invalid', 'agenda_plan_stale',
    'agenda_action_reference_invalid', 'agenda_source_reference_invalid', 'agenda_source_body_required', 'agenda_sources_unprocessed', 'agenda_group_reference_invalid',
    'agenda_conflicting_operations', 'agenda_review_required', 'agenda_model_configuration_required', 'agenda_whole_snapshot_required'))
ERROR_CODES |= frozenset((
    'planner_configuration_required','planner_schema_unsupported','planner_endpoint_refused','planner_egress_unapproved',
    'planner_input_budget_exceeded','planner_budget_configuration_required','planner_budget_unavailable','planner_budget_exhausted',
    'planner_response_invalid','planner_incomplete','planner_model_mismatch','planner_refused','planner_timeout','planner_unavailable',
    'planner_usage_outside_reservation','planner_projection_configuration_required','planner_projection_reference_invalid',
    'planner_projection_prose_invalid',
    'planner_http_400','planner_http_401','planner_http_403','planner_http_429','planner_http_500','planner_http_502',
    'planner_http_503','planner_http_504',
    'calendar_authorization_unavailable','calendar_binding_invalid','calendar_binding_unverified','calendar_create_id_unpinned',
    'calendar_discovery_changed','calendar_discovery_incomplete','calendar_discovery_invalid','calendar_dispatch_uncertain',
    'calendar_event_id_invalid','calendar_permission_denied','calendar_provider_unavailable','calendar_rate_limited',
    'calendar_request_too_large','calendar_transport_target_invalid','calendar_transport_unavailable','calendar_write_target_invalid',
    'calendar_read_only','google_access_unavailable','google_binding_changed','google_binding_not_confirmed','google_binding_unavailable',
    'google_private_grant_unavailable','google_scope_mismatch','google_identity_mismatch','google_calendar_rights_changed',
))
PROBE_RESULTS = frozenset(('running', 'ok', 'failed', 'interrupted'))
PROBE_FIELDS = ('attempt_number', 'model', 'effort', 'cli_version', 'started_at', 'completed_at', 'result',
    'safe_code', 'process_code', 'started_count', 'completed_count', 'parse_error_count', 'unknown_event_count',
    'incomplete_count', 'expected_tool_name', 'expected_tool_arguments')


DIAGNOSTIC_FIELDS = frozenset({'phase', 'state', 'requested_count', 'received_count',
    'duration_seconds', 'process_code', 'started_count', 'completed_count'})
DIAGNOSTIC_OPTIONAL_FIELDS = frozenset({'error_code', 'source_kind', 'collection_step', 'http_status', 'evidence',
    'private_capture_status', 'private_capture_id', 'process_observation',
    'batch_index', 'attempt_number', 'retry_decision', 'recovered', 'parse_error_count',
    'unknown_event_count', 'incomplete_count', 'turn_completed', 'final_answer_classification',
    'logical_call_index', 'operation_kind', 'retry_reason', 'attempt_started_at', 'attempt_finished_at'})
CODEX_OPERATION_KINDS = frozenset(('agenda_plan', 'list_calendars', 'search_events', 'list_events',
    'read_event', 'batch_read_event', 'fetch', 'create_event', 'update_event', 'delete_event',
    'tool_free', 'other_tool'))
CODEX_RETRY_REASONS = frozenset(('app_timeout', 'possible_write', 'interrupted', 'clean_batch_zero_calls',
    'probe_tool_count', 'other_failure', 'none'))
CODEX_TIMEOUT_COUNTS = ('codex_timeout_retries_24h', 'codex_timeout_recovered_24h',
                        'codex_timeout_retry_failures_24h')
STRUCTURE_TAGS = frozenset(('html', 'body', 'div', 'table', 'tbody', 'thead', 'tfoot', 'tr',
    'td', 'th', 'br', 'a', 'span', 'p', 'b', 'strong', 'script', 'form', 'input', 'select', 'other'))
STRUCTURE_ATTRIBUTES = frozenset(('class', 'style', 'title', 'onclick', 'href', 'id', 'form', 'other'))
CELL_EVIDENCE_FIELDS = frozenset(('tag_path', 'child_tags', 'attribute_categories',
    'provider_type', 'child_count', 'row_cell_count'))
MAX_FORM_DESCRIPTORS = 16
FORM_EVIDENCE_FIELDS = frozenset(('form_count', 'forms', 'omitted_form_count'))
FORM_DESCRIPTOR_FIELDS = frozenset(('position', 'identity_category', 'action_category', 'method',
    'tag_path', 'control_count', 'control_types', 'field_categories'))
FORM_IDENTITIES = frozenset(('expected_calendar_id', 'missing_id', 'other_id'))
FORM_ACTIONS = frozenset(('calendar', 'known_source', 'same_origin_other', 'untrusted', 'invalid'))
FORM_METHODS = frozenset(('get', 'post', 'dialog', 'other'))
FORM_CONTROL_TYPES = frozenset(('input_hidden', 'input_text', 'input_password', 'input_search',
    'input_checkbox', 'input_radio', 'input_submit', 'input_button', 'input_other', 'select', 'button', 'textarea'))
FORM_FIELD_CATEGORIES = frozenset(('month', 'year', 'request_token', 'language', 'other'))
FORM_DIAGNOSTIC_CODES = frozenset('calendar_form_' + suffix for suffix in (
    'count', 'id', 'target', 'method', 'button', 'textarea', 'external_control', 'external_form',
    'language_id', 'language_name', 'language_duplicate', 'language_empty', 'language_limit',
    'learner_switch', 'select_name', 'select_duplicate', 'selected_count', 'selected_value',
    'month_missing', 'year_missing', 'month_range', 'year_range', 'hidden_name',
    'hidden_type', 'hidden_field', 'hidden_duplicate', 'token_missing'))
MESSAGE_DIAGNOSTIC_CODES = frozenset('message_fetch_' + suffix for suffix in (
    'timeout', 'connection', 'http', 'parsing', 'unknown'))
COLLECTION_STEPS = frozenset(('learner', 'learner_check', 'announcement', 'calendar_initial',
    'calendar_collect', 'calendar_select', 'calendar_restore', 'message_list', 'message_body', 'message_observation'))


def _form_evidence(value):
    """Validate every nested field before evidence reaches storage or the panel."""
    if any(type(value[key]) is not int or not 0 <= value[key] <= 1000000
           for key in ('form_count', 'omitted_form_count')):
        raise ValueError('Invalid form evidence count.')
    forms = value['forms']
    if (not isinstance(forms, list) or len(forms) != min(value['form_count'], MAX_FORM_DESCRIPTORS)
            or value['omitted_form_count'] != value['form_count'] - len(forms)):
        raise ValueError('Invalid form evidence bounds.')
    result = []
    for position, form in enumerate(forms, 1):
        if not isinstance(form, dict) or set(form) != FORM_DESCRIPTOR_FIELDS:
            raise ValueError('Invalid form evidence fields.')
        if type(form['position']) is not int or form['position'] != position:
            raise ValueError('Invalid form evidence position.')
        for key, allowed in (('identity_category', FORM_IDENTITIES), ('action_category', FORM_ACTIONS),
                             ('method', FORM_METHODS)):
            if not isinstance(form[key], str) or form[key] not in allowed:
                raise ValueError('Invalid form evidence enum.')
        path = form['tag_path']
        if (not isinstance(path, list) or not 1 <= len(path) <= 8 or path[-1] != 'form'
                or any(not isinstance(tag, str) or tag not in STRUCTURE_TAGS for tag in path)):
            raise ValueError('Invalid form evidence path.')
        if type(form['control_count']) is not int or not 0 <= form['control_count'] <= 1000000:
            raise ValueError('Invalid form evidence control count.')
        for key, allowed in (('control_types', FORM_CONTROL_TYPES), ('field_categories', FORM_FIELD_CATEGORIES)):
            counts = form[key]
            if (not isinstance(counts, dict) or set(counts) - allowed
                    or any(type(count) is not int or not 1 <= count <= 1000000 for count in counts.values())
                    or sum(counts.values()) != form['control_count']):
                raise ValueError('Invalid form evidence control categories.')
        result.append(dict(form, tag_path=list(path), control_types=dict(form['control_types']),
                           field_categories=dict(form['field_categories'])))
    return dict(form_count=value['form_count'], forms=result, omitted_form_count=value['omitted_form_count'])


def structural_evidence(value):
    """Closed structural outline only; names/values/text from HTML never pass."""
    if not isinstance(value, dict):
        raise ValueError('Invalid structural evidence.')
    if set(value) == FORM_EVIDENCE_FIELDS:
        return _form_evidence(value)
    elif set(value) == {'form_count'}:
        counts = ('form_count',)
    elif set(value) == CELL_EVIDENCE_FIELDS:
        counts = ('child_count', 'row_cell_count')
        for key, allowed, limit in (('tag_path', STRUCTURE_TAGS, 8),
                                    ('child_tags', STRUCTURE_TAGS, len(STRUCTURE_TAGS)),
                                    ('attribute_categories', STRUCTURE_ATTRIBUTES, len(STRUCTURE_ATTRIBUTES))):
            values = value[key]
            if (not isinstance(values, list) or len(values) > limit
                    or key == 'tag_path' and not values
                    or any(not isinstance(entry, str) or entry not in allowed for entry in values)
                    or key != 'tag_path' and len(values) != len(set(values))):
                raise ValueError('Invalid structural evidence enum.')
        if not isinstance(value['provider_type'], str) or value['provider_type'] not in {'cancelled_lessons', 'substitution', 'unknown'}:
            raise ValueError('Invalid structural evidence type.')
    else:
        raise ValueError('Invalid structural evidence fields.')
    if any(type(value[key]) is not int or not 0 <= value[key] <= 1000000 for key in counts):
        raise ValueError('Invalid structural evidence count.')
    return {key: list(entry) if isinstance(entry, list) else entry for key, entry in value.items()}


def private_capture_metadata(value):
    """Closed status plus random opaque reference; no technical names or paths."""
    status = value.get('private_capture_status')
    artifact_id = value.get('private_capture_id')
    if not isinstance(status, str) or status not in {'written', 'capture_failed', 'not_configured'}:
        raise ValueError('Invalid private capture status.')
    if status == 'written':
        if not isinstance(artifact_id, str) or not re.fullmatch(r'[a-f0-9]{32}', artifact_id):
            raise ValueError('Invalid private capture reference.')
        return dict(private_capture_status=status, private_capture_id=artifact_id)
    if artifact_id is not None:
        raise ValueError('Unexpected private capture reference.')
    return dict(private_capture_status=status)


def _attempt_timestamp(value):
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError('Invalid diagnostic attempt timestamp.')
    stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if stamp.tzinfo is None:
        raise ValueError('Diagnostic attempt timestamp must include a timezone.')
    return stamp


def _timeout_retry_records(value):
    # Each real retry needs a timed-out invocation and a five-second delay
    # within the 45-minute maximum sync duration.
    if not isinstance(value, list) or len(value) > 512:
        raise ValueError('Invalid timeout retry records.')
    result = []
    for record in value:
        if (not isinstance(record, list) or len(record) not in (2, 4)
                or type(record[0]) is not int or not 1 <= record[0] <= 1000000):
            raise ValueError('Invalid timeout retry record.')
        started = _attempt_timestamp(record[1])
        finished, outcome = None, None
        if len(record) == 4:
            finished, outcome = _attempt_timestamp(record[2]), record[3]
            if finished < started or not isinstance(outcome, str) or outcome not in {'recovered', 'failed'}:
                raise ValueError('Invalid timeout retry result.')
        result.append((started, finished, outcome))
    return result


def sync_diagnostics(value):
    """Bounded technical fields only; never tool names, IDs, arguments or text."""
    if value is None:
        return None
    required = {'invocations', 'omitted_count'}
    if (not isinstance(value, dict) or not required <= set(value)
            or set(value) - required - {'timeout_retries'}
            or not isinstance(value['invocations'], list) or len(value['invocations']) > 512
            or type(value['omitted_count']) is not int or value['omitted_count'] < 0):
        raise ValueError('Invalid sync diagnostics.')
    if 'timeout_retries' in value:
        _timeout_retry_records(value['timeout_retries'])
    for item in value['invocations']:
        if (not isinstance(item, dict) or not DIAGNOSTIC_FIELDS <= set(item)
                or set(item) - DIAGNOSTIC_FIELDS - DIAGNOSTIC_OPTIONAL_FIELDS
                or item['phase'] not in STAGES or item['state'] not in {'running','completed','failed','interrupted'}):
            raise ValueError('Invalid sync diagnostic fields.')
        if ('error_code' in item and (not isinstance(item['error_code'], str) or item['error_code'] not in ERROR_CODES | SOURCE_ERROR_CODES | FORM_DIAGNOSTIC_CODES | MESSAGE_DIAGNOSTIC_CODES)
                or 'source_kind' in item and (not isinstance(item['source_kind'], str) or item['source_kind'] not in SOURCE_KINDS)
                or 'collection_step' in item and (not isinstance(item['collection_step'], str) or item['collection_step'] not in COLLECTION_STEPS)
                or 'http_status' in item and (type(item['http_status']) is not int or not 100 <= item['http_status'] <= 599)):
            raise ValueError('Invalid sync diagnostic detail.')
        for key in ('batch_index', 'logical_call_index', 'parse_error_count', 'unknown_event_count', 'incomplete_count'):
            minimum = 1 if key in {'batch_index', 'logical_call_index'} else 0
            if key in item and (type(item[key]) is not int or not minimum <= item[key] <= 1000000):
                raise ValueError('Invalid sync diagnostic index or parser count.')
        if 'attempt_number' in item and (type(item['attempt_number']) is not int or item['attempt_number'] not in (1, 2)):
            raise ValueError('Invalid sync diagnostic attempt.')
        for key in ('turn_completed', 'recovered'):
            if key in item and type(item[key]) is not bool:
                raise ValueError('Invalid sync diagnostic flag.')
        for key, allowed in (('retry_decision', {'pending', 'retry', 'exhausted', 'deadline_exhausted', 'not_eligible', 'not_needed'}),
                             ('operation_kind', CODEX_OPERATION_KINDS), ('retry_reason', CODEX_RETRY_REASONS),
                             ('final_answer_classification', {'missing', 'exact_ok_true', 'exact_ok_false', 'other', 'multiple'})):
            if key in item and (not isinstance(item[key], str) or item[key] not in allowed):
                raise ValueError('Invalid sync diagnostic classification.')
        started = _attempt_timestamp(item['attempt_started_at']) if 'attempt_started_at' in item else None
        if 'attempt_finished_at' in item:
            finished = _attempt_timestamp(item['attempt_finished_at'])
            if item['state'] == 'running' or started is None or finished < started:
                raise ValueError('Invalid sync diagnostic attempt finish.')
        if 'process_observation' in item:
            from .codex_diagnostics import validate_process_observation
            validate_process_observation(item['process_observation'])
        if 'private_capture_status' in item or 'private_capture_id' in item:
            private_capture_metadata(item)
        if 'evidence' in item:
            structural_evidence(item['evidence'])
        for key in ('requested_count','received_count','started_count','completed_count'):
            if type(item[key]) is not int or not 0 <= item[key] <= 1000000:
                raise ValueError('Invalid sync diagnostic count.')
        duration = item['duration_seconds']
        code = item['process_code']
        if (type(duration) not in (int,float) or not math.isfinite(duration) or not 0 <= duration <= 7*86400
                or code is not None and (type(code) is not int or not -255 <= code <= 255)):
            raise ValueError('Invalid sync diagnostic process metadata.')
    if len(json.dumps(value)) > 131072:
        raise ValueError('Sync diagnostics exceed limit.')
    return value


def failure_diagnostic(error, *, source_kind=None, collection_step=None):
    """Classify trusted types/metadata only; exception text is never inspected."""
    import requests
    allowed = ERROR_CODES | SOURCE_ERROR_CODES | FORM_DIAGNOSTIC_CODES | MESSAGE_DIAGNOSTIC_CODES
    code = getattr(error, 'diagnostic_code', None)
    if not isinstance(code, str) or code not in allowed:
        code = getattr(error, 'code', None)
    if not isinstance(code, str) or code not in allowed:
        code = 'source_collection_failed' if collection_step else 'codex_failed'
    if not isinstance(error, Exception):
        code = code if code in {'sync_timeout', 'sync_interrupted'} else 'sync_interrupted'
    elif source_kind == 'message' and collection_step != 'message_list':
        code = ('message_fetch_timeout' if isinstance(error, (TimeoutError, requests.exceptions.Timeout))
            else 'message_fetch_http' if isinstance(error, requests.exceptions.HTTPError)
            else 'message_fetch_connection' if isinstance(error, (ConnectionError, requests.exceptions.ConnectionError))
            else 'message_fetch_parsing' if isinstance(error, (ValueError, TypeError, KeyError)) or code == 'message_fetch_parsing'
            else 'message_fetch_unknown')
    elif collection_step == 'message_list':
        code = error_code(error, 'discovery')
    result = {'error_code': code}
    status = (getattr(getattr(error, 'response', None), 'status_code', None)
              if isinstance(error, requests.exceptions.HTTPError) else getattr(error, 'http_status', None))
    if type(status) is int and 100 <= status <= 599:
        result['http_status'] = status
    evidence = getattr(error, 'evidence', None)
    if evidence is not None:
        try:
            result['evidence'] = structural_evidence(evidence)
        except ValueError:
            pass
    try:
        result.update(private_capture_metadata(dict(
            private_capture_status=getattr(error, 'private_capture_status', None),
            private_capture_id=getattr(error, 'private_capture_id', None))))
    except ValueError:
        pass
    return result


@contextmanager
def collection_attempt(sink, *, source_kind=None, collection_step):
    """Use the same sequential durable start/end contract as Codex invocations."""
    metadata = dict(state='running', requested_count=1, received_count=0,
                    duration_seconds=0.0, process_code=None, started_count=0, completed_count=0,
                    collection_step=collection_step)
    if source_kind is not None:
        metadata['source_kind'] = source_kind
    started = time.monotonic()
    if sink:
        sink(dict(metadata))
    try:
        yield
    except BaseException as error:
        metadata['state'] = 'failed' if isinstance(error, Exception) else 'interrupted'
        metadata.update(failure_diagnostic(error, source_kind=source_kind, collection_step=collection_step))
        if collection_step == 'calendar_collect' and getattr(error, 'collection_step', None) in COLLECTION_STEPS:
            metadata['collection_step'] = error.collection_step
        raise
    else:
        metadata.update(state='completed', received_count=1)
    finally:
        metadata['duration_seconds'] = min(max(0, time.monotonic()-started), 7*86400)
        if sink:
            sink(dict(metadata))


def probe_metadata(value):
    """Strict whitelist for private-free technical attempt records."""
    if not isinstance(value, dict) or set(value) != set(PROBE_FIELDS):
        raise ValueError('Invalid calendar probe metadata fields.')
    result = dict(value)
    if type(result['attempt_number']) is not int or result['attempt_number'] not in (1, 2):
        raise ValueError('Invalid calendar probe attempt number.')
    if not isinstance(result['model'], str) or (result['model'] != 'google-calendar-rest'
            and not re.fullmatch(r'gpt-[0-9][a-z0-9.-]{0,80}', result['model'])):
        raise ValueError('Invalid calendar probe model.')
    if result['effort'] not in {'none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max', 'ultra'}:
        raise ValueError('Invalid calendar probe effort.')
    version = result['cli_version']
    if result['model'] == 'google-calendar-rest' and (result['attempt_number'] != 1 or result['effort'] != 'none'
            or any(result[k] is not None for k in ('cli_version', 'process_code', 'started_count', 'completed_count',
                'parse_error_count', 'unknown_event_count', 'incomplete_count', 'expected_tool_name', 'expected_tool_arguments'))):
        raise ValueError('Direct Calendar probe contains legacy tool evidence.')
    if version is not None and (not isinstance(version, str) or not re.fullmatch(r'[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}(?:[-+][A-Za-z0-9.-]{1,40})?', version)):
        raise ValueError('Invalid calendar probe CLI version.')
    if result['result'] not in PROBE_RESULTS or (result['safe_code'] is not None and result['safe_code'] not in ERROR_CODES):
        raise ValueError('Invalid calendar probe result.')
    for key in ('started_count', 'completed_count', 'parse_error_count', 'unknown_event_count', 'incomplete_count'):
        if result[key] is not None and (type(result[key]) is not int or not 0 <= result[key] <= 1000000):
            raise ValueError('Invalid calendar probe count.')
    code = result['process_code']
    if code is not None and (type(code) is not int or not -255 <= code <= 255):
        raise ValueError('Invalid calendar probe process code.')
    for key in ('expected_tool_name', 'expected_tool_arguments'):
        if result[key] is not None and type(result[key]) is not bool:
            raise ValueError('Invalid calendar probe evidence flag.')
    result['started_at'] = timestamp(result['started_at'])
    result['completed_at'] = timestamp(result['completed_at'])
    if not result['started_at'] or (result['result'] == 'running') != (result['completed_at'] is None):
        raise ValueError('Invalid calendar probe timestamps.')
    if result['completed_at'] and result['completed_at'] < result['started_at']:
        raise ValueError('Invalid calendar probe time order.')
    if ((result['result'] in {'running', 'ok'} and result['safe_code'] is not None)
            or (result['result'] in {'failed', 'interrupted'} and result['safe_code'] is None)):
        raise ValueError('Invalid calendar probe error code.')
    return result


def timestamp(value):
    if value in (None, ''):
        return None
    parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    if parsed.tzinfo is None:
        raise ValueError('Health timestamp must include a timezone.')
    return parsed.astimezone(timezone.utc).isoformat()


def error_code(error, stage=None):
    code = getattr(error, 'code', None)
    if code in ERROR_CODES:
        return code
    if isinstance(error, FileNotFoundError):
        return 'missing_private_file'
    if stage == 'discovery':
        import requests
        if isinstance(error, (TimeoutError, requests.exceptions.Timeout)):
            return 'discovery_timeout'
        if isinstance(error, requests.exceptions.HTTPError):
            return 'discovery_http_failed'
        if isinstance(error, (ConnectionError, requests.exceptions.ConnectionError)):
            return 'discovery_connection_failed'
        if isinstance(error, (ValueError, TypeError, KeyError)):
            return 'discovery_parsing_failed'
    return {'credentials': 'invalid_credentials', 'login': 'login_failed', 'calendar_probe': 'calendar_write_access_missing',
            'discovery': 'discovery_failed', 'fetch': 'fetch_failed', 'analysis': 'analysis_failed'}.get(stage, 'operation_failed')


SOURCE_KINDS = ('message', 'announcement', 'school_event', 'substitution')
SOURCE_MODES = ('off', 'preview', 'active')
SOURCE_ERROR_CODES = frozenset(('source_collection_incomplete', 'source_collection_failed', 'source_analysis_failed', 'source_context_mismatch', 'source_changed', 'source_match_failed', 'source_operation_failed', 'source_response_limit', 'source_markup_invalid', 'source_fields_ambiguous', 'source_date_invalid', 'source_pagination_unsupported', 'announcement_markup_invalid', 'announcement_limit', 'announcement_identity_ambiguous', 'learner_context_ambiguous', 'learner_context_unverified', 'calendar_form_invalid', 'calendar_markup_invalid', 'calendar_date_invalid', 'calendar_detail_route_invalid', 'calendar_identity_unverified', 'calendar_limit', 'calendar_month_incomplete', 'calendar_detail_markup_invalid', 'source_session_invalid', 'calendar_window_unsupported', 'calendar_selection_failed', 'calendar_identity_ambiguous', 'calendar_publication_ambiguous', 'calendar_restore_failed', 'source_window_invalid', 'learner_collection_failed', 'announcement_collection_failed', 'school_event_collection_failed', 'learner_context_changed'))
SOURCE_ERROR_CODES |= frozenset(('source_preview_time_budget_exhausted', 'source_preview_call_budget_exhausted', 'source_preview_worker_required'))


def read_source_health(db, tables):
    """Emit aggregates only; retry eligibility uses private identity metadata, never source bodies."""
    if not {'sources', 'source_health', 'action_sources', 'source_previews'}.issubset(tables):
        return None
    # Older read-only schemas have no planner contract; they establish no readiness.
    current_preview=current_preview_sql() if 'payload' in {r[1] for r in db.execute('PRAGMA table_info(source_previews)')} else '0'
    settings=dict(db.execute('SELECT key,value FROM settings WHERE key IN (?,?,?,?)',PREVIEW_RETRY_SETTINGS))
    preview_queue,queue_args=preview_queue_sql(settings)
    engine_row = db.execute("SELECT value FROM settings WHERE key='agenda_engine'").fetchone()
    simple = bool(engine_row and engine_row[0] == 'simple-agenda')
    row = db.execute("SELECT value FROM settings WHERE key='multi_source_mode'").fetchone()
    mode = 'active' if simple else (row[0] if row else 'off')
    if mode not in SOURCE_MODES:
        raise ValueError('Invalid source mode.')
    kinds = {}
    for kind in SOURCE_KINDS:
        health = db.execute('SELECT last_successful_fetch,last_result,last_error FROM source_health WHERE kind=?', (kind,)).fetchone()
        counts = dict(db.execute('SELECT status,COUNT(*) FROM sources WHERE kind=? GROUP BY status', (kind,)))
        links = db.execute('SELECT COUNT(*) FROM action_sources a JOIN sources s ON s.id=a.source_id WHERE s.kind=?', (kind,)).fetchone()[0]
        result, code = (health[1], health[2]) if health else (None, None)
        if result is not None and result not in {'ok', 'partial', 'failed', 'running', 'unsupported', 'off'}:
            raise ValueError('Invalid source result.')
        if code is not None and code not in SOURCE_ERROR_CODES:
            code = 'source_operation_failed'
        pending, failed, preview_ready = counts.get('pending', 0), counts.get('failed', 0), 0 if simple else None
        if mode == 'preview' and kind != 'message':
            preview_counts = dict(db.execute(f'SELECT p.status,COUNT(*) FROM source_previews p JOIN sources s ON s.id=p.source_id AND s.content_hash=p.source_hash WHERE s.kind=? AND s.deleted=0 AND ({current_preview}) GROUP BY p.status', (kind,)))
            preview_ready = preview_counts.get('ready', 0)
            failed = preview_counts.get('failed', 0)
            pending = int(db.execute(f"SELECT COUNT(*) FROM sources s WHERE s.kind=? AND s.deleted=0 AND ({preview_queue}) AND NOT EXISTS (SELECT 1 FROM source_previews p WHERE p.source_id=s.id AND p.source_hash=s.content_hash AND p.status IN ('ready','failed') AND ({current_preview}))", (kind,*queue_args)).fetchone()[0])
        kinds[kind] = dict(mode='active' if kind == 'message' else mode,
            last_successful_fetch=timestamp(health[0]) if health else None,
            pending=pending, failed=failed, preview_ready=preview_ready, links=links,
            last_result=result, last_error=code)
    return dict(mode=mode, kinds=kinds, **({'engine': 'simple-agenda'} if simple else {}),
        preview_count=0 if simple else int(db.execute(f"SELECT COUNT(*) FROM source_previews p JOIN sources s ON s.id=p.source_id AND s.content_hash=p.source_hash WHERE p.status='ready' AND s.deleted=0 AND ({current_preview})").fetchone()[0]))


def read_agenda_health(db, tables):
    """Technical plan outcomes only: no payload, source ID, hash or model text."""
    if 'agenda_plans' not in tables:
        return None
    result = {'engine': 'simple-agenda'}
    for name, clause in (('latest_plan', "NOT IN ('preview','preview_failed')"),
                         ('latest_preview', "IN ('preview','preview_failed')")):
        row = db.execute('SELECT status,created_at,error_code FROM agenda_plans WHERE status ' + clause +
                         ' ORDER BY created_at DESC,rowid DESC LIMIT 1').fetchone()
        if row:
            status, created_at, code = row
            if status not in {'applied', 'failed', 'preview', 'preview_failed'}:
                raise ValueError('Invalid agenda status.')
            result[name] = {'status': status, 'created_at': timestamp(created_at),
                            'error_code': code if code in ERROR_CODES else ('operation_failed' if code else None)}
        else:
            result[name] = None
    return result


def _read_timeout_counts(db, now, *, has_evidence):
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    cutoff = now - timedelta(hours=24)
    attempts = recovered = failed = 0
    # Keep the rolling totals independent of eviction of the larger invocation
    # observations. Older rows have no timeout retry records.
    for raw, in db.execute("""
        SELECT CASE WHEN json_valid(diagnostics) THEN json_extract(diagnostics,'$.timeout_retries') END
        FROM sync_runs WHERE finished_at IS NULL OR julianday(finished_at)>=julianday(?)
    """, (cutoff.isoformat(),)):
        if raw is None:
            continue
        has_evidence = True
        for started, finished, outcome in _timeout_retry_records(json.loads(raw)):
            attempts += cutoff <= started <= now
            if finished is not None and cutoff <= finished <= now:
                recovered += outcome == 'recovered'
                failed += outcome == 'failed'
    return (attempts, recovered, failed) if has_evidence else (None,) * len(CODEX_TIMEOUT_COUNTS)


def read_connection_state(db, now=None):
    """Read aggregate columns only, on the caller's existing consistent snapshot."""
    from .collection_gaps import read_collection_health

    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {'settings', 'messages', 'proposals', 'operations'}.issubset(tables):
        raise ValueError('Unusable application health database.')
    keys = ('health_initialized_at', 'last_sync', 'last_successful_sync', 'consecutive_sync_failures',
            'writes_paused', 'writes_paused_since', 'last_backup_success_at', 'last_backup_attempt_at', 'last_backup_result')
    settings = dict(db.execute('SELECT key,value FROM settings WHERE key IN (' + ','.join('?' for _ in keys) + ')', keys))
    count = lambda table, clause: int(db.execute('SELECT COUNT(*) FROM ' + table + ' WHERE ' + clause).fetchone()[0])
    messages_pending = count('messages', "status IN ('fetch_pending','fetch_failed','analysis_pending','analysis_failed')")
    pending_clause = "p.status='pending' AND NOT EXISTS (SELECT 1 FROM operations o WHERE o.proposal_id=p.id AND o.status IN ('pending','inflight','unknown'))"
    operations_pending = count('operations', "status='pending'") + count('proposals p', pending_clause)
    metadata_pending = count('metadata_refresh', "status IN ('pending','inflight')") if 'metadata_refresh' in tables else 0
    metadata_unknown = count('metadata_refresh', "status='unknown'") if 'metadata_refresh' in tables else 0
    operations_pending += metadata_pending
    proposal_columns = {row[1] for row in db.execute('PRAGMA table_info(proposals)')}
    # The reader also supports unmigrated databases without initializing them.
    # Preparation/retry updates are not new eligibility transitions.
    proposal_stamp = 'COALESCE(p.pending_since,p.created_at)' if 'pending_since' in proposal_columns else 'p.created_at'
    oldest = db.execute("""SELECT MIN(stamp) FROM (
        SELECT COALESCE(""" + proposal_stamp + """,o.created_at) AS stamp FROM operations o
        LEFT JOIN proposals p ON p.id=o.proposal_id AND p.status='pending' WHERE o.status='pending'
        UNION ALL SELECT """ + proposal_stamp + ' FROM proposals p WHERE ' + pending_clause + ')').fetchone()[0]
    message_columns = {row[1] for row in db.execute('PRAGMA table_info(messages)')}
    available_stamps = [column for column in ('pending_since', 'discovered_at', 'fetched_at') if column in message_columns]
    message_stamp = 'COALESCE(' + ','.join(available_stamps + ['?']) + ')'
    oldest_message = db.execute('SELECT MIN(' + message_stamp + ") FROM messages WHERE status IN ('fetch_pending','fetch_failed','analysis_pending','analysis_failed')",
                                (settings.get('health_initialized_at'),)).fetchone()[0]
    oldest = min((value for value in (oldest, oldest_message) if value), default=None)
    if 'metadata_refresh' in tables:
        metadata_oldest = db.execute("SELECT MIN(created_at) FROM metadata_refresh WHERE status IN ('pending','inflight')").fetchone()[0]
        oldest = min((value for value in (oldest, metadata_oldest) if value), default=None)
    last = None
    completed = dict(last_completed_result=None, last_completed_stage=None, last_completed_error_code=None)
    timeout_counts = dict.fromkeys(CODEX_TIMEOUT_COUNTS)
    if 'sync_runs' in tables:
        cursor = db.execute('SELECT id,started_at,finished_at,stage,result,error_code,duration_seconds FROM sync_runs ORDER BY started_at DESC,rowid DESC LIMIT 1')
        row = cursor.fetchone()
        last = dict(zip((col[0] for col in cursor.description), row)) if row else None
        if last and 'diagnostics' in {row[1] for row in db.execute('PRAGMA table_info(sync_runs)')}:
            raw = db.execute('SELECT diagnostics FROM sync_runs WHERE id=?', (last['id'],)).fetchone()[0]
            diagnostics = sync_diagnostics(json.loads(raw)) if raw else None
            if diagnostics is not None:
                last['diagnostics'] = {key: diagnostics[key] for key in ('invocations', 'omitted_count')}
            counts = _read_timeout_counts(db, now, has_evidence='timeout_retries' in (diagnostics or {}))
            timeout_counts.update(zip(CODEX_TIMEOUT_COUNTS, counts))
        # A running attempt, preview or pause does not resolve an earlier sync
        # failure. Keep the latest finished actual sync, ordered by UTC instant.
        row = db.execute("SELECT result,stage,error_code,finished_at FROM sync_runs "
                         "WHERE finished_at IS NOT NULL AND result IN ('ok','partial','failed','interrupted') "
                         "ORDER BY julianday(finished_at) DESC,rowid DESC LIMIT 1").fetchone()
        if row:
            completed_result, completed_stage, completed_code, finished_at = row
            timestamp(finished_at)
            if ((completed_stage is not None and completed_stage not in STAGES)
                    or (completed_code is not None and completed_code not in ERROR_CODES)):
                raise ValueError('Invalid completed sync health metadata.')
            completed.update(last_completed_result=completed_result, last_completed_stage=completed_stage,
                             last_completed_error_code=completed_code)
    result = last['result'] if last else 'idle'
    stage = last['stage'] if last else None
    code = last['error_code'] if last else None
    if result not in RESULTS or (stage is not None and stage not in STAGES) or (code is not None and code not in ERROR_CODES):
        raise ValueError('Invalid technical health metadata.')
    duration = last['duration_seconds'] if last else None
    if duration is not None and (not isinstance(duration, (int, float)) or not math.isfinite(duration) or duration < 0):
        raise ValueError('Invalid health duration.')
    backup_result = settings.get('last_backup_result')
    if backup_result not in (None, 'running', 'ok', 'failed'):
        raise ValueError('Invalid backup health metadata.')
    failures = int(settings.get('consecutive_sync_failures', '0'))
    if failures < 0:
        raise ValueError('Invalid failure count.')
    probe = dict(calendar_probe_result=None, calendar_probe_attempts=None, calendar_probe_recovered=None,
                 calendar_probe_retries_24h=None, calendar_probe_recoveries_24h=None)
    if 'calendar_probe_attempts' in tables and 'sync_runs' in tables:
        # Read only whitelisted columns, never payloads or tool/private strings.
        cursor = db.execute('SELECT sync_run_id,' + ','.join(PROBE_FIELDS) + ' FROM calendar_probe_attempts')
        columns = [column[0] for column in cursor.description]
        attempts = []
        for row in cursor:
            values = dict(zip(columns, row))
            run_id = values.pop('sync_run_id')
            for flag in ('expected_tool_name', 'expected_tool_arguments'):
                if values[flag] in (0, 1) and values[flag] is not None:
                    values[flag] = bool(values[flag])
            attempts.append((run_id, probe_metadata(values)))
        if attempts:
            cutoff = ((now or datetime.now(timezone.utc)).astimezone(timezone.utc) - timedelta(hours=24)).isoformat()
            probe['calendar_probe_retries_24h'] = sum(item['attempt_number'] == 2 and item['started_at'] >= cutoff for _, item in attempts)
            probe['calendar_probe_recoveries_24h'] = sum(item['attempt_number'] == 2 and item['result'] == 'ok' and item['completed_at'] >= cutoff for _, item in attempts)
            latest = [item for run_id, item in attempts if last and run_id == last['id']]
            if latest:
                item = max(latest, key=lambda value: value['attempt_number'])
                probe.update(calendar_probe_result=item['result'], calendar_probe_attempts=len(latest),
                    calendar_probe_recovered=None if item['result'] == 'running' else item['result'] == 'ok' and item['attempt_number'] == 2)
    return dict(schema_version=1, sources=read_source_health(db, tables), agenda=read_agenda_health(db, tables),
        collection=read_collection_health(db, tables), **probe, **completed, **timeout_counts,
        initialized_at=timestamp(settings.get('health_initialized_at')),
        last_attempt_at=timestamp(last['started_at'] if last else settings.get('last_sync')),
        last_successful_sync=timestamp(settings.get('last_successful_sync')),
        sync_diagnostics=last.get('diagnostics') if last else None,
        last_result=result, last_stage=stage, last_error_code=code, last_duration_seconds=duration,
        running_since=timestamp(last['started_at']) if last and result == 'running' else None,
        consecutive_failures=failures, writes_paused=settings.get('writes_paused', 'true') == 'true',
        writes_paused_since=timestamp(settings.get('writes_paused_since')),
        messages_pending=messages_pending, operations_pending=operations_pending,
        operations_unknown=count('operations', "status IN ('unknown','inflight')") + metadata_unknown, oldest_pending_at=timestamp(oldest),
        review_count=count('proposals', "status='review'") + (count('metadata_refresh', "status='review'") if 'metadata_refresh' in tables else 0),
        last_backup_success_at=timestamp(settings.get('last_backup_success_at')),
        last_backup_attempt_at=timestamp(settings.get('last_backup_attempt_at')), last_backup_result=backup_result)


def read_monitoring_state(path, now=None):
    """Strict read-only SQLite access, including legacy DBs. No AppStore/migrations."""
    # mode=ro also refuses a missing file instead of creating an empty database.
    uri = Path(path).expanduser().resolve().as_uri() + '?mode=ro'
    db = sqlite3.connect(uri, uri=True, timeout=10)
    try:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        return read_connection_state(db, now=now)
    finally:
        db.close()
