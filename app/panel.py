"""Polish presentation helpers for the server-rendered parent panel."""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta, timezone
import re
from urllib.parse import quote, urlencode

from .runtime_contract import ends_day
from .activity_view import METRICS, PERIODS
from .agenda_view import decision_target
from .core import WARSAW, as_datetime, digest

MONTHS = ('stycznia', 'lutego', 'marca', 'kwietnia', 'maja', 'czerwca',
          'lipca', 'sierpnia', 'września', 'października', 'listopada', 'grudnia')
WEEKDAYS = ('Poniedziałek', 'Wtorek', 'Środa', 'Czwartek', 'Piątek', 'Sobota', 'Niedziela')
DELIVERIES: dict[str, str] = {
    'confirmed': 'W kalendarzu', 'cancelled': 'Odwołano w kalendarzu',
    'review': 'Do sprawdzenia', 'offer': 'Jeden z terminów do wyboru',
    'paused': 'Zapis wstrzymany', 'pending': 'Czeka na zapis', 'ignored': 'Pominięto',
    'conflict': 'Konflikt zapisu', 'unknown': 'Wynik zapisu nieznany', 'error': 'Błąd zapisu',
    'missing': 'Brak aktualnego powiązania', 'unconfirmed': 'Brak potwierdzenia zapisu',
}
DECISIONS = {
    'edit': 'zachowano edycję', 'approve': 'zatwierdzono', 'select': 'wybrano termin',
    'reject': 'odrzucono', 'ignore': 'odrzucono', 'reject_group': 'odrzucono całą ofertę',
    'not_selected': 'wybrano inny termin', 'confirm_cancel': 'potwierdzono odwołanie',
}
RESULT_LABELS = {
    'ok': 'Pełny sukces', 'failed': 'Błąd', 'interrupted': 'Przerwano',
    'running': 'W toku', 'partial': 'Częściowo wykonano', 'paused': 'Zapisy wstrzymane',
    'dry_run': 'Próba bez zapisu', 'idle': 'Jeszcze nie wykonano',
}
KINDS = {'message': 'Wiadomość', 'announcement': 'Ogłoszenie', 'school_event': 'Terminarz',
         'substitution': 'Zastępstwo', 'missing': 'Niedostępny materiał'}
PERIOD_LABELS = {'24h': '24 godziny', '7d': '7 dni', '30d': '30 dni', 'all': 'Cała dostępna historia'}
METRIC_LABELS = {
    'attempts': 'Wszystkie próby', 'ok': 'Udane', 'failed': 'Błędy', 'interrupted': 'Przerwane',
    'running': 'W toku', 'partial': 'Częściowe', 'paused': 'Wstrzymane',
    'message_handled_new': 'Nowe z obsłużoną wersją', 'message_waiting': 'Nowe w oczekiwaniu',
    'create': 'Utworzone', 'update': 'Zmienione', 'cancel': 'Odwołane',
    'external': 'Zmiany poza aplikacją', 'human_decision': 'Decyzje rodzica',
    **{kind + '_' + metric: label + ' · ' + name.lower()
       for kind, label in KINDS.items() if kind != 'missing'
       for metric, name in [('new', 'Nowe'), ('changed', 'Zmienione'), ('processed', 'Przetworzone')]},
}
FACT_LABELS = {**METRIC_LABELS, 'new': 'Pierwszy odczyt', 'changed': 'Nowa wersja',
               'supports': 'Powiązanie z terminem', 'processed': 'Przetworzono',
               'create': 'Utworzono wpis', 'update': 'Zmieniono wpis', 'cancel': 'Odwołano wpis',
               'external': 'Zmiana poza aplikacją', 'human_decision': 'Decyzja rodzica'}
TRIGGERS = {'timer': 'Z harmonogramu', 'manual': 'Ręcznie', 'unknown': 'Sposób uruchomienia nieznany'}
REASONS = {
    'Invalid or ambiguous event date; manual correction required.': 'Uzupełnij datę i sprawdź godziny.',
    'Source quote is missing or does not match the message text.': 'Brakuje zgodnego cytatu. Sprawdź treść źródła.',
    'Cancellation requires manual review; no automatic deletion.': 'Potwierdź odwołanie, aby usunąć wpis.',
    'Another school event starts at the same time; confirm duplicate, overlap, or update.':
        'Inny termin zaczyna się o tej samej porze. Sprawdź, czy to dwa różne wydarzenia.',
    'Choose one alternative from the complete offer group.': 'Wybierz jeden z dostępnych terminów.',
    'Date or meaning needs confirmation.': 'Sprawdź datę i treść propozycji.',
    'Extra activity or unclassified participation requires confirmation.': 'Potwierdź udział w zajęciach.',
    'Past date: no calendar write.': 'Termin już minął.',
    'Preference evidence does not authorize this action; human review required.':
        'Dotychczasowe wybory nie wystarczą, żeby potwierdzić udział.',
    'Existing human intent or external Calendar edit requires approval.':
        'Sprawdź zmianę ze względu na wcześniejszą decyzję lub edycję w kalendarzu.',
    'Potential existing duplicate requires review.': 'Sprawdź, czy taki wpis już istnieje.',
    'Observed holiday window cannot shorten the existing Calendar interval automatically.':
        'Krótszy okres wolny wymaga potwierdzenia.',
    'Supporting current source text is unavailable.': 'Brak aktualnej treści źródła.',
    'An exact owned Calendar target is required.': 'Nie udało się jednoznacznie ustalić wpisu w kalendarzu.',
    'Calendar conflict requires manual review.': 'Sprawdź różnice wobec wpisu w kalendarzu.',
    'description_policy_changed':
        'Zmieniła się dostępność opisu. Sprawdź ponownie, które pola zmienią się w kalendarzu.',
    'queued_description_conflict':
        'Wstrzymano wcześniejszą zmianę, aby chronić opis w kalendarzu. Sprawdź propozycję ponownie.',
    'manual_edit_conflict': 'Wpis zmieniono w kalendarzu. Sprawdź tę zmianę przed potwierdzeniem.',
    'Prior write must be reconciled before this change can be approved.':
        'Przed zatwierdzeniem zmiany trzeba ustalić wynik poprzedniego zapisu.',
    'Prior unknown write reconciled; confirm this newer source correction.':
        'Potwierdzono wcześniejszy zapis. Sprawdź nową poprawkę ze źródła.',
    'Another alternative was chosen.': 'Wybrano inny termin.',
    'Entire offer rejected by the user.': 'Odrzucono całą ofertę.',
    'Target event is not owned by this application.': 'Nie można potwierdzić, że wpis należy do aplikacji.',
    'Source content retention expired; explicit review required.': 'Minął okres przechowywania treści.',
    'This message offers an optional activity or requires sign-up; participation must be confirmed.':
        'Udział wymaga potwierdzenia lub osobnego zapisu.',
    'This source already has an event; confirm whether this is a new date or an update.':
        'To źródło ma już wpis. Sprawdź, czy podano nowy termin.',
}


def reason_label(reason):
    # Translate only known application annotations. Keep the recorded explanation verbatim.
    value = re.sub(r'^Automatic acceptance from [0-9]+ independent future human choices\. ', '', reason)
    for annotation, label in REASONS.items():
        if value == annotation:
            return label
        if value.startswith(annotation + ' '):
            return label + ' ' + value[len(annotation) + 1:]
    return value


def link(path, identity=None, *, anchor=None, **params):
    if identity is not None:
        path += '/' + quote(str(identity), safe='')
    query = urlencode({k: v for k, v in params.items() if v is not None})
    return path + ('?' + query if query else '') + ('#' + quote(anchor, safe='') if anchor else '')


def row_id(identity):
    return 'row-' + digest(identity)[:24]


def review_url(view, aid, size):
    target = decision_target(view, aid, size)
    if target:
        return link('/review', offset=target[0], anchor=target[1])
    return None


def display_title(value, due_at=None):
    title = str(value or '').strip()
    if due_at:
        due = local(due_at)
        if due:
            title = title.removesuffix(due.strftime(' — do %H:%M')).removesuffix(' — do końca dnia').rstrip()
    return re.sub(r'^(?:\[(?:Librus|Szkoła)\]\s*)+', '', title) or 'Termin do ustalenia'


def day_heading(day, now):
    local = date.fromisoformat(day)
    delta = (local - now.astimezone(WARSAW).date()).days
    return dict(number=local.day, month=MONTHS[local.month - 1], year=local.year,
                weekday=WEEKDAYS[local.weekday()], relative={0: 'Dziś', 1: 'Jutro', -1: 'Wczoraj'}.get(delta))


def local(value):
    try:
        return as_datetime(value)
    except (TypeError, ValueError, OverflowError):
        return None


def short_success_time(live, attempt, now):
    """Keep the date visible for older results and during incidents."""
    success = local(live['last_ok'])
    return (success is not None and success.date() == now.astimezone(WARSAW).date()
            and not live['warnings'] and (not attempt or attempt['result'] == 'ok'))


def wall_time(value):
    # Midnight must be explicit, including in digests and corrections.
    if isinstance(value, str) and len(value.strip()) == 10:
        return 'Brak godziny'
    when = local(value)
    if not when:
        return 'Brak godziny'
    stamp = when.strftime('%H:%M')
    if when.replace(fold=0).utcoffset() != when.replace(fold=1).utcoffset():
        stamp += ' ' + when.tzname()
    return stamp


def when_label(item, full=True):
    start, end = local(item.get('start')), local(item.get('end'))
    due = local(item.get('due_at'))
    if not start:
        return 'Brak daty rozpoczęcia'
    day = start.strftime('%d.%m.%Y')
    prefix = day + ', ' if full else ''
    if due:
        if ends_day(start.date(), due):
            return prefix + 'do końca dnia'
        return prefix + 'do ' + wall_time(item['due_at'])
    if item.get('all_day'):
        if end and (end.date() - start.date()).days > 1:
            return day + ' – ' + (end.date() - timedelta(days=1)).strftime('%d.%m.%Y') + ' włącznie'
        return prefix + 'cały dzień'
    text = prefix + wall_time(item['start'])
    if end:
        text += ' – ' + (end.strftime('%d.%m.%Y, ') if end.date() != start.date() else '') + wall_time(item['end'])
    return text


def activity_window(query, now):
    if any(len(query.getlist(key)) > 1 for key in ('at', 'period', 'metric', 'run_id')):
        raise ValueError()
    period, metric, run_id = query.get('period', '24h'), query.get('metric'), query.get('run_id')
    if (period not in PERIODS or metric is not None and metric not in METRICS
            or run_id is not None and not re.fullmatch('[a-zA-Z0-9_-]{1,128}', run_id)):
        raise ValueError()
    at = datetime.fromisoformat(query['at'].replace('Z', '+00:00')) if 'at' in query else now
    if at.tzinfo is None or at.astimezone(timezone.utc) > now.astimezone(timezone.utc) or at.year < 1970:
        raise ValueError()
    return dict(at=at, period=period, metric=metric, run_id=run_id)


def delivery(case):
    label = DELIVERIES.get(case.get('delivery'), DELIVERIES['unconfirmed'])
    if case.get('delivery') == 'review':
        return {'cancel': 'Odwołanie do potwierdzenia', 'update': 'Zmiana do sprawdzenia'}.get(case.get('kind'), label)
    return label


def fact_link(view, fact):
    subject = fact['subject']
    if fact['source_kind'] in KINDS:
        source = view['source_by_id'].get(subject)
        if source:
            return link('/sources', subject, anchor='detail'), source.get('title') or KINDS[source['kind']]
    if fact['source_kind'] == 'group':
        group = next((g for g in view['groups'] if g['id'] == subject), None)
        if group:
            return link('/messages', group['message_id'], anchor='detail'), 'Oferta z terminami'
    aid = view['by_event'].get(subject) or view['by_proposal'].get(subject)
    if aid and aid in view['by_action']:
        return link('/actions', aid, anchor='detail'), display_title(view['by_action'][aid]['title'])
    return None


def timeline_slots(data):
    """Equal elapsed-time bins. A blank means no recorded attempt, not a timer failure."""
    start = datetime.fromisoformat(data['start'])
    step = (datetime.fromisoformat(data['at']) - start) / 24
    slots = [dict(begin=(start + step * index).isoformat(), end=(start + step * (index + 1)).isoformat(),
                  count=0, latest=None, problem=None, selected=False) for index in range(24)]
    selected = (data.get('selected_run') or {}).get('id')
    for run in data['runs']:
        elapsed = datetime.fromisoformat(run['started_at']) - start
        # Like the counters, each interval is open on the left and closed on the right.
        slot = slots[max(0, (elapsed - timedelta(microseconds=1)) // step)]
        slot['count'] += 1
        slot['latest'] = slot['latest'] or run
        # Runs are newest first. Keep the two destinations in the very same bin.
        if run['result'] in ('failed', 'interrupted', 'partial') and not slot['problem']:
            slot['problem'] = run
        if run['id'] == selected:
            slot['selected'] = True
    return slots


def reminder_labels(settings):
    if not isinstance(settings, dict):
        return []
    default = settings.get('useDefault', settings.get('use_default'))
    overrides = settings.get('overrides', [])
    if type(default) is not bool or not isinstance(overrides, list):
        return []
    if default:
        return ['Domyślne ustawienia kalendarza']
    alerts = []
    for entry in overrides:
        if not isinstance(entry, dict):
            return []
        method = {'email': 'E-mail', 'popup': 'Powiadomienie'}.get(str(entry.get('method')))
        minutes = entry.get('minutes')
        if not method or type(minutes) is not int or minutes < 0:
            return []
        if not minutes:
            alerts.append(f'{method} w chwili rozpoczęcia')
        elif minutes % 1440 == 0:
            days = minutes // 1440
            unit = 'dzień' if days == 1 else 'dni'
            alerts.append(f'{method} {days} {unit} przed rozpoczęciem')
        elif minutes % 60 == 0:
            alerts.append(f'{method} {minutes // 60} godz. przed rozpoczęciem')
        else:
            alerts.append(f'{method} {minutes} min przed rozpoczęciem')
    return alerts or ['Wyłączone']


def prepare_agenda(view, page_size):
    closed_offers = {g['id'] for g in view['groups'] if g['status'] in ('selected', 'rejected')}
    selected_reviews = {card['case']['id'] for card in view['decisions'] if card.get('selected_for_offer')}
    for group in view['groups']:
        group['selected_rejected'] = any(
            member['id'] == group['selected_proposal_id'] and member.get('user_rejected')
            for member in group['members'])
    cases = view['by_action'].values()
    repeats = Counter((c['title'], c['start']) for c in cases)
    for case in cases:
        case['decision_url'] = review_url(view, case['id'], page_size)
        case['closed_offer'] = case.get('group_id') in closed_offers
        case['selected_review'] = case['id'] in selected_reviews
        case['source_hint'] = ''
        case['reminder_labels'] = reminder_labels((case.get('current') or {}).get('reminders'))
        if repeats[case['title'], case['start']] > 1:
            case['source_hint'] = next((s['title'] for s in case['sources']
                                        if s['version_matches'] and s.get('title')), '')
    for source in view['sources']:
        source['cases'] = [view['by_action'][aid] for aid in source['action_ids']]
        source['decisions'] = list(dict.fromkeys(c['decision_url'] for c in source['cases'] if c['decision_url']))
        if source.get('deleted'):
            outcome = 'Usunięto u źródła'
        elif source.get('retained'):
            outcome = 'Treść wygasła'
        elif source['status'] == 'fetch_failed':
            outcome = 'Nie udało się pobrać wiadomości'
        elif source['status'] in ('failed', 'analysis_failed'):
            outcome = 'Analiza niepełna'
        elif source['status'] in ('pending', 'fetch_pending', 'analysis_pending'):
            outcome = 'Czeka na analizę'
        elif source['decisions']:
            outcome = 'Do sprawdzenia'
        elif source['kind'] != 'message' and source.get('outcome') in ('linked', 'enriched', 'added'):
            outcome = {'added': 'Dodano', 'linked': 'Powiązano', 'enriched': 'Uzupełniono'}[source['outcome']]
        elif any(c['delivery'] == 'missing' for c in source['cases']):
            outcome = 'Brak aktualnego powiązania'
        elif source['cases'] and all(c['delivery'] == 'ignored' for c in source['cases']):
            outcome = 'Pominięto'
        elif source['cases']:
            outcome = 'Rozpoznano termin'
        elif source.get('outcome') == 'review':
            outcome = 'Niejasność bez aktywnej decyzji'
        elif source.get('outcome') == 'ignored':
            outcome = 'Pominięto'
        elif source.get('analyzed_at') or source['status'] == 'analyzed':
            outcome = 'Przetworzono bez działania'
        else:
            outcome = 'Brak wyniku analizy'
        source['result'] = outcome


def source_page(view, *, messages, kind, offset, source_id, from_action):
    selected = view['source_by_id'].get(source_id)
    if selected and selected['kind'] != 'message':
        messages = False
    if selected and kind and selected['kind'] != kind:
        kind = None
    base = '/messages' if messages else '/sources'
    items = view['messages'] if messages else [s for s in view['sources'] if not kind or s['kind'] == kind]
    if selected and selected not in items[offset:offset + 50]:
        offset = next((i // 50 * 50 for i, item in enumerate(items) if item['id'] == source_id), 0)
    rows = items[offset:offset + 50]
    for source in rows:
        key = source['upstream_id'] if messages else source['id']
        source['url'] = link(base, key, kind=kind, offset=offset, anchor='detail')
    back = link(base, kind=kind, offset=offset, anchor=row_id(source_id) if selected else 'directory')
    parent = view['by_action'].get(from_action) if selected and from_action in selected['action_ids'] else None
    return dict(section=base[1:], selected_source=selected, source_items=rows,
                source_kind=kind, source_offset=offset, source_total=len(items), back=back,
                previous=link(base, kind=kind, offset=max(0, offset-50), anchor='directory') if offset else None,
                following=link(base, kind=kind, offset=offset+50, anchor='directory') if offset+50 < len(items) else None,
                parent=parent, source_groups=[g for g in view['groups']
                                             if selected and view['by_message'].get(g['message_id']) == source_id])


# Evaluation is deliberately a separate view model, not an agenda or a source of approvals.
EVAL_STATES = {'expired':'Dane wygasły', 'ready':'Czeka', 'starting':'Przygotowanie', 'running':'W toku', 'complete':'Zakończono',
               'interrupted':'Przerwano', 'uncertain':'Nieznany skutek wysłania', 'failed':'Zatrzymano'}
EVAL_WORDS = {
    'missing':'Brak wpisu', 'extra':'Dodatkowy wpis', 'duplicate':'Duplikat',
    'wrong_time':'Inna godzina', 'wrong_date':'Inny dzień', 'wrong_title':'Inny tytuł',
    'wrong_source':'Inne źródło', 'wrong_version':'Inna wersja', 'wrong_updates':'Inny przebieg zmian',
    'cancellation':'Różnica w odwołaniu', 'late':'Opóźnienie', 'correct':'Zgodne z oceną',
    'unknown':'Nie można ustalić', 'outside_window':'Poza zakresem', 'not_adjudicated':'Bez oceny',
    'incomplete':'Niepełny przebieg', 'missing_evidence':'Brak dowodu', 'ambiguous':'Niejednoznaczne powiązanie',
    'insufficient_evidence':'Za mało dowodów', 'origin_not_observed':'Brak obserwacji źródła',
    'no_reference':'Brak odniesienia', 'unread':'Nieodczytana wiadomość',
    'evaluation_interrupted':'Przerwano przez operatora', 'evaluation_step_failed':'Nie udało się dokończyć kroku',
    'school_event':'Terminarz', 'substitution':'Zastępstwa', 'reference_missing':'Brak potwierdzonego zrzutu odniesienia',
    'first_observed_later':'Treść potwierdzono później niż datę publikacji', 'not_applied':'Nie zastosowano',
    'uncertain_order':'Niejednoznaczna kolejność decyzji', 'changed_after_end':'Późniejsza zmiana bez wcześniejszego stanu',
    'dataset_expired':'Zakończył się rok szkolny. Treści usunięto zgodnie z retencją.',
    'unknown_message_date':'Brak daty wysłania', 'body_unavailable':'Nie można potwierdzić treści',
    'unknown_publication':'Brak daty publikacji. Nie można potwierdzić wcześniejszej dostępności',
    'archive_gap':'Przerwa archiwizacji', 'all':'Wszystkie źródła', 'learner_unverified':'Nie potwierdzono ucznia',
    'unread_risk':'Odczyt mógłby zmienić status wiadomości',
    'next_tick_outside_window':'Pierwsza synchronizacja po obserwacji wypada poza zakresem',
    'source_unavailable':'Przed decyzją symulacja nie znała tej wersji źródła',
    'message':'Wiadomości', 'announcement':'Ogłoszenia', 'event':'Wydarzenia', 'homework':'Zadania',
    'create':'Utworzono', 'update':'Zmieniono', 'cancel':'Odwołano', 'delete':'Usunięto',
    'pending':'Dodaj', 'ignored':'Pomiń', 'review':'Poproś o decyzję', 'approve':'Akceptacja',
    'ignore':'Odrzucenie', 'reject':'Odrzucenie', 'confirm_cancel':'Potwierdzenie odwołania',
    'select':'Wybór terminu', 'applied':'Zastosowano', 'already_applied':'Już zastosowano',
    'matched':'Dopasowano', 'missing_revision':'Brak wersji historycznej', 'abstention':'Brak prognozy',
    'provider':'Publikacja', 'observation':'Pierwsza potwierdzona obserwacja', 'end_of_day':'Koniec dnia',
    'evaluation_worker_stopped':'Praca przerwana przed zakończeniem',
    'evaluation_dispatch_unresolved':'Brak potwierdzenia odpowiedzi. Nie powtarzaj zapytania.',
    'evaluation_launch_interrupted':'Przerwa podczas uruchamiania',
    'no_comparable_path':'Brak porównywalnej historii zmian', 'missing_origin':'Brak potwierdzonego pochodzenia',
    'conflict':'Konflikt z wyborem', 'edit_unavailable':'Nie można potwierdzić pełnej korekty',
    'planner_insufficient_quota':'Dostawca wskazał brak środków lub przekroczenie limitu',
    'planner_credit_balance_exhausted':'Wyczerpały się przedpłacone środki organizacji',
    'planner_organization_usage_limit_exceeded':'Osiągnięto limit użycia przydzielony organizacji przez OpenAI',
    'planner_organization_spend_limit_exceeded':'Osiągnięto limit wydatków organizacji',
    'planner_project_spend_limit_exceeded':'Osiągnięto limit wydatków projektu',
    'planner_api_key_spend_limit_exceeded':'Osiągnięto limit wydatków klucza API',
    'planner_billing_hard_limit_reached':'Osiągnięto limit wydatków u dostawcy',
    'planner_rate_limit_exceeded':'Dostawca ograniczył częstotliwość żądań',
    'planner_http_429':'Dostawca odrzucił żądanie (429), bez dokładnej przyczyny',
    'planner_http_401':'Dostawca odmówił uwierzytelnienia',
    'planner_http_403':'Brak uprawnień u dostawcy',
    'planner_timeout':'Przekroczono czas oczekiwania na odpowiedź',
    'planner_unavailable':'Połączenie z dostawcą nie powiodło się',
    'planner_response_invalid':'Odpowiedź nie spełnia wymagań',
    'planner_egress_unapproved':'Brak aktualnego potwierdzenia uprawnień',
    'planner_incomplete':'Odpowiedź niepełna', 'planner_model_mismatch':'Inny model niż zatwierdzony',
    'planner_refused':'Model odmówił odpowiedzi', 'missing_snapshot':'Brak potwierdzonego stanu wpisu',
    'missing_change_snapshot':'Potwierdzono operację, ale brakuje jej stanu kalendarza',
    'regression':'Nowy błąd', 'binding_violation':'Naruszenie decyzji', 'token_target':'Brak potwierdzenia 60%',
    'missing_variant':'Brak A lub B', 'lost_coverage':'Spadek pokrycia', 'different_dataset':'Różne dane',
    'more_interventions':'Więcej próśb o decyzję', 'omission':'Pominięta decyzja',
}


def latest_dev_denial(store):
    # This is the ordinary DEV planner, not a series, preview or provider response.
    from .responses_planner import PROVIDER_DENIALS
    with store.lock:
        row = store.db.execute('''SELECT status,created_at,
              CASE WHEN json_valid(metadata) THEN json_extract(metadata,'$.provider_denial') END
            FROM agenda_plans WHERE status IN ('failed','applied')
            ORDER BY created_at DESC,rowid DESC LIMIT 1''').fetchone()
    if row and row[0] == 'failed' and row[2] in PROVIDER_DENIALS:
        return dict(stamp=row[1], code=row[2])
    return None


class EvaluationPanel:
    def __init__(self, instance, workspace):
        self.instance = instance
        self.workspace = workspace

    def available(self):
        from .config import ConfigurationError
        from .evaluation_profiles import live_binding
        import sqlite3
        try:
            live_binding(self.instance)
        except (ConfigurationError, ValueError, OSError, sqlite3.Error):
            return False
        return True

    def list(self):
        from .evaluation_series import list_series
        return list_series(self.workspace)

    def report(self, run_id):
        from .evaluation_report import private_report
        return private_report(self.workspace, run_id)


def evaluation_hours(report, day):
    """Expand only one selected local day. Key the repeated 02:00 by UTC, never its label."""
    from .evaluation_state import hour_ticks
    start = datetime.fromisoformat(day).replace(tzinfo=WARSAW)
    rows = {int(t.timestamp()):dict(time=t.strftime('%H:%M %Z'),utc=t.astimezone(timezone.utc).isoformat(),
                                   variants={},sources={}) for t in hour_ticks(start,start+timedelta(days=1))}
    versions = {(v['source']['id'],v['version']):v for v in report['manifest']['versions']}
    def step(stamp):
        instant = int(datetime.fromisoformat(stamp).timestamp())
        return instant - instant%3600
    for name, result in report['results'].items():
        for row in rows.values():
            row['variants'][name] = dict(hour=None,changes=[],decisions=[])
        for hour in result.get('history', []):
            row = rows.get(step(hour['instant']))
            if not row:
                continue
            row['variants'][name]['hour'] = hour
            for observation in hour.get('observations', []):
                key = observation['id'],observation['version']
                if key in versions:
                    row['sources'][key] = versions[key]
        for event in result['events']:
            for change in event.get('changes',[]):
                row = rows.get(step(change['at']))
                if row:
                    row['variants'][name]['changes'].append(change)
        for choice in result['decisions']:
            row = rows.get(step(choice['stamp']))
            if row:
                row['variants'][name]['decisions'].append(choice)
    return list(rows.values())


class EvaluationFilterError(ValueError):
    pass


def _gap_time(value):
    when = local(value)
    if not when:
        return 'nieznanej daty'
    if len(value) == 10:
        return when.strftime('%d.%m.%Y')
    stamp = when.strftime('%d.%m.%Y, %H:%M:%S')
    if when.microsecond:
        stamp += f'.{when.microsecond:06d}'.rstrip('0')
    return stamp + ' ' + when.tzname()


def evaluation_view(access, run_id=None, case_id=None, selected='all', day=None):
    from .evaluation_compare import Labels
    from .evaluation_state import identifier
    base = dict(states=EVAL_STATES, words=EVAL_WORDS, selected=selected, detail=None, report=None,
                gap_time=_gap_time)
    if run_id is None:
        return dict(base, series=access.list())
    identifier(run_id, 32)
    report = access.report(run_id)
    profiles = report['progress']['profiles']
    filters = {'all':'Wszystkie', 'different':'Różnice', 'pending':'Do oceny', 'unavailable':'Brak danych'}
    filters.update({v:'Różnice: '+v for v in profiles})
    if selected not in filters:
        raise EvaluationFilterError('evaluation_filter_invalid')
    if day is not None:
        try:
            if date.fromisoformat(day).isoformat()!=day or not report['progress']['start']<=day<report['progress']['end']:
                raise ValueError()
        except ValueError:
            raise EvaluationFilterError('evaluation_filter_invalid') from None
        if report['progress']['status'] != 'expired' and not case_id:
            base.update(inspection_day=day,hour_rows=evaluation_hours(report,day))
    root = '/evaluation/' + run_id
    cases = []
    for case in report['cases']:
        findings = case['findings']
        case['different'] = [v for v in profiles if case['verified'].get(v) or
                             findings.get(v, {}).get('differences') or
                             (findings.get(v, {}).get('delay_seconds') or 0) > 0]
        case['unavailable'] = any(f.get('unavailable') for f in findings.values())
        case['path'] = root + '/cases/' + case['id']
        case['href'] = link(case['path'], filter=selected)
        if case_id == case['id']:
            base.update(detail=case, back=link(root, filter=selected, anchor='case-'+case_id),
                        label_url=link(case['path']+'/label', filter=selected),
                        ratings=Labels(access.workspace).history(case_id))
        if (selected == 'all' or selected in case['different'] or selected == 'different' and case['different']
                or selected == 'pending' and not case['label'] or selected == 'unavailable' and case['unavailable']):
            cases.append(case)
    if case_id is not None and not base['detail']:
        raise ValueError('evaluation_case_missing')
    if case_id is not None and not any(c['id']==case_id for c in cases):
        # Rating can remove the current item from a filter, notably “Do oceny”.
        visible = {c['id'] for c in cases}
        position = next(i for i,c in enumerate(report['cases']) if c['id']==case_id)
        following = (c['id'] for c in report['cases'][position+1:] if c['id'] in visible)
        target = next(following, cases[-1]['id'] if cases else None)
        base['back'] = link(root, filter=selected, anchor=('case-'+target if target else 'comparisons'))
    base.update(report=report, root=root, filters=filters, cases=cases, progress=report['progress'],
                last_day=(date.fromisoformat(report['progress']['end']) - timedelta(days=1)).isoformat())
    return base


def expected_rating(case, form):
    choice = form.get('selection')
    if choice == 'none':
        return dict(kind='none')
    if choice in ('unknown', 'outside_window', 'insufficient_evidence'):
        return dict(kind='exclude', reason=choice)
    if choice == 'manual':
        title = str(form.get('title','')).strip()
        if not title or len(title)>240 or form.get('state') not in ('active','cancelled'):
            raise ValueError('evaluation_manual_invalid')
        times = {}
        for key in ('start','end'):
            instant = datetime.strptime(str(form[key]), '%Y-%m-%dT%H:%M')
            aware = instant.replace(tzinfo=WARSAW)
            if aware.utcoffset() != aware.replace(fold=1).utcoffset():
                raise ValueError('evaluation_clock_ambiguous')
            times[key] = aware.isoformat()
        event = dict(title=title, state=form['state'], sources=case['anchor']['sources'], **times)
    else:
        event = case['reference'] if choice == 'PROD' else case['profiles'].get(choice)
    if not event:
        raise ValueError('evaluation_selection_invalid')
    return dict(kind='event', selected=choice, event=event)
