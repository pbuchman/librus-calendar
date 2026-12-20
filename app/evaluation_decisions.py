"""Transfer a verified historical click to an exact local simulation state."""
from datetime import datetime, timezone
import json
import re

from .agenda_incremental import source_version
from .core import digest
from .evaluation_choices import CUTOFF, FACT_FIELDS, _revision
from .source_store import collection_authority, observation_unavailable

SHA256 = re.compile(r'[0-9a-f]{64}')


def _point(stamp):
    if not isinstance(stamp, str):
        return None
    try:
        point = datetime.fromisoformat(stamp)
        return point.astimezone(timezone.utc) if point.utcoffset() is not None else None
    except (ValueError, OverflowError):
        return None


def _before(stamp, point):
    observed = _point(stamp)
    return observed is not None and observed < point


def proposal_fact_failure(fact, point, tied):
    """Require a verified before-click revision with exact source evidence."""
    if (tied or not isinstance(fact, dict) or fact.get('actor') != 'human'
            or fact.get('kind') != 'proposal' or not isinstance(point, datetime)
            or point.utcoffset() is None):
        return 'blocked'
    point = point.astimezone(timezone.utc)
    if point < CUTOFF or _point(fact.get('stamp')) != point:
        return 'blocked'
    revision = fact.get('revision')
    if fact.get('verified') is not True or not isinstance(revision, str) or not SHA256.fullmatch(revision):
        return 'missing_revision'
    subject = fact.get('id')
    decision = fact.get('decision')
    if (not isinstance(subject, str) or not subject or decision not in ('approve', 'ignore', 'confirm_cancel')
            or fact.get('group_id') is not None or fact.get('selected') is not None
            or fact.get('alternatives') is not None):
        return 'blocked'
    if fact.get('key') != digest(['decision', False, subject, revision, decision]):
        return 'missing_revision'
    proposed, action, edits = (fact.get(name) for name in ('proposed', 'action', 'edits'))
    if (not all(isinstance(value, dict) for value in (proposed, action, edits))
            or set(proposed) - set(FACT_FIELDS)
            or 'school_cancelled' in proposed and proposed['school_cancelled'] is not True
            or not isinstance(proposed.get('title'), str)
            or action != (proposed | {k: v for k, v in edits.items() if k != 'description_digest'})):
        return 'blocked'
    if fact.get('replayable', True) is not True:
        return 'source_unavailable'
    sources = fact.get('sources')
    if not isinstance(sources, list) or not sources:
        return 'source_unavailable'
    if (any(not isinstance(ref, list) or len(ref) != 2 or not isinstance(ref[0], str) or not ref[0]
            or not isinstance(ref[1], str) or not SHA256.fullmatch(ref[1]) for ref in sources)
            or len({ref[0] for ref in sources}) != len(sources) or sources != sorted(sources)
            or fact.get('identity') != digest([sources, proposed])):
        return 'blocked'
    return None


def decision_learner(store, fact):
    context = store.source_context_snapshot()
    learner = context['id']
    if (context['verified'] == 'true' and learner and learner == context['pinned_id']
            and ('learner_id' not in fact or fact['learner_id'] == learner)):
        return {field: context[field] for field in ('id', 'class_id')}
    return None


def _versions(store, facts, learner, point):
    refs = {}
    authority = collection_authority(store.db)
    for sid, expected in facts:
        source = store.get_source(sid)
        if (not source or source['learner_id'] != learner or source['content_hash'] != expected
                or source['status'] not in ('analyzed', 'pending') or not _before(source['fetched_at'], point)
                or observation_unavailable(source, authority)):
            return None
        ref = source_version(source)
        if ref['deleted'] or ref['retained'] or ref.get('partial_fields'):
            return None
        if source['kind'] == 'message':
            message = store.db.execute('SELECT status FROM messages WHERE id=?', (source['upstream_id'],)).fetchone()
            if message is None or message['status'] in ('fetch_failed', 'fetch_pending', 'retained'):
                return None
        refs[sid] = ref
    return refs


def _ref_scope(refs, versions):
    """Return exact refs only when every contributor belongs to the click."""
    if not refs or any(versions.get(ref['source_id']) != ref for ref in refs):
        return set()
    return {ref['source_id'] for ref in refs}


def strict_proposal_result(store, candidate, fact, instant):
    """Confirm a prior strict write or require its exact proposal and sources before the click."""
    point = instant.astimezone(timezone.utc)
    target, revision = candidate['id'], candidate.get('proposal_revision')
    if not revision:
        return 'blocked'
    decision = fact['decision']
    key = digest(['decision', False, target, revision, decision])
    if store.db.execute("""SELECT 1 FROM activity_facts WHERE key=? AND kind='human_decision'
                           AND source_kind='proposal' AND subject=? AND version=? AND related=? AND stamp=?""",
                        (key, target, revision, decision, point.isoformat())).fetchone():
        return 'applied'
    learner = decision_learner(store, fact)
    if learner is None:
        return 'blocked'
    versions = _versions(store, fact['sources'], learner['id'], point)
    if not versions:
        return 'source_unavailable'
    row = store.db.execute('SELECT * FROM proposals WHERE id=?', (target,)).fetchone()
    if (row is None or _revision(row) != revision or row['status'] != candidate['status']
            or not _before(row['created_at'], point) or not _before(row['updated_at'], point)):
        return 'blocked'
    payload = json.loads(row['payload'])
    if payload.get('agenda_learner', learner) != learner:
        return 'blocked'
    refs = payload.get('agenda_source_versions')
    if refs is not None and (_ref_scope(refs, versions) != versions.keys() or len(refs) != len(versions)):
        return 'source_unavailable'
    return None
