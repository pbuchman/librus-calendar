"""Translate the calendar-only response against the exact in-flight projection."""

import json
from .runtime_contract import SCHEMAS, RuntimeFailure, deadline_datetime

SCHEMA = json.loads((SCHEMAS / 'agenda_plan.json').read_bytes())


def canonical_time(action, *, as_of_date):
    """Only convert unambiguous representations. Keep malformed times for review."""
    result = dict(action)
    kind = action.get('temporal_kind')
    if kind == 'request':
        result['temporal_kind'] = 'reminder'
        if action.get('all_day') and action.get('due_at') is None and action.get('end') is None:
            result['start'] = as_of_date
    elif (kind == 'deadline' and not action.get('all_day') and action.get('end') is None
          and action.get('start') == action.get('due_at')):
        try:
            due = deadline_datetime(action['start'])
        except (ValueError, KeyError, OverflowError):
            return result
        if due.hour or due.minute or due.second or due.microsecond:
            result.update(start=due.date().isoformat(), all_day=True)
    return result


def expand(plan, view, references=None):
    if references is not None:
        versions = references.allowed['sources']
    else:
        versions = {(s['id'], s['content_hash']) for section in ('source_catalog', 'sources')
                    for s in view.get(section, [])}
    hashes = dict(versions)
    if len(hashes) != len(versions):
        raise RuntimeFailure('planner_projection_reference_invalid')

    items = []
    for item in plan['items']:
        op, target, action = item['operation'], item['action_id'], item['action']
        if op == 'review_trip_confirmation':
            op = 'review'
            item = dict(item, operation=op, trip_confirmation=True)
        if any(sid not in hashes for sid in item['sources']):
            raise RuntimeFailure('planner_projection_reference_invalid')
        sources = [dict(source_id=sid, source_hash=hashes[sid]) for sid in item['sources']]
        if action is not None:
            day = view.get('as_of_date')
            if target and action.get('temporal_kind') == 'request':
                day = next((e['action'].get('start') for e in view.get('agenda', [])
                            if (references.aliases.get(e['id']) if references else e['id']) == target
                            and e['action'].get('temporal_kind') == 'reminder'), None)
                if not day:
                    op = 'review'
                    item = dict(item, operation=op)
            action = canonical_time(dict(action, activity_scope='school'), as_of_date=day)
            if not action['school_cancelled']:
                del action['school_cancelled']
        review = ('update' if target else 'create') if op == 'review' else None
        items.append(dict(item, sources=sources, action=action, review_change=review,
                          candidate_action_ids=[], new_offer_key=None, offer_group_id=None))
    return dict(snapshot_hash=view['snapshot_hash'], decision_reason=plan['decision_reason'], items=items)
