"""Format only bounded diagnostic fields. Never render an exception or a response."""
from .health_state import SOURCE_KINDS
from .calendar_incidents import READ_RETRY_OUTCOMES, TIMEOUT_PHASES
from .google_calendar import AUTH_REASONS, GOOGLE_REASONS
from .planner_incidents import SCHEMA_VALIDATORS
from .responses_planner import PROVIDER_DENIALS, _RESPONSE_PATH_FIELDS, response_diagnostic
from .runtime_contract import RuntimeFailure
from .sentry_descriptions import DESCRIPTIONS
from .sentry_sync import source_facts


_ENUMS = {
    'budget_scope': {'day', 'month', 'total', 'agenda_input', 'planner_context'},
    'budget_unit': {'microusd', 'bytes', 'tokens'},
    'budget_reset': {'next_utc_day', 'next_utc_month', 'no_reset'},
    'provider': {'google_calendar', 'openai_responses'},
    'calendar_operation': {'verify_target', 'read_event', 'list_events', 'create', 'update', 'cancel'},
    'calendar_cause': {'authorization', 'timeout', 'transport', 'provider', 'response', 'binding'},
    'calendar_timeout_phase': TIMEOUT_PHASES,
    'calendar_retry_timeout_phase': TIMEOUT_PHASES,
    'calendar_retry_outcome': READ_RETRY_OUTCOMES,
    'authorization_reason': AUTH_REASONS,
    'provider_reason': GOOGLE_REASONS | PROVIDER_DENIALS,
}
_FLAGS = ('learner_verified', 'learner_present', 'learner_pin_matches', 'learner_source_matches')


def failure_facts(error):
    if not isinstance(error, RuntimeFailure):
        facts = source_facts(error)
        if facts.get('reason') == 'unexpected_failure':
            facts.pop('reason')
        return facts
    facts = {}
    if error.possible_write is True:
        facts['possible_write'] = True
    diagnostic = response_diagnostic(error)
    if diagnostic:
        category = diagnostic.get('category')
        code = diagnostic.get('code')
        if type(category) is str and category in ('envelope', 'plan_json', 'schema', 'limit'):
            facts['response_category'] = category
        if type(code) is str and code in SCHEMA_VALIDATORS | {
            'invalid_envelope', 'incomplete', 'model_mismatch', 'refused', 'invalid_json', 'schema_definition',
            'invalid_usage', 'response_bytes', 'max_output_tokens', 'reported_usage',
        }:
            facts['response_check'] = code
        path = diagnostic.get('schema_path')
        if type(path) is list and 0 < len(path) <= 8 and all(
                type(field) is str and field in _RESPONSE_PATH_FIELDS | {'*'} for field in path):
            facts['schema_path'] = '.'.join(path)
    raw = getattr(error, 'sentry_facts', None)
    if type(raw) is not dict:
        return facts
    for key, allowed in _ENUMS.items():
        value = raw.get(key)
        if type(value) is str and value in allowed:
            facts[key] = value
    for key in _FLAGS:
        if type(raw.get(key)) is bool:
            facts[key] = raw[key]
    for key in ('budget_used', 'budget_limit', 'budget_requested'):
        value = raw.get(key)
        if type(value) is int and 0 <= value <= 1_000_000_000:
            facts[key] = value
    status = raw.get('http_status')
    if type(status) is int and 100 <= status <= 599:
        facts['http_status'] = status
    if 'budget_used' in facts and 'budget_limit' in facts:
        facts['budget_remaining'] = max(0, facts['budget_limit'] - facts['budget_used'])
    return facts


def describe(code, tags, facts):
    title, guidance = DESCRIPTIONS[code]
    # The operation is sometimes more specific than the sync stage.
    operation = facts.get('calendar_operation') or tags.get('route') or tags['stage']
    reason = facts.get('authorization_reason') or facts.get('provider_reason') or facts.get('reason')
    if code == 'planner_budget_exhausted':
        reason = facts.get('budget_scope')
    if code == 'operation_failed' and facts.get('calendar_operation'):
        title = 'Calendar operation failed — ' + facts['calendar_operation'].replace('_', ' ')
        if 'http_status' in facts:
            title += f" (HTTP {facts['http_status']})"
    elif reason and reason != 'unexpected_failure':
        title += ' — ' + reason.replace('_', ' ')
    elif tags['component'] in ('web', 'api') and 'route' in tags:
        title += ' — ' + operation

    lines = [guidance, f"{tags['component'].upper()} / {operation}"]
    if facts.get('operations_unknown') or facts.get('possible_write') or code == 'operations_unknown':
        lines.append('Verify the Calendar outcome before retrying any write.')
    elif 'status' in facts:
        lines.append('The next scheduled sync rechecks state. This does not guarantee a retry of the failed operation.')
    for kind in SOURCE_KINDS:
        prefix = f'coverage_{kind}_'
        counts = [f"{key.removeprefix(prefix).replace('_', ' ')}={value}"
                  for key, value in facts.items() if key.startswith(prefix)]
        if counts:
            lines.append(f"{kind.replace('_', ' ').capitalize()}: " + ', '.join(counts))
    for key, value in facts.items():
        if key.startswith('coverage_') or key.startswith('gap_blocking_'):
            continue
        if key.startswith('gap_') and key != 'gap_reason_groups_omitted':
            blocking = facts.get('gap_blocking_' + key[4:], 0)
            value = f'{value} ({blocking} blocking)'
        if key in ('budget_limit', 'budget_used', 'budget_requested', 'budget_remaining') and facts.get('budget_unit') == 'microusd':
            value = f'USD {value / 1_000_000:.6f}'
        label = 'Confirmed calendar writes' if key == 'calendar_writes' else key.replace('_', ' ').capitalize()
        lines.append(f"{label}: {value}")
    return title, '\n'.join(lines)
