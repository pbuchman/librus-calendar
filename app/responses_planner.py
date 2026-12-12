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

from .planner import PlannerInput, PlannerOutput
from .runtime_contract import RuntimeFailure

RESPONSES_ENDPOINT = 'https://api.openai.com/v1/responses'
MAX_REPLY = 2_000_000
WIRE_VERSION = 'responses-structured-v1'
_TRANSIENT = {500, 502, 503, 504}
_SAFE_EFFORTS = {'none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'}
_LIMITS = {'minItems', 'maxItems', 'maxLength', 'minLength', 'pattern'}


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
        elif key in ('type', 'required', 'additionalProperties', 'enum'):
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


def post_responses(url, body, headers, timeout):
    """A bounded single HTTP attempt. No proxy env, redirects or implicit retry."""
    if url != RESPONSES_ENDPOINT:
        raise RuntimeFailure('planner_endpoint_refused')
    deadline = time.monotonic() + timeout
    with requests.Session() as session:
        session.trust_env = False
        with session.post(url, data=body, headers=headers, allow_redirects=False, stream=True,
                          timeout=(min(10, timeout), timeout)) as response:
            # Error bodies are provider data; do not read them or surface them.
            if response.status_code != 200:
                return response.status_code, b''
            chunks = bytearray()
            for chunk in response.iter_content(chunk_size=16384):
                if time.monotonic() > deadline:
                    raise requests.Timeout()
                if len(chunks) + len(chunk) > MAX_REPLY:
                    raise RuntimeFailure('planner_response_invalid')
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
            if per_day > self.day_limit or per_month > self.month_limit:
                raise RuntimeFailure('planner_budget_exhausted')
            if self._scope is not None:
                saved = self.db.execute('SELECT value FROM settings WHERE key=?', (self._scope,)).fetchone()
                if saved and (not isinstance(saved[0], str) or not re.fullmatch(r'[0-9]{1,10}', saved[0])):
                    raise RuntimeFailure('planner_budget_unavailable')
                total = (int(saved[0]) if saved else 0) + amount
                if total > self.total_limit:
                    raise RuntimeFailure('planner_budget_exhausted')
                self.db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)', (self._scope, str(total)))
            self.db.execute("INSERT OR REPLACE INTO settings VALUES ('responses_budget_v1',?)",
                            (canonical({'date': day, 'day': per_day, 'month': per_month}).decode(),))


class ResponsesPlanner:
    def __init__(self, identity, *, api_key, approved, reserve, post=post_responses,
                 context_tokens=400_000, max_output_tokens=4096, timeout=300,
                 input_microusd_per_million=10_000_000, output_microusd_per_million=100_000_000,
                 deadline=None, authorize=None, activation_key=None):
        scalar = (context_tokens, max_output_tokens, timeout, input_microusd_per_million, output_microusd_per_million)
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
        self._post = post
        self._context = context_tokens
        self._output = max_output_tokens
        self._timeout = timeout
        self._rates = input_microusd_per_million, output_microusd_per_million
        self._deadline = deadline
        self._authorize = authorize
        self.activation_key = activation_key

    def check_admission(self):
        if self._authorize is not None:
            self._authorize()

    def plan(self, request: PlannerInput) -> PlannerOutput:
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
            raise RuntimeFailure('planner_input_budget_exceeded')
        exposure = (token_ceiling * self._rates[0] + self._output * self._rates[1] + 999_999) // 1_000_000
        started = time.monotonic()
        deadline = min(self._deadline or float('inf'), started + self._timeout)
        headers = {'Authorization': 'Bearer ' + self._api_key, 'OpenAI-Project': self.identity.project,
                   'Content-Type': 'application/json', 'Accept': 'application/json'}
        for attempt in (1, 2):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeFailure('planner_timeout')
            self.check_admission()
            self._reserve(exposure)
            # A local reservation may have waited for the SQLite writer. A
            # granted cost reservation is not continued recipient permission.
            self.check_admission()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeFailure('planner_timeout')
            try:
                status, raw = self._post(RESPONSES_ENDPOINT, body, headers, remaining)
            except (TimeoutError, requests.Timeout):
                if attempt == 1:
                    continue
                raise RuntimeFailure('planner_timeout') from None
            except (OSError, requests.ConnectionError):
                if attempt == 1:
                    continue
                raise RuntimeFailure('planner_unavailable') from None
            except requests.RequestException:
                raise RuntimeFailure('planner_unavailable') from None
            if time.monotonic() > deadline:
                raise RuntimeFailure('planner_timeout')
            if status in _TRANSIENT and attempt == 1:
                continue
            if status != 200:
                raise RuntimeFailure('planner_http_' + str(status) if status in {400, 401, 403, 429, *_TRANSIENT}
                                     else 'planner_response_invalid')
            self.check_admission()
            plan, input_tokens, output_tokens = self._decode(raw, request)
            if input_tokens > token_ceiling or output_tokens > self._output:
                raise RuntimeFailure('planner_usage_outside_reservation')
            return PlannerOutput(plan, hashlib.sha256(body).hexdigest(), len(body), attempt,
                                 input_tokens, output_tokens, time.monotonic() - started)
        raise RuntimeFailure('planner_unavailable')

    def _decode(self, raw, request):
        try:
            if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_REPLY:
                raise ValueError('bad_response_size')
            envelope = strict_json(raw)
            if not isinstance(envelope, dict):
                raise ValueError('invalid_envelope')
            if envelope.get('status') != 'completed' or envelope.get('incomplete_details') is not None:
                raise RuntimeFailure('planner_incomplete')
            if envelope.get('model') != self.identity.model:
                raise RuntimeFailure('planner_model_mismatch')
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
                    raise RuntimeFailure('planner_refused')
                if block.get('type') != 'output_text' or block.get('annotations') not in (None, []):
                    raise ValueError('unexpected_output_type')
                messages.append(block['text'])
            if len(messages) != 1 or not isinstance(messages[0], str):
                raise ValueError('unexpected_output_count')
            plan = strict_json(messages[0].encode())
            jsonschema.validate(plan, request.schema)
            usage = envelope['usage']
            totals = tuple(usage[k] for k in ('input_tokens', 'output_tokens'))
            if any(type(value) is not int or value <= 0 for value in totals):
                raise ValueError('invalid_usage')
            return plan, *totals
        except RuntimeFailure:
            raise
        except (ValueError, KeyError, TypeError, UnicodeError, AttributeError, RecursionError, jsonschema.ValidationError,
                jsonschema.SchemaError):
            raise RuntimeFailure('planner_response_invalid') from None
