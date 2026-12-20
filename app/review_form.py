"""Civil-time decision input and the read-only state bound to a review card."""
from __future__ import annotations

from datetime import date, timedelta, timezone
from enum import StrEnum
import hmac
import re

from .core import as_datetime, digest, librus_title, without_deadline_title_label
from .runtime_contract import ends_day
from .source_store import source_identity


class ReviewIssue(StrEnum):
    """Only the stable keys are needed to describe a previous attempt."""

    MISSING_DAY = 'Wpisz dzień.'
    INVALID_DAY = 'Podaj prawidłową datę.'
    END_OF_DAY = 'Wybierz koniec dnia albo podaj konkretną godzinę.'
    TIME_FORMAT = 'Podaj godzinę w formacie GG:MM.'
    TIME_CHANGE = 'Sprawdź godzinę. Wybierz czas poza zmianą czasu w Polsce.'
    DUPLICATE = 'Podaj tylko jedną wartość.'
    TITLE = 'Wpisz tytuł o długości od 1 do 300 znaków.'
    ALL_DAY = 'Sprawdź ustawienie czasu.'
    LAST_DAY = 'Wybierz wcześniejszy dzień.'
    END_DAY = 'Ostatni dzień nie może wypadać przed początkiem.'
    END_TIME = 'Koniec musi przypadać po początku.'
    PAST = 'Termin już minął. Popraw datę albo odrzuć propozycję.'


class PastReview(ValueError):
    """A request to approve a past entry must not silently turn into a dismissal."""


class StaleReview(ValueError):
    """The user must see the current proposal before making another decision."""


def revision_for(proposal: dict) -> str:
    # Only persisted fields are included. UI enrichment, link destinations and
    # the current clock must not invalidate an otherwise unchanged form.
    return digest({key: proposal.get(key) for key in (
        'id', 'message_id', 'canonical_action_id', 'source_id', 'source_hash',
        'agenda_sources', 'agenda_source_versions', 'agenda_plan_id', 'agenda_learner',
        'status', 'kind', 'event_id', 'title', 'description', 'start', 'end', 'all_day',
        'temporal_kind', 'due_at', 'default_duration', 'updated_at', '_binding')})


def review_record(store, row):
    """Caller holds the store lock and a snapshot or the write reservation."""
    from .agenda_incremental import source_version
    db = store.db
    item = store._proposal(row)
    aid = item.get('canonical_action_id') or row['id']
    owners = [tuple(r) for r in db.execute(
        'SELECT id,proposal_id,status FROM canonical_actions WHERE id=? OR proposal_id=? ORDER BY id',
        (aid, row['id']))]
    valid = len(owners) == 1 and owners[0][:2] == (aid, row['id'])
    message = db.execute('SELECT payload_hash,status FROM messages WHERE id=?', (row['message_id'],)).fetchone()
    valid = valid and message is not None and message['payload_hash'] == row['source_hash']
    refs = item.get('agenda_sources') or [
        {'source_id': item.get('source_id') or source_identity('message', row['message_id']),
         'source_hash': item.get('source_hash') or row['source_hash']}]
    versions = []
    for ref in refs:
        source = store.get_source(ref['source_id'])
        if not source:
            valid = False
            break
        version = source_version(source)
        versions.append(version)
        if version['deleted'] or version['retained'] or version['content_hash'] != ref['source_hash']:
            valid = False
    if item.get('agenda_source_versions') and versions != item['agenda_source_versions']:
        valid = False
    if item.get('agenda_sources'):
        # Re-use the planner's existing learner, plan and current action
        # checks. An explicit choice does not rely on a learned preference.
        valid = valid and not store._source_write_reason(dict(item, user_approved=True))
    elif message and message['status'] == 'retained':
        valid = False
    # Bind the result itself. Two observations can have the same timestamp.
    operation = db.execute('SELECT id,status,updated_at,payload,result FROM operations WHERE proposal_id=?',
                           (row['id'],)).fetchone()
    group = db.execute('''SELECT g.id,g.status,g.revision,g.selected_proposal_id FROM proposal_groups g
                          JOIN proposal_group_members m ON g.id=m.group_id WHERE m.proposal_id=?''',
                       (row['id'],)).fetchone()
    # The original source can expire independently of the correction.
    # Bind the same description projection even when the fingerprint holds.
    events = []
    for event in db.execute("SELECT *,json_extract(snapshot,'$._content_pruned') AS pruned FROM events "
                            "WHERE id=? OR proposal_id=? ORDER BY id", (item.get('event_id'), row['id'])):
        content = store._calendar_description(event) if item['kind'] == 'update' else None
        events.append((event['id'], event['state'], event['fingerprint'], event['pruned'], content))
    binding = [owners, versions, row['source_hash'], row['payload'], events,
               tuple(operation) if operation else None, tuple(group) if group else None]
    return dict(item, updated_at=row['updated_at'], _binding=digest(binding), _stale=not valid)


def check_revision(proposal, expected):
    if (not proposal or proposal['status'] != 'review' or proposal.get('_stale')
            or not isinstance(expected, str) or not hmac.compare_digest(revision_for(proposal).encode(), expected.encode())):
        raise StaleReview()


def _local(value):
    try:
        return as_datetime(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _clock(value):
    if not value:
        return ''
    return value.time().isoformat(timespec='auto' if value.second or value.microsecond else 'minutes')


def form_values(proposal, form=None):
    start, end, due = (_local(proposal.get(k)) for k in ('start', 'end', 'due_at'))
    fixed = proposal.get('temporal_kind') in ('deadline', 'reminder')
    all_day = bool(proposal.get('all_day') or fixed)
    title = (proposal.get('title') or '').removeprefix('[Librus] ')
    at_end = bool(start and ends_day(start.date(), due))
    result = dict(title=without_deadline_title_label(title, due) if due else title,
                  start=start.date().isoformat() if start else '',
                  end=(end.date() - timedelta(days=int(all_day))).isoformat() if end and not fixed else '',
                  start_time='' if all_day else _clock(start), end_time='' if all_day else _clock(end),
                  due_time='' if at_end else _clock(due), due_end=at_end, all_day=all_day)
    if form is not None:
        for key in result:
            if key in form:
                result[key] = str(form[key])
        result['due_end'] = form.get('due_end') == 'true'
        result['all_day'] = fixed or form.get('all_day') == 'true'
    return result


def _day(text, field, errors):
    try:
        if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', text):
            raise ValueError()
        return date.fromisoformat(text)
    except ValueError:
        errors[field] = ReviewIssue.MISSING_DAY if not text else ReviewIssue.INVALID_DAY
        return None


def _time(day, text, field, errors, original=None):
    if not re.fullmatch(r'[0-9]{2}:[0-9]{2}(:[0-9]{2}(\.[0-9]{1,6})?)?', text):
        errors[field] = ReviewIssue.TIME_FORMAT
    elif day:
        # An existing offset-qualified appointment is already unambiguous.
        # Preserve that exact instant only if neither of its fields changed.
        prior = _local(original)
        if prior and prior.date() == day and _clock(prior) == text:
            return prior
        try:
            return as_datetime(day.isoformat() + 'T' + text)
        except (ValueError, OverflowError):
            errors[field] = ReviewIssue.TIME_CHANGE
    return None


def parse_review(form, proposal: dict) -> tuple[dict, dict[str, ReviewIssue]]:
    errors = {}
    for key in form:
        if hasattr(form, 'getlist') and len(form.getlist(key)) != 1:
            errors[key] = ReviewIssue.DUPLICATE
    if form.get('action') in ('reject', 'confirm_cancel'):
        return {}, errors
    title = str(form.get('title', '')).strip()
    if not title or not librus_title(title).removeprefix('[Librus] ').strip() or len(title) > 300:
        errors['title'] = ReviewIssue.TITLE
    fixed = proposal.get('temporal_kind') in ('deadline', 'reminder')
    if form.get('all_day') not in (None, 'true'):
        errors['all_day'] = ReviewIssue.ALL_DAY
    all_day = fixed or form.get('all_day') == 'true'
    day = _day(str(form.get('start', '')), 'start', errors)
    edit = dict(title=title, all_day=all_day)
    if all_day:
        if day:
            edit['start'] = day.isoformat()
            if day == date.max:
                errors['start'] = ReviewIssue.LAST_DAY
    else:
        start = _time(day, str(form.get('start_time', '')), 'start_time', errors, proposal.get('start'))
        if start:
            edit['start'] = start.isoformat()
    if proposal.get('temporal_kind') == 'deadline' and ('due_time' in form or 'due_end' in form):
        due = str(form.get('due_time', ''))
        if 'due_end' in form:
            if due or form['due_end'] != 'true':
                errors['due_time'] = ReviewIssue.END_OF_DAY
            due = '24:00'
        elif due:
            _time(day, due, 'due_time', errors, proposal.get('due_at'))
        edit['due_time'] = due
    if not fixed and ('end' in form or 'end_time' in form):
        end_date = str(form.get('end', ''))
        end_time = str(form.get('end_time', '')) if not all_day else ''
        if not end_date and not end_time:
            edit['end'] = None
        else:
            last = _day(end_date, 'end', errors)
            if all_day:
                if last and day:
                    if last < day or last == date.max:
                        errors['end'] = ReviewIssue.END_DAY
                    else:
                        edit['end'] = (last + timedelta(days=1)).isoformat()
            else:
                end = _time(last, end_time, 'end_time', errors, proposal.get('end'))
                if start and end:
                    # A still-unchanged inferred end follows a moved start.
                    if proposal.get('default_duration') and end.isoformat() == proposal.get('end'):
                        pass
                    elif end.astimezone(timezone.utc) <= start.astimezone(timezone.utc):
                        errors['end_time'] = ReviewIssue.END_TIME
                    else:
                        edit['end'] = end.isoformat()
    return ({} if errors else edit), errors
