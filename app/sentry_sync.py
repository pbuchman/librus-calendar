"""Project synchronization evidence onto the SentryBox privacy boundary."""
from collections import Counter

from .collection_gaps import COUNTS, GAP_CODES, OUTAGES, _coverage
from .health_state import RESULTS, SOURCE_KINDS
from .source_incidents import LOGIN_OPERATIONS, TRANSPORT_CAUSES, _REASONS, _failure, transport_cause


MAX_COUNT = 10**12
MAX_GAP_REASON_GROUPS = 12
RUN_COUNTS = ('calendar_writes', 'operations_applied', 'operations_review', 'listed', 'fetched',
              'changed', 'fetch_failures', 'analyzed', 'analysis_failures')
STATE_COUNTS = ('operations_unknown', 'operations_pending', 'messages_pending', 'review_count')


def _count(facts, key, value):
    if type(value) is int and 0 <= value <= MAX_COUNT:
        facts[key] = value


def _object(value):
    return value if isinstance(value, dict) else {}


def _enum(value, allowed, default=None):
    return value if type(value) is str and value in allowed else default


def _gap_facts(facts, gaps):
    if not isinstance(gaps, (list, tuple)):
        return
    counts, blocking = Counter(), Counter()
    for gap in gaps:
        gap = _object(gap)
        kind = _enum(gap.get('kind'), SOURCE_KINDS)
        if kind is not None:
            reason = _enum(gap.get('code'), GAP_CODES, 'source_collection_failed')
            counts[kind, reason] += 1
            if gap.get('blocking') is True:
                blocking[kind, reason] += 1

    _count(facts, 'gaps_total', sum(counts.values()))
    _count(facts, 'gaps_blocking', sum(blocking.values()))
    for kind in SOURCE_KINDS:
        total = sum(value for (source_kind, _), value in counts.items() if source_kind == kind)
        if total:
            _count(facts, f'gaps_{kind}_total', total)
            _count(facts, f'gaps_{kind}_blocking', sum(
                value for (source_kind, _), value in blocking.items() if source_kind == kind))

    # Keep blocking reasons visible first and bound the event even when many reasons occur.
    ranked = sorted(counts, key=lambda group: (-blocking[group], -counts[group], group))
    for kind, reason in ranked[:MAX_GAP_REASON_GROUPS]:
        _count(facts, f'gap_{kind}_{reason}', counts[kind, reason])
        _count(facts, f'gap_blocking_{kind}_{reason}', blocking[kind, reason])
    if len(ranked) > MAX_GAP_REASON_GROUPS:
        facts['gap_reason_groups_omitted'] = len(ranked) - MAX_GAP_REASON_GROUPS


def sync_facts(result, collection=None, *, impact=None):
    """Return scalar run counts and current collection evidence, with no row data."""
    result, collection = _object(result), _object(collection)
    state = _object(result.get('state'))
    agenda = _object(result.get('agenda'))
    sources = _object(result.get('sources'))
    health = _object(state.get('collection'))

    facts = {'status': _enum(result.get('status'), RESULTS | {'already_running'}, 'unknown')}
    if isinstance(impact, (set, frozenset, tuple, list)):
        scopes = sorted({scope for scope in impact if _enum(scope, OUTAGES) is not None})
        facts['impact'] = ','.join(scopes) or 'none'
    for key in RUN_COUNTS:
        _count(facts, key, result.get(key))
    for key in STATE_COUNTS:
        _count(facts, key, state.get(key))
    _count(facts, 'operations_unknown_this_run', result.get('operations_unknown'))
    if type(state.get('writes_paused')) is bool:
        facts['writes_paused'] = state['writes_paused']

    for key in ('model_calls', 'source_count', 'input_bytes'):
        _count(facts, f'agenda_{key}', agenda.get(key))
    for prefix, section, statuses in (('agenda', agenda, ('applied', 'preview', 'unchanged')),
                                      ('sources', sources, ('ok', 'partial', 'failed'))):
        status = _enum(section.get('status'), statuses)
        if status is not None:
            facts[f'{prefix}_status'] = status
    if type(agenda.get('reused')) is bool:
        facts['agenda_reused'] = agenda['reused']
    for key in ('collected', 'changed', 'failures'):
        _count(facts, f'sources_{key}', sources.get(key))
    for key in ('open', 'blocking', 'alerting'):
        _count(facts, f'collection_{key}', health.get(key))

    coverage = _coverage(sources.get('coverage')) | _coverage(collection.get('coverage'))
    for kind, summary in coverage.items():
        for key in (*COUNTS, 'list_complete'):
            facts[f'coverage_{kind}_{key}'] = summary[key]
    _gap_facts(facts, collection.get('gaps'))
    return facts


def source_facts(error):
    """Project Librus failures onto bounded source and sign-in diagnostics."""
    if not isinstance(error, BaseException):
        return {}
    try:
        reason, evidence = _failure(error)
    except Exception:
        reason, evidence = 'unexpected_failure', {}
    facts = {'reason': _enum(reason, _REASONS, 'unexpected_failure')}
    operation = _enum(getattr(error, '_login_operation', None), LOGIN_OPERATIONS)
    if operation is not None:
        facts['login_operation'] = operation
    cause = _enum(transport_cause(error), TRANSPORT_CAUSES)
    if cause is not None:
        facts['transport_cause'] = cause
    status = _object(evidence).get('http_status')
    if type(status) is int and 100 <= status <= 599:
        facts['http_status'] = status
    return facts
