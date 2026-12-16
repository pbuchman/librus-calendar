"""Owner facts on DEV. This journal cannot authorize operations in the live app."""
from datetime import datetime
import json

from . import activity
from .core import WARSAW, digest
from .preferences import CONTEXT_EXAMPLES

CUTOFF = datetime(2026, 12, 15, tzinfo=WARSAW)
REASONS = {'exception': 'jednorazowa przeszkoda', 'duplicate': 'duplikat',
           'uninterested': 'brak zainteresowania', 'other': 'inny'}
FACT_FIELDS = ('title', 'kind', 'start', 'end', 'all_day', 'due_at', 'temporal_kind',
               'activity_scope', 'optional')


def _facts(item):
    return {k: item[k] for k in FACT_FIELDS if k in item}


def choice_candidate(item, *, source_hash=None):
    """Match the proposed action, not the result of the user's edit or generated IDs."""
    refs = item.get('agenda_sources') or [{
        'source_id': item.get('source_id') or 'message:' + item['message_id'],
        'source_hash': item.get('source_hash') or source_hash}]
    sources = sorted([[r['source_id'], r['source_hash']] for r in refs])
    action = _facts(item)
    return dict(id=item['id'], sources=sources, proposed=action, identity=digest([sources, action]))


def _revision(row):
    return digest([row['id'], row['payload'], row['updated_at']])


def match_choice(choice, candidates):
    if not choice.get('verified'):
        return {'status': 'missing_revision'}
    matches = [c for c in candidates if c['identity'] == choice['identity']
               and c['sources'] == choice['sources'] and c.get('alternatives') == choice.get('alternatives')]
    if len(matches) != 1:
        return {'status': 'ambiguous' if matches else 'missing'}
    return dict(status='matched', candidate=matches[0])


def _eligible(fact, instant):
    return (fact.get('actor') == 'human' and fact.get('verified') is True
            and fact.get('reason') not in ('exception', 'duplicate')
            and fact['proposed'].get('kind') == 'create'
            and CUTOFF <= datetime.fromisoformat(fact['stamp']) <= instant)


def examples_until(facts, instant):
    """One fact per offer, never negative examples for its unselected siblings."""
    selected = {}
    for fact in sorted(facts, key=lambda x: (x['stamp'], x['key'])):
        if _eligible(fact, instant):
            selected[fact['key']] = fact
    latest = list(reversed(selected.values()))[:CONTEXT_EXAMPLES]
    examples = []
    for fact in latest:
        item = dict(kind=fact['kind'], id=fact['key'][:32], action=fact['action'],
                    source_ids=sorted({ref[0] for ref in fact['sources']}),
                    outcome='accept' if fact['decision'] in ('approve', 'select') else 'reject')
        if fact['kind'] == 'offer':
            item['alternative_count'] = len(fact['alternatives'])
            item['meaning'] = 'One participation choice; unselected alternative dates are not negative preferences.'
        examples.append(item)
    return dict(enabled=True, context_window=CONTEXT_EXAMPLES, total_examples=len(selected),
                omitted_older_examples=len(selected) - len(examples),
                boundary_hash=digest(['evaluation', CUTOFF.isoformat()]), examples=examples)


class ChoiceStream:
    def __init__(self, db):
        self.db = db

    @classmethod
    def enable(cls, store):
        if store.simulation:
            raise ValueError('evaluation_choices_live_dev_only')
        with store.lock, store.db:
            store.db.execute('''CREATE TABLE IF NOT EXISTS evaluation_choices(
                key TEXT PRIMARY KEY, stamp TEXT NOT NULL, payload TEXT NOT NULL)''')
        store.evaluation_choices = cls(store.db)
        return store.evaluation_choices

    def choices_until(self, instant):
        upper = activity.utc(instant.isoformat())
        return [json.loads(row[0]) for row in self.db.execute(
            'SELECT payload FROM evaluation_choices WHERE stamp<=? ORDER BY stamp,key', (upper,))]

    def record(self, row, item, decision, stamp, reason=None, *, members=None):
        if not self.db.in_transaction:
            raise ValueError('evaluation_choice_transaction_required')
        if reason is not None and (reason not in REASONS or decision not in ('ignore', 'reject')):
            raise ValueError('invalid_decline_reason')
        if datetime.fromisoformat(stamp) < CUTOFF:
            return
        fact = _choice_fact(row, item, decision, stamp, reason, members)
        self._insert(fact)

    def _insert(self, fact):
        self.db.execute('INSERT OR IGNORE INTO evaluation_choices VALUES (?,?,?)',
                        (fact['key'], fact['stamp'], json.dumps(fact, ensure_ascii=False)))

    def import_verified(self):
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            for fact in migration_report(self.db):
                if fact['verified']:
                    self._insert(fact)


def _choice_fact(row, item, decision, stamp, reason=None, members=None):
    group = members is not None
    revision = str(row['revision']) if group else _revision(row)
    key = digest(['decision', group, row['id'], revision, decision])
    original = next((r for r in members if r['id'] == item['id']), members[0]) if group else row
    candidate = row_candidate(original)
    if group:
        candidate['alternatives'] = sorted(row_candidate(m)['identity'] for m in members)
    action = _facts(item)
    edits = {k: v for k, v in action.items() if v != candidate['proposed'].get(k)}
    if not group and item.get('description') != json.loads(original['payload']).get('description'):
        # No free text is retained in the permanent stream.
        edits['description_digest'] = digest(item.get('description'))
    valid = all(sid and version for sid, version in candidate['sources'])
    fact = dict(candidate, actor='human', key=key, stamp=activity.utc(stamp), decision=decision,
                revision=revision, reason=reason, kind='offer' if group else 'proposal',
                group_id=row['id'] if group else None, selected=item['id'] if decision == 'select' else None,
                action=action, edits=edits, verified=bool(valid), effect=item.get('status'))
    return fact


def row_candidate(row):
    return choice_candidate(dict(json.loads(row['payload']), id=row['id'], message_id=row['message_id']),
                            source_hash=row['source_hash'])


def _historical_proposal(db, key, subject, stamp, version, decision):
    """Only recover a single materialized review if the exact before-click SHA matches."""
    from .core import normalize_proposal
    from .data_admin import intent_signature
    if decision not in ('approve', 'ignore') or key != digest(['decision', False, subject, version, decision]):
        return None
    row = db.execute("""SELECT p.*,d.payload AS intent FROM proposals p JOIN decision_intents d
            ON p.id=d.id AND p.message_id=d.message_id AND p.source_hash=d.source_hash
            WHERE p.id=?""", (subject,)).fetchone()
    if not row or db.execute("""SELECT count(*) FROM activity_facts WHERE kind='human_decision'
                               AND subject=?""", (subject,)).fetchone()[0] != 1:
        return None
    intent, after = json.loads(row['intent']), json.loads(row['payload'])
    chosen = intent['proposal']
    if chosen.get('user_approved' if decision == 'approve' else 'user_rejected') is not True:
        return None
    if chosen.get('alternative_group_id') or chosen.get('id') != subject:
        return None
    plan = db.execute("""SELECT payload,created_at FROM agenda_plans WHERE id=? AND status='applied'""",
                      (chosen.get('agenda_plan_id'),)).fetchone()
    if not plan or plan['created_at'] != row['created_at']:
        return None
    items = [i for i in json.loads(plan['payload'])['items'] if i.get('proposal_id') == subject]
    if len(items) != 1:
        return None
    entry = items[0]
    if (entry.get('operation'), entry.get('review_change')) != ('review', 'create') or 'action' not in entry:
        return None
    reason, refs = entry['reason'], entry['sources']
    undated = entry['action'] is None
    raw = dict(entry['action'] or {}, kind='create', confidence='high', source_quote='', needs_review=True,
               review_reason=reason, user_approved=False, user_edited=False, user_rejected=False,
               deletion_approved=False, event_id=None)
    if undated:
        # The same factual placeholder used by _prepare_item for a new
        # undated review. Only the exact before-click revision below proves
        # that this version was shown; never reconstruct from its later title.
        raw.update(title='Termin lub zastosowanie do potwierdzenia', start=None, end=None, all_day=True,
                   temporal_kind='event', due_at=None, activity_scope='unknown')
    try:
        original = normalize_proposal(raw, datetime.fromisoformat(plan['created_at']))
    except (ValueError,TypeError,OverflowError):
        if not undated:
            return None
        original = dict(raw,status='review',needs_review=True)
    original.update(status='review', needs_review=True, review_reason=reason,
                    id=subject, message_id=row['message_id'], canonical_action_id=entry['action_id'],
                    source_id=refs[0]['source_id'], source_hash=refs[0]['source_hash'],
                    source_kind=chosen['source_kind'], source_version_at=chosen.get('source_version_at'),
                    agenda_plan_id=chosen['agenda_plan_id'], agenda_sources=refs,
                    agenda_message_hash=row['source_hash'], agenda_learner=chosen['agenda_learner'],
                    agenda_source_versions=after['agenda_source_versions'])
    before = dict(row, payload=json.dumps(original, ensure_ascii=False), updated_at=row['created_at'])
    if _revision(before) != version or digest(intent['signature']) != digest(intent_signature(original)):
        return None
    if refs != chosen['agenda_sources'] or chosen['canonical_action_id'] != entry['action_id']:
        return None
    if not chosen.get('user_edited') and _facts(chosen) != _facts(original):
        return None
    if decision == 'ignore':
        chosen['description'] = original.get('description')
    return _choice_fact(before, chosen, decision, stamp)


def migration_report(db):
    """Read-only. A later proposal or an activity fingerprint is not a historical snapshot."""
    saved = {r[0]: json.loads(r[1]) for r in db.execute('SELECT key,payload FROM evaluation_choices')} if db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='evaluation_choices'").fetchone() else {}
    rows = db.execute("""SELECT key,subject,stamp,version,related,source_kind FROM activity_facts
        WHERE kind='human_decision' AND stamp>=? ORDER BY stamp,key""", (activity.utc(CUTOFF.isoformat()),))
    for key, subject, stamp, version, decision, kind in rows:
        if key in saved:
            continue
        if kind == 'proposal':
            try:
                proven = _historical_proposal(db, key, subject, stamp, version, decision)
            except (TypeError, ValueError, KeyError, IndexError, OverflowError):
                proven = None
            if proven:
                saved[key] = proven
                continue
        saved[key] = dict(key=key, id=subject, stamp=stamp, revision=version, actor='human',
                              decision=decision, kind=kind, verified=False, reason='missing_revision')
    return sorted(saved.values(), key=lambda row: (row['stamp'], row['key']))
