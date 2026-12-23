"""Google Calendar REST, bound to one verified target; never used by the planner."""
from copy import deepcopy
from dataclasses import dataclass
from datetime import date, datetime
from hashlib import sha256
from http.client import HTTPSConnection
import json
from random import uniform
import re
from time import monotonic, sleep
from urllib.parse import quote, urlencode, urlsplit

from .calendar_incidents import observe_read_timeout
from .google_oauth import GoogleOAuthError
from .runtime_contract import (
    RuntimeFailure, event_fingerprint, external_attendees, marker_present, normalize_event,
    notify_calendar_failure, operation_result,
)

_HOST = "www.googleapis.com"
_BASE = "https://" + _HOST + "/calendar/v3"
_MAX_BODY = 2 * 1024 * 1024
_CALENDAR_ID = re.compile(r"[A-Za-z0-9._+@-]{1,1024}\Z")
_EVENT_ID = re.compile(r"[A-Za-z0-9_-]{1,1024}\Z")
_OP_ID = re.compile(r"[A-Za-z0-9_-]{8,128}\Z")
_MARKER = re.compile(r"librus-calendar:[A-Za-z0-9_-]{8,128}\Z")
_FINGERPRINT = re.compile(r"[0-9a-f]{64}\Z")
_WRITABLE = {"summary", "description", "location", "start", "end", "reminders"}
_REQUIRED = _WRITABLE - {"location"}
from .reminder_schedule import SUMMARY_ORIGIN, owned_reminder_change, stale_alarm, valid_summary

GOOGLE_REASONS = frozenset({
    'authError', 'forbidden', 'insufficientPermissions', 'accessNotConfigured', 'rateLimitExceeded',
    'userRateLimitExceeded', 'quotaExceeded', 'dailyLimitExceeded', 'notFound', 'deleted', 'backendError',
    'internalError', 'serviceUnavailable', 'badRequest',
})
AUTH_REASONS = frozenset({
    'token_supplier_failed', 'invalid_access_token', 'account_profile_unverified', 'google_binding_changed',
    'google_binding_unavailable', 'google_private_grant_unavailable', 'google_private_grant_directory_required',
    'google_connection_failed', 'google_access_unavailable', 'google_token_invalid', 'google_scope_missing',
    'google_scope_mismatch',
})


def _calendar_facts(operation, cause, *, status=None, reason=None):
    facts = {'provider': 'google_calendar', 'calendar_operation': operation, 'calendar_cause': cause}
    if type(status) is int and 100 <= status <= 599:
        facts['http_status'] = status
    if reason in GOOGLE_REASONS:
        facts['provider_reason'] = reason
    return facts


class _CalendarTransportTimeout(TimeoutError):
    def __init__(self, phase, status):
        super().__init__('calendar_transport_timeout')
        self.phase, self.status = phase, status


def _calendar_transport_facts(operation, error):
    if type(error) is _CalendarTransportTimeout:
        return {**_calendar_facts(operation, 'timeout', status=error.status),
                'calendar_timeout_phase': error.phase}
    if isinstance(error, TimeoutError):
        return {**_calendar_facts(operation, 'timeout'), 'calendar_timeout_phase': 'unknown'}
    return _calendar_facts(operation, 'transport')


@dataclass(frozen=True)
class HttpResponse:
    status: int
    headers: dict
    body: bytes


def deterministic_event_id(operation_id):
    """Use Google-compatible base32hex subset, distinct from an observed ID."""
    if not isinstance(operation_id, str) or not _OP_ID.fullmatch(operation_id):
        raise RuntimeFailure("invalid_operation_marker")
    return sha256(("librus-google-calendar-v1\0" + operation_id).encode()).hexdigest()[:32]


def _send(method, url, headers, body, timeout):
    target = urlsplit(url)
    if (target.scheme, target.netloc) != ("https", _HOST) or target.fragment:
        raise RuntimeFailure("calendar_transport_target_invalid")
    # Standard TLS verification, no proxy/environment fallback, redirect or retry.
    connection = HTTPSConnection(_HOST, timeout=timeout)
    phase = 'connect'
    status = None
    try:
        path = target.path + ("?" + target.query if target.query else "")
        connection.connect()
        phase = 'request'
        connection.request(method, path, body=body, headers=headers)
        phase = 'headers'
        result = connection.getresponse()
        status = result.status
        phase = 'body'
        return HttpResponse(status, {}, result.read(_MAX_BODY + 1))
    except TimeoutError:
        raise _CalendarTransportTimeout(phase, status) from None
    finally:
        connection.close()


def _json(response, *, operation=None):
    def exact(pairs):
        values = dict(pairs)
        if len(values) != len(pairs):
            raise ValueError("duplicate")
        return values
    def reject_constant(_):
        raise ValueError("nonfinite")
    try:
        value = json.loads(response.body, object_pairs_hook=exact, parse_constant=reject_constant)
        if not isinstance(value, dict):
            raise ValueError()
        return value
    except (ValueError, TypeError, RecursionError):
        facts = _calendar_facts(operation, 'response', status=response.status) if operation is not None else None
        raise RuntimeFailure("calendar_result_unreadable", sentry_facts=facts) from None


def _error_reason(response):
    try:
        error = _json(response).get("error")
        issues = error.get("errors") if isinstance(error, dict) and error.get("code") == response.status else None
        reasons = {item.get("reason") for item in issues if isinstance(item, dict) and isinstance(item.get("reason"), str)} if isinstance(issues, list) else set()
        return next(iter(reasons)) if len(reasons) == 1 else None
    except RuntimeFailure:
        return None


def _observe_write_response(action, code, response, *, possible_write=False):
    reason = _error_reason(response) if len(response.body) <= 8192 else None
    facts = _calendar_facts(action, 'provider', status=response.status, reason=reason)
    notify_calendar_failure(RuntimeFailure(code, possible_write=possible_write, sentry_facts=facts))


def _id(value):
    return isinstance(value, str) and bool(_EVENT_ID.fullmatch(value))


def _event_times(event):
    start, end = event["start"], event["end"]
    if any(not isinstance(when, dict) or set(when) - {"date", "dateTime", "timeZone"} or
           ("date" in when) == ("dateTime" in when) for when in (start, end)):
        raise ValueError()
    if "date" in start and "date" in end:
        if any(not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v["date"]) for v in (start,end)):
            raise ValueError()
        first, last = date.fromisoformat(start["date"]), date.fromisoformat(end["date"])
    elif "dateTime" in start and "dateTime" in end:
        first, last = (datetime.fromisoformat(v["dateTime"].replace("Z", "+00:00")) for v in (start,end))
        if first.utcoffset() is None or last.utcoffset() is None:
            raise ValueError()
    else:
        raise ValueError()
    if last <= first:
        raise ValueError()


def _reminders(value):
    if (not isinstance(value, dict) or set(value) - {"useDefault", "overrides"}
            or type(value.get("useDefault")) is not bool):
        raise ValueError()
    rows = value.get("overrides", [])
    if not isinstance(rows, list) or len(rows) > 5 or value["useDefault"] and rows:
        raise ValueError()
    for row in rows:
        if (not isinstance(row, dict) or set(row) != {"method", "minutes"}
                or row["method"] not in ("popup", "email") or type(row["minutes"]) is not int
                or not 0 <= row["minutes"] <= 40320):
            raise ValueError()


class GoogleCalendarReader:
    """GET-only surface, including reconciliation. Supply a separate RO grant for evaluation."""

    read_only = True

    def __init__(self, expected_calendar_id, owner_email, token_supplier, *, transport=_send, timeout=15,
                 required_access_role=None, required_data_owner=None, require_secondary=False):
        if (not isinstance(expected_calendar_id, str) or not _CALENDAR_ID.fullmatch(expected_calendar_id)
                or expected_calendar_id.casefold() in ("primary", ".", "..")
                or not isinstance(owner_email, str) or "@" not in owner_email
                or type(require_secondary) is not bool
                or (require_secondary and expected_calendar_id.casefold() == owner_email.casefold())
                or not callable(token_supplier) or not callable(transport)
                or type(timeout) not in (int,float) or not 0 < timeout <= 30
                or required_access_role not in (None, 'owner')
                or required_data_owner is not None and not isinstance(required_data_owner, str)):
            raise RuntimeFailure("calendar_binding_invalid")
        self.calendar_id = expected_calendar_id
        self.owner_email = owner_email
        self._supplier = token_supplier
        self._required_role, self._required_owner = required_access_role, required_data_owner
        self._require_secondary = require_secondary
        self._transport = transport
        self._timeout = timeout
        self._batch_retry_deadline = None
        self._batch_retry_available = False
        segment = quote(expected_calendar_id, safe="")
        self._events = f"/calendars/{segment}/events"
        self._binding = "/users/" + f"me/calendarList/{segment}"

    def _token(self, operation, *, verify_bound=True):
        try:
            token = self._supplier()
        except Exception as error:
            reason = error.args[0] if type(error) is GoogleOAuthError and len(error.args) == 1 else None
            facts = _calendar_facts(operation, 'authorization')
            facts['authorization_reason'] = reason if type(reason) is str and reason in AUTH_REASONS else 'token_supplier_failed'
            raise RuntimeFailure("calendar_authorization_unavailable", sentry_facts=facts) from None
        if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9._~+\-/=]{1,8192}", token):
            facts = _calendar_facts(operation, 'authorization')
            facts['authorization_reason'] = 'invalid_access_token'
            raise RuntimeFailure("calendar_authorization_unavailable", sentry_facts=facts)
        if verify_bound and (self._required_role is not None or self._require_secondary):
            self._verify_target(token)
        return token

    def _get(self, path, token, params=None, *, operation):
        url = _BASE + path + ("?" + urlencode(params) if params else "")
        try:
            response = self._transport("GET", url, {"Authorization": "Bearer " + token, "Accept": "application/json"}, None, self._timeout)
            if isinstance(response, HttpResponse) and type(response.status) is int and type(response.body) is bytes and len(response.body) <= _MAX_BODY:
                return response
        except Exception as error:
            raise RuntimeFailure("calendar_transport_unavailable", retryable_probe=True,
                                 sentry_facts=_calendar_transport_facts(operation, error)) from None
        status = response.status if type(response) is HttpResponse else None
        raise RuntimeFailure("calendar_transport_unavailable", retryable_probe=True,
                             sentry_facts=_calendar_facts(operation, 'response', status=status))

    def _expect(self, response, operation):
        if response.status == 200:
            return _json(response, operation=operation)
        reason = _error_reason(response)
        facts = _calendar_facts(operation, 'provider', status=response.status, reason=reason)
        if response.status == 429 or (response.status == 403 and reason in {"rateLimitExceeded","userRateLimitExceeded","quotaExceeded"}):
            raise RuntimeFailure("calendar_rate_limited", retryable_probe=True, sentry_facts=facts)
        if response.status in (401,403):
            raise RuntimeFailure("calendar_permission_denied", sentry_facts={**facts, 'calendar_cause': 'authorization'})
        if 500 <= response.status <= 599:
            raise RuntimeFailure("calendar_provider_unavailable", retryable_probe=True, sentry_facts=facts)
        raise RuntimeFailure("calendar_result_unreadable", sentry_facts=facts)

    def verify_target(self):
        return self._verify_target(self._token('verify_target', verify_bound=False))

    def probe(self):
        return self.verify_target()

    def _verify_target(self, token):
        operation = 'verify_target'
        row = self._expect(self._get(self._binding, token, operation=operation), operation)
        if (row.get("id") != self.calendar_id or row.get("deleted") is True or row.get("accessRole") not in ("owner","writer")
                or self._require_secondary and row.get("primary", False) is not False
                or self._required_role is not None and row.get("accessRole") != self._required_role
                or self._required_owner is not None and row.get("dataOwner", "") != self._required_owner):
            raise RuntimeFailure("calendar_binding_unverified", sentry_facts=_calendar_facts(operation, 'binding', status=200))
        return {"calendar_id": self.calendar_id, "access_role": row["accessRole"],
                "time_zone": row.get("timeZone")}

    def _lookup(self, event_id, token):
        operation = 'read_event'
        if not _id(event_id):
            raise RuntimeFailure("calendar_event_id_invalid")
        response = self._get(self._events + "/" + quote(event_id, safe=""), token, operation=operation)
        if response.status in (404,410) and (response.status, _error_reason(response)) in ((404,"notFound"),(410,"deleted")):
            # 404 without a same-principal positive target probe is not absence.
            self._verify_target(token)
            return None
        row = self._expect(response, operation)
        if row.get("id") != event_id:
            raise RuntimeFailure("calendar_event_id_mismatch", sentry_facts=_calendar_facts(operation, 'response', status=200))
        if row.get("status") == "cancelled":
            return row
        try:
            if ("error" in row or "errors" in row or row.get("status") not in ("confirmed", "tentative")
                    or any(key in row and not isinstance(row[key], str) for key in ("summary","description","location"))
                    or row.get("transparency", "opaque") not in ("opaque", "transparent")):
                raise ValueError()
            _event_times(row)
            _reminders(row["reminders"])
            # No fields are backfilled from the journal's expected projection.
            event_fingerprint(row, owner_email=self.owner_email)
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
            raise RuntimeFailure("calendar_result_unreadable", sentry_facts=_calendar_facts(operation, 'response', status=200)) from None
        return row

    def read_event(self, event_id, expected_event=None):
        event = self._lookup(event_id, self._token('read_event'))
        if event is None:
            raise RuntimeFailure("calendar_event_not_found")
        return event

    def reset_batch_retry_budget(self, *, deadline):
        self._batch_retry_deadline = deadline if self.read_only else None
        self._batch_retry_available = self._batch_retry_deadline is not None

    def _reserve_read_retry(self, facts):
        if facts.get('http_status') not in (None, 200):
            return 'not_eligible'
        if not self._batch_retry_available:
            return 'budget_exhausted'
        delay = uniform(0.10, 0.25)
        latest_start = self._batch_retry_deadline - self._timeout
        if monotonic() + delay >= latest_start:
            return 'deadline_exhausted'
        sleep(delay)
        if monotonic() >= latest_start:
            return 'deadline_exhausted'
        self._batch_retry_available = False
        return None

    def _snapshot_event(self, event_id, token):
        try:
            return self._lookup(event_id, token)
        except RuntimeFailure as error:
            facts = error.sentry_facts
            if (self._batch_retry_deadline is None or error.code != 'calendar_transport_unavailable'
                    or facts.get('calendar_operation') != 'read_event' or facts.get('calendar_cause') != 'timeout'):
                raise
            skipped = self._reserve_read_retry(facts)
            if skipped:
                facts['calendar_retry_outcome'] = skipped
                observe_read_timeout(facts)
                raise

        # Preserve the second failure's classification, including binding checks on 404/410.
        try:
            event = self._lookup(event_id, token)
        except RuntimeFailure as error:
            final = error.sentry_facts
            if 'calendar_timeout_phase' in final:
                final['calendar_retry_timeout_phase'] = final['calendar_timeout_phase']
            final.update(calendar_timeout_phase=facts['calendar_timeout_phase'], calendar_retry_outcome='failed')
            observe_read_timeout(final)
            raise
        observe_read_timeout({**facts, 'calendar_retry_outcome': 'recovered'})
        return event

    def read_events(self, expected_events):
        if not isinstance(expected_events, dict) or any(not _id(eid) for eid in expected_events):
            raise RuntimeFailure("agenda_calendar_snapshot_invalid")
        if not expected_events:
            return {}
        token = self._token('read_event')
        return {eid: self._snapshot_event(eid, token) for eid in expected_events}

    def _list(self, query, token, *, max_pages):
        operation = 'list_events'
        visited = set()
        seen = set()
        next_page = None
        for _ in range(max_pages):
            args = {"timeZone": "Europe/Warsaw", "maxResults": 100, "showDeleted": "true", "singleEvents": "false"}
            if query is not None:
                args["q"] = query
            if next_page:
                args["pageToken"] = next_page
            row = self._expect(self._get(self._events, token, args, operation=operation), operation)
            if not isinstance(row.get("items"), list):
                raise RuntimeFailure("calendar_discovery_incomplete")
            for event in row["items"]:
                if not isinstance(event, dict) or not _id(event.get("id")) or event["id"] in seen:
                    raise RuntimeFailure("calendar_discovery_invalid")
                seen.add(event["id"])
                yield event
            if "nextPageToken" not in row:
                if "nextSyncToken" in row and not isinstance(row["nextSyncToken"], str):
                    raise RuntimeFailure("calendar_discovery_invalid")
                return
            next_page = row["nextPageToken"]
            if (not isinstance(next_page, str) or not 0 < len(next_page) <= 8192
                    or any(ord(c) < 32 or ord(c) == 127 for c in next_page) or next_page in visited):
                raise RuntimeFailure("calendar_discovery_incomplete")
            visited.add(next_page)
        raise RuntimeFailure("calendar_discovery_incomplete")

    def _find_marker(self, marker, token):
        matches = {}
        for candidate in self._list(marker, token, max_pages=10):
            if marker_present(candidate.get("description"), marker):
                event = self._lookup(candidate["id"], token)
                if event is None or not marker_present(event.get("description"), marker):
                    raise RuntimeFailure("calendar_discovery_changed")
                matches[event["id"]] = event
        return matches

    def discover_events(self):
        token = self._token('list_events')
        self._verify_target(token)
        found = {}
        for term in ("librus-calendar:", "Źródło: Librus"):
            for row in self._list(term, token, max_pages=1000):
                event = self._lookup(row["id"], token)
                if event is None:
                    raise RuntimeFailure("calendar_discovery_changed")
                if event["id"] in found and found[event["id"]] != event:
                    raise RuntimeFailure("calendar_discovery_changed")
                found[event["id"]] = event
        return list(found.values())

    def _result(self, status, *, event=None, event_id=None, error=None):
        if event is not None:
            event = dict(event)
            # Preserve supported provider links as data, never fetch or trust arbitrary schemes.
            link = event.get("htmlLink")
            for key in ("htmlLink","html_link","web_link","url"):
                event.pop(key,None)
            try:
                parsed = urlsplit(link or "")
                if parsed.scheme == "https" and parsed.netloc in ("calendar.google.com","www.google.com"):
                    event["htmlLink"] = link
            except (TypeError, ValueError):
                pass
        try:
            return operation_result(status, event=event, event_id=event_id, error=error, owner_email=self.owner_email)
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
            return operation_result("unknown" if status in ("applied", "unknown") else status,
                                    event_id=event_id, error="calendar_result_unreadable", owner_email=self.owner_email)

    def _prior_owned(self, operation):
        prior = operation.get("prior_snapshot")
        marker = operation.get("prior_marker")
        expected = operation.get("expected_fingerprint")
        return (isinstance(prior, dict) and prior.get("id") == operation.get("event_id")
                and marker == operation.get("marker") and marker_present(prior.get("description"), marker)
                and self._compatible(prior) and operation.get("prior_fingerprint") == expected
                and self._fingerprint(prior) == expected)

    def _reviewed_create(self, operation, *, applying):
        history = operation.get("reviewed_create")
        if not isinstance(history, dict) or set(history) != {"event", "result"}:
            return False
        original, receipt = history["event"], history["result"]
        marker = operation["marker"]
        if (marker != "librus-calendar:" + operation["operation_id"]
                or not isinstance(original, dict) or not isinstance(receipt, dict)
                or not marker_present(original.get("description"), marker)
                or not isinstance(original.get("summary"), str)
                or not original["summary"].startswith(("[Librus]", "[Szkoła]"))
                or receipt.get("status") != "review"
                or receipt.get("error") not in ("write_verification_mismatch", "existing_event_changed")
                or receipt.get("event_id") != operation.get("event_id")):
            return False
        snapshot = receipt.get("snapshot")
        if (not isinstance(snapshot, dict) or snapshot.get("id") != operation.get("event_id")
                or not self._compatible(snapshot, created=True) or not marker_present(snapshot.get("description"), marker)
                or receipt.get("fingerprint") != self._fingerprint(snapshot)):
            return False
        if not applying:
            return True
        fields = operation.get("approved_fields")
        if (not self._prior_owned(operation) or not isinstance(fields, list)
                or any(not isinstance(x, str) or x not in ("summary","description","start","end") for x in fields)):
            return False
        before = normalize_event(operation["prior_snapshot"], self.owner_email)
        after = normalize_event(operation["event"], self.owner_email)
        return all(before[k] == after[k] for k in _WRITABLE - set(fields))

    def _reconciled(self, event):
        return {**self._result("applied", event=event), "reconciled": True}

    def _validate(self, operation, *, applying=False):
        if not isinstance(operation,dict) or operation.get("calendar_id") != self.calendar_id:
            raise RuntimeFailure("calendar_not_allowed")
        action = operation.get("action")
        if action not in ("create","update","cancel"):
            raise RuntimeFailure("operation_not_allowed")
        op_id = operation.get("operation_id")
        marker = operation.get("marker")
        if (not isinstance(op_id,str) or not _OP_ID.fullmatch(op_id) or not isinstance(marker,str)
                or not _MARKER.fullmatch(marker) or action == "create" and marker != "librus-calendar:" + op_id):
            raise RuntimeFailure("invalid_operation_marker")
        desired = operation.get("event")
        try:
            technical = operation.get("local_origin") == SUMMARY_ORIGIN
            allowed = _WRITABLE | {"transparency"} if technical else _WRITABLE
            if (not isinstance(desired,dict) or set(desired) - allowed or _REQUIRED - set(desired)
                    or technical and not valid_summary(operation)):
                raise ValueError()
            if any(not isinstance(desired[key], str) for key in set(desired) & {"summary", "description", "location"}):
                raise ValueError()
            reviewed = action == "update" and self._reviewed_create(operation, applying=applying)
            if action == "update" and "reviewed_create" in operation and not reviewed:
                raise RuntimeFailure("reviewed_create_evidence_invalid")
            if not marker_present(desired["description"], operation["marker"]) or not (
                desired["summary"].startswith(("[Librus]","[Szkoła]")) or reviewed or technical
            ):
                raise RuntimeFailure("event_ownership_missing")
            _event_times(desired)
            _reminders(desired["reminders"])
            if "school_cancelled" in operation and (
                    operation["school_cancelled"] is not True or action != "update"
                    or not desired["summary"].startswith(("[Librus] [ODWOŁANE] ", "[Szkoła] [ODWOŁANE] "))
                    or normalize_event(desired, self.owner_email)["reminders"] != {"useDefault": False, "overrides": []}):
                raise ValueError()
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
            raise RuntimeFailure("unsafe_event_fields") from None
        event_id = operation.get("event_id")
        planned = operation.get("planned_event_id")
        if event_id is not None and not _id(event_id):
            raise RuntimeFailure("calendar_event_id_invalid")
        if action == "create":
            if planned is not None and planned != deterministic_event_id(op_id):
                raise RuntimeFailure("calendar_create_id_unpinned")
            if applying and event_id is None and planned is None:
                raise RuntimeFailure("calendar_create_id_unpinned")
        elif not event_id or not isinstance(operation.get("expected_fingerprint"), str) or not _FINGERPRINT.fullmatch(operation["expected_fingerprint"]):
            raise RuntimeFailure("existing_event_required")
        if action == "cancel" and operation.get("deletion_approved") is not True:
            raise RuntimeFailure("deletion_requires_approval")

    def _compatible(self, current, *, created=False):
        """Fail closed on recurrence, guest access, or an unverifiable organizer perspective."""
        organizer = current.get("organizer")
        creator = current.get("creator")
        return (
            current.get("status") == "confirmed" and current.get("visibility") == "private"
            and current.get("eventType", "default") == "default"
            and current.get("recurrence",[]) == [] and not current.get("recurringEventId") and not current.get("originalStartTime")
            and isinstance(current.get("attendees",[]),list) and current.get("attendeesOmitted",False) is False
            and not external_attendees(current, owner_email=self.owner_email)
            and not (current.get("attachments") or current.get("conferenceData") or current.get("hangoutLink"))
            and current.get("guestsCanModify",False) is False
            and isinstance(organizer,dict) and organizer.get("self") is True
            and isinstance(organizer.get("email"), str)
            and organizer["email"].casefold() in (self.calendar_id.casefold(), self.owner_email.casefold())
            and (not created or isinstance(creator,dict) and isinstance(creator.get("email"),str)
                 and creator["email"].casefold() == self.owner_email.casefold())
        )

    def _fingerprint(self, event):
        return event_fingerprint(event, owner_email=self.owner_email)

    def _create_state(self, operation, token):
        observed = operation.get("event_id")
        planned = operation.get("planned_event_id")
        matches = self._find_marker(operation["marker"], token)
        current = self._lookup(observed or planned, token) if observed or planned else None
        if current is not None:
            if not marker_present(current.get("description"), operation["marker"]):
                return self._result("review", event_id=observed, error="known_event_marker_missing")
            if current["id"] in matches and matches[current["id"]] != current:
                raise RuntimeFailure("calendar_discovery_changed")
            matches[current["id"]] = current
        if len(matches) > 1:
            return self._result("review", error="duplicate_marker")
        if matches:
            event = next(iter(matches.values()))
            if observed and event["id"] != observed or planned and event["id"] != planned and not observed:
                return self._result("review", error="calendar_create_id_conflict")
            if not self._compatible(event, created=True):
                return self._result("review", event=event, error="event_not_owned")
            same = self._fingerprint(event) == self._fingerprint(operation["event"])
            return self._reconciled(event) if same else self._result("review", event=event, error="existing_event_changed")
        if observed:
            return self._result("review", event_id=observed, error="event_deleted_or_unavailable")
        return None

    def _cancel_tombstone(self, operation, current):
        previous = operation.get("prior_snapshot")
        prior_marker = operation.get("prior_marker")
        expected = operation["expected_fingerprint"]
        if (not isinstance(previous,dict) or previous.get("id") != operation["event_id"]
                or not isinstance(prior_marker,str) or not _MARKER.fullmatch(prior_marker)
                or not marker_present(previous.get("description"), prior_marker)
                or operation.get("prior_fingerprint") != expected or self._fingerprint(previous) != expected
                or external_attendees(previous, owner_email=self.owner_email)
                or previous.get("recurrence") or previous.get("recurringEventId") or previous.get("attendeesOmitted")):
            return None
        if current and (current.get("status") != "cancelled" or current.get("id") != previous["id"]
                        or external_attendees(current, owner_email=self.owner_email)
                        or current.get("description") and self._fingerprint(current) != expected):
            return None
        return dict(previous, status="cancelled")

    def reconcile(self, operation):
        """Read alone proves success; absence is never permission to replay."""
        try:
            self._validate(operation)
        except RuntimeFailure as exc:
            notify_calendar_failure(exc)
            return self._result("failed", error=exc.code)
        eid = operation.get("event_id")
        try:
            token = self._token(operation['action'])
            if operation["action"] == "create":
                return self._create_state(operation, token) or self._result("unknown", error="write_not_reconciled")
            current = self._lookup(eid, token)
            if operation["action"] == "cancel" and (current is None or current.get("status") == "cancelled"):
                evidence = self._cancel_tombstone(operation, current)
                if evidence:
                    return self._reconciled(evidence)
                return self._result("review", event_id=eid, error="cancel_audit_snapshot_missing")
            if (operation["action"] == "update" and current and self._compatible(current)
                    and marker_present(current.get("description"), operation["marker"])
                    and self._fingerprint(current) == self._fingerprint(operation["event"])):
                return self._reconciled(current)
            return self._result("unknown", event_id=eid, error="write_not_reconciled")
        except RuntimeFailure as exc:
            notify_calendar_failure(exc)
            return self._result("unknown", event_id=eid, error=exc.code)
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
            notify_calendar_failure(RuntimeFailure('calendar_result_unreadable',
                                                  sentry_facts=_calendar_facts(operation['action'], 'response')))
            return self._result("unknown", event_id=eid, error="calendar_result_unreadable")


class GoogleCalendarWriter(GoogleCalendarReader):
    """Consumes claimed operations only; policy/claim/CAS authority remains in the caller."""

    read_only = False

    def __init__(self, *args, authorize_mutation=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._authorize_mutation = authorize_mutation
        self.before_mutation = None

    def _mutate(self, method, event_id, token, *, data=None, etag=None):
        if not ((method == "POST" and event_id is None and etag is None) or
                (method in ("PATCH","DELETE") and _id(event_id) and isinstance(etag,str) and re.fullmatch(r'"[^"\x00-\x1f\x7f]{1,1024}"', etag))):
            raise RuntimeFailure("calendar_write_target_invalid")
        headers = {"Authorization": "Bearer " + token, "Accept": "application/json"}
        suffix = "" if event_id is None else "/" + quote(event_id, safe="")
        body = None
        if data is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
            if len(body) > _MAX_BODY:
                raise RuntimeFailure("calendar_request_too_large")
        if etag:
            headers["If-Match"] = etag
        operation = {'POST': 'create', 'PATCH': 'update', 'DELETE': 'cancel'}[method]
        try:
            response = self._transport(method, _BASE + self._events + suffix + "?sendUpdates=none",
                                       headers, body, self._timeout)
            if isinstance(response, HttpResponse) and type(response.status) is int and type(response.body) is bytes and len(response.body) <= _MAX_BODY:
                return response
        except Exception as error:
            raise RuntimeFailure("calendar_dispatch_uncertain", possible_write=True,
                                 sentry_facts=_calendar_transport_facts(operation, error)) from None
        status = response.status if type(response) is HttpResponse else None
        raise RuntimeFailure("calendar_dispatch_uncertain", possible_write=True,
                             sentry_facts=_calendar_facts(operation, 'response', status=status))

    def _owned_before(self, operation, current):
        return (self._prior_owned(operation) and self._compatible(current)
                and marker_present(current.get("description"), operation["marker"]))

    def _edit_conflict(self, operation, current):
        try:
            if current is not None and self._owned_before(operation, current):
                return self._result("review", event=current, error="manual_edit_conflict")
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
            pass
        return self._result("review", event_id=operation.get("event_id"), error="manual_edit_conflict")

    def apply(self, operation):
        if isinstance(operation,dict) and operation.get("reconcile_only") is True:
            return self.reconcile(operation)
        try:
            self._validate(operation, applying=True)
        except RuntimeFailure as exc:
            notify_calendar_failure(exc)
            return self._result("failed", error=exc.code)
        action = operation["action"]
        observed = operation.get("event_id")
        target = observed or operation.get("planned_event_id")
        dispatched = False
        try:
            token = self._token(action)
            desired = deepcopy(operation["event"])
            if action == "create":
                known = self._create_state(operation, token)
                if known:
                    return known
                method, dispatch_id, etag = "POST", None, None
                data = {**desired, "id": target, "visibility": "private", "guestsCanModify": False}
            else:
                current = self._lookup(observed, token)
                if current and current.get("status") == "cancelled" and action == "cancel":
                    prior = self._cancel_tombstone(operation,current) if self._prior_owned(operation) else None
                    return (self._reconciled(prior) if prior else
                            self._result("review",event_id=observed,error="cancelled_event_conflict"))
                if current is None and action == "cancel":
                    prior = self._cancel_tombstone(operation, None)
                    if prior and self._prior_owned(operation):
                        return self._reconciled(prior)
                if current is None or current.get("status") == "cancelled":
                    return self._result("review", event_id=observed, error="event_deleted_or_unavailable")
                if not self._owned_before(operation,current):
                    return self._result("review", event_id=observed, error="event_not_owned")
                if self._fingerprint(current) != operation["expected_fingerprint"]:
                    return self._edit_conflict(operation, current)
                if action == "update":
                    before = normalize_event(current, self.owner_email)
                    after = normalize_event(desired, self.owner_email)
                    if operation.get("school_cancelled"):
                        if any(before[field] != after[field] for field in ("start", "end")):
                            return self._edit_conflict(operation, current)
                    elif before["reminders"] != after["reminders"] and not owned_reminder_change(operation, before):
                        # Older frozen intents may contain defaults instead of the user's settings.
                        return self._edit_conflict(operation, current)
                if (action == "update" and operation.get("reviewed_create")
                        and current["description"] != desired["description"]):
                    from .core import calendar_description
                    prepared = operation["reviewed_create"]["event"]["description"]
                    content = calendar_description(current, operation["marker"], prepared)
                    if not content.allows_replacement(desired, operation["marker"]):
                        return self._edit_conflict(operation, current)
                if action == "update" and self._fingerprint(current) == self._fingerprint(desired):
                    return self._reconciled(current)
                if action == "cancel" and not self._cancel_tombstone(operation, None):
                    return self._result("review", event_id=observed, error="cancel_audit_snapshot_missing")
                if action == "update" and "location" not in desired and current.get("location"):
                    return self._result("review", event_id=observed, error="calendar_projection_incomplete")
                etag = current.get("etag")
                if not isinstance(etag,str) or not re.fullmatch(r'"[^"\x00-\x1f\x7f]{1,1024}"', etag):
                    return self._result("review", event_id=observed, error="calendar_etag_missing")
                method, dispatch_id = ("DELETE" if action == "cancel" else "PATCH"), observed
                data = None if action == "cancel" else desired
            target_calendar = self._verify_target(token)
            if operation.get("alarm_mode") == "native" and target_calendar["time_zone"] != "Europe/Warsaw":
                return self._result("review", error="calendar_binding_unverified", event_id=observed)
            from .core import as_datetime, utcnow
            if stale_alarm(operation, as_datetime(utcnow())):
                return self._result("review", error="alarm_time_elapsed", event_id=observed)
            if self._authorize_mutation is not None:
                self._authorize_mutation()
            if self.before_mutation is not None:
                try:
                    self.before_mutation(operation, current if observed else None)
                except ValueError:
                    return self._result("review", event_id=observed, error="manual_edit_conflict")
            response = self._mutate(method, dispatch_id, token, data=data, etag=etag)
            if response.status == 412 and observed:
                try:
                    current = self._lookup(observed, token)
                except (RuntimeFailure, ValueError, TypeError, KeyError, AttributeError, OverflowError):
                    current = None
                return self._edit_conflict(operation, current)
            if response.status in (409,412):
                return self._result("review", event_id=observed, error="calendar_id_conflict")
            if response.status in (404,410):
                return self._result("review", event_id=observed, error="event_deleted_or_unavailable")
            if response.status in (400,401,403,413,429):
                _observe_write_response(action, 'calendar_write_rejected', response)
                return self._result("failed", event_id=observed, error="calendar_write_rejected")
            dispatched = True
            if response.status not in ((204,) if action == "cancel" else (200,201)):
                _observe_write_response(action, 'calendar_dispatch_uncertain', response, possible_write=True)
                return self._result("unknown", event_id=observed, error="calendar_dispatch_uncertain")
            if action != "cancel" and _json(response, operation=action).get("id") != target:
                return self._result("unknown", event_id=observed, error="calendar_event_id_mismatch")
            after = self._lookup(target, token)
            if action == "cancel":
                evidence = self._cancel_tombstone(operation,after)
                return (self._result("applied", event=evidence) if evidence
                        else self._result("unknown", event_id=observed, error="delete_verification_failed"))
            if after and marker_present(after.get("description"),operation["marker"]):
                if after.get("status") == "cancelled":
                    return self._result("review",event=after,error="event_deleted_or_unavailable")
                if self._compatible(after,created=action=="create"):
                    if self._fingerprint(after) == self._fingerprint(desired):
                        return self._result("applied",event=after)
                    return self._result("review",event=after,error="write_verification_mismatch")
            return self._result("unknown", event_id=observed, error="write_verification_mismatch")
        except RuntimeFailure as exc:
            notify_calendar_failure(exc, possible_write=dispatched)
            return self._result("unknown" if dispatched or exc.possible_write else "failed", event_id=observed, error=exc.code)
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
            notify_calendar_failure(RuntimeFailure('calendar_result_unreadable', possible_write=dispatched,
                                                  sentry_facts=_calendar_facts(action, 'response')))
            return self._result("unknown" if dispatched else "failed", event_id=observed, error="calendar_result_unreadable")

    def execute(self, operation):
        return self.apply(operation)
