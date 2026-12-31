#!/usr/bin/env python3
"""Deterministic, synthetic UI demo. No Librus, Codex or Calendar clients."""
from __future__ import annotations
import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import tempfile
from zoneinfo import ZoneInfo
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import AppConfig
from app.core import AppStore
from app.web import create_app
from scripts.agenda_fixture import SCENARIOS, fixed_time, make_synthetic_sync, scenario_time, seed_acceptance

DEMO_NOW = datetime(2030, 3, 6, 10, 15, tzinfo=ZoneInfo('Europe/Warsaw'))
DEMO_STAMP = DEMO_NOW.isoformat()
DEMO_LABEL = 'Demo — dane fikcyjne / fictional data'
DEMO_CONFIG = AppConfig( calendar_id='calendar@example.test', calendar_owner='owner@example.test',
                        state_path=Path('demo-state-unused.sqlite3'), credentials_path=Path('demo-credentials-unused.json'))

# Newly authored synthetic messages; no private source messages were reused.
MESSAGES = [
    {'id': 'demo-training-choice', 'subject': 'Szkolenie pierwszej pomocy — wybierz jeden termin',
     'sender': 'Anna Demonstracyjna · trenerka demo', 'sent_at': '2030-03-06T10:00:00+01:00',
     'text': 'Zapraszamy na jedno dobrowolne szkolenie pierwszej pomocy. Proszę wybrać jeden z trzech terminów: 5 marca 2030 od 16:00 do 18:00 w sali A; 9 marca 2030 od 10:00 do 12:00 w sali C; 12 marca 2030 od 17:00 do 19:00 w centrum szkoleniowym przy ulicy Przykładowej 8. To alternatywy tej samej oferty, nie cykl spotkań.\n\nWiadomość demonstracyjna — dane fikcyjne.', 'attachment_count': 0},
    {'id': 'demo-training-series', 'subject': 'Cykl zajęć teatralnych — dwa spotkania',
     'sender': 'Olga Przykładowa · nauczycielka demo', 'sent_at': '2030-03-06T07:00:00+01:00',
     'text': 'Dobrowolny cykl teatralny obejmuje dwa osobne spotkania: 11 marca 2030 od 16:00 do 17:00 w sali T oraz 18 marca 2030 od 16:00 do 17:00 w sali T. Uczestnicy biorą udział w obu spotkaniach.\n\nWiadomość demonstracyjna — dane fikcyjne.', 'attachment_count': 0},
    {'id': 'demo-trip', 'subject': 'Wyjście klasy do planetarium', 'sender': 'Marta Fikcyjna · nauczycielka demo',
     'sent_at': '2030-03-06T09:30:00+01:00',
     'text': 'Dzień dobry!\n\n8 marca 2030 klasa odwiedzi planetarium. Zbiórka przed szkołą o 08:30, powrót o 12:00. Proszę spakować wodę i małą przekąskę.\n\nMarta Fikcyjna\nWiadomość demonstracyjna — dane fikcyjne.', 'attachment_count': 0},
    {'id': 'demo-robotics', 'subject': 'Koło robotyki — zapisy na warsztaty', 'sender': 'Tomasz Przykładowy · nauczyciel demo',
     'sent_at': '2030-03-06T08:20:00+01:00',
     'text': 'Zapraszamy chętne osoby na dodatkowe warsztaty robotyki 9 marca 2030, od 15:00 do 16:30 w pracowni R. Udział jest dobrowolny i wymaga zapisu przez rodzica.\n\nTomasz Przykładowy\nWiadomość demonstracyjna — dane fikcyjne.', 'attachment_count': 0},
    {'id': 'demo-meeting', 'subject': 'Spotkanie rodziców w sali B', 'sender': 'Marta Fikcyjna · nauczycielka demo',
     'sent_at': '2030-03-05T16:40:00+01:00',
     'text': 'Spotkanie rodziców odbędzie się 7 marca 2030 od 17:30 do 18:30 w sali B. Omówimy plan pracy na kolejny miesiąc.\n\nMarta Fikcyjna\nWiadomość demonstracyjna — dane fikcyjne.', 'attachment_count': 0},
    {'id': 'demo-consent', 'subject': 'Zgoda na szkolne wyjście — termin', 'sender': 'Jan Testowy · sekretariat demo',
     'sent_at': '2030-03-05T12:00:00+01:00',
     'text': 'Prosimy dostarczyć podpisaną zgodę na szkolne wyjście do 7 marca 2030 do godziny 18:00. Formularz otrzymali Państwo podczas spotkania.\n\nJan Testowy\nWiadomość demonstracyjna — dane fikcyjne.', 'attachment_count': 0},
    {'id': 'demo-bulletin', 'subject': 'Biblioteka — nowa półka z książkami', 'sender': 'Ewa Demonstracyjna · biblioteka demo',
     'sent_at': '2030-03-04T11:00:00+01:00',
     'text': 'W bibliotece pojawiła się nowa półka z opowieściami o kosmosie. Zapraszamy do czytania w wolnej chwili. Ta informacja nie zawiera terminu wydarzenia.\n\nEwa Demonstracyjna\nWiadomość demonstracyjna — dane fikcyjne.', 'attachment_count': 0},
]
MESSAGES.append({'id':'demo-rejected-club','subject':'Klub szachowy — zaproszenie',
    'sender':'Jan Demonstracyjny · nauczyciel demo','sent_at':'2030-03-04T09:00:00+01:00',
    'text':'Dobrowolny klub szachowy spotyka się 14 marca 2030 od 16:00 do 17:00. Udział wymaga zapisu rodzica. Wiadomość demonstracyjna — dane fikcyjne.',
    'attachment_count':0})

CALENDAR_EVENTS = [
    {'message_id': 'demo-trip', 'title': 'Wyjście do planetarium', 'start': '2030-03-08T08:30:00+01:00', 'end': '2030-03-08T12:00:00+01:00', 'all_day': False,
     'quote': '8 marca 2030 klasa odwiedzi planetarium. Zbiórka przed szkołą o 08:30, powrót o 12:00.'},
    {'message_id': 'demo-meeting', 'title': 'Spotkanie rodziców', 'start': '2030-03-07T17:30:00+01:00', 'end': '2030-03-07T18:30:00+01:00', 'all_day': False,
     'quote': 'Spotkanie rodziców odbędzie się 7 marca 2030 od 17:30 do 18:30 w sali B.'},
    {'message_id': 'demo-consent', 'title': 'Dostarczyć zgodę na wyjście', 'start': '2030-03-07', 'end': None, 'all_day': True, 'temporal_kind': 'deadline', 'due_at': '2030-03-07T18:00:00+01:00',
     'quote': 'Prosimy dostarczyć podpisaną zgodę na szkolne wyjście do 7 marca 2030 do godziny 18:00.'},
]


def seed_store(path: Path, scenario='default') -> AppStore:
    """Explicit demo DB/config; no home configuration or external clients."""
    if scenario.startswith('evaluation'):
        # macOS temp directories may enter through /var, an alias of /private/var.
        path = path.resolve()
        directory = path.parent / ('live-' + path.stem)
        directory.mkdir(mode=0o700)
        path = directory / path.name
    if scenario != 'default':
        now = scenario_time(scenario)
        with fixed_time(now - timedelta(days=45)):
            store = AppStore(path, config=DEMO_CONFIG)
        try:
            with fixed_time(now):
                seed_acceptance(store, scenario, now)
            return store
        except Exception:
            store.close()
            raise
    with patch('app.core.utcnow', return_value=DEMO_STAMP):
        return _seed_store(path)


def _seed_store(path: Path) -> AppStore:
    store = AppStore(path, config=DEMO_CONFIG)
    by_message = {item['message_id']: item for item in CALENDAR_EVENTS}
    for message in MESSAGES:
        store.save_message(message)
        event = by_message.get(message['id'])
        proposals = []
        if event:
            proposals = [{'kind': 'create', 'title': event['title'], 'description': DEMO_LABEL,
                          'start': event['start'], 'end': event['end'], 'all_day': event['all_day'],
                          'temporal_kind': event.get('temporal_kind', 'event'), 'due_at': event.get('due_at'),
                          'activity_scope': 'school', 'confidence': 'high', 'needs_review': False,
                          'source_quote': event['quote'], 'event_id': None}]
        elif message['id'] == 'demo-training-choice':
            evidence = 'Proszę wybrać jeden z trzech terminów'
            terms = [('2030-03-05T16:00:00+01:00', '2030-03-05T18:00:00+01:00', 'Sala A'),
                     ('2030-03-09T10:00:00+01:00', '2030-03-09T12:00:00+01:00', 'Sala C'),
                     ('2030-03-12T17:00:00+01:00', '2030-03-12T19:00:00+01:00', 'Centrum szkoleniowe, ul. Przykładowa 8')]
            proposals = [dict(kind='create', title='Szkolenie pierwszej pomocy', description=place,
                             start=start, end=end, all_day=False, activity_scope='extracurricular',
                             confidence='high', needs_review=True, review_reason='Wybierz jeden termin szkolenia.',
                             source_quote=evidence, event_id=None, alternative_group='first-aid-choice',
                             alternative_group_evidence=evidence) for start, end, place in terms]
        elif message['id'] == 'demo-training-series':
            proposals = [dict(kind='create', title=f'Cykl teatralny — spotkanie {index}', description='Sala T',
                             start=f'2030-03-{day}T16:00:00+01:00', end=f'2030-03-{day}T17:00:00+01:00',
                             all_day=False, activity_scope='extracurricular', confidence='high', needs_review=True,
                             review_reason='Potwierdź udział w zajęciach dodatkowych.',
                             source_quote='Uczestnicy biorą udział w obu spotkaniach.', event_id=None)
                          for index, day in enumerate(('11', '18'), 1)]
        elif message['id'] == 'demo-rejected-club':
            proposals=[dict(kind='create',title='Dobrowolny klub szachowy',description=DEMO_LABEL,
                start='2030-03-14T16:00:00+01:00',end='2030-03-14T17:00:00+01:00',all_day=False,
                activity_scope='extracurricular',confidence='high',needs_review=True,
                review_reason='Potwierdź udział w klubie.',event_id=None,
                source_quote='Dobrowolny klub szachowy spotyka się 14 marca 2030 od 16:00 do 17:00.')]
        elif message['id'] == 'demo-robotics':
            proposals = [{'kind': 'create', 'title': 'Dodatkowe warsztaty robotyki', 'description': DEMO_LABEL,
                          'start': '2030-03-09T15:00:00+01:00', 'end': '2030-03-09T16:30:00+01:00',
                          'all_day': False, 'activity_scope': 'extracurricular', 'confidence': 'high', 'needs_review': True,
                          'review_reason': 'Zajęcia dodatkowe wymagają potwierdzenia udziału. Zatwierdź dopiero po podjęciu decyzji o zapisaniu dziecka.',
                          'source_quote': 'Udział jest dobrowolny i wymaga zapisu przez rodzica.', 'event_id': None}]
        store.save_proposals(message['id'], proposals, current=DEMO_NOW, metadata={
            'model': 'synthetic-fixture (no model called)', 'effort': 'none',
            'prompt_version': 'demo-v1', 'decision_reason': 'Synthetic fixture; no AI analysis or calendar write occurred.'})
    rejected=next(item for item in store.list_proposals() if item['message_id']=='demo-rejected-club')
    store.resolve_proposal(rejected['id'],'ignore')
    # Fake locally verified snapshots; never contact an external calendar.
    for operation in store.queue_operations(current=DEMO_NOW):
        snapshot = {**operation['event'], 'id': 'demo-event-' + operation['message_id']}
        store.record_result(operation['operation_id'], {'status': 'applied', 'event_id': snapshot['id'], 'snapshot': snapshot})
    with store.db:
        for table, columns in {'messages': ['fetched_at', 'analyzed_at'], 'proposals': ['created_at', 'updated_at'],
                               'operations': ['created_at', 'updated_at'], 'events': ['updated_at'], 'analysis_audit': ['analyzed_at']}.items():
            for column in columns:
                store.db.execute(f'UPDATE {table} SET {column}=?', (DEMO_STAMP,))
        store.db.execute("INSERT INTO sync_runs(id,started_at,finished_at,stage,result,error_code,duration_seconds) VALUES ('demo-run',?,?,'complete','ok',NULL,12)", (DEMO_STAMP, DEMO_STAMP))
    for key, value in {'health_initialized_at': DEMO_STAMP, 'last_sync': DEMO_STAMP,
                       'last_successful_sync': DEMO_STAMP, 'writes_paused': 'false',
                       'writes_paused_since': '', 'consecutive_sync_failures': '0'}.items():
        store.set_setting(key, value)
    seed_sources(store)
    return store


def seed_sources(store):
    """Synthetic multi-source state; no collector, attachment or model calls."""
    from app.source_store import source_identity
    fixtures = [
        ('announcement', 'demo-trip-announcement', 'Wyjście do planetarium — ogłoszenie',
         '8 marca 2030 klasa odwiedzi planetarium. Zbiórka przed szkołą o 08:30.', 'linked',
         'Ta sama szkolna wycieczka: powiązano z istniejącym działaniem.'),
        ('school_event', 'demo-trip-calendar', 'Planetarium — terminarz',
         '8 marca 2030 od 08:30 do 12:00. Zbiórka przed szkołą, sala P.', 'enriched',
         'Terminarz uzupełnia miejsce tej samej wycieczki.'),
        ('announcement', 'demo-optional-reminder', 'Materiały na lekcję plastyki',
         'Na 11 marca 2030 chętni mogą przynieść kolorowy papier.', 'added',
         'Opcjonalne szkolne przypomnienie; fikcyjny wynik bez zapisu.'),
        ('school_event', 'demo-extra-review', 'Zajęcia dodatkowe — nieznany udział',
         'Warsztaty dodatkowe 12 marca 2030 o 16:00; udział po zapisaniu.', 'review',
         'Udział w zajęciach dodatkowych wymaga decyzji rodzica.'),
        ('announcement', 'demo-undated', 'Możliwe nowe koło szachowe',
         'Jeżeli zbierze się grupa, rozważymy nowe koło. Termin nieustalony.', 'ignored',
         'Warunkowa informacja bez daty: bez wpisu w kalendarzu.'),
        ('announcement', 'demo-attachment', 'Materiały biblioteczne w załączniku',
         'Przesyłamy materiały do samodzielnego przejrzenia. Bez terminu wydarzenia.', 'ignored',
         'Załącznik nieanalizowany; informacja bez daty pozostaje poza kalendarzem.'),
        ('announcement', 'demo-rejected-announcement', 'Klub szachowy — ponowne ogłoszenie',
         'Dobrowolny klub szachowy spotyka się 14 marca 2030 od 16:00 do 17:00. Udział wymaga zapisu rodzica.',
         'ignored', 'Zachowano wcześniejsze odrzucenie udziału przez rodzica.'),
        ('school_event', 'demo-incomplete', 'Wpis wymagający ponowienia analizy',
         'Szkolny konkurs odbędzie się 13 marca 2030 o 10:00.', 'analysis_incomplete',
         'Fikcyjny limit czasu analizy; wynik nie jest kompletny.'),
    ]
    batch = {'learner': {'id':'demo-learner','class_id':'demo-class'}, 'status':'ok',
             'complete_kinds':['announcement','school_event','substitution'], 'sources':[
        {'kind':kind,'upstream_id':upstream,'learner_id':'demo-learner','title':title,
         'sender':'Sekretariat demonstracyjny','published_at':DEMO_STAMP,'updated_at':None,
         'text':text,'url':'','metadata':{'attachment_count':int(upstream=='demo-attachment')}}
        for kind,upstream,title,text,outcome,reason in fixtures]}
    store.ingest_sources(batch)
    trip = next(item for item in store.list_proposals() if item['message_id']=='demo-trip')
    with store.db:
        for kind,upstream,title,text,outcome,reason in fixtures:
            sid=source_identity(kind,upstream,'demo-learner')
            store.db.execute("UPDATE sources SET status=?,outcome=?,reason=?,analyzed_at=? WHERE id=?",
                             ('failed' if outcome=='analysis_incomplete' else 'analyzed',outcome,reason,DEMO_STAMP,sid))
            if outcome in {'linked','enriched'}:
                source=store.get_source(sid)
                store.db.execute('INSERT INTO action_sources VALUES (?,?,?,?,?,?)',
                                 (trip['id'],sid,source['content_hash'],text,outcome,DEMO_STAMP))
    optional=source_identity('announcement','demo-optional-reminder','demo-learner')
    planned={'kind':'create','title':'Przynieść kolorowy papier (opcjonalnie)',
        'start':'2030-03-11','end':None,'all_day':True,'optional':True,'confidence':'high',
        'activity_scope':'school','source_quote':'Na 11 marca 2030 chętni mogą przynieść kolorowy papier.',
        'review_reason':'Opcjonalne zwykłe przypomnienie szkolne; wyłącznie podgląd.'}
    linked=source_identity('announcement','demo-trip-announcement','demo-learner')
    calendar_source=source_identity('school_event','demo-trip-calendar','demo-learner')
    rejected=next(item for item in store.list_proposals() if item['message_id']=='demo-rejected-club')
    rejected_source=source_identity('announcement','demo-rejected-announcement','demo-learner')
    def item(operation, ids, action=None, target=None, reason=''):
        return dict(operation=operation, action_id=target, proposal_id=target,
                    sources=[{'source_id': sid, 'source_hash': store.get_source(sid)['content_hash']} for sid in ids],
                    reason=reason, action=action, review_change=None, offer_group_id=None,
                    new_offer_key=None, candidate_action_ids=[])
    plan={'snapshot_hash':'synthetic-demo-snapshot','decision_reason':DEMO_LABEL,
          'items':[item('create',[optional],planned,reason='Opcjonalne szkolne przypomnienie, bez zapisu w podglądzie.'),
                   item('link',[source_identity('message',trip['message_id']),linked,calendar_source],target=trip['id'],
                        reason='To samo wyjście w trzech źródłach: jedno działanie i jeden wpis.'),
                   item('ignore',[rejected_source],target=rejected['id'],
                        reason='Zachowano wcześniejsze odrzucenie udziału przez rodzica.')]}
    metadata={'model':'synthetic-fixture','effort':'none','prompt_version':'demo-simple-agenda',
              'source_collection_at':DEMO_STAMP,'sources_refreshed_by_preview':False}
    with store.db:
        store.db.execute('INSERT INTO agenda_plans VALUES (?,?,?,?,?,?,NULL)',
                         ('demo-agenda-preview','synthetic-demo-snapshot',json.dumps(plan),json.dumps(metadata),'preview',DEMO_STAMP))


def make_demo_app(store: AppStore, port=8795, scenario='default'):
    evaluation = None
    if scenario.startswith('evaluation'):
        from scripts.agenda_fixture import SyntheticEvaluation
        evaluation = SyntheticEvaluation(store, scenario)
    sync = make_synthetic_sync(store, scenario, scenario_time(scenario))
    with patch.dict('os.environ', {'LIBRUS_SYNC_MINUTE': '0' if scenario == 'default' else '15'}):
        app = create_app(store, sync_request=sync, config=store.config, allow_local=True,
                         hosts={f'127.0.0.1:{port}', f'localhost:{port}', 'testserver'},
                         demo_mode=True, now=lambda: sync.now, evaluation=evaluation)
    app.state.demo_time = lambda: sync.now.astimezone(timezone.utc).isoformat()
    return app


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8795)
    parser.add_argument('--scenario', choices=SCENARIOS, default='default')
    args = parser.parse_args(argv)
    if not 1024 <= args.port <= 65535:
        parser.error('Use an unprivileged local port between 1024 and 65535.')
    import uvicorn
    with tempfile.TemporaryDirectory(prefix='librus-public-demo-') as directory:
        store = seed_store(Path(directory) / 'state.sqlite3', args.scenario)
        try:
            print(f'{DEMO_LABEL}\nOffline demo: http://127.0.0.1:{args.port}', flush=True)
            app = make_demo_app(store, args.port, args.scenario)
            with patch('app.core.utcnow', side_effect=app.state.demo_time):
                uvicorn.run(app, host='127.0.0.1', port=args.port,
                            proxy_headers=False, access_log=False, log_level='warning')
        finally:
            store.close()


if __name__ == '__main__':
    main()
