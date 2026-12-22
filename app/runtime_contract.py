"""Provider-neutral planner validation and stable Calendar journal projection."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import copy
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import unicodedata
from zoneinfo import ZoneInfo

SCHEMAS = Path(__file__).with_name("schemas")
ZONE = ZoneInfo("Europe/Warsaw")
_calendar_failure_observer = ContextVar('calendar_failure_observer', default=None)


class RuntimeFailure(RuntimeError):
    """Sanitized failure whose text never contains a teacher message or token."""

    def __init__(self, code, *, possible_write=False, retryable_probe=False, sentry_facts=None):
        super().__init__(code)
        self.code = code
        self.possible_write = possible_write
        self.retryable_probe = retryable_probe
        self.sentry_facts = dict(sentry_facts or {})


@contextmanager
def observe_calendar_failure(observer):
    """Observe failures translated into results during one Calendar dispatch."""
    token = _calendar_failure_observer.set(observer)
    try:
        yield
    finally:
        _calendar_failure_observer.reset(token)


def notify_calendar_failure(error, *, possible_write=False):
    observer = _calendar_failure_observer.get()
    if observer is None:
        return
    try:
        # A fresh exception contains the safe facts without a traceback or the
        # original exception's implicit context from the transport.
        observer(RuntimeFailure(error.code, possible_write=possible_write or error.possible_write,
                                retryable_probe=error.retryable_probe, sentry_facts=error.sentry_facts))
    except Exception:
        pass  # Diagnostics cannot change the operation's outcome.


def budget_facts(scope, unit, *, limit, requested, used=None, reset=None):
    facts = {'budget_scope': scope, 'budget_unit': unit}
    amounts = {'budget_limit': limit, 'budget_requested': requested, 'budget_used': used}
    facts.update({key: value for key, value in amounts.items()
                  if type(value) is int and 0 <= value <= 1_000_000_000})
    if reset is not None:
        facts['budget_reset'] = reset
    return facts


def marker_present(description, marker):
    """Calendar's text renderer may insert soft wrapping inside the marker."""
    compact_marker = "".join(str(marker or "").split())
    return bool(compact_marker) and bool(re.search(re.escape(compact_marker) + r"(?![A-Za-z0-9_-])", "".join(str(description or "").split())))


def external_attendees(event, owner_email=""):
    """The connector can include the owner's self attendance without invitations."""
    attendees = event.get("attendees") or []
    if not isinstance(attendees, list):
        return ["invalid-attendees"]
    return [attendee for attendee in attendees
            if not isinstance(attendee, dict) or not owner_email
            or str(attendee.get("email", "")).casefold() != owner_email.casefold()
            or not (attendee.get("self") is True or attendee.get("is_self") is True)]


def _canonical_description(value):
    text = unicodedata.normalize("NFC", str(value or ""))
    # Generated application markers are always last. Rejoin only that known final
    # marker, then collapse rendered paragraph/line wrapping throughout the text.
    prefixes = list(re.finditer(r"librus\s*-\s*calendar\s*:\s*", text))
    if prefixes:
        prefix = prefixes[-1]
        tail = "".join(text[prefix.end():].split())
        if re.fullmatch(r"[A-Za-z0-9_-]{8,128}", tail):
            text = text[:prefix.start()] + "librus-calendar:" + tail
    return " ".join(text.split())


def _boundary(value):
    if isinstance(value, dict):
        if value.get("date"):
            return {"date": str(value["date"])}
        stamp = value.get("dateTime") or value.get("date_time")
        if stamp:
            return {"dateTime": _iso(stamp)}
        return {}
    if isinstance(value, str):
        return {"date": value} if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) else {"dateTime": _iso(value)}
    return {}


def _iso(value):
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo:
            return parsed.astimezone(timezone.utc).isoformat()
    except (TypeError, ValueError):
        pass
    return str(value)


def normalize_event(event, owner_email=""):
    """Normalize Google API and connector projections to stable writable fields."""
    ev = copy.deepcopy(event)
    reminders = ev.get("reminders") or {}
    overrides = reminders.get("overrides") or []
    normalized = {
        "summary": ev.get("summary", ev.get("title", "")) or "",
        "description": _canonical_description(ev.get("description", "")),
        "location": ev.get("location", "") or "",
        "start": _boundary(ev.get("start") or ev.get("start_time") or ev.get("start_date")),
        "end": _boundary(ev.get("end") or ev.get("end_time") or ev.get("end_date")),
        "reminders": {
            "useDefault": bool(reminders.get("useDefault", reminders.get("use_default", False))),
            "overrides": sorted(
                [{"method": x.get("method"), "minutes": int(x.get("minutes", 0))} for x in overrides],
                key=lambda x: (str(x["method"]), x["minutes"]),
            ),
        },
        "attendees": sorted(
            [x if isinstance(x, str) else x.get("email", "") if isinstance(x, dict) else "invalid-attendee" for x in external_attendees(ev, owner_email)]
        ),
        "recurrence": ev.get("recurrence") or [],
    }
    from .reminder_schedule import summary_event
    if summary_event(ev):
        normalized['transparency'] = ev.get('transparency', 'opaque')
    return normalized


def event_fingerprint(event, owner_email=""):
    canonical = json.dumps(normalize_event(event, owner_email), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def operation_result(status, *, event=None, event_id=None, error=None, owner_email=""):
    return {
        "status": status,
        "event_id": event_id or (event or {}).get("id"),
        "event_url": (event or {}).get("htmlLink") or (event or {}).get("html_link") or (event or {}).get("web_link") or (event or {}).get("url"),
        "snapshot": event,
        "fingerprint": event_fingerprint(event, owner_email) if event else None,
        "error": error,
    }


def deadline_datetime(value):
    """An exact school deadline needs a real, explicitly offset Warsaw wall time."""
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?[+-]\d{2}:\d{2}', value):
        raise ValueError('An exact deadline requires an explicit ISO timestamp and Warsaw offset.')
    parsed = datetime.fromisoformat(value)
    local = parsed.astimezone(ZONE)
    if value[-6:] != local.isoformat()[-6:] or parsed.replace(tzinfo=None) != local.replace(tzinfo=None):
        raise ValueError('The deadline offset does not match Europe/Warsaw.')
    return local


def ends_day(day, due):
    """Both values are Warsaw civil dates/times, not elapsed 24-hour spans."""
    return (due is not None and due.time() == datetime.min.time()
            and (due.date() - day).days == 1)


def validate_deadline_day(day, due):
    if due.date() != day and not ends_day(day, due):
        raise ValueError('Deadline timestamp and calendar day do not match.')


def validate_analysis_time(proposal):
    """Reject malformed temporal contracts before persistence or calendar use."""
    def aware(value):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None or parsed.utcoffset() is None or "T" not in value:
            raise ValueError("timezone required")
        local = parsed.astimezone(ZONE)
        if parsed.utcoffset() != local.utcoffset() or parsed.replace(tzinfo=None) != local.replace(tzinfo=None):
            raise ValueError('invalid Europe/Warsaw wall time or offset')
        return parsed

    try:
        if proposal["all_day"]:
            start = date.fromisoformat(proposal["start"])
            if proposal["start"] != start.isoformat() or start == date.max:
                raise ValueError("canonical date required")
            if proposal["end"] is not None:
                end = date.fromisoformat(proposal["end"])
                if proposal["end"] != end.isoformat() or end <= start:
                    raise ValueError("invalid exclusive end")
        else:
            start = aware(proposal["start"])
            if proposal["end"] is not None and aware(proposal["end"]) <= start:
                raise ValueError("invalid end")
        temporal_kind = proposal["temporal_kind"]
        due = proposal["due_at"]
        if temporal_kind in {"deadline", "reminder"}:
            if not proposal["all_day"] or proposal["end"] is not None:
                raise ValueError("actions are all-day without duration")
        if temporal_kind == "deadline" and due is not None:
            validate_deadline_day(start, deadline_datetime(due))
        elif due is not None:
            raise ValueError("only deadline has due_at")
    except (ValueError, TypeError, KeyError, OverflowError):
        raise RuntimeFailure("invalid_analysis_temporal_fields")
