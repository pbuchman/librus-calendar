#!/usr/bin/env python3
"""Exercise synthetic scenarios in Chrome against the loopback-only demo."""
import argparse
from datetime import date, datetime, timedelta
import html
from http.client import HTTPConnection, HTTPException
import socket
from pathlib import Path
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.ui_fixture import CALENDAR_EVENTS, DEMO_LABEL, SCENARIOS


def calendar_illustration():
    """Illustration only: this is neither an app calendar route nor Google UI."""
    monday = date(2030, 3, 4)
    first_hour, last_hour = 8, 20
    pixels_per_hour = 56
    days = ['Pon / Mon', 'Wt / Tue', 'Śr / Wed', 'Czw / Thu', 'Pt / Fri', 'Sob / Sat', 'Ndz / Sun']
    headings = ''.join(f'<div>{name}<strong>{(monday + timedelta(days=i)).day}</strong></div>' for i, name in enumerate(days))
    events = ''
    all_day = ''
    for event in CALENDAR_EVENTS:
        day_index = (date.fromisoformat(event['start'][:10]) - monday).days
        title = html.escape('[Librus] ' + event['title'])
        if event['all_day']:
            due = datetime.fromisoformat(event['due_at']).strftime('%H:%M')
            all_day += f'<div class="deadline" style="grid-column:{day_index+2}">{title} — do&nbsp;{due}</div>'
        else:
            start, end = (datetime.fromisoformat(event[key]) for key in ('start', 'end'))
            top = (start.hour + start.minute / 60 - first_hour) * pixels_per_hour
            height = (end - start).total_seconds() / 3600 * pixels_per_hour
            events += (
                f'<article style="--day:{day_index};top:{top}px;height:{height}px">'
                f'<b>{title}</b><small>{start:%H:%M}–{end:%H:%M}</small></article>'
            )
    hours = ''.join(
        f'<div class="hour" style="top:{(hour - first_hour) * pixels_per_hour}px"><span>{hour:02}:00</span></div>'
        for hour in range(first_hour, last_hour)
    )
    grid_height = (last_hour - first_hour) * pixels_per_hour
    return f'''<!doctype html>
<html lang="pl">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Demo calendar illustration</title>
<style>
* {{ box-sizing: border-box; }}
body {{ margin: 0; background: #f3f5f5; color: #243831; font: 15px system-ui, sans-serif; }}
main {{ max-width: 1320px; margin: auto; padding: 26px 36px; }}
.banner {{ background: #e7eee8; border: 1px solid #bdcec0; border-radius: 8px; padding: 12px 18px; font-weight: 700; }}
header {{ display: flex; justify-content: space-between; align-items: center; padding: 22px 0 18px; }}
h1 {{ margin: 0; font-size: 30px; letter-spacing: -1px; }}
header p {{ margin: 8px 0; color: #4a6054; }}
.pill {{ background: white; padding: 10px 16px; border-radius: 9px; border: 1px solid #d8e0da; }}
.calendar {{
    --time-column: 64px;
    --grid-line: #e0e7e2;
    background: white; border: 1px solid #d8e0da; border-radius: 12px; overflow: hidden;
}}
.headings, .all-day {{
    display: grid; grid-template-columns: var(--time-column) repeat(7, minmax(0, 1fr));
    border-bottom: 1px solid #dce4df;
}}
.headings {{ text-align: center; padding: 14px 0; color: #4a6054; }}
.headings strong {{ display: block; color: #243831; font-size: 24px; margin-top: 5px; }}
.all-day {{ min-height: 55px; align-items: center; }}
.all-day > span {{ font-size: 12px; text-align: center; color: #4a6054; }}
.deadline {{ font-size: 13px; background: #f3e9bd; border-radius: 5px; margin: 5px; padding: 6px 8px; color: #604b17; }}
.grid {{ height: {grid_height}px; position: relative; }}
.grid::before {{
    content: ""; position: absolute; inset: 0 0 0 var(--time-column);
    background: repeating-linear-gradient(to right, var(--grid-line) 0 1px, transparent 1px calc(100% / 7));
}}
.hour {{ position: absolute; width: 100%; border-top: 1px solid var(--grid-line); }}
.hour span {{ position: absolute; left: 12px; top: 5px; font-size: 13px; color: #4a6054; }}
article {{
    position: absolute;
    left: calc(var(--time-column) + (100% - var(--time-column)) * var(--day) / 7 + 5px);
    width: calc((100% - var(--time-column)) / 7 - 10px);
    background: #dae9e0; border-left: 3px solid #4d7660; border-radius: 5px;
    padding: 4px 8px; font-size: 14px; line-height: 16px;
}}
article small {{ display: block; margin-top: 2px; color: #345341; font-size: 12px; line-height: 14px; }}
footer {{ padding: 15px 0 0; color: #4a6054; font-size: 14px; }}
footer strong {{ color: #344f40; }}
</style>
<main>
    <div class="banner">{DEMO_LABEL}</div>
    <header>
        <div><h1>Kalendarz tygodniowy / Week view</h1><p>4–10 marca / March 2030 · Europe/Warsaw</p></div>
        <span class="pill">calendar@example.test</span>
    </header>
    <section class="calendar">
        <div class="headings"><div></div>{headings}</div>
        <div class="all-day"><span>cały dzień<br>all-day</span>{all_day}</div>
        <div class="grid">{hours}{events}</div>
    </section>
    <footer><strong>Lokalna ilustracja / Local illustration.</strong> Nie jest funkcją kalendarza aplikacji ani zrzutem Google Calendar.<br>
        Not an app calendar feature or a Google Calendar screenshot.</footer>
</main>
</html>'''


def offline_panels(folder):
    """Render the production templates with fictional, unconnected contexts for Chrome.

    These temporary responses are intercepted by Playwright, never served by a test
    endpoint on the application. OAuth actions are exercised in test_google_picker_web.
    """
    from contextlib import closing
    from unittest.mock import patch
    from fastapi.testclient import TestClient
    from app.core import AppStore
    from app.google_oauth import CalendarChoice, CalendarPanel
    from app.web import create_app
    from scripts.agenda_fixture import fixed_time, scenario_time
    from scripts.ui_fixture import DEMO_CONFIG, make_demo_app, seed_store

    start = scenario_time('audit') + timedelta(seconds=1)
    with fixed_time(start - timedelta(days=32)):
        store = AppStore(folder / 'clock.sqlite3', config=DEMO_CONFIG)
    with closing(store):
        store.set_writes_paused(False)
        with fixed_time(start):
            store.finish_sync_run(store.start_sync_run(trigger='manual'), 'ok')
        with patch.dict('os.environ', {'LIBRUS_SYNC_MINUTE': '15'}):
            panel = create_app(store, lambda: None, demo_mode=True, config=DEMO_CONFIG, now=lambda: current)
        with TestClient(panel, client=('127.0.0.1', 50000)) as client:
            configured = store.status
            for name, seconds, fetching in (
                ('before', 14 * 60 + 59, None), ('after', 15 * 60 + 1, None), ('ninety', 90 * 60, True),
                ('stale', 90 * 60 + 1, True), ('disabled', 90 * 60 + 2, False),
                ('resumed', 90 * 60 + 4, True), ('paused', 90 * 60 + 3, True)
            ):
                current = start + timedelta(seconds=seconds)
                store.set_writes_paused(name == 'paused')
                with patch.object(store, 'status', side_effect=lambda: dict(configured(), fetch_enabled=fetching)):
                    result = client.get('/activity/summary')
                    result.raise_for_status()
                    (folder / (name + '.html')).write_text(result.text, encoding='utf-8')

            response = client.get('/')
            response.raise_for_status()
            long_id = 'kalendarz-' + 'bardzodluganazwacelu' * 10 + '@example.test'
            option = CalendarChoice('fictional-id', long_id, 'Kalendarz szkoły', 'owner',
                                    'owner@example.test', 'Europe/Warsaw')
            picker = CalendarPanel('choose', 'owner@example.test', (option,), calendar_id=long_id)
            content = response.template.render(dict(response.context, google_calendar=picker,
                                               calendar_label=long_id, dev_mode=True))
            (folder / 'picker.html').write_text(content, encoding='utf-8')

            bad_plan = dict(latest_plan=dict(error_code='agenda_context_overflow',
                                             metadata=dict(input_bytes=100001, input_limit_bytes=100000)))
            with fixed_time(current):
                attempt = store.start_sync_run(trigger='manual')
            with patch.object(store, 'status', side_effect=lambda: dict(configured(), agenda=bad_plan)):
                running = client.get('/')
                running.raise_for_status()
                (folder / 'running.html').write_text(running.text, encoding='utf-8')
            current += timedelta(seconds=13)
            with fixed_time(current):
                store.finish_sync_run(attempt, 'failed', error_code='login_failed')
            for name, response in (
                ('attempt-refresh', client.get('/activity/summary')),
                ('attempt-reload', client.get('/activity?settings=diagnostics')),
            ):
                response.raise_for_status()
                (folder / (name + '.html')).write_text(response.text, encoding='utf-8')

    # Rare link contexts, rendered without sending an invalid or repeated decision.
    with closing(seed_store(folder / 'links.sqlite3', scenario='audit')) as store:
        with TestClient(make_demo_app(store, scenario='audit'), client=('127.0.0.1', 50000)) as client:
            def snapshot(name, path, **changes):
                response = client.get(path)
                response.raise_for_status()
                html = response.template.render(dict(response.context, **changes))
                (folder / (name + '.html')).write_text(html, encoding='utf-8')

            review = client.get('/review').context
            view, cards = review['view'], review['cards']
            offer = view['groups'][0]
            view['issues'] = [cards[0]['case']]
            cards[0]['proposal'].update(blocked_offer=True, blocked_offer_message_id=offer['message_id'])
            snapshot('issues', '/', view=view)
            snapshot('conflict', '/review', view=view, cards=cards, conflict=True,
                     proposal_id=cards[0]['proposal']['id'])
            snapshot('offer-conflict', '/review', conflict=True, group_id=offer['id'])
            gap = dict(kind='message', source_id=view['by_message']['audit-5'], blocking=True,
                       first_at=start.isoformat(), last_at=start.isoformat(), attempts=1,
                       code='fetch_failed', first_run='demo')
            recovered = dict(gap, first_at=(start - timedelta(days=2)).isoformat(),
                             last_at=(start - timedelta(days=1)).isoformat(), recovered_at=start.isoformat())
            del recovered['first_run']
            snapshot('gap', '/sources', gap_history=dict(open=[gap], recovered=[recovered]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path(__file__).resolve().parents[1]/'docs/assets')
    parser.add_argument('--qa-output', type=Path, default=Path(tempfile.gettempdir())/'librus-demo-qa')
    parser.add_argument('--node', default='node')
    parser.add_argument('--playwright-module', default='playwright')
    parser.add_argument('--browser-executable', default='', help='Optional existing Chromium/Chrome executable')
    parser.add_argument('--port', type=int, default=8796)
    parser.add_argument('--scenario', choices=SCENARIOS, default='default')
    parser.add_argument('--probe', choices=('mobile-focus', 'priority', 'covered-decision'),
                        help='Run one focused browser check instead of the full scenario')
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error('Use an unprivileged local port between 1024 and 65535.')
    if args.probe and args.scenario != ('history' if args.probe == 'covered-decision' else 'audit'):
        parser.error('Use audit for mobile-focus and priority, history for covered-decision.')
    try:
        with socket.create_server(('127.0.0.1', args.port)):
            pass
    except OSError as exc:
        raise RuntimeError('Demo port is unavailable. Choose another local port.') from exc
    args.output.mkdir(parents=True, exist_ok=True)
    args.qa_output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='librus-demo-render-') as scratch:
        if args.scenario == 'audit' and args.probe is None:
            offline_panels(Path(scratch))
        calendar = Path(scratch)/'calendar.html'
        calendar.write_text(calendar_illustration(), encoding='utf-8')
        with subprocess.Popen([sys.executable, str(Path(__file__).with_name('ui_fixture.py')), '--port', str(args.port), '--scenario', args.scenario], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE) as server:
            try:
                url = f'http://127.0.0.1:{args.port}'
                # The history fixture builds over a hundred entries before listening.
                deadline = time.monotonic() + 45
                while time.monotonic() < deadline:
                    if server.poll() is not None:
                        raise RuntimeError('Demo server stopped: ' + server.stderr.read().decode())
                    # Direct loopback only. Never use a proxy or follow a redirect.
                    connection = HTTPConnection('127.0.0.1', args.port, timeout=2)
                    try:
                        connection.request('GET', '/')
                        with connection.getresponse() as response:
                            if response.status != 200 or DEMO_LABEL.encode() not in response.read():
                                raise RuntimeError('Unexpected response on demo port.')
                        break
                    except (OSError, HTTPException):
                        time.sleep(0.1)
                    finally:
                        connection.close()
                else:
                    raise RuntimeError('Demo server did not become ready.')
                subprocess.run([args.node, str(Path(__file__).with_name('render_demo.cjs')), url,
                                str(args.output.resolve()), str(calendar), str(args.qa_output.resolve()),
                                args.playwright_module, args.browser_executable, args.scenario, args.probe or ''], check=True)
            finally:
                server.terminate()
                try:
                    server.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    server.kill()
    print(f'{args.probe or args.scenario} synthetic checks complete. Evidence in {args.qa_output}')


if __name__ == '__main__':
    main()
