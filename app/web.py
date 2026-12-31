"""Small private inbox. Only the local Tailscale reverse proxy is trusted."""
from __future__ import annotations
import base64
import hashlib
import hmac
import os
import secrets
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
from dataclasses import replace
from urllib.parse import urlsplit
from .config import AppConfig, ConfigurationError, load_config
from .core import deadline_datetime, without_deadline_title_label
from .dev_socket import is_unix_request, unix_serve_authority
from .google_oauth import CALLBACK_PATH, FLOW_LIFETIME, CalendarPanel, GoogleOAuthError
from .runtime_contract import RuntimeFailure
from . import panel
from .agenda_view import read_agenda
from .activity_view import activity_view
from .review_form import PastReview, ReviewIssue, check_revision, form_values, parse_review, revision_for
from .sentrybox import OAUTH_FAILURES

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.routing import APIRoute
from starlette.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

ROOT = Path(__file__).parent
WARSAW = ZoneInfo('Europe/Warsaw')


def agenda_integrity(filename: str = 'agenda.js') -> str:
    data = (ROOT / 'static' / filename).read_bytes()
    return 'sha256-' + base64.b64encode(hashlib.sha256(data).digest()).decode('ascii')

REVIEW_PAGE_SIZE = 100
SOURCE_KINDS = {'message': 'Wiadomości', 'announcement': 'Ogłoszenia',
                'school_event': 'Terminarz', 'substitution': 'Zastępstwa'}
SOURCE_OUTCOMES = {'added': 'Dodano', 'linked': 'Powiązano', 'enriched': 'Uzupełniono',
                   'review': 'Do sprawdzenia', 'ignored': 'Pominięto',
                   'analysis_incomplete': 'Analiza niepełna', 'pending': 'Czeka na analizę',
                   'analyzed': 'Przeanalizowano', 'failed': 'Analiza niepełna',
                   'deleted': 'Usunięto u źródła', 'retained': 'Zachowano decyzję',
                   'ready': 'Podgląd gotowy', 'stale': 'Nieaktualny podgląd', 'activated': 'Aktywowano',
                   'applied': 'W kalendarzu'}


SOURCE_LABELS = {
    'confidence': {'high': 'wysoka', 'medium': 'średnia', 'low': 'niska', 'unknown': 'nieznana'},
    'activity_scope': {'school': 'wydarzenie szkolne', 'extracurricular': 'zajęcia dodatkowe',
                       'unknown': 'nieznany udział'},
    'relation': {'origin': 'Źródło pierwotne', 'added': 'Dodano', 'linked': 'Powiązano',
                 'enriched': 'Uzupełniono', 'retained': 'Zachowano powiązanie',
                 'corroborates_unverified_recipient': 'Potwierdzenie bez uprawnień do zmian; odbiorca niezweryfikowany',
                 'expired_unverified_fact': 'Historyczna informacja bez uprawnień; odbiorca niezweryfikowany',
                 'agenda_plan': 'Wspólny plan agendy',
                 'retains_closed_offer_decision': 'Zachowano wcześniejszą decyzję; nowe źródło nie zatwierdza udziału'},
    'decision': {'approve': 'zatwierdzono', 'approved': 'zatwierdzono',
                 'reject': 'odrzucono', 'rejected': 'odrzucono', 'ignore': 'odrzucono',
                 'ignored': 'odrzucono', 'select': 'wybrano termin', 'selected': 'wybrano termin',
                 'confirm_cancel': 'potwierdzono odwołanie', 'cancelled': 'potwierdzono odwołanie'},
}
SOURCE_FALLBACKS = {'confidence': 'nieznana', 'activity_scope': 'nieznany udział',
                    'relation': 'Powiązanie źródłowe', 'decision': 'zapisana'}


def source_label(value, family):
    fallback = SOURCE_FALLBACKS.get(family, 'Brak danych')
    return SOURCE_LABELS.get(family, {}).get(value, fallback) if isinstance(value, str) else fallback


def source_outcome(source):
    if source.get('current_preview'):
        return 'Podgląd gotowy'
    metadata = source.get('metadata') or {}
    return SOURCE_OUTCOMES.get(source.get('outcome') or metadata.get('outcome') or source.get('status'), 'Brak danych')



def retained_decision(record):
    if not isinstance(record, dict):
        return None
    proposal = record.get('proposal') or record
    if isinstance(proposal, dict):
        for field, label in (('user_rejected', 'odrzucono'), ('user_edited', 'zachowano edycję'),
                             ('user_approved', 'zatwierdzono')):
            if proposal.get(field) is True:
                return label
    return source_label(record.get('decision') or record.get('action'), 'decision')


def calendar_changes(case):
    current, planned = case['current'], case['proposed']
    if not current or not planned or (case['kind'] == 'update' and current['description_blocked']):
        return []
    # Planner-only fields such as participation are not Calendar mutations.
    # Keep historical plan comparisons separate from the active decision.
    after = {} if case['kind'] == 'cancel' else dict(planned)
    if after.get('title') and (after.get('default_duration') or after.get('calendar_facts')):
        from .calendar_logistics import render
        from .core import librus_title
        title, _ = render(after)
        after['title'] = librus_title(title, limit=None if after.get('user_approved') else 241)
        # Compare the same editable description the current event exposes.
        after['description'] = render(dict(after, default_duration=False))[1]
    if current['description_policy'] == 'preserve':
        after['description'] = current['description']
    elif after:
        text = (after.get('description') or '').strip()
        after['description'] = '\n'.join(part for part in (text, current['calendar_note']) if part)
    return preview_changes(current, {key: after.get(key) for key in current})


def preview_changes(previous, planned):
    if not isinstance(previous, dict) or not isinstance(planned, dict):
        return []
    fields = {'title': 'Tytuł', 'start': 'Początek', 'end': 'Koniec', 'due_at': 'Termin',
              'all_day': 'Cały dzień', 'optional': 'Opcjonalne przypomnienie',
              'description': 'Opis', 'activity_scope': 'Udział'}
    def display(key, value):
        if value in (None, ''):
            return 'brak'
        if key in {'start', 'end', 'due_at'}:
            return human_date(value)
        if key in {'all_day', 'optional'}:
            return 'tak' if value is True else 'nie'
        if key == 'activity_scope':
            return source_label(value, 'activity_scope')
        return str(value)
    changes = []
    for key, label in fields.items():
        before, after = previous.get(key), planned.get(key)
        if before != after:
            changes.append(dict(label=label, before=display(key, before), after=display(key, after)))
    return changes


def human_date(value):
    if not value:
        return 'Jeszcze nie wykonano'
    try:
        if len(str(value)) == 10:
            return datetime.fromisoformat(str(value)).strftime('%d.%m.%Y')
        parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        if parsed.tzinfo:
            parsed = parsed.astimezone(WARSAW)
        return parsed.strftime('%d.%m.%Y, ') + panel.wall_time(value)
    except (ValueError, TypeError):
        return str(value)


def deadline_form_time(value):
    try:
        hour = deadline_datetime(value).time()
        return hour.isoformat(timespec='auto' if hour.second or hour.microsecond else 'minutes')
    except ValueError:
        return ''


def event_date(snapshot):
    boundary = snapshot.get('start') or snapshot.get('start_time') or snapshot.get('start_date')
    if isinstance(boundary, dict):
        boundary = boundary.get('dateTime') or boundary.get('date_time') or boundary.get('date')
    return human_date(boundary) if boundary else 'Termin nieznany'


def calendar_probe_status(status):
    """Render only recognized aggregate evidence, including legacy unknowns."""
    labels = {'running': 'W toku', 'ok': 'Dostęp potwierdzony',
              'failed': 'Błąd sprawdzenia', 'interrupted': 'Przerwano'}
    result = status.get('calendar_probe_result')
    attempts = status.get('calendar_probe_attempts')
    recovered = status.get('calendar_probe_recovered')
    return {
        'result': labels.get(result, 'Brak danych') if isinstance(result, str) else 'Brak danych',
        'attempts': str(attempts) if type(attempts) is int and attempts in (1, 2) else 'Brak danych',
        'recovered': ('Tak' if recovered else 'Nie') if type(recovered) is bool else 'Brak danych',
    }


def request_sync():
    subprocess.run(['systemctl', '--user', 'start', '--no-block', 'librus-sync.service'],
                   check=True, timeout=10, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def create_app(store=None, sync_request=None, *, config=None, owner=None, hosts=None,
               allow_local=None, demo_mode=False, now=None, google_integration=None,
               trusted_serve=None, allow_write_resume=True, resume_writes=None, dev_unix_transport=False,
               sentrybox=None, evaluation=None):
    if demo_mode:
        if getattr(store, 'simulation', None):
            raise ConfigurationError('simulation_not_a_public_demo')
        sentrybox = None
        # A demo may never discover a database or call the real synchronization service.
        if store is None or sync_request is None or config is None:
            raise ConfigurationError('demo_requires_injected_store_config_and_sync')
        if not isinstance(config, AppConfig):
            raise ConfigurationError('validated_configuration_required')
        owner = ''
        allow_local = True
        hosts = set(hosts or ('127.0.0.1:8795', 'localhost:8795', 'testserver'))
        if any(urlsplit('http://' + host).hostname not in {'127.0.0.1', 'localhost', '::1', 'testserver'} for host in hosts):
            raise ConfigurationError('demo_requires_loopback_hosts')
    else:
        config = config if config is not None else (store.config if store is not None and hasattr(store, 'config') else load_config())
        config = replace(config, tailscale_owner=config.tailscale_owner if owner is None else owner,
                         allowed_hosts=config.allowed_hosts if hosts is None else tuple(hosts),
                         allow_local=config.allow_local if allow_local is None else allow_local)
        config.require_web()
        owner, hosts, allow_local = config.tailscale_owner, set(config.allowed_hosts), config.allow_local
        if store is None:
            from app.core import AppStore
            store = AppStore(config=config)
        sync_request = sync_request or request_sync
    if allow_local:
        hosts.update({'127.0.0.1:8795', 'localhost:8795', 'testserver'})
    if dev_unix_transport and (allow_local or not callable(trusted_serve) or len(hosts) != 1):
        raise ConfigurationError('unix_web_requires_exact_private_serve_origin')
    if google_integration is not None and (
        allow_local or not callable(trusted_serve) or google_integration.host not in hosts
        or google_integration.settings.tailnet_owner != owner
    ):
        raise ConfigurationError('google_requires_exact_private_serve_origin')

    if evaluation is not None and not demo_mode and not (
            dev_unix_transport and not allow_local and owner and isinstance(evaluation, panel.EvaluationPanel)
            and evaluation.instance.is_dev is True and evaluation.workspace is store.evaluation_workspace
            and evaluation.instance.config.state_path == store.path):
        raise ConfigurationError('evaluation_requires_private_dev')

    def csrf_cookie(host):
        if allow_local:
            return 'librus_csrf'
        if trusted_serve is None:
            return '__Host-librus_csrf'
        origin_key = hashlib.sha256(host.encode('utf-8')).hexdigest()[:16]
        return '__Host-librus_csrf_' + origin_key

    clock = now or (lambda: datetime.now(WARSAW))
    try:
        sync_minute = int(os.environ.get('LIBRUS_SYNC_MINUTE', '0'))
        if not 0 <= sync_minute < 60:
            raise ValueError
    except ValueError:
        raise ConfigurationError('invalid_sync_minute') from None

    application = FastAPI(docs_url=None, redoc_url=None, openapi_url=None,
                          redirect_slashes=not dev_unix_transport)
    integrity = agenda_integrity()
    position_integrity = agenda_integrity('review-position.js')
    templates = Jinja2Templates(directory=str(ROOT / 'templates'))
    templates.env.filters['human_date'] = human_date
    templates.env.filters['deadline_form_time'] = deadline_form_time
    templates.env.filters['deadline_base_title'] = without_deadline_title_label
    templates.env.filters['event_date'] = event_date
    templates.env.filters['calendar_probe_status'] = calendar_probe_status
    templates.env.filters['source_outcome'] = source_outcome
    templates.env.filters['source_label'] = source_label
    templates.env.filters['retained_decision'] = retained_decision
    templates.env.filters.update(when=panel.when_label, wall_time=panel.wall_time,
                                 title_text=panel.display_title, delivery=panel.delivery,
                                 row_id=panel.row_id)
    templates.env.globals.update(deliveries=panel.DELIVERIES, delivery_label=panel.delivery,
                                 link=panel.link, day_heading=panel.day_heading, source_kinds=SOURCE_KINDS,
                                 kinds=panel.KINDS, reason_label=panel.reason_label, decisions=panel.DECISIONS,
                                 result_labels=panel.RESULT_LABELS, periods=panel.PERIOD_LABELS,
                                 metrics=panel.METRIC_LABELS, fact_labels=panel.FACT_LABELS,
                                 triggers=panel.TRIGGERS, fact_link=panel.fact_link, timeline_slots=panel.timeline_slots)

    @application.middleware('http')
    async def private_access(request: Request, call_next):
        from starlette.responses import PlainTextResponse
        peer = request.client.host if request.client else ''
        local = peer in {'127.0.0.1', '::1'}
        host_headers = request.headers.getlist('host')
        identities = request.headers.getlist('tailscale-user-login')
        host = host_headers[0] if len(host_headers) == 1 else ''
        identity = identities[0] if len(identities) == 1 else ''
        expected_transport = is_unix_request(request) if dev_unix_transport else local
        if dev_unix_transport:
            host = unix_serve_authority(request)
        proxy_allowed = True
        if trusted_serve is not None:
            try:
                proxy_allowed = expected_transport and host in hosts and identity == owner and bool(trusted_serve(request))
            except Exception:
                proxy_allowed = False
        if (not expected_transport or not proxy_allowed or host not in hosts or len(identities) > 1
                or request.headers.getlist('tailscale-funnel-request')
                or (identity != owner and not (allow_local and not identity))):
            return PlainTextResponse('Dostęp wyłącznie dla właściciela przez Tailscale.', status_code=403)
        request.state.serve_authority = host
        if request.method not in {'GET', 'HEAD', 'OPTIONS'}:
            expected_scheme = 'http' if demo_mode or (allow_local and urlsplit('http://' + host).hostname in {'127.0.0.1', 'localhost', '::1', 'testserver'}) else 'https'
            if request.headers.getlist('origin') != [f'{expected_scheme}://{host}']:
                return PlainTextResponse('Nieprawidłowe źródło żądania.', status_code=403)
            await request.body()
            form = await request.form()
            cookie = request.cookies.get(csrf_cookie(host), '')
            if (not cookie or len(form.getlist('csrf')) != 1
                    or not hmac.compare_digest(cookie.encode(), str(form.get('csrf', '')).encode())):
                return PlainTextResponse('Odśwież stronę i spróbuj ponownie.', status_code=403)
        return await call_next(request)

    @application.middleware('http')
    async def private_headers(request: Request, call_next):
        response = await call_next(request)
        scripts = getattr(request.state, 'agenda_scripts', ())
        allowed = ' '.join(f"'{digest}'" for digest in scripts) or "'none'"
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer' if request.url.path == CALLBACK_PATH else 'same-origin'
        google_form_origin = ' https://accounts.google.com' if google_integration is not None else ''
        response.headers['Content-Security-Policy'] = (
            f"default-src 'self'; style-src 'self'; script-src {allowed}; img-src 'self'; "
            "frame-ancestors 'none'; base-uri 'none'; form-action 'self'" + google_form_origin)
        return response

    application.mount('/static', StaticFiles(directory=str(ROOT / 'static')), name='static')

    if google_integration is not None:
        def google_browser(request):
            if request.state.serve_authority != google_integration.host:
                raise HTTPException(403, 'Integracja Google jest dostępna tylko przez jej prywatny adres.')
            return request.cookies.get(google_integration.session_cookie)

        def google_return(notice=''):
            return RedirectResponse('/' +
                                    ('?notice=' + notice if notice else '') + '#google-calendar',
                                    status_code=303)

        @application.post('/integrations/google/start')
        def google_start(request: Request):
            browser = google_browser(request) or secrets.token_urlsafe(32)
            try:
                location = google_integration.start(owner, browser)
            except GoogleOAuthError:
                return google_return('google_failed')
            response = RedirectResponse(location, status_code=303)
            response.set_cookie(google_integration.session_cookie, browser, httponly=True, secure=True,
                                samesite='lax', path='/', max_age=FLOW_LIFETIME)
            return response

        @application.get(CALLBACK_PATH)
        def google_callback(request: Request):
            browser = google_browser(request)
            query = request.query_params
            state, codes, errors = (query.getlist(key) for key in ('state', 'code', 'error'))
            if not browser or len(state) != 1 or len(codes) + len(errors) != 1:
                return google_return('google_failed')
            try:
                google_integration.callback(owner, browser, state[0], codes[0] if codes else None)
            except GoogleOAuthError:
                return google_return('google_failed')
            return google_return()

        @application.post('/integrations/google/preview')
        async def google_preview(request: Request):
            browser = google_browser(request)
            values = (await request.form()).getlist('calendar')
            if not browser or len(values) != 1 or not isinstance(values[0], str):
                return google_return('google_failed')
            try:
                await run_in_threadpool(google_integration.preview, owner, browser, values[0])
            except GoogleOAuthError:
                return google_return('google_failed')
            return google_return()

        confirm_route = '/integrations/google/confirm'

        @application.post(confirm_route)
        async def google_confirm(request: Request):
            browser = google_browser(request)
            values = (await request.form()).getlist('confirmation')
            if not browser or len(values) != 1 or not isinstance(values[0], str):
                return google_return('google_failed')
            try:
                await run_in_threadpool(google_integration.confirm, owner, browser, values[0])
            except GoogleOAuthError as error:
                code = str(error)
                if sentrybox is not None and code in OAUTH_FAILURES:
                    await run_in_threadpool(sentrybox.capture, 'web', code, stage=OAUTH_FAILURES[code],
                                            route=confirm_route, error=error)
                return google_return('google_busy' if code == 'google_confirmation_busy' else 'google_failed')
            return google_return('google_connected')

        @application.post('/integrations/google/cancel')
        def google_cancel(request: Request):
            browser = google_browser(request)
            if browser:
                google_integration.cancel(owner, browser)
            response = google_return()
            response.delete_cookie(google_integration.session_cookie, httponly=True, secure=True, samesite='lax')
            return response

    def reviews(view, offset, draft):
        cards = view['decisions']
        if draft:
            aid = view['by_proposal'].get(draft['id'])
            if aid in view['positions']:
                offset = view['positions'][aid] // REVIEW_PAGE_SIZE * REVIEW_PAGE_SIZE
        validation = None
        visible = cards[offset:offset + REVIEW_PAGE_SIZE]
        for card in visible:
            if card['type'] != 'proposal':
                continue
            item = card['proposal']
            group_id = item.get('blocked_by_offer_group')
            group = next((g for g in view['groups'] if g['id'] == group_id), None)
            item['selected_for_offer'] = card['selected_for_offer']
            card['changes'] = calendar_changes(card['case'])
            item['blocked_offer'] = bool(group_id or (item.get('alternative_group') and not card['selected_for_offer']))
            item['blocked_offer_message_id'] = group['message_id'] if group else item.get('message_id')
            item['revision'] = revision_for(item)
            invalid = draft and draft['id'] == item['id'] and draft['revision'] == item['revision']
            item['errors'] = draft['errors'] if invalid else {}
            item['original'] = form_values(item)
            item['fields'] = form_values(item, draft['form']) if invalid else item['original']
            if invalid:
                # Exclude submitted names and values, revisions and private text from history.
                fields = {k: item['errors'][k].name for k in item['original'] if k in item['errors']}
                validation = dict(id=card['anchor'], fields=fields)
        return dict(cards=visible, review_offset=offset, validation=validation,
                    review_issues={error.name: error.value for error in ReviewIssue},
                    review_previous=max(0, offset - REVIEW_PAGE_SIZE) if offset else None,
                    review_next=offset + REVIEW_PAGE_SIZE if offset + REVIEW_PAGE_SIZE < len(cards) else None)

    def summary(now):
        status = store.status()
        live = activity_view(store, at=now, period='24h', sync_minute=sync_minute)
        attempt = live['last_attempt']
        latest = store.db.execute("""
            SELECT s.result='dry_run' OR COALESCE(a.preview,0)
            FROM sync_runs s LEFT JOIN activity_runs a ON a.run_id=s.id
            ORDER BY s.started_at DESC,s.rowid DESC LIMIT 1""").fetchone()
        # Legacy status is useful only in the absence of a journal. A preview
        # in that journal must never supply any field of the sync summary.
        if not attempt and not latest and status.get('last_attempt_at'):
            attempt = dict(started_at=status['last_attempt_at'], result=status.get('last_result'),
                           duration_seconds=status.get('last_duration_seconds'), error_code=status.get('last_error_code'))
        paused = status.get('writes_paused')
        sync_effect = ('Pełne sprawdzenie pobiera dane z Librusa i może oznaczyć wiadomości jako przeczytane. '
                       + ('Zapisy do kalendarza są wstrzymane. Oczekujące zmiany pozostaną w kolejce.'
                          if paused else 'Może też wprowadzić oczekujące zmiany w kalendarzu.'))
        decision_effect = ('Zapisy są wstrzymane. Zachowamy decyzję. Zapis do kalendarza będzie możliwy '
                           'podczas synchronizacji po wznowieniu zapisów.' if paused else
                           'Zachowamy decyzję. Podczas synchronizacji spróbujemy zapisać zmianę w kalendarzu.')
        return dict(now=now, status=status, sync_minute=sync_minute, live=live, attempt=attempt,
                    sync_effect=sync_effect, decision_effect=decision_effect,
                    write_mode='Wstrzymany' if paused else 'Automatyczny',
                    short_success_time=panel.short_success_time(live, attempt, now),
                    preview_diagnostics=bool(latest and latest[0]))

    def page(request, section='agenda', *, selected=None, extra=None, review_offset=0,
             status_code=200, draft=None, offset=0):
        cookie_name = csrf_cookie(request.state.serve_authority)
        csrf = request.cookies.get(cookie_name) or secrets.token_urlsafe(32)
        now = clock()
        query = request.query_params
        notice = query.get('notice')
        if any(len(query.getlist(k)) > 1 for k in ('kind', 'offset', 'from_action', 'source', 'via', 'history')):
            raise HTTPException(400, 'Podaj jedno ustawienie widoku.')
        kind = source_kind(query.get('kind') or None)
        with store.lock, store._group_snapshot():
            view = read_agenda(store, at=now)
            panel.prepare_agenda(view, REVIEW_PAGE_SIZE)
            context = dict(summary(now), view=view, request=request, csrf=csrf, section=section, notice=notice,
                           review_count=len(view['decisions']), demo_mode=demo_mode, demo_banner='Demo — dane fikcyjne / fictional data',
                           dev_mode=dev_unix_transport and not demo_mode,
                           calendar_label='calendar@example.test' if demo_mode else
                           (config.calendar_id or 'Nie skonfigurowano'), allow_write_resume=allow_write_resume)
            if section == 'agenda':
                history = query.get('history', '0')
                if history not in ('0', '1'):
                    raise HTTPException(400, 'Nieznany widok terminarza.')
                context['history'] = history == '1'
            elif section == 'review':
                if draft:
                    index = view['positions'].get(view['by_proposal'].get(draft['id']))
                    active = view['decisions'][index].get('proposal') if index is not None else None
                    if not active or active['id'] != draft['id'] or revision_for(active) != draft['revision']:
                        context.update(conflict=True, proposal_id=draft['id'])
                        draft = None
                        status_code = 409
                context.update(reviews(view, review_offset, draft))
            elif section in ('sources', 'messages'):
                sid = view['by_message'].get(selected) if section == 'messages' else selected
                if selected and sid not in view['source_by_id']:
                    raise HTTPException(404, 'Nie znaleziono materiału. Wróć do listy źródeł.')
                context.update(panel.source_page(view, messages=section == 'messages', kind=kind,
                                                 offset=offset, source_id=sid, from_action=query.get('from_action')))
                context['gap_history'] = store.collection_gap_history()
            elif section == 'case':
                case = view['by_action'].get(selected)
                if not case:
                    raise HTTPException(404, 'Nie znaleziono działania.')
                source = view['source_by_id'].get(query.get('source'))
                back = panel.link('/', history='1' if case in view['past'] else None, anchor=panel.row_id(case['id']))
                back_label = 'Wróć do terminarza'
                if source and selected in source['action_ids']:
                    inbox = query.get('via') == 'messages' and source['kind'] == 'message'
                    back = panel.link('/messages' if inbox else '/sources',
                                      source['upstream_id'] if inbox else source['id'],
                                      kind=kind, offset=offset, anchor='detail')
                    back_label = 'Wróć do materiału'
                context.update(case=case, back=back, back_label=back_label,
                               changes=calendar_changes(case))
            elif section == 'preview':
                context['agenda_preview'] = present_agenda(store.latest_agenda_plan(preview=True), view['by_action'])
            elif section == 'activity':
                try:
                    window = panel.activity_window(query, now)
                except (ValueError, OverflowError):
                    raise HTTPException(400, 'Sprawdź okres, rodzaj wyniku i czas odczytu.') from None
                context['activity'] = activity_view(store, sync_minute=sync_minute, **window)
                context['fixed_time'] = 'at' in query
                context['selected_run_id'] = window['run_id']
        context.update(extra or {})
        if evaluation is not None and evaluation.available():
            from .evaluation_choices import REASONS
            context.update(has_evaluation=True, decline_reasons=REASONS)
        elif section == 'evaluation':
            raise HTTPException(404, 'Widok niedostępny.')
        has_google_calendar = google_integration is not None and request.state.serve_authority == google_integration.host
        context['has_google_calendar'] = has_google_calendar
        if section == 'activity':
            settings_target = query.get('settings')
            if settings_target in ('sync', 'diagnostics') or (settings_target == 'google' and has_google_calendar):
                context['settings_target'] = settings_target
        if section != 'preview' and has_google_calendar:
            try:
                connection = google_integration.panel(owner, request.cookies.get(google_integration.session_cookie))
            except GoogleOAuthError:
                connection = CalendarPanel('unavailable')
            context.update(google_calendar=connection, calendar_label=connection.calendar_id or 'Nie skonfigurowano')
        context['agenda_integrity'] = integrity
        if section == 'review':
            context['position_integrity'] = position_integrity
        response = templates.TemplateResponse(request=request, name='inbox.html', context=context, status_code=status_code)
        request.state.agenda_scripts = (position_integrity, integrity) if section == 'review' else (integrity,)
        response.set_cookie(cookie_name, csrf, httponly=True, secure=not allow_local,
                            samesite='strict', max_age=86400)
        return response

    def decline_reason(form, reject):
        from .evaluation_choices import REASONS
        if not reject or not evaluation or not evaluation.available():
            return None
        values = form.getlist('decline_reason')
        if len(values)>1 or (values and values[0] and values[0] not in REASONS):
            raise HTTPException(400, 'Nieprawidłowy powód odrzucenia.')
        return (values[0] or None) if values else None

    if evaluation is not None:
        from .evaluation_compare import LabelConflict, Labels

        def evaluation_data(request, run_id=None, case_id=None):
            if not evaluation.available():
                raise HTTPException(404, 'Widok niedostępny.')
            query = request.query_params
            if len(query.getlist('filter')) > 1 or len(query.getlist('day')) > 1:
                raise HTTPException(400, 'Wybierz jeden filtr i jeden dzień.')
            try:
                return panel.evaluation_view(evaluation, run_id, case_id, query.get('filter','all'),query.get('day'))
            except panel.EvaluationFilterError:
                raise HTTPException(400, 'Nieznany filtr lub dzień poza zakresem.') from None
            except (ValueError, FileNotFoundError):
                raise HTTPException(404, 'Nie znaleziono wyniku lub minął okres przechowywania.') from None

        @application.get('/evaluation', response_class=HTMLResponse)
        def experiments(request: Request):
            view = evaluation_data(request)
            view['dev_denial'] = panel.latest_dev_denial(store)
            return page(request, 'evaluation', extra=view)

        @application.get('/evaluation/{run_id}', response_class=HTMLResponse)
        def experiment(request: Request, run_id: str):
            return page(request, 'evaluation', extra=evaluation_data(request, run_id))

        @application.get('/evaluation/{run_id}/cases/{case_id}', response_class=HTMLResponse)
        def comparison(request: Request, run_id: str, case_id: str):
            return page(request, 'evaluation', extra=evaluation_data(request, run_id, case_id))

        @application.post('/evaluation/{run_id}/cases/{case_id}/label')
        async def rate(request: Request, run_id: str, case_id: str):
            form = await request.form()
            if any(len(form.getlist(key)) != 1 for key in form):
                raise HTTPException(400, 'Podaj jedną ocenę.')
            data = evaluation_data(request, run_id, case_id)
            if data['progress']['status'] != 'complete':
                raise HTTPException(409, 'Poczekaj na zakończenie przebiegu.')
            try:
                expected = panel.expected_rating(data['detail'], form)
                revision = int(form['expected_revision'])
                Labels(evaluation.workspace).save_label(case_id, revision, expected)
            except LabelConflict:
                data = evaluation_data(request, run_id, case_id)
                return page(request, 'evaluation', extra=dict(data, label_conflict=True), status_code=409)
            except (KeyError, TypeError, ValueError, OverflowError):
                raise HTTPException(400, 'Sprawdź ocenę, daty i godziny. Użyj godzin jednoznacznych w Polsce.') from None
            return RedirectResponse(panel.link(data['detail']['path'], filter=data['selected'],
                                               notice='rated', anchor='rating'), status_code=303)

    @application.get('/', response_class=HTMLResponse)
    @application.get('/events', response_class=HTMLResponse)
    def home(request: Request):
        return page(request)

    @application.get('/messages', response_class=HTMLResponse)
    @application.get('/messages/{message_id:path}', response_class=HTMLResponse)
    def message(request: Request, message_id: str | None = None, offset: int = Query(0, ge=0, le=2**63-1)):
        return page(request, section='messages', selected=message_id, offset=offset)

    @application.get('/review', response_class=HTMLResponse)
    def review(request: Request, offset: int = Query(0, ge=0, le=2**63-1)):
        return page(request, section='review', review_offset=offset)

    @application.get('/activity', response_class=HTMLResponse)
    def history_page(request: Request):
        return page(request, section='activity')

    @application.get('/activity/summary', response_class=HTMLResponse)
    def refresh(request: Request):
        with store.lock, store._group_snapshot():
            data = summary(clock())
        return templates.TemplateResponse(request=request, name='summary.html', context=data)

    def source_kind(kind):
        if kind == 'school_calendar':
            kind = 'school_event'
        if kind is not None and kind not in SOURCE_KINDS:
            raise HTTPException(400, 'Nieprawidłowy rodzaj źródła.')
        return kind

    def present_agenda_item(item, cases):
        action = item.get('action') or {}
        aid = item.get('action_id')
        existing = store.get_action(aid) if aid else None
        links = list(item.get('sources') or []) + list((existing or {}).get('source_links') or [])
        source_ids = dict.fromkeys(link['source_id'] for link in links)
        baseline = (existing or {}).get('payload')
        change = item.get('review_change') or item.get('operation')
        # A cancellation can have no action, or an action with different details.
        # Only the local calendar projection identifies the observed entry.
        current = (cases.get(aid) or {}).get('current')
        event_ids = (existing or {}).get('event_ids')
        if current and event_ids and event_ids != [current['event_id']]:
            current = None
        return {**item, 'action': action, 'existing': existing, 'change': change, 'current': current,
                'sources': [store.get_source(key) for key in source_ids],
                'changes': preview_changes(baseline, action) if baseline and action and change == 'update' else []}

    def present_agenda(plan, cases):
        if not plan:
            return None
        # An immutable preview may repeat a source or even an entire item.
        # Count copies only within that item, independent of the live list.
        items, copies = [], {}
        for item in (plan.get('payload') or {}).get('items') or []:
            key = panel.row_id((plan['id'], item))
            copies[key] = copies.get(key, 0) + 1
            items.append(dict(present_agenda_item(item, cases), return_id=f'{key}-{copies[key]}'))
        return {**plan, 'planned_items': items}

    @application.get('/sources', response_class=HTMLResponse)
    @application.get('/sources/{source_id:path}', response_class=HTMLResponse)
    def sources(request: Request, source_id: str | None = None, offset: int = Query(0, ge=0, le=2**63-1)):
        return page(request, section='sources', selected=source_id, offset=offset)

    @application.get('/actions/{action_id}', response_class=HTMLResponse)
    def action_detail(request: Request, action_id: str, offset: int = Query(0, ge=0, le=2**63-1)):
        return page(request, section='case', selected=action_id, offset=offset)

    @application.get('/preview', response_class=HTMLResponse)
    def preview(request: Request):
        return page(request, section='preview')

    @application.get('/api/sources')
    def sources_api(limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0),
                    kind: str | None = None, status: str | None = None):
        items = store.list_sources(limit=limit + 1, offset=offset, kind=source_kind(kind), status=status)
        return {'items': items[:limit], 'limit': limit, 'offset': offset,
                'next_offset': offset + limit if len(items) > limit else None}

    @application.get('/api/actions/{action_id}')
    def action_api(action_id: str):
        action = store.get_action(action_id)
        if action is None:
            raise HTTPException(404, 'Nie znaleziono działania.')
        return {**action, 'sources': [store.get_source(link['source_id']) for link in action.get('source_links', [])]}

    @application.get('/api/agenda')
    def agenda_api():
        return {**store.agenda_status(), 'preview': store.latest_agenda_plan(preview=True)}

    @application.get('/api/source-previews')
    def source_previews_api(limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
        items = store.list_source_previews(limit=limit + 1, offset=offset)
        return {'engine': 'legacy-source-planner', 'historical': True,
                'items': items[:limit], 'limit': limit, 'offset': offset,
                'next_offset': offset + limit if len(items) > limit else None}

    @application.get('/api/status')
    def status():
        return store.status()

    @application.get('/api/messages')
    def messages_api():
        return store.list_messages()

    @application.get('/api/proposals')
    def proposals_api():
        return store.list_proposals()

    @application.get('/api/proposal-groups')
    def proposal_groups_api():
        return store.list_proposal_groups(current=clock())

    @application.get('/api/events')
    def events_api():
        return store.list_events()

    def require_calendar_binding():
        if google_integration is not None:
            try:
                google_integration.load_active_grant()
            except GoogleOAuthError:
                raise HTTPException(503, 'Najpierw połącz Google i potwierdź kalendarz.') from None

    sync_route = '/sync'

    @application.post(sync_route)
    def sync():
        require_calendar_binding()
        try:
            store.request_sync()
            sync_request()
        except (subprocess.SubprocessError, OSError, ConfigurationError) as error:
            if sentrybox is not None:
                sentrybox.capture('web', 'sync_launch_failed', stage='launch', route=sync_route, error=error)
            raise HTTPException(503, 'Nie udało się rozpocząć sprawdzania. Sprawdź stan usługi.') from None
        return RedirectResponse('/?notice=sync', status_code=303)

    @application.post('/writes')
    async def writes(request: Request):
        form = await request.form()
        if form.get('paused') not in {'true', 'false'}:
            raise HTTPException(400, 'Nieprawidłowa operacja.')
        if form['paused'] == 'true':
            await run_in_threadpool(store.set_writes_paused, True)
        elif not allow_write_resume:
            raise HTTPException(409, 'Zapisy do kalendarza są niedostępne.')
        elif resume_writes is not None:
            try:
                await run_in_threadpool(resume_writes)
            except (ConfigurationError, GoogleOAuthError, RuntimeFailure):
                raise HTTPException(409, 'Sprawdź połączenie z kalendarzem i konfigurację synchronizacji.') from None
        else:
            require_calendar_binding()
            if google_integration is not None:
                try:
                    google_integration.require_verified_for_writes()
                except GoogleOAuthError:
                    raise HTTPException(409, 'Sprawdź połączenie z kalendarzem przy wstrzymanych zapisach.') from None
            await run_in_threadpool(store.set_writes_paused, False)
        return RedirectResponse('/?notice=writes', status_code=303)

    @application.post('/api/proposal-groups/{group_id}/decision')
    async def resolve_group(request: Request, group_id: str):
        form = await request.form()
        if any(len(form.getlist(key)) != 1 for key in form):
            raise HTTPException(400, 'Wybierz jedną decyzję.')
        decision = str(form.get('decision', ''))
        proposal_id = (str(form.get('proposal_id', '')).strip() or None) if decision == 'select' else None
        if decision not in {'select', 'reject'} or (decision == 'select' and not proposal_id):
            raise HTTPException(400, 'Wybierz jeden termin albo odrzuć całą ofertę.')
        decision_at = clock()
        try:
            revision = int(str(form.get('expected_revision', '')))
        except ValueError:
            raise HTTPException(400, 'Nieprawidłowa wersja oferty.') from None
        group = store.get_proposal_group(group_id, current=decision_at)
        if not group or group['status'] != 'open' or group['stale'] or group['revision'] != revision:
            return conflict(request, group_id=group_id)
        if decision == 'select' and all(member['id'] != proposal_id for member in group['members']):
            raise HTTPException(400, 'Wybierz termin z tej oferty.')
        eligible = {member['id'] for member in group['members'] if member['eligible']}
        if not eligible or (decision == 'select' and proposal_id not in eligible):
            return conflict(request, group_id=group_id)
        try:
            extra = dict(reason=decline_reason(form, decision=='reject')) if evaluation else {}
            store.resolve_proposal_group(group_id, decision, proposal_id=proposal_id,
                                         expected_revision=revision, current=decision_at if now else None, **extra)
        except (ValueError, KeyError):
            return conflict(request, group_id=group_id)
        target = '/review'
        return_to = str(form.get('return_to', ''))
        if return_to == 'message':
            from urllib.parse import quote
            target = '/messages/' + quote(str(group['message_id']), safe='')
        return RedirectResponse(target + '?notice=resolved', status_code=303)

    def conflict(request, proposal_id=None, *, group_id=None):
        # Resolve the submitted ID against the same snapshot as the refreshed queue.
        return page(request, section='review', status_code=409, extra={
            'conflict': True, 'proposal_id': proposal_id, 'group_id': group_id,
        })

    @application.post('/proposals/{proposal_id}')
    async def resolve(request: Request, proposal_id: str):
        form = await request.form()
        action = str(form.get('action', ''))
        revision = str(form.get('expected_revision', ''))
        if (action not in {'approve', 'reject', 'confirm_cancel'} or len(form.getlist('action')) != 1
                or not revision or len(form.getlist('expected_revision')) != 1):
            raise HTTPException(400, 'Brak jednoznacznej decyzji lub wersji formularza.')
        try:
            proposal = store.review_snapshot(proposal_id)
            check_revision(proposal, revision)
            if action != 'reject' and (proposal.get('kind') == 'cancel') != (action == 'confirm_cancel'):
                raise HTTPException(400, 'Odwołanie wymaga osobnego potwierdzenia.')
            changes, errors = parse_review(form, proposal)
            if not errors:
                extra = dict(reason=decline_reason(form, action=='reject')) if evaluation else {}
                store.resolve_proposal(proposal_id, 'ignore' if action == 'reject' else action, changes,
                                       current=clock() if now else None, expected_revision=revision, **extra)
        except PastReview:
            errors = {'start': ReviewIssue.PAST}
        except (ValueError, KeyError, OverflowError):
            return conflict(request, proposal_id)
        if errors:
            offset = str(form.get('offset', '0'))
            return page(request, section='review', status_code=422,
                        review_offset=int(offset) if offset.isdecimal() and len(offset) < 10 else 0,
                        draft=dict(id=proposal_id, errors=errors, form=form, revision=revision))
        return RedirectResponse('/review?notice=resolved', status_code=303)

    if sentrybox is not None:
        class CaptureUnhandled:
            def __init__(self, app):
                self.app = app

            async def __call__(self, scope, receive, send):
                try:
                    await self.app(scope, receive, send)
                except Exception as error:
                    route = scope.get('route')
                    if scope['type'] == 'http' and isinstance(route, APIRoute) and route.endpoint.__module__ == __name__:
                        component = 'api' if route.path.startswith('/api/') else 'web'
                        await run_in_threadpool(sentrybox.capture, component, 'unhandled_exception',
                                                stage='request', route=route.path_format, error=error)
                    raise

        application.add_middleware(CaptureUnhandled)

    application.state.demo_mode = demo_mode
    application.state.store = store
    return application


def app_factory():
    from .instance import create_instance_web
    return create_instance_web()
