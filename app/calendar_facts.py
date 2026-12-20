"""Read school calendar lesson numbers from the exact bound source versions."""

from datetime import date, datetime
import re

from .agenda_incremental import source_version
from .core import WARSAW


def _local_temporal(value):
    if not isinstance(value, str):
        return None
    try:
        if len(value) == 10:
            return date.fromisoformat(value)
        if 'T' in value:
            instant = datetime.fromisoformat(value)
            if instant.utcoffset() is not None:
                return instant.astimezone(WARSAW)
    except (ValueError, OverflowError):
        return None
    return None


def _local_day(value):
    local = _local_temporal(value)
    return local.date() if isinstance(local, datetime) else local


def _matching_sources(proposal, sources):
    bound = {ref['source_id']: ref for ref in proposal.get('agenda_source_versions') or ()}
    hashes = {ref['source_id']: ref['source_hash'] for ref in proposal.get('agenda_sources') or ()}
    learner = (proposal.get('agenda_learner') or {}).get('id')
    for source in sources:
        if not source or source['id'] not in bound or source.get('observation_unavailable'):
            continue
        if learner and source.get('learner_id') != learner:
            continue
        version = source_version(source)
        if (version == bound[source['id']] and version['body_available']
                and not version.get('partial_fields') and source['status'] != 'failed'
                and (not hashes or hashes.get(source['id']) == version['content_hash'])):
            yield source


def facts_for(proposal, sources):
    """Return only exact structured lesson numbers for the action day."""
    day = _local_day(proposal.get('start'))
    if day is None or proposal.get('kind') in ('cancel', 'ignore'):
        return {}
    lessons = set()
    for source in _matching_sources(proposal, sources):
        metadata = source.get('metadata') or {}
        if source['kind'] == 'school_event' and _local_day(metadata.get('event_start')) == day:
            lesson = (metadata.get('fields') or {}).get('nr lekcji')
            if isinstance(lesson, str) and re.fullmatch(r'[0-9]*[1-9][0-9]*', lesson):
                lessons.add(lesson.lstrip('0'))
    if len(lessons) > 1:
        raise ValueError('Conflicting lesson numbers for this Calendar action.')
    return {'lesson': lessons.pop()} if lessons else {}


def store_facts(store, proposal):
    """Read the exact source versions without consulting other stores."""
    refs = proposal.get('agenda_source_versions')
    if not refs:
        return {}
    with store.lock:
        sources = [store.get_source(ref['source_id']) for ref in refs]
        return facts_for(proposal, sources)
