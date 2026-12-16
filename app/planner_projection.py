"""Local versioned projection and exact-reference restoration for planner egress.

Not an anonymization claim: a data owner must approve the actual projected
corpus and free-text terms before any private payload leaves the instance.
"""
from __future__ import annotations

import copy
import hashlib
import hmac
import re

from .runtime_contract import RuntimeFailure

REDACTION_VERSION = 'librus-projector-v2'
_REFERENCE_KEYS = frozenset({
    'id', 'pinned_id', 'learner_id', 'class_id', 'source_id', 'content_hash', 'source_hash',
    'event_id', 'proposal_id', 'message_id', 'action_id', 'canonical_action_id', 'group_id',
    'offer_group_id', 'alternative_group_id', 'selected_proposal_id', 'example_id', 'operation_id', 'deferred_unknown_operation',
    'saved_fingerprint', 'marker', 'snapshot_hash', 'approval_id', 'decision_id',
})
_REFERENCE_LISTS = frozenset({'unavailable_source_ids', 'candidate_action_ids', 'example_ids', 'offer_keys'})
_PRIVATE_CONTACT = re.compile(r'https?://[^\s<>"\]]+|(?<![\w.+-])[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}', re.IGNORECASE)
_TEXT_ALIAS = re.compile(r'\[librus-private:[0-9a-f]{24}\]')
_PRIVATE_SENTINEL = re.compile(r'\[?librus-private:', re.IGNORECASE)
_ROOT_PRIVATE = frozenset({'observation', 'credentials', 'contract', 'private_token', 'calendar_binding'})


def _problem():
    return RuntimeFailure('planner_projection_reference_invalid')


class PlannerProjection:
    def __init__(self, key, *, additional_terms=()):
        if not isinstance(key, bytes) or len(key) != 32:
            raise RuntimeFailure('planner_projection_configuration_required')
        if (not isinstance(additional_terms, (tuple, list)) or len(additional_terms) > 500
                or any(not isinstance(value, str) or not 1 <= len(value) <= 300 or not value.strip()
                       for value in additional_terms)):
            raise RuntimeFailure('planner_projection_configuration_required')
        self._key = key
        self._reference_lists = _REFERENCE_LISTS
        self._terms = tuple(sorted(set(additional_terms)))

    def for_evaluation(self):
        # Choices can refer to an identity outside the current input window.
        projection = copy.copy(self)
        projection._reference_lists = _REFERENCE_LISTS | {'source_ids', 'event_ids', 'member_ids', 'proposal_ids'}
        return projection

    @property
    def policy_fingerprint(self):
        # A nonreversible configuration commitment, not a publishable term list.
        return hmac.digest(self._key, ('\0'.join((REDACTION_VERSION, *self._terms))).encode(), 'sha256').hex()

    def __call__(self, snapshot):
        if not isinstance(snapshot, dict) or not re.fullmatch('[0-9a-f]{64}', str(snapshot.get('snapshot_hash', ''))):
            raise _problem()
        salt = hmac.digest(self._key, snapshot['snapshot_hash'].encode(), 'sha256')
        refs = {}

        def add(value):
            if isinstance(value, str) and value:
                refs[value] = hmac.digest(salt, ('ref\0' + value).encode(), 'sha256').hex()

        def collect(value, key=''):
            if isinstance(value, dict):
                for name, item in value.items():
                    collect(item, name)
            elif isinstance(value, list):
                for item in value:
                    collect(item, key)
            elif key in _REFERENCE_KEYS or key in self._reference_lists:
                add(value)

        projected = {key: copy.deepcopy(value) for key, value in snapshot.items() if key not in _ROOT_PRIVATE}
        projected['calendar_binding'] = 'bound' if snapshot.get('calendar_binding') else None
        # Journal payload/result columns are serialized *strings*, not safe
        # records to recurse through. Local CAS retains the entire journal.
        if 'unsettled_operations' in projected:
            projected['unsettled_operations'] = [
                {field: row[field] for field in ('id', 'proposal_id', 'status', 'attempts')}
                for row in projected['unsettled_operations']
            ]
        collect(projected)
        person_names = [value for key, value in projected.get('learner', {}).items()
                        if key in {'name', 'first_name', 'last_name', 'email'} and isinstance(value, str) and value.strip()]
        terms = sorted({*self._terms, *person_names}, key=lambda v: (-len(v), v))
        # Tails of technical markers may occur in titles/descriptions; avoid
        # short ids here as replacing them as words could change a date/fact.
        text_values = sorted({*terms, *(value for value in refs if len(value) >= 12)}, key=lambda v: (-len(v), v))
        known = (re.compile(r'(?<!\w)(?:' + '|'.join(map(re.escape, text_values)) + r')(?!\w)', re.IGNORECASE)
                 if text_values else None)
        text_refs = {}

        def alias_contact(value):
            alias = '[librus-private:' + hmac.digest(salt, ('text\0' + value).encode(), 'sha256').hex()[:24] + ']'
            if alias in text_refs and text_refs[alias] != value:
                raise _problem()
            text_refs[alias] = value
            return alias

        def project(value, key=''):
            if isinstance(value, dict):
                return {name: project(item, name) for name, item in value.items()}
            if isinstance(value, list):
                return [project(item, key) for item in value]
            if not isinstance(value, str):
                return value
            if (key in _REFERENCE_KEYS or key in self._reference_lists) and value in refs:
                return refs[value]
            if _TEXT_ALIAS.search(value):
                raise _problem()
            protected = _PRIVATE_CONTACT.sub(lambda found: alias_contact(found.group()), value)
            return known.sub(lambda found: alias_contact(found.group()), protected) if known else protected

        view = project(projected)
        original = {alias: value for value, alias in refs.items()}
        if len(original) != len(refs):
            raise _problem()

        def exact(value):
            if not isinstance(value, str) or value not in original:
                raise _problem()
            return original[value]

        def quote(value):
            if not isinstance(value, str):
                raise _problem()
            return _TEXT_ALIAS.sub(lambda found: text_refs[found.group()]
                                   if found.group() in text_refs else _raise_problem(), value)

        def check_prose(value):
            if isinstance(value, str) and (_PRIVATE_SENTINEL.search(value) or
                    any(token in original for token in re.findall(r'(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])', value))):
                # Redacted facts may be safely restored only in exact source
                # evidence; never publish placeholders or guessed substitutions.
                raise RuntimeFailure('planner_projection_prose_invalid')

        def restore(result):
            translated = copy.deepcopy(result)
            if translated.get('snapshot_hash') != view['snapshot_hash']:
                raise RuntimeFailure('agenda_plan_stale')
            translated['snapshot_hash'] = exact(translated['snapshot_hash'])
            check_prose(translated.get('decision_reason'))
            for item in translated['items']:
                check_prose(item.get('reason'))
                for value in (item.get('action') or {}).values():
                    check_prose(value)
                for key in ('action_id', 'offer_group_id'):
                    if item.get(key) is not None:
                        item[key] = exact(item[key])
                if 'candidate_action_ids' in item:
                    item['candidate_action_ids'] = list(map(exact, item['candidate_action_ids']))
                for ref in item['sources']:
                    ref['source_id'] = exact(ref['source_id'])
                    ref['source_hash'] = exact(ref['source_hash'])
                basis = item.get('preference_basis')
                if basis:
                    basis['example_ids'] = list(map(exact, basis['example_ids']))
                evidence = item.get('day_evidence')
                if evidence:
                    evidence['source_id'] = exact(evidence['source_id'])
                    evidence['quote'] = quote(evidence['quote'])
            return translated

        return view, restore


def _raise_problem():
    raise _problem()
