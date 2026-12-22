"""Fixed-endpoint OpenAI Responses adapter; never a Calendar executor."""
from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import hmac
import json
import re
import time

import jsonschema
import requests

from . import incidents
from .planner import PlannerInput, PlannerOutput
from .planner_incidents import SCHEMA_PATH_FIELDS, SCHEMA_VALIDATORS
from .runtime_contract import RuntimeFailure, budget_facts

RESPONSES_ENDPOINT = 'https://api.openai.com/v1/responses'
MAX_REPLY = 2_000_000
WIRE_VERSION = 'responses-structured-v1'
_TRANSIENT = {500, 502, 503, 504}
_MAX_PROVIDER_ERROR = 8192
_PROVIDER_AUTH_CATEGORIES = {
    'invalid_api_key': 'invalid_api_key',
    'invalid_project': 'invalid_project',
    'invalid_organization': 'invalid_organization',
    'deactivated_workspace': 'deactivated_workspace',
    'organization_membership_required': 'organization_membership_required',
    'revoked_api_key': 'revoked_api_key',
    'api_key_revoked': 'revoked_api_key',
    'expired_api_key': 'expired_api_key',
    'api_key_expired': 'expired_api_key',
    'key_expired': 'expired_api_key',
}
# Match a direct statement at the start of the message after common error prefixes.
_EXPIRED_API_KEY_MESSAGE = re.compile(
    r'\s*(?:(?:authentication failed|error)\s*:\s*){0,2}'
    r'(?:(?:(?:your|the|this) )?(?:provided )?api key '
    r'(?:has expired|is expired|expired|provided has expired|you provided has expired)'
    r'|(?:(?:an|the|your|this) )?expired api key)'
    r'\s*(?:[.!]|$)',
    re.IGNORECASE | re.ASCII,
)
# Only these closed codes from a bounded provider error are safe to store and show.
PROVIDER_DENIALS = frozenset({
    'planner_insufficient_quota', 'planner_billing_hard_limit_reached', 'planner_rate_limit_exceeded',
    'planner_credit_balance_exhausted', 'planner_organization_usage_limit_exceeded',
    'planner_organization_spend_limit_exceeded', 'planner_project_spend_limit_exceeded',
    'planner_api_key_spend_limit_exceeded',
})
_SAFE_EFFORTS = {'none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'}
_LIMITS = {'minItems', 'maxItems', 'maxLength', 'minLength', 'pattern'}
_SIZE_VALIDATORS = _LIMITS - {'pattern'}
_RESPONSE_PATH_FIELDS = (SCHEMA_PATH_FIELDS - {'other'}) | frozenset((
    'calendar', 'cases', 'choices', 'day_evidence', 'deadline', 'deadline_index', 'declines',
    'departure', 'departure_place', 'destination', 'end_at', 'end_precision', 'external_reply',
    'id', 'index', 'key', 'kind', 'label', 'meeting', 'meeting_place', 'notes', 'offer_id',
    'one_time', 'options', 'participation', 'place', 'question', 'quote', 'reply_preparations',
    'return_at', 'return_precision', 'schedule', 'starts_at', 'status', 'text', 'use',
))
_INVALID_JSON = (ValueError, RecursionError)
_INVALID_STRUCTURE = (*_INVALID_JSON, KeyError, TypeError, AttributeError)


class _ResponseFailure(RuntimeFailure):
    """The public exception text remains the RuntimeFailure code."""

    def __init__(self, category, code, *, public='planner_response_invalid', schema_path=None):
        super().__init__(public, sentry_facts={'provider': 'openai_responses'})
        self.diagnostic = dict(category=category, code=code)
        if schema_path is not None:
            self.diagnostic['schema_path'] = schema_path


def response_body_failure(raw):
    if isinstance(raw, bytes) and len(raw) > MAX_REPLY:
        return _ResponseFailure('limit', 'response_bytes')
    if not isinstance(raw, bytes) or not raw:
        return _ResponseFailure('envelope', 'invalid_envelope')
    return None


def _schema_path(error):
    # Use the schema location, excluding the validator keyword. Never use
    # instance keys or array positions, including within patternProperties.
    path = iter(tuple(error.absolute_schema_path)[:-1])
    result = []
    for step in path:
        if step == 'properties':
            field = next(path, None)
            if field not in _RESPONSE_PATH_FIELDS:
                return None
            result.append(field)
        elif step == 'items':
            result.append('*')
        elif step == 'anyOf' and type(next(path, None)) is int:
            continue
        else:
            return None
    return result if len(result) <= 8 else None


def _schema_cause(error):
    # jsonschema's best match can be an individual variant. A variant's limit
    # explains the union rejection only with independent evidence from its peers.
    while error.parent is not None and error.parent.validator == 'anyOf':
        error = error.parent
    if error.validator != 'anyOf' or not error.context:
        return error

    branches = {}
    for child in error.context:
        branches.setdefault(child.schema_path[0], []).append(child)
    sole_failures = [children[0] for children in branches.values() if len(children) == 1]
    if len(sole_failures) == 1 and sole_failures[0].validator in _SIZE_VALIDATORS:
        return sole_failures[0]

    # Instance paths are only used internally to prove that every variant failed
    # on the same field of the same item. The journal uses the schema path.
    limits = [{(child.validator, tuple(child.absolute_path)): child
               for child in children if child.validator in _SIZE_VALIDATORS}
              for children in branches.values()]
    shared = set(limits[0]).intersection(*limits[1:])
    return limits[0][shared.pop()] if len(shared) == 1 else error


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def strict_json(wire):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('duplicate_json_key')
            result[key] = value
        return result

    def invalid(_value):
        raise ValueError('non_json_constant')

    return json.loads(wire.decode('utf-8'), object_pairs_hook=pairs, parse_constant=invalid)


def reported_usage(envelope):
    """Whitelisted token receipt, independent of the validity of the returned plan."""
    from .evaluation_profiles import usage_parts
    usage = envelope['usage']
    if not isinstance(usage, dict):
        raise ValueError('invalid_usage')
    result = {key: usage[key] for key in ('input_tokens', 'output_tokens')}
    if any(type(n) is not int or n < 0 for n in result.values()):
        raise ValueError('invalid_usage')
    for field, names in [('input_tokens_details', ('cached_tokens', 'cache_write_tokens')),
                         ('output_tokens_details', ('reasoning_tokens',))]:
        details = usage.get(field)
        if details is None:
            details = {}
        if not isinstance(details, dict):
            raise ValueError('invalid_usage')
        result[field] = {k: details[k] for k in names if k in details}
    usage_parts(result)
    return result


def _decode_response(raw, schema, model, *, development):
    if failure := response_body_failure(raw):
        raise failure
    try:
        envelope = strict_json(raw)
        if not isinstance(envelope, dict):
            raise ValueError('invalid_envelope')
        status = envelope.get('status')
        details = envelope.get('incomplete_details')
        if status != 'completed' or details is not None:
            if status == 'incomplete' and isinstance(details, dict) and details.get('reason') == 'max_output_tokens':
                raise _ResponseFailure('limit', 'max_output_tokens', public='planner_incomplete')
            raise _ResponseFailure('envelope', 'incomplete', public='planner_incomplete')
        if envelope.get('model') != model:
            raise _ResponseFailure('envelope', 'model_mismatch', public='planner_model_mismatch')
        if envelope.get('error') is not None or not isinstance(envelope.get('output'), list):
            raise ValueError('invalid_response_error')
        messages = []
        for part in envelope['output']:
            if part.get('type') == 'reasoning':
                if part.get('summary') not in (None, []):
                    raise ValueError('unexpected_reasoning_summary')
                continue
            if part.get('type') != 'message' or part.get('role') != 'assistant' or part.get('status') != 'completed':
                raise ValueError('unexpected_output_activity')
            content = part.get('content')
            if not isinstance(content, list) or len(content) != 1:
                raise ValueError('unexpected_output_content')
            block = content[0]
            if block.get('type') == 'refusal':
                raise _ResponseFailure('envelope', 'refused', public='planner_refused')
            if block.get('type') != 'output_text' or block.get('annotations') not in (None, []):
                raise ValueError('unexpected_output_type')
            messages.append(block['text'])
        if len(messages) != 1 or not isinstance(messages[0], str):
            raise ValueError('unexpected_output_count')
    except _INVALID_STRUCTURE:
        raise _ResponseFailure('envelope', 'invalid_envelope') from None

    try:
        plan = strict_json(messages[0].encode())
    except _INVALID_JSON:
        raise _ResponseFailure('plan_json', 'invalid_json') from None

    try:
        jsonschema.validate(plan, schema)
    except jsonschema.ValidationError as error:
        error = _schema_cause(error)
        validator = error.validator if error.validator in SCHEMA_VALIDATORS else 'other'
        category = 'limit' if validator in _SIZE_VALIDATORS else 'schema'
        raise _ResponseFailure(category, validator, schema_path=_schema_path(error)) from None
    except (*_INVALID_STRUCTURE, jsonschema.SchemaError):
        raise _ResponseFailure('schema', 'schema_definition') from None

    try:
        usage = envelope['usage']
        totals = tuple(usage[k] for k in ('input_tokens', 'output_tokens'))
        if any(type(value) is not int or value <= 0 for value in totals):
            raise ValueError('invalid_usage')
        receipt = reported_usage(envelope) if development else None
    except _INVALID_STRUCTURE:
        raise _ResponseFailure('envelope', 'invalid_usage') from None
    return plan, totals, receipt


def response_diagnostic(error, *, raw=None, request=None, model=None):
    """Return closed evidence from the adapter or a locally staged DEV receipt."""
    if type(error) is _ResponseFailure:
        return error.diagnostic
    if raw is not None:
        # Older bridge clients return only the public code alongside the staged raw receipt.
        try:
            _decode_response(raw, request.schema, model, development=True)
        except _ResponseFailure as classified:
            if error.code == classified.code:
                return classified.diagnostic
    return None


def response_limit_code(error):
    """Return the two adapter limits that cannot be inferred from staged JSON alone."""
    if type(error) is _ResponseFailure and error.code == 'planner_response_invalid':
        diagnostic = error.diagnostic
        code = diagnostic['code']
        if diagnostic['category'] == 'limit' and code in ('response_bytes', 'reported_usage'):
            return code
    return None


def response_limit_failure(public_code, limit_code, *, before_receipt):
    expected = 'response_bytes' if before_receipt else 'reported_usage'
    if public_code == 'planner_response_invalid' and limit_code == expected:
        return _ResponseFailure('limit', expected)
    return None


def provider_schema(schema):
    """Portable strict subset; the full business schema is still enforced locally."""
    types = schema.get('type')
    if isinstance(types, list):
        # The pinned domain schema uses exactly one substantive type + null.
        if len(types) != 2 or 'null' not in types:
            raise RuntimeFailure('planner_schema_unsupported')
        nonnull = next(kind for kind in types if kind != 'null')
        part = dict(schema, type=nonnull)
        if 'enum' in part:
            part['enum'] = [value for value in part['enum'] if value is not None]
        return {'anyOf': [provider_schema(part), {'type': 'null'}]}
    result = {}
    for key, value in schema.items():
        if key in _LIMITS:
            continue
        if key == 'properties':
            result[key] = {name: provider_schema(child) for name, child in value.items()}
        elif key == 'items':
            result[key] = provider_schema(value)
        elif key == 'anyOf':
            result[key] = [provider_schema(branch) for branch in value]
        elif key in ('type', 'required', 'additionalProperties', 'enum'):
            result[key] = value
        elif key == 'description' and isinstance(value, str):
            result[key] = value
        else:
            raise RuntimeFailure('planner_schema_unsupported')
    if types == 'object' and (result.get('additionalProperties') is not False
                             or set(result.get('required', [])) != set(result.get('properties', {}))):
        raise RuntimeFailure('planner_schema_unsupported')
    return result


def approved_fingerprint(identity, instructions, schema):
    return hashlib.sha256(canonical({
        'endpoint': RESPONSES_ENDPOINT, 'wire': WIRE_VERSION, 'identity': asdict(identity),
        'instructions': instructions, 'domain_schema': schema, 'provider_schema': provider_schema(schema),
    })).hexdigest()


def provider_error_code(status, raw):
    if status in {402, 429} and isinstance(raw, bytes) and len(raw) <= _MAX_PROVIDER_ERROR:
        try:
            code = strict_json(raw)['error']['code']
            if isinstance(code, str) and 'planner_' + code in PROVIDER_DENIALS:
                return 'planner_' + code
        except (TypeError, KeyError, ValueError, UnicodeError, RecursionError):
            pass
    return ('planner_http_' + str(status) if status in {400, 401, 402, 403, 429, *_TRANSIENT}
            else 'planner_response_invalid')


def _read_provider_error(response, deadline):
    data = bytearray()
    for block in response.iter_content(chunk_size=4096):
        if len(data) + len(block) > _MAX_PROVIDER_ERROR or time.monotonic() > deadline:
            return None
        data.extend(block)
    return bytes(data) if time.monotonic() <= deadline else None


def _auth_category(response, deadline):
    try:
        raw = _read_provider_error(response, deadline)
        if raw:
            error = strict_json(raw)['error']
            for field in ('code', 'type'):
                value = error.get(field)
                if isinstance(value, str) and value in _PROVIDER_AUTH_CATEGORIES:
                    return _PROVIDER_AUTH_CATEGORIES[value]
            message = error.get('message')
            if (error.get('type') == 'invalid_request_error' and isinstance(message, str)
                    and _EXPIRED_API_KEY_MESSAGE.match(message)):
                return 'expired_api_key'
    except (OSError, *_INVALID_STRUCTURE):
        # A failed diagnostic read cannot change a confirmed HTTP 401.
        pass
    return 'unknown'


def post_responses(url, body, headers, timeout, *, classify=False):
    """A bounded single HTTP attempt. No proxy env, redirects or implicit retry."""
    if url != RESPONSES_ENDPOINT:
        raise RuntimeFailure('planner_endpoint_refused')
    deadline = time.monotonic() + timeout
    with requests.Session() as session:
        session.trust_env = False
        with session.post(url, data=body, headers=headers, allow_redirects=False, stream=True,
                          timeout=(min(10, timeout), timeout)) as response:
            if response.status_code == 401 and incidents.active():
                incidents.observe('planner', 'provider_response', 'planner_http_401', 'blocked',
                                  auth_category=_auth_category(response, deadline))
            if response.status_code != 200:
                raw = b''
                if classify and response.status_code in {402, 429}:
                    data = _read_provider_error(response, deadline)
                    if data is not None:
                        code = provider_error_code(response.status_code, data)
                        raw = canonical({'error': {'code': code.removeprefix('planner_')}})
                return response.status_code, raw
            chunks = bytearray()
            for chunk in response.iter_content(chunk_size=16384):
                if time.monotonic() > deadline:
                    raise requests.Timeout()
                if len(chunks) + len(chunk) > MAX_REPLY:
                    error = _ResponseFailure('limit', 'response_bytes')
                    error.sentry_facts['http_status'] = response.status_code
                    raise error
                chunks.extend(chunk)
            return response.status_code, bytes(chunks)


class SQLiteBudget:
    """Durably reserve conservative micro-USD before each possible dispatch."""
    def __init__(self, db, *, day_limit, month_limit, now=None, total_limit=None, budget_scope=None):
        if (type(day_limit) is not int or type(month_limit) is not int
                or not 0 < day_limit <= month_limit <= 1_000_000_000
                or (total_limit is not None and (type(total_limit) is not int
                    or not 0 < total_limit <= 1_000_000_000 or not isinstance(budget_scope, str)
                    or not re.fullmatch(r'[a-f0-9]{64}', budget_scope)))):
            raise RuntimeFailure('planner_budget_configuration_required')
        self.db = db
        self.day_limit = day_limit
        self.month_limit = month_limit
        self.total_limit = total_limit
        self._scope = None if total_limit is None else 'responses_budget_total_v1:' + budget_scope
        self.now = now or (lambda: datetime.now(timezone.utc))

    def reserve(self, amount):
        if type(amount) is not int or amount <= 0 or self.db.in_transaction:
            raise RuntimeFailure('planner_budget_unavailable')
        day = self.now().astimezone(timezone.utc).date().isoformat()
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            row = self.db.execute("SELECT value FROM settings WHERE key='responses_budget_v1'").fetchone()
            try:
                state = strict_json(row[0].encode()) if row else {'date': day, 'day': 0, 'month': 0}
                if (set(state) != {'date', 'day', 'month'} or not isinstance(state['date'], str)
                        or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', state['date']) or state['date'] > day
                        or any(type(state[k]) is not int or not 0 <= state[k] <= 1_000_000_000 for k in ('day', 'month'))
                        or state['day'] > state['month']):
                    raise ValueError('invalid_budget_state')
                per_day = (state['day'] if state['date'] == day else 0) + amount
                per_month = (state['month'] if state['date'][:7] == day[:7] else 0) + amount
            except (TypeError, ValueError, UnicodeError, AttributeError):
                raise RuntimeFailure('planner_budget_unavailable') from None
            if per_day > self.day_limit:
                raise RuntimeFailure('planner_budget_exhausted', sentry_facts=budget_facts(
                    'day', 'microusd', limit=self.day_limit, used=per_day - amount,
                    requested=amount, reset='next_utc_day'))
            if per_month > self.month_limit:
                raise RuntimeFailure('planner_budget_exhausted', sentry_facts=budget_facts(
                    'month', 'microusd', limit=self.month_limit, used=per_month - amount,
                    requested=amount, reset='next_utc_month'))
            if self._scope is not None:
                saved = self.db.execute('SELECT value FROM settings WHERE key=?', (self._scope,)).fetchone()
                if saved and (not isinstance(saved[0], str) or not re.fullmatch(r'[0-9]{1,10}', saved[0])):
                    raise RuntimeFailure('planner_budget_unavailable')
                total = (int(saved[0]) if saved else 0) + amount
                if total > self.total_limit:
                    raise RuntimeFailure('planner_budget_exhausted', sentry_facts=budget_facts(
                        'total', 'microusd', limit=self.total_limit, used=total - amount,
                        requested=amount, reset='no_reset'))
                self.db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)', (self._scope, str(total)))
            self.db.execute("INSERT OR REPLACE INTO settings VALUES ('responses_budget_v1',?)",
                            (canonical({'date': day, 'day': per_day, 'month': per_month}).decode(),))


class ResponsesPlanner:
    def __init__(self, identity, *, api_key, approved, reserve, post=post_responses,
                 context_tokens=400_000, max_output_tokens=4096, timeout=300,
                 input_microusd_per_million=10_000_000, output_microusd_per_million=100_000_000,
                 deadline=None, authorize=None, activation_key=None, development=False, provider_enforced=False):
        if (type(development) is not bool or type(provider_enforced) is not bool
                or (development and provider_enforced)):
            raise RuntimeFailure('planner_configuration_required')
        self._uses_local_budget = not (development or provider_enforced)
        if (self._uses_local_budget and not callable(reserve)) or (
                not self._uses_local_budget and (reserve is not None or not callable(authorize))):
            raise RuntimeFailure('planner_configuration_required')
        scalar = (context_tokens, max_output_tokens, timeout)
        if self._uses_local_budget:
            scalar += (input_microusd_per_million, output_microusd_per_million)
        self.development = development
        self.last_usage = None
        if (identity.provider != 'openai-responses' or identity.effort not in _SAFE_EFFORTS
                or not all(isinstance(x, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,119}', x)
                           for x in asdict(identity).values())
                or not isinstance(api_key, str) or not re.fullmatch(r'[!-~]{1,2048}', api_key)
                or not isinstance(approved, str) or not re.fullmatch(r'[0-9a-f]{64}', approved)
                or any(type(value) is not int or value <= 0 for value in scalar) or timeout > 300
                or not max_output_tokens < context_tokens <= 1_000_000):
            raise RuntimeFailure('planner_configuration_required')
        self.identity = identity
        self._api_key = api_key
        self._approved = approved
        self._reserve = reserve
        self._classify_denials = development or provider_enforced
        from functools import partial
        self._post = partial(post, classify=True) if self._classify_denials and post is post_responses else post
        self._context = context_tokens
        self._output = max_output_tokens
        self._timeout = timeout
        self._rates = (input_microusd_per_million, output_microusd_per_million) if self._uses_local_budget else None
        self._deadline = deadline
        self._authorize = authorize
        self.activation_key = activation_key

    def check_admission(self):
        if self._authorize is not None:
            self._authorize()

    def request_body(self, request: PlannerInput) -> bytes:
        actual = approved_fingerprint(self.identity, request.instructions, request.schema)
        if not hmac.compare_digest(self._approved, actual):
            raise RuntimeFailure('planner_egress_unapproved')
        body = canonical({
            'model': self.identity.model, 'reasoning': {'effort': self.identity.effort},
            'instructions': request.instructions, 'input': request.prompt,
            'store': False, 'background': False, 'tools': [],
            'max_output_tokens': self._output, 'truncation': 'disabled',
            'text': {'format': {'type': 'json_schema', 'name': 'librus_agenda',
                                'strict': True, 'schema': provider_schema(request.schema)}},
        })
        # A conservative byte-per-token estimate including the entire request
        # and a framing reserve. Actual usage over the reservation blocks use.
        token_ceiling = len(body) + 2048
        if token_ceiling + self._output > self._context:
            raise RuntimeFailure('planner_input_budget_exceeded', sentry_facts=budget_facts(
                'planner_context', 'tokens', limit=self._context, requested=token_ceiling + self._output))
        return body

    def wire_hash(self, request):
        return hashlib.sha256(self.request_body(request)).hexdigest()

    def plan(self, request: PlannerInput) -> PlannerOutput:
        return self._plan(request, None)

    def plan_recorded(self, request, receive):
        if not self.development or not callable(receive):
            raise RuntimeFailure('planner_egress_unapproved')
        return self._plan(request, receive)

    def _plan(self, request, receive):
        body = self.request_body(request)
        self.last_usage = None
        if self._uses_local_budget:
            exposure = ((len(body) + 2048) * self._rates[0] + self._output * self._rates[1] + 999_999) // 1_000_000
        started = time.monotonic()
        deadline = min(self._deadline or float('inf'), started + self._timeout)
        headers = {'Authorization': 'Bearer ' + self._api_key, 'OpenAI-Project': self.identity.project,
                   'Content-Type': 'application/json', 'Accept': 'application/json'}
        provider = {'provider': 'openai_responses'}
        retry = receive is None
        for attempt in ((1, 2) if retry else (1,)):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeFailure('planner_timeout', sentry_facts=provider)
            self.check_admission()
            if self._uses_local_budget:
                self._reserve(exposure)
            # A local reservation may have waited for the SQLite writer. A
            # granted cost reservation is not continued recipient permission.
            self.check_admission()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeFailure('planner_timeout', sentry_facts=provider)
            try:
                status, raw = self._post(RESPONSES_ENDPOINT, body, headers, remaining)
            except (TimeoutError, requests.Timeout):
                if retry and attempt == 1:
                    continue
                raise RuntimeFailure('planner_timeout', sentry_facts=provider) from None
            except (OSError, requests.ConnectionError):
                if retry and attempt == 1:
                    continue
                raise RuntimeFailure('planner_unavailable', sentry_facts=provider) from None
            except requests.RequestException:
                raise RuntimeFailure('planner_unavailable', sentry_facts=provider) from None
            facts = dict(provider)
            if type(status) is int and 100 <= status <= 599:
                facts['http_status'] = status
            elapsed = time.monotonic() - started
            if receive is not None:
                receive(status, raw, elapsed)
            if status != 401 and time.monotonic() > deadline:
                raise RuntimeFailure('planner_timeout', sentry_facts=facts)
            if retry and status in _TRANSIENT and attempt == 1:
                continue
            if status != 200:
                if self._classify_denials:
                    code = provider_error_code(status, raw)
                    if code in PROVIDER_DENIALS:
                        facts['provider_reason'] = code
                    raise RuntimeFailure(code, sentry_facts=facts)
                raise RuntimeFailure('planner_http_' + str(status) if status in {400, 401, 403, 429, *_TRANSIENT}
                                     else 'planner_response_invalid', sentry_facts=facts)
            try:
                return self._answer(raw, request, body, attempt, elapsed)
            except _ResponseFailure as error:
                error.sentry_facts.update(facts)
                raise
        raise RuntimeFailure('planner_unavailable', sentry_facts=provider)

    def recover_response(self, request, raw, elapsed):
        if not self.development:
            raise RuntimeFailure('planner_egress_unapproved')
        return self._answer(raw, request, self.request_body(request), 1, elapsed)

    def _answer(self, raw, request, body, attempt, elapsed):
        self.check_admission()
        plan, input_tokens, output_tokens = self._decode(raw, request)
        if not self.development and (input_tokens > len(body) + 2048 or output_tokens > self._output):
            raise _ResponseFailure('limit', 'reported_usage', public='planner_usage_outside_reservation')
        if self.development and (input_tokens + output_tokens > self._context or output_tokens > self._output):
            raise _ResponseFailure('limit', 'reported_usage')
        return PlannerOutput(plan, hashlib.sha256(body).hexdigest(), len(body), attempt,
                             input_tokens, output_tokens, elapsed)

    def _decode(self, raw, request):
        plan, totals, receipt = _decode_response(raw, request.schema, self.identity.model, development=self.development)
        if self.development:
            self.last_usage = receipt
        return plan, *totals
