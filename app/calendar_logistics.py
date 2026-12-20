"""Project structured school logistics into a Calendar interval and display."""

from datetime import timedelta, timezone
import re
import unicodedata

from . import core


_TIMES = ('meeting_at', 'departure_at', 'event_start_at', 'end_at', 'return_at')
_PLACES = ('meeting_place', 'departure_place', 'destination')
_PRECISION = {**{k: {'exact', 'approximate'} for k in ('meeting', 'departure', 'event_start')},
              'end': {'exact', 'approximate', 'technical'},
              'return': {'exact', 'approximate', 'unknown'}}
_PARTICIPATION = {'confirmed': 'Udział potwierdzony.',
                  'unconfirmed': 'Udział niepotwierdzony.',
                  'declined': 'Brak udziału.'}
_UNKNOWN_SUFFIX = ' — koniec nieznany'
_DEFAULT_DURATION = 'Czas trwania 60 minut przyjęty automatycznie (koniec nieznany).'


def _instant(value):
    return value.astimezone(timezone.utc)


def _read_facts(facts):
    if not isinstance(facts, dict):
        raise ValueError('Calendar logistics must be an object.')

    safe = {}
    for key in _PLACES:
        value = facts.get(key)
        if value is not None and not isinstance(value, str):
            raise ValueError('A Calendar logistics label must be text.')
        if value:
            safe[key] = ' '.join(value.split())[:300]
    lesson = facts.get('lesson')
    if lesson is not None:
        if not isinstance(lesson, str) or not re.fullmatch(r'[1-9][0-9]*', lesson):
            raise ValueError('A lesson number must be a positive integer.')
        safe['lesson'] = lesson
    participation = facts.get('participation')
    if participation is not None:
        if not isinstance(participation, str) or participation not in _PARTICIPATION:
            raise ValueError('Invalid participation status.')
        safe['participation'] = participation

    for boundary, allowed in _PRECISION.items():
        precision_key = boundary + '_precision'
        precision = facts.get(precision_key)
        if precision is None:
            continue
        if not isinstance(precision, str) or precision not in allowed:
            raise ValueError('Invalid Calendar time precision.')
        safe[precision_key] = precision

    times = {}
    for key in _TIMES:
        if facts.get(key) is None or safe.get(key.removesuffix('_at') + '_precision') in ('unknown', 'technical'):
            continue
        value = facts[key]
        if not isinstance(value, str) or not re.match(r'\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}', value.strip()):
            raise ValueError('Calendar logistics require a dated clock time.')
        times[key] = core.as_datetime(value)
        safe[key] = times[key].isoformat()
        latest_key = key.removesuffix('_at') + '_latest'
        if facts.get(latest_key) is not None:
            latest = core.as_datetime(facts[latest_key])
            if safe.get(key.removesuffix('_at') + '_precision') != 'approximate' or _instant(latest) < _instant(times[key]):
                raise ValueError('Calendar logistics time range is invalid.')
            safe[latest_key] = latest.isoformat()
    return safe, times


def canonical_facts(facts):
    """Use one representation for prepared intervals and claim-time comparisons."""
    return _read_facts(facts)[0]


def project(proposal, facts=None):
    """Return a new proposal. Invalid time claims require caller-side review."""
    result = dict(proposal)
    if proposal.get('kind') in ('cancel', 'ignore'):
        return result
    if facts is None:
        facts = proposal.get('calendar_facts')
    if facts is None:
        return result

    safe, times = _read_facts(facts)
    result['calendar_facts'] = safe
    if (proposal.get('all_day') or proposal.get('temporal_kind', 'event') != 'event'
            or proposal.get('user_approved') or proposal.get('user_edited') or proposal.get('school_cancelled')):
        return result

    starts = [times[key] for key in ('meeting_at', 'departure_at', 'event_start_at') if key in times]
    if any(_instant(second) < _instant(first) for first, second in zip(starts, starts[1:])):
        raise ValueError('Calendar logistics milestones are out of order.')
    start = starts[0] if starts else core.as_datetime(proposal['start'])
    latest = _instant(starts[-1] if starts else start)
    end = times.get('end_at')
    if end is None and proposal.get('end') and not proposal.get('default_duration') and safe.get('end_precision') != 'technical':
        end = core.as_datetime(proposal['end'])
    if end and _instant(end) < latest:
        raise ValueError('Calendar logistics end before a known milestone.')
    if 'return_at' in times:
        if end and _instant(times['return_at']) < _instant(end):
            raise ValueError('Calendar return precedes the end of the event.')
        end = times['return_at']

    technical = end is None
    if technical:
        end = (_instant(start) + timedelta(hours=1)).astimezone(core.WARSAW)
    if _instant(end) <= _instant(start) or _instant(end) < latest:
        raise ValueError('Calendar interval ends before a known logistics milestone.')
    return dict(result, start=start.isoformat(), end=end.isoformat(), default_duration=technical)


def _when(value, day):
    when = core.as_datetime(value)
    label = when.strftime('%H:%M' if when.date().isoformat() == day else '%d.%m.%Y %H:%M')
    if when.replace(fold=0).utcoffset() != when.replace(fold=1).utcoffset():
        label += when.strftime(' (%z)')
    return label


def _render_lesson(number, title, description):
    if not number:
        return description, []
    number_pattern = re.escape(number)
    if not re.search(rf'\b{number_pattern}\. lekcja\b', description, re.IGNORECASE):
        annotation = rf'\b(?:(?:nr\.?|numer) lekcji|lekcja)[ \t]*:[ \t]*{number_pattern}\b'
        description = re.sub(annotation, f'{number}. lekcja', description, count=1, flags=re.IGNORECASE)
    already_named = rf'\b(?:{number_pattern}\.?\s+lekcj[aęie]|lekcja\s+{number_pattern})\b'
    if re.search(already_named, title + '\n' + description, re.IGNORECASE):
        return description, []
    return description, [f'{number}. lekcja']


def render(proposal):
    """Return the title and description before Calendar branding and footer."""
    title = core.librus_title(proposal['title'], limit=None).removeprefix('[Librus] ')
    description = proposal['description'].strip()
    if proposal.get('kind') in ('cancel', 'ignore'):
        return title, description

    withdrawn = proposal.get('school_cancelled')
    if withdrawn:
        title = re.sub(r'\[odwołane\]\s*', '', title, count=1, flags=re.IGNORECASE).strip()
    if proposal.get('agenda_plan_id') and not proposal.get('title_edited', proposal.get('user_edited')):
        # Model-supplied icons and status labels carry more specific categories.
        if not withdrawn and proposal.get('optional') and '[opcjonalne]' not in title.casefold():
            title = '[Opcjonalne] ' + title
        label = re.sub(r'^(?:\[[^\[\]]+\]\s*)+', '', title)
        if label and unicodedata.category(label[0]) != 'So':
            icon = {'deadline': '📝', 'reminder': '🎒', 'event': '📅'}[proposal.get('temporal_kind', 'event')]
            title = icon + ' ' + title
    if withdrawn:
        title = '[ODWOŁANE] ' + title

    facts = proposal.get('calendar_facts') or {}
    description, lesson = _render_lesson(facts.get('lesson'), title, description)
    if proposal.get('temporal_kind', 'event') != 'event':
        return title, '\n\n'.join(text for text in (description, *lesson) if text)
    day = str(proposal.get('start') or '')[:10]
    lines = []
    for label, estimate, time_key, place_key in (
        ('Zbiórka' if facts.get('meeting_place') else 'Przybycie', facts.get('meeting_precision') == 'approximate', 'meeting_at', 'meeting_place'),
        ('Wyjazd', facts.get('departure_precision') == 'approximate', 'departure_at', 'departure_place'),
        ('Początek wydarzenia', facts.get('event_start_precision') == 'approximate', 'event_start_at', None),
        ('Koniec', facts.get('end_precision') == 'approximate', 'end_at', None),
        ('Powrót', facts.get('return_precision') == 'approximate', 'return_at', None),
    ):
        at, place = facts.get(time_key), facts.get(place_key)
        if at or place:
            when = ' około ' if estimate else ' o '
            latest = facts.get(time_key.removesuffix('_at') + '_latest')
            display = _when(at, day) + ('–' + _when(latest, day) if latest else '') if at else ''
            lines.append(label + (when + display if at else '') + (' · ' + place if place else ''))
    if facts.get('destination'):
        lines.append('Miejsce docelowe · ' + facts['destination'])
    if facts.get('return_precision') == 'unknown':
        lines.append('Godzina powrotu nieznana.')
    if facts.get('participation'):
        lines.append(_PARTICIPATION[facts['participation']])
    lines.extend(lesson)

    if not withdrawn and proposal.get('default_duration') and not proposal.get('all_day'):
        if not proposal.get('agenda_plan_id') and not proposal.get('title_edited', proposal.get('user_edited')):
            if title.casefold().endswith(_UNKNOWN_SUFFIX):
                title = title[:-len(_UNKNOWN_SUFFIX)]
            title = title[:241 - len(_UNKNOWN_SUFFIX)].rstrip() + _UNKNOWN_SUFFIX
        lines.append(_DEFAULT_DURATION)
    existing = description.splitlines()
    extra = '\n'.join(line for line in lines if line not in existing)
    return title, '\n\n'.join(text for text in (description, extra) if text)
