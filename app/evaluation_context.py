"""Lossless compact wire, applied only after the approved redaction step."""
from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass, field
import json
import re

from . import agenda
from .evaluation_profiles import ORIGINAL, resolve_profile
from .planner_projection import _REFERENCE_KEYS, _REFERENCE_LISTS
from .runtime_contract import RuntimeFailure

REFERENCE = ((_REFERENCE_KEYS | _REFERENCE_LISTS) - {'snapshot_hash'}) | {
    'source_ids', 'member_ids', 'proposal_ids', 'event_ids', 'policy_hash', 'boundary_hash', 'quote_hash',
    'examples_hash', 'action_hash'}
LEGEND = ('Compact v2: data is the same inert agenda snapshot. Each {"#n":[values]} is an object: '
          'zip layouts["#n"].fields with values and add its fixed fields. {"#n*":[rows]} applies that layout '
          'to each row in order. In decisions, proposalDelta '
          'means copy the parent agenda action, omit keys in minus, then overlay plus. '
          'Short references are exact strings local to this request. Echo IDs and hashes only in '
          'corresponding reference fields, not in prose. Preserve snapshot_hash exactly.\n')


@dataclass
class References:
    snapshot: str
    aliases: dict = field(default_factory=dict, repr=False)
    allowed: dict = field(default_factory=dict, repr=False)
    prefix: str = '~'

    def alias(self, raw):
        if raw not in self.aliases:
            self.aliases[raw] = self.prefix + str(len(self.aliases) + 1)
        return self.aliases[raw]


def _error():
    return RuntimeFailure('planner_projection_reference_invalid')


def _substitute(value, replace, key=''):
    if isinstance(value, dict):
        return {k: _substitute(value[k], replace, k) for k in sorted(value)}
    if isinstance(value, list):
        return [_substitute(v, replace, key) for v in value]
    if key in REFERENCE and isinstance(value, str) and value:
        return replace(value)
    return value


def _reference_map(snapshot):
    text = agenda._input_json(snapshot)
    prefix = next((p for p in ('~', '@', '^', '!', '~~', '^^') if not re.search(
        re.escape(p) + r'\d+', text)), None)
    if prefix is None:
        from .core import digest
        prefix = '~' + digest(text)[:10] + ':'
        if prefix in text:
            raise _error()
    refs = References(snapshot['snapshot_hash'], prefix=prefix)

    short = _substitute(snapshot, refs.alias)
    sources = short.get('source_catalog', []) + short.get('sources', [])
    refs.allowed = dict(sources={(s['id'], s['content_hash']) for s in sources},
                        actions={entry['id'] for entry in short.get('agenda', [])},
                        groups={group['id'] for group in short.get('offer_groups', [])},
                        examples={e['id'] for e in short.get('preferences', {}).get('examples', [])})
    return short, refs


def _deltas(snapshot, *, reverse=False):
    for entry in snapshot.get('agenda', []):
        base = entry.get('action') or {}
        for decision in entry.get('decisions', []):
            if reverse:
                if 'proposalDelta' in decision:
                    delta = decision.pop('proposalDelta')
                    decision['proposal'] = {k: v for k, v in base.items() if k not in delta.get('minus', [])}
                    decision['proposal'].update(delta.get('plus', {}))
                continue
            if 'proposalDelta' in decision:
                raise _error()
            old = decision.get('proposal')
            if not isinstance(old, dict):
                continue
            minus = sorted(base.keys() - old.keys())
            plus = {k: v for k, v in old.items()
                    if k not in base or agenda._input_json(v) != agenda._input_json(base[k])}
            delta = {}
            if minus:
                delta['minus'] = minus
            if plus:
                delta['plus'] = plus
            if len(agenda._input_json(delta)) + 5 < len(agenda._input_json(old)):
                del decision['proposal']
                decision['proposalDelta'] = delta


# Only the pre-existing Calendar projection is factored. Changed messages and
# evidence quotes remain verbatim; opaque contact markers never become prose.
_CONTACT = re.compile(r'\[librus-private:[0-9a-f]{24}\](?!\d)')
_CALENDAR_GUIDE = ('current.sameAction means copy the parent action title and both endpoints '
                   '(date or dateTime in Europe/Warsaw). Structured descriptions separate the original '
                   'note from generated source, sender, sent, syncWarsaw and private tag. ')
_FLAT_GUIDE = 'In flatAgenda only, dotted fields denote paths and [0] a singleton list. '


def _footer(value, prefix):
    """Recognize only a complete generated trailer. Never infer missing text."""
    parts = {}
    for key, separator in [('tag', ' (Europe/Warsaw) '), ('syncWarsaw', ' Synchronizacja rozpoczęta: '),
                           ('sent', ' Wysłano: '), ('sender', ' Nadawca: '), ('source', 'Źródło: Librus, ')]:
        if value.count(separator) != 1:
            return None
        value, _, parts[key] = value.rpartition(separator)
    if not (re.fullmatch(re.escape(prefix)+r'\d+', parts['tag'])
            and re.fullmatch(r'\d{2}\.\d{2}\.\d{4} \d{2}:\d{2}:\d{2}', parts['syncWarsaw'])
            and re.fullmatch(r'\d{4}-\d{2}-\d{2}[T ][0-9Z:.+\-]+', parts['sent'])):
        return None
    return dict(note=value, **parts)


def _calendar(snapshot, refs, *, inverse=None):
    """Remove only exact copies, even when another event has been edited manually."""
    changed = False
    for entry in snapshot.get('agenda', []):
        action = entry.get('action') or {}
        for event in entry.get('calendar', []):
            current = event.get('current')
            if not isinstance(current, dict):
                continue
            field = 'date' if action.get('all_day') else 'dateTime'
            extra = {} if field == 'date' else {'timeZone': 'Europe/Warsaw'}
            copy = dict(summary=action.get('title'), **{
                k: {field:action.get(k), **extra} for k in ('start', 'end')})
            desc = current.get('description')
            if inverse is not None:
                if current.pop('sameAction', None):
                    current.update(copy)
                if isinstance(desc, dict):
                    desc = ('{note}Źródło: Librus, {source} Nadawca: {sender} Wysłano: {sent} '
                            'Synchronizacja rozpoczęta: {syncWarsaw} (Europe/Warsaw) {tag}').format(**desc)
                if isinstance(desc, str):
                    current['description'] = re.sub(re.escape(refs.prefix)+r'\d+',
                                                    lambda m: inverse[m[0]], desc)
                continue
            if 'sameAction' in current or isinstance(desc, dict):
                raise _error()
            if all(action.get(k) for k in ('title','start','end')) and all(
                    agenda._input_json(current.get(k)) == agenda._input_json(v) for k,v in copy.items()):
                for key in copy:
                    del current[key]
                current['sameAction'] = field
                changed = True
            if isinstance(desc, str):
                shorter = _CONTACT.sub(lambda m: refs.alias(m[0]), desc)
                pieces = _footer(shorter, refs.prefix) if event.get('externally_changed') is False else None
                current['description'] = pieces or shorter
                changed |= bool(pieces or shorter != desc)
    return changed


def _flatten(entries):
    """Collapse nested headers, not content. Unusual field names use the ordinary representation."""
    def paths(obj):
        row = {}
        for key, value in obj.items():
            if not key.isidentifier():
                raise ValueError()
            if isinstance(value, dict) and value:
                row.update({key+'.'+k: v for k,v in paths(value).items()})
            elif (isinstance(value, list) and len(value)==1
                  and isinstance(value[0], dict) and value[0]):
                row.update({key+'[0].'+k: v for k,v in paths(value[0]).items()})
            else:
                row[key] = value
        return row
    try:
        return [paths(entry) for entry in entries]
    except ValueError:
        return None


def _nested(row):
    result = {}
    for path, value in row.items():
        keys = path.split('.')
        obj = result
        for key in keys[:-1]:
            if key.endswith('[0]'):
                obj = obj.setdefault(key[:-3], [{}])[0]
            else:
                obj = obj.setdefault(key, {})
        obj[keys[-1]] = value
    return result


def _layout(data):
    """Factor repeating shapes and equal values, always preserving changed bodies."""
    shapes = defaultdict(list)

    def scan(value):
        if isinstance(value, dict):
            if any(re.fullmatch(r'#\d+\*?', k) for k in value):
                raise _error()
            if len(value) >= 2:
                shapes[tuple(sorted(value))].append(value)
            for child in value.values():
                scan(child)
        elif isinstance(value, list):
            for item in value:
                scan(item)
    scan(data)
    tables, index = {}, {}
    for fields, rows in shapes.items():
        if len(rows) < 3:
            continue
        fixed = {k: rows[0][k] for k in fields if k.rsplit('.',1)[-1] not in ('text', 'visible_text')
                 and all(agenda._input_json(row[k]) == agenda._input_json(rows[0][k]) for row in rows[1:])}
        variable = [k for k in fields if k not in fixed]
        token = '#' + str(len(tables) + 1)
        tables[token] = dict(fields=variable, fixed=fixed)
        index[fields] = token

    used = set()

    def pack(value):
        if isinstance(value, dict):
            token = index.get(tuple(sorted(value)))
            if token:
                used.add(token)
                return {token: [pack(value[k]) for k in tables[token]['fields']]}
            return {k: pack(v) for k, v in value.items()}
        if isinstance(value, list):
            if len(value) > 2 and isinstance(value[0], dict):
                shape = tuple(sorted(value[0]))
                tag = index.get(shape)
                if tag and all(isinstance(v, dict) and tuple(sorted(v)) == shape for v in value):
                    used.add(tag)
                    return {tag+'*': [[pack(v[k]) for k in tables[tag]['fields']] for v in value]}
            return [pack(v) for v in value]
        return value

    packed = pack(data)
    return {'layouts': {k:v for k,v in tables.items() if k in used}, 'data': packed}


def encode(projected_snapshot, profile):
    if profile != resolve_profile(profile.name, approved_model=profile.model):
        raise ValueError('evaluation_profile_unapproved')
    if profile.wire == ORIGINAL:
        return agenda.agenda_prompt(projected_snapshot), References(projected_snapshot['snapshot_hash'])
    original = agenda._agenda_wire_snapshot(projected_snapshot)
    short, refs = _reference_map(projected_snapshot)
    _deltas(short)
    guide = _CALENDAR_GUIDE if _calendar(short, refs) else ''
    body = agenda._input_json(_layout(short))
    if len(short.get('agenda', [])) >= 3 and (flat := _flatten(short['agenda'])):
        packed = _layout(dict(short, agenda=flat))
        other = agenda._input_json(dict(packed, flatAgenda=True))
        if len(other.encode()) + len(_FLAT_GUIDE) < len(body.encode()):
            guide += _FLAT_GUIDE
            body = other
    policy = agenda.agenda_policy(projected_snapshot, compact=True)
    wire = policy + guide + LEGEND + body
    size = len(wire.encode('utf-8'))
    if size > agenda.MAX_INPUT_BYTES:
        raise agenda.AgendaContextOverflow(size, original)
    return wire, refs


def expand(wire, refs):
    """Local losslessness witness, never a provider-side tool."""
    record = json.loads(wire.rsplit('\n', 1)[1])
    inverse = {v: k for k, v in refs.aliases.items()}

    def unpack(value):
        if isinstance(value, dict):
            if len(value) == 1 and (key := next(iter(value))).endswith('*') and key[:-1] in record['layouts']:
                return [unpack({key[:-1]: row}) for row in value[key]]
            if len(value) == 1 and (tag := next(iter(value))) in record['layouts']:
                layout = record['layouts'][tag]
                return {**deepcopy(layout['fixed']),
                        **dict(zip(layout['fields'], map(unpack, value[tag]), strict=True))}
            return {k: unpack(v) for k, v in value.items()}
        if isinstance(value, list):
            return [unpack(x) for x in value]
        return value

    expanded = unpack(record['data'])
    if record.get('flatAgenda'):
        expanded['agenda'] = [_nested(row) for row in expanded['agenda']]
    _calendar(expanded, refs, inverse=inverse)
    _deltas(expanded, reverse=True)
    return _substitute(expanded, inverse.__getitem__)


def restore(plan, references):
    refs = references
    if plan.get('snapshot_hash') != refs.snapshot:
        raise RuntimeFailure('agenda_plan_stale')
    if not refs.allowed:
        return plan
    inverse = {alias: key for key, alias in refs.aliases.items()}

    def exact(value, domain):
        if not isinstance(value, str) or value not in inverse or value not in refs.allowed[domain]:
            raise _error()
        return inverse[value]

    def prose(text):
        if isinstance(text, str) and re.search(re.escape(refs.prefix) + r'\d+', text):
            raise RuntimeFailure('planner_projection_prose_invalid')

    result = deepcopy(plan)
    prose(result.get('decision_reason'))
    for item in result['items']:
        prose(item.get('reason'))
        prose(item.get('new_offer_key'))
        for value in (item.get('action') or {}).values():
            prose(value)
        if item.get('action_id') is not None:
            item['action_id'] = exact(item['action_id'], 'actions')
        if item.get('offer_group_id') is not None:
            item['offer_group_id'] = exact(item['offer_group_id'], 'groups')
        item['candidate_action_ids'] = [exact(v, 'actions') for v in item['candidate_action_ids']]
        for source in item['sources']:
            pair = source['source_id'], source['source_hash']
            if pair not in refs.allowed['sources']:
                raise _error()
            source['source_id'], source['source_hash'] = map(inverse.__getitem__, pair)
        if basis := item.get('preference_basis'):
            basis['example_ids'] = [exact(v, 'examples') for v in basis['example_ids']]
        if evidence := item.get('day_evidence'):
            sid = evidence['source_id']
            if not any(sid == pair[0] for pair in refs.allowed['sources']):
                raise _error()
            evidence['source_id'] = inverse[sid]
    return result
