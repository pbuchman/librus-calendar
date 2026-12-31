#!/usr/bin/env python3
"""Prepare fictional Librus responses and audit the real UI in Chrome."""
from argparse import ArgumentParser
from contextlib import closing
from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient
from app.google_oauth import CalendarChoice, CalendarPanel
from app.web import REVIEW_PAGE_SIZE
from scripts.agenda_fixture import fixed_time
from scripts.render_demo import offline_panels
from scripts.ui_fixture import make_demo_app, scenario_time, seed_store


CLIENT = {'client': ('127.0.0.1', 50000)}


def fixtures(scratch):
    offline_panels(scratch)
    pages = []

    def capture(name, url, response, ready='#main', *, status=200, open_steps=(), fill=None, return_to=None, summary_failure=False):
        if response.status_code != status:
            raise RuntimeError(f'{name} {url}: expected HTTP {status}, got {response.status_code}')
        (scratch / f'{name}.html').write_bytes(response.content)
        pages.append(dict(name=name, seed=seed, url=url, ready=ready, status=status,
                          openSteps=open_steps, fill=fill, returnTo=return_to, summaryFailure=summary_failure,
                          contentType=response.headers['content-type']))

    for seed in ('default', 'audit', 'empty', 'failure', 'history', 'evaluation', 'evaluation-empty'):
        with fixed_time(scenario_time(seed)), closing(seed_store(scratch / (seed + '.sqlite3'), seed)) as store:
            with TestClient(make_demo_app(store, scenario=seed), **CLIENT) as client:
                def get(name, url, ready='#main', **kwargs):
                    capture(name, url, client.get(url), ready, **kwargs)

                (scratch / f'summary-{seed}.html').write_bytes(client.get('/activity/summary').content)
                if seed == 'default':
                    get('agenda', '/', '.entry')
                    get('settings', '/', '#settings[open]', open_steps=('#settings > summary',))
                    get('inbox', '/messages', '#menu-messages[aria-current]')
                    message_url = '/messages/demo-trip#detail'
                    get('message-detail', message_url, '#detail', return_to='/messages')
                    get('offer-details', '/messages/demo-training-choice#detail', '#detail', return_to='/messages')
                    get('sources', '/sources', '#tab-sources[aria-current=page]')
                    get('sources-filtered', '/sources?kind=school_event', '#tab-sources[aria-current=page]')
                    action = client.get(message_url).context['view']['by_message']['demo-trip']
                    source = client.get('/sources').context['view']['source_by_id'][action]
                    get('source-detail', f'/sources/{action}#detail', '#detail', return_to='/sources')
                    get('action-detail', f'/actions/{source["action_ids"][0]}#detail', '#detail', return_to='/')
                    get('preview', '/preview', '#menu-preview[aria-current]')
                    get('not-found', '/messages/fictional-missing', 'body', status=404)
                elif seed == 'audit':
                    get('agenda-audit', '/', '.entry')
                    get('agenda-undated', '/#undated', '#undated')
                    get('diagnostics', '/', '.diagnostic-table', open_steps=('#settings > summary', '.technical details > summary'))
                    get('review', '/review', '.proposal')
                    get('review-evidence', '/review', '.proposal .evidence[open]', open_steps=('.proposal .evidence > summary',))
                    get('review-draft', '/review', '[data-unsaved]:not([hidden])',
                        fill=('.decision-form input[name="title"]', 'Zmieniony tytuł demonstracyjny'))
                    review = client.get('/review').context
                    proposal = next(card['proposal'] for card in review['cards']
                                    if card['type'] == 'proposal' and card['proposal']['kind'] != 'cancel')
                    invalid = dict(proposal['original'], csrf=review['csrf'], expected_revision=proposal['revision'],
                                   action='approve', title='')
                    response = client.post('/proposals/' + proposal['id'], data=invalid, headers={'Origin': 'http://testserver'})
                    capture('review-invalid', '/review', response, '[aria-invalid="true"]', status=422)
                elif seed == 'empty':
                    get('agenda-empty', '/', '#empty-history')
                    get('review-empty', '/review', '.decisions .empty')
                    get('preview-empty', '/preview', '#menu-preview[aria-current]')
                    get('inbox-empty', '/messages', '#menu-messages[aria-current]')
                    get('sources-empty', '/sources', '#tab-sources[aria-current=page]')
                elif seed == 'failure':
                    get('activity-failure', '/activity', '#menu-activity[aria-current]')
                    get('review-recovery', '/review', '.proposal')
                    get('sync-notice', '/?notice=sync', '.notice[role="status"]')
                    get('refresh-error', '/', '.refresh-error:not([hidden])', summary_failure=True)
                    activity = client.get('/activity?period=7d').context['activity']
                    run = next(run for run in activity['runs'] if run['error_code'])
                    get('activity-run-error', f'/activity?period=7d&run_id={run["id"]}#run', '#run details[open]',
                        open_steps=('#run details > summary',), return_to='/activity')
                elif seed == 'history':
                    get('agenda-history', '/?history=1', '#agenda-switch', return_to='/')
                    get('activity', '/activity', '#menu-activity[aria-current]')
                    get('activity-week', '/activity?period=7d', '#menu-activity[aria-current]')
                    get('review-page-two', f'/review?offset={REVIEW_PAGE_SIZE}', '.proposal', return_to='/review')
                    activity = client.get('/activity').context['activity']
                    run = next(iter(activity['runs']))
                    get('activity-run', f'/activity?run_id={run["id"]}', '#run', return_to='/activity')
                else:
                    get(seed, '/evaluation', '.evaluation')
                    if seed == 'evaluation-empty':
                        continue
                    complete = '/evaluation/' + '3' * 32
                    get('evaluation-running', '/evaluation/' + '1' * 32, '#progress')
                    get('evaluation-interrupted', '/evaluation/' + '2' * 32, '#progress')
                    get('evaluation-complete', complete, '#progress', open_steps=('#variant-B details > summary',))
                    get('evaluation-gaps', '/evaluation/' + '4' * 32, '#eval-gaps[open]', open_steps=('#eval-gaps > summary',))
                    get('evaluation-hour', complete + '?day=2030-03-02', '#eval-hour-10[open]',
                        open_steps=('#eval-hour-10 > summary', '#eval-hour-10 details > summary'))
                    data = client.get(complete + '?filter=B').context
                    case_url = data['cases'][0]['path'] + '?filter=B'
                    get('evaluation-case', case_url, '#eval-rating details[open]',
                        open_steps=('#eval-rating details > summary',), return_to=complete + '?filter=B')
                    case = client.get(case_url).context
                    stale_rating = client.post(case['label_url'], data=dict(csrf=case['csrf'], selection='none',
                                               expected_revision='999'), headers={'Origin': 'http://testserver'})
                    capture('evaluation-conflict', case_url, stale_rating, '#rating [role="alert"]', status=409)
                    get('evaluation-source', case_url + '#source-evidence', '#source-evidence details[open]',
                        open_steps=('#source-evidence summary',), return_to=case_url)

    seed = 'audit'
    for name, url, ready in (
        ('picker', '/', '#google-calendar select'), ('running', '/', '.technical [role="alert"]'),
        ('issues', '/', '#digest-issues'), ('conflict', '/review', '[role="alert"]'),
        ('offer-conflict', '/review', '[role="alert"]'), ('gap', '/sources', '[aria-label="Problemy z danymi"]'),
    ):
        steps = {'running': ('#settings > summary',),
                 'gap': ('#source-health > summary', '[aria-label="Problemy z danymi"] summary')}.get(name, ())
        pages.append(dict(name=name, seed=seed, url=url, ready=ready, status=200, openSteps=steps))
    stages = {'unconnected': ('unconnected', None), 'reconnect': ('reconnect', 'google_failed'),
              'connected': ('connected', 'google_connected'), 'unavailable': ('unavailable', 'google_busy')}
    with closing(seed_store(scratch / 'oauth.sqlite3')) as store:
        with TestClient(make_demo_app(store), **CLIENT) as client:
            response = client.get('/')
            owner = CalendarChoice('fictional-owner', 'calendar@example.test', 'Szkolny terminarz',
                                   'owner', 'owner@example.test', 'Europe/Warsaw')
            writer = replace(owner, role='writer')
            panels = {name: (CalendarPanel(status, owner.data_owner), notice) for name, (status, notice) in stages.items()}
            panels.update({
                'no-calendars': (CalendarPanel('choose', owner.data_owner), None),
                'confirm': (CalendarPanel('preview', owner.data_owner, selected=owner,
                                          confirmation='fictional-confirmation', can_confirm=True), None),
                'writer': (CalendarPanel('preview', writer.data_owner, selected=writer), None),
            })
            for name, (panel, notice) in panels.items():
                name = 'picker-' + name
                html = response.template.render(dict(response.context, google_calendar=panel, notice=notice))
                (scratch / f'{name}.html').write_text(html, encoding='utf-8')
                pages.append(dict(name=name, seed='default', url='/', ready='#google-calendar', status=200,
                                  openSteps=() if notice or panel.status in ('choose', 'preview') else ('#settings > summary',)))

    for page in pages:
        page['clock'] = scenario_time(page['seed']).isoformat()
        page.setdefault('contentType', 'text/html; charset=utf-8')
    (scratch / 'manifest.json').write_text(json.dumps(pages), encoding='utf-8')


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--playwright-module', default='playwright')
    parser.add_argument('--axe-module', default='axe-core')
    parser.add_argument('--browser-executable', default='')
    parser.add_argument('--node', default='node')
    parser.add_argument('--revision', default='unspecified', help='Label for the audited source revision')
    parser.add_argument('--report-only', action='store_true', help='Record findings without failing the accessibility gates')
    parser.add_argument('--state', action='append', default=[], help='Run an individual fixture (repeat if needed)')
    args = parser.parse_args()
    output = args.output.resolve()
    if output.is_relative_to(ROOT):
        parser.error('Write the audit output outside the checkout.')
    output.mkdir(parents=True, exist_ok=True)
    modules = [str(Path(name).resolve()) if Path(name).exists() else name
               for name in (args.playwright_module, args.axe_module)]
    browser = str(Path(args.browser_executable).resolve()) if args.browser_executable else ''
    with TemporaryDirectory(prefix='librus-material-audit-') as scratch:
        scratch = str(Path(scratch).resolve())
        fixtures(Path(scratch))
        command = [args.node, str(ROOT / 'scripts/material_audit.cjs'), scratch, str(output),
                   *modules, browser, args.revision,
                   'report' if args.report_only else 'check', *args.state]
        return subprocess.run(command, cwd=ROOT, check=False).returncode


if __name__ == '__main__':
    raise SystemExit(main())
