"""Small private inbox. Only the local Tailscale reverse proxy is trusted."""
from __future__ import annotations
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
from .review_form import PastReview, check_revision, form_values, parse_review, revision_for
from .sentrybox import OAUTH_FAILURES

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.routing import APIRoute
from starlette.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

ROOT = Path(__file__).parent
WARSAW = ZoneInfo('Europe/Warsaw')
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
    return [{'label': label, 'before': display(key, previous.get(key)),
             'after': display(key, planned.get(key))}
            for key, label in fields.items() if previous.get(key) != planned.get(key)]


def human_date(value):
    if not value:
        return 'Jeszcze nie wykonano'
    try:
        if len(str(value)) == 10:
            return datetime.fromisoformat(str(value)).strftime('%d.%m.%Y')
        parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        if parsed.tzinfo:
            parsed = parsed.astimezone(WARSAW)
        return parsed.strftime('%d.%m.%Y, %H:%M')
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
               sentrybox=None):
    if demo_mode:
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
    templates = Jinja2Templates(directory=str(ROOT / 'templates'))
    templates.env.filters['human_date'] = human_date
    templates.env.filters['deadline_form_time'] = deadline_form_time
    templates.env.filters['deadline_base_title'] = without_deadline_title_label
    templates.env.filters['event_date'] = event_date
    templates.env.filters['calendar_probe_status'] = calendar_probe_status
    templates.env.filters['source_outcome'] = source_outcome
    templates.env.filters['source_label'] = source_label
    templates.env.filters['retained_decision'] = retained_decision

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
        response = await call_next(request)
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer' if request.url.path == CALLBACK_PATH else 'same-origin'
        google_form_origin = ' https://accounts.google.com' if google_integration is not None else ''
        response.headers['Content-Security-Policy'] = (
            "default-src 'self'; style-src 'self'; script-src 'none'; img-src 'self'; "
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

    def page(request, section='messages', selected=None, notice=None, extra=None, review_offset=0,
             status_code=200, draft=None):
        cookie_name = csrf_cookie(request.state.serve_authority)
        csrf = request.cookies.get(cookie_name) or secrets.token_urlsafe(32)
        decision_at = clock()
        current_utc = decision_at.astimezone(timezone.utc)
        next_sync = current_utc.replace(minute=sync_minute, second=0, microsecond=0)
        if next_sync <= current_utc:
            next_sync += timedelta(hours=1)
        events = store.list_events()
        groups = store.list_proposal_groups(current=decision_at)
        review_more = False
        if section == 'review':
            proposals = store.list_proposals(status='review', limit=REVIEW_PAGE_SIZE + 1,
                                             offset=review_offset, exclude_grouped=True)
            review_more = len(proposals) > REVIEW_PAGE_SIZE
            proposals = proposals[:REVIEW_PAGE_SIZE]
        else:
            grouped_ids = {member['id'] for group in groups for member in group['members']}
            proposals = [item for item in store.list_proposals() if item['id'] not in grouped_ids]
        selected_reviews = [{**member, 'selected_for_offer': True} for group in groups
                            for member in group['members'] if group['status'] == 'selected'
                            and member['id'] == group['selected_proposal_id'] and member['status'] == 'review']
        proposals.extend(selected_reviews)
        for item in proposals:
            if section == 'review' and item['status'] == 'review':
                snapshot = store.review_snapshot(item['id'])
                if snapshot:
                    item.update(snapshot)
                item['revision'] = revision_for(item)
                invalid = draft and draft['id'] == item['id'] and draft['revision'] == item['revision']
                item['errors'] = draft['errors'] if invalid else {}
                item['original'] = form_values(item)
                item['fields'] = form_values(item, draft['form']) if invalid else item['original']
            group_id = item.get('blocked_by_offer_group')
            original = store.get_proposal_group(group_id, current=decision_at) if group_id else None
            membership = store.get_proposal_group_for_proposal(item['id'], current=decision_at) if item.get('alternative_group') else None
            item['blocked_offer'] = bool(group_id or (item.get('alternative_group') and membership is None))
            item['blocked_offer_message_id'] = original['message_id'] if original else item.get('message_id')
            if item['status'] == 'review' and item.get('canonical_action_id'):
                event = next((event for event in events if event.get('id') == item.get('event_id')), None)
                snapshot = (event or {}).get('snapshot') or {}
                def boundary(value):
                    return (value.get('dateTime') or value.get('date_time') or value.get('date')) if isinstance(value, dict) else value
                previous = {'title': snapshot.get('summary') or snapshot.get('title'),
                            'start': boundary(snapshot.get('start') or snapshot.get('start_time') or snapshot.get('start_date')),
                            'end': boundary(snapshot.get('end') or snapshot.get('end_time') or snapshot.get('end_date')),
                            'all_day': len(str(boundary(snapshot.get('start') or snapshot.get('start_time') or snapshot.get('start_date')) or '')) == 10,
                            'description': snapshot.get('description')} if snapshot else {}
                item['agenda_context'] = present_agenda_item(
                    {'action_id': item['canonical_action_id'], 'action': {key: value for key, value in item.items() if key != 'agenda_context'},
                     'sources': item.get('agenda_sources') or [], 'operation': item['kind'],
                     'review_change': item['kind']}, previous=previous)
                item['agenda_context']['has_baseline'] = bool(previous)

        selected_review_ids = {member['id'] for member in selected_reviews}
        status = store.status()
        grouped_review_count = sum(member['status'] == 'review' and member['id'] not in selected_review_ids
                                   for group in groups for member in group['members'])
        open_groups = [group for group in groups if group['status'] == 'open']
        review_count = max(0, status.get('proposals_review', 0) - grouped_review_count) + len(open_groups)
        selected_groups = [group for group in groups if selected and group['message_id'] == selected['id']]
        context = {'next_sync': next_sync.isoformat(), 'sync_minute': sync_minute, 'request': request, 'csrf': csrf, 'section': section,
                   'status': status, 'review_count': review_count, 'messages': store.list_messages(),
                   'events': events, 'proposals': proposals, 'proposal_groups': open_groups,
                   'selected_groups': selected_groups,
                   'review_offset': review_offset,
                   'review_previous': max(0, review_offset - REVIEW_PAGE_SIZE) if review_offset else None,
                   'review_next': review_offset + REVIEW_PAGE_SIZE if review_more else None,
                   'selected': selected, 'notice': notice or request.query_params.get('notice'),
                   'demo_mode': demo_mode, 'demo_banner': 'Demo — dane fikcyjne / fictional data',
                   'calendar_label': 'calendar@example.test' if demo_mode else (config.calendar_id or 'Nie skonfigurowano'),
                   'selected_proposals': [item for item in proposals if selected and item.get('message_id') == selected.get('id') and not item.get('selected_for_offer')]}
        context.update({'source_kinds': SOURCE_KINDS, 'source_outcomes': SOURCE_OUTCOMES,
                        'source_health': status.get('sources') or {}, 'selected_source': None,
                        'selected_action': None, 'source_items': [], 'agenda_preview': None})
        context.update(extra or {})
        if google_integration is not None and request.state.serve_authority == google_integration.host:
            try:
                panel = google_integration.panel(owner, request.cookies.get(google_integration.session_cookie))
            except GoogleOAuthError:
                panel = CalendarPanel('unavailable')
            context['google_calendar'] = panel
            context['calendar_label'] = panel.calendar_id or 'Nie skonfigurowano'
        response = templates.TemplateResponse(request=request, name='inbox.html', context=context, status_code=status_code)
        response.set_cookie(cookie_name, csrf, httponly=True, secure=not allow_local,
                            samesite='strict', max_age=86400)
        return response

    @application.get('/', response_class=HTMLResponse)
    def inbox(request: Request):
        return page(request)

    @application.get('/messages/{message_id}', response_class=HTMLResponse)
    def message(request: Request, message_id: str):
        selected = store.get_message(message_id)
        if not selected:
            raise HTTPException(404, 'Nie znaleziono wiadomości.')
        return page(request, selected=selected)

    @application.get('/events', response_class=HTMLResponse)
    def events(request: Request):
        return page(request, section='events')

    @application.get('/review', response_class=HTMLResponse)
    def review(request: Request, offset: int = Query(0, ge=0, le=2**63 - 1)):
        return page(request, section='review', review_offset=offset)

    def source_kind(kind):
        if kind == 'school_calendar':
            kind = 'school_event'
        if kind is not None and kind not in SOURCE_KINDS:
            raise HTTPException(400, 'Nieprawidłowy rodzaj źródła.')
        return kind

    def present_agenda_item(item, previous=None):
        action = item.get('action') or {}
        existing = store.get_action(item.get('action_id')) if item.get('action_id') else None
        links = list(item.get('sources') or []) + list((existing or {}).get('source_links') or [])
        source_ids = dict.fromkeys(link['source_id'] for link in links)
        baseline = (existing or {}).get('payload') if previous is None else previous
        change = item.get('review_change') or item.get('operation')
        return {**item, 'action': action, 'existing': existing,
                'sources': [store.get_source(key) for key in source_ids],
                'changes': preview_changes(baseline, {} if change == 'cancel' else action)
                if baseline and action and change in ('update', 'cancel') else []}

    def present_agenda(plan):
        if not plan:
            return None
        return {**plan, 'planned_items': [present_agenda_item(item)
                for item in (plan.get('payload') or {}).get('items') or []]}

    def sources_page(request, *, selected_source=None, selected_action=None):
        kind = source_kind(request.query_params.get('kind') or None)
        try:
            offset = int(request.query_params.get('offset', '0'))
        except ValueError:
            raise HTTPException(400, 'Nieprawidłowa strona.') from None
        if offset < 0:
            raise HTTPException(400, 'Nieprawidłowa strona.')
        items = store.list_sources(limit=51, offset=offset, kind=kind)
        visible = items[:50]
        return page(request, section='sources', extra={
            'source_items': visible, 'source_kind': kind, 'source_offset': offset,
            'gap_history': store.collection_gap_history(),
            'source_more': len(items) > 50, 'selected_source': selected_source,
            'selected_action': selected_action,
            'source_actions': [store.get_action(key) for key in (selected_source or {}).get('action_ids', [])]})

    @application.get('/sources', response_class=HTMLResponse)
    def sources(request: Request):
        return sources_page(request)

    @application.get('/sources/{source_id}', response_class=HTMLResponse)
    def source_detail(request: Request, source_id: str):
        item = store.get_source(source_id)
        if item is None:
            raise HTTPException(404, 'Nie znaleziono źródła.')
        return sources_page(request, selected_source=item)

    @application.get('/actions/{action_id}', response_class=HTMLResponse)
    def action_detail(request: Request, action_id: str):
        action = store.get_action(action_id)
        if action is None:
            raise HTTPException(404, 'Nie znaleziono działania.')
        action = {**action, 'sources': [store.get_source(link['source_id']) for link in action.get('source_links', [])]}
        return sources_page(request, selected_action=action)

    @application.get('/preview', response_class=HTMLResponse)
    def preview(request: Request):
        return page(request, section='preview', extra={'agenda_preview': present_agenda(store.latest_agenda_plan(preview=True)) if hasattr(store, 'latest_agenda_plan') else None})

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
            group = store.get_proposal_group(group_id, current=decision_at)
            if not group or group['status'] != 'open' or group['stale'] or group['revision'] != revision:
                return conflict(request)
            store.resolve_proposal_group(group_id, decision, proposal_id=proposal_id, expected_revision=revision, current=decision_at)
        except (ValueError, KeyError):
            active = store.get_proposal_group(group_id, current=decision_at)
            if not active or active['status'] != 'open' or active['stale']:
                return conflict(request)
            raise HTTPException(400, 'Nie można zapisać tej decyzji. Odśwież ofertę i sprawdź dostępne terminy.') from None
        target = '/review'
        return_to = str(form.get('return_to', ''))
        group = store.get_proposal_group(group_id, current=decision_at)
        if group and return_to == 'message':
            from urllib.parse import quote
            target = '/messages/' + quote(str(group['message_id']), safe='')
        return RedirectResponse(target + '?notice=resolved', status_code=303)

    def conflict(request, proposal_id=None):
        latest = store.get_proposal(proposal_id) if proposal_id else None
        return page(request, section='review', status_code=409, extra={
            'conflict': True, 'current_proposal': latest,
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
                store.resolve_proposal(proposal_id, 'ignore' if action == 'reject' else action, changes,
                                       current=clock(), expected_revision=revision)
        except PastReview:
            errors = {'start': 'Termin już minął. Popraw datę albo odrzuć propozycję.'}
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
                                                stage='request', route=route.path, error=error)
                    raise

        application.add_middleware(CaptureUnhandled)

    application.state.demo_mode = demo_mode
    application.state.store = store
    return application


def app_factory():
    from .instance import create_instance_web
    return create_instance_web()
