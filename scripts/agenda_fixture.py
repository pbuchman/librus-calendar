"""Fictional offline acceptance data. Never import this module into the deployed application."""
from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from app.activity import run_context
from app.agenda import materialize_plan
from app.agenda_incremental import assemble_incremental_snapshot
from app.core import AppStore, WARSAW
from app.data_admin import prune_state
from app.health_state import PROBE_FIELDS
from app.preferences import enable_preferences, preference_snapshot
from app.runtime_contract import event_fingerprint
from app.source_admin import write_private_json
from app.source_store import source_identity

SCENARIOS = ('default', 'audit', 'empty', 'failure', 'history', 'evaluation', 'evaluation-empty')
LEARNER = {'id': 'demo-learner', 'class_id': 'demo-class'}
MINUTE = 15


def scenario_time(scenario: str) -> datetime:
    if scenario in ('audit','evaluation'):
        return datetime(2030, 12, 29, 9, 59, 59, tzinfo=WARSAW)
    if scenario == 'history':
        return datetime(2030, 12, 29, 10, 17, tzinfo=WARSAW)
    if scenario == 'failure':
        return datetime(2030, 3, 6, 10, 17, tzinfo=WARSAW)
    if scenario not in SCENARIOS:
        raise ValueError('Unknown demo scenario')
    return datetime(2030, 3, 6, 10, 15, tzinfo=WARSAW)


@contextmanager
def fixed_time(now):
    stamp = now.astimezone(timezone.utc).isoformat()
    with patch('app.core.utcnow', return_value=stamp), patch('app.agenda.utcnow', return_value=stamp), \
         patch('app.data_admin.utcnow', return_value=stamp):
        yield


@contextmanager
def _run(store, when, *, trigger='timer', result='ok', error=None, collection_close=None):
    with fixed_time(when):
        rid = store.start_sync_run(trigger=trigger)
        with run_context(rid, preview=False):
            yield rid
    if result != 'running':
        with fixed_time(when.astimezone(timezone.utc) + timedelta(seconds=5)):
            store.finish_sync_run(rid, result, error, collection_close=collection_close)


def _diagnostics(store, rid):
    stamp, = store.db.execute('SELECT started_at FROM sync_runs WHERE id=?', (rid,)).fetchone()
    probe = dict.fromkeys(PROBE_FIELDS)
    probe.update(attempt_number=1, model='google-calendar-rest', effort='none', started_at=stamp, result='running')
    store.record_probe_attempt(rid, probe)
    store.record_probe_attempt(rid, dict(probe, result='ok', completed_at=stamp))
    for count in range(1, 10):
        entry = dict(phase='reconcile', state='running', requested_count=count, received_count=0,
                     duration_seconds=0.0, process_code=None, started_count=0, completed_count=0)
        store.record_sync_diagnostic(rid, entry)
        store.record_sync_diagnostic(rid, dict(entry, state='completed', requested_count=count, received_count=count,
                                               duration_seconds=0.2, process_code=0, started_count=count,
                                               completed_count=count))


def _message(store, now, mid, title, body, *, attachments=0):
    store.save_message(dict(id=mid, sent_at=now.isoformat(), subject=title, text=body,
                            sender='Zespół szkoły demonstracyjnej', attachment_count=attachments))
    return source_identity('message', mid)


def _source(store, now, kind, uid, title, body):
    data = dict(kind=kind, upstream_id=uid, learner_id=LEARNER['id'], title=title, text=body, metadata={},
                published_at=None if kind == 'substitution' else now.isoformat(), sender='Szkoła demonstracyjna')
    # Publication belongs to the item. Observation belongs to the current run's clock.
    store.ingest_sources(dict(learner=LEARNER, sources=[data], complete_kinds=[]))
    return source_identity(kind, uid, LEARNER['id'])


def _term(title, start, *, due=None, scope='school'):
    timed = isinstance(start, datetime)
    return dict(title=title, description='Dane fikcyjne', start=start.isoformat(),
                end=(start + timedelta(hours=1)).isoformat() if timed else None, all_day=not timed,
                temporal_kind='deadline' if due else 'event', due_at=due.isoformat() if due else None,
                activity_scope=scope, optional=False)


def _item(sources, action, *, operation='create', change=None, target=None, offer=None, basis=None, reason=None):
    return dict(operation=operation, action_id=target, candidate_action_ids=[], sources=sources,
                reason=reason or 'Termin wynika z podanych materiałów demonstracyjnych.', action=action,
                review_change=change, offer_group_id=None, new_offer_key=offer, preference_basis=basis,
                day_evidence=None)


def _calendar(store):
    return {e['id']: e['snapshot'] for e in store.list_events(limit=500, include_cancelled=True)}


def _plan(store, when, items, *, preview=False):
    """Use the same checked local materialization as a complete fictional planner response."""
    calendar = _calendar(store)
    snapshot, contract = assemble_incremental_snapshot(store, calendar, current=when,
                                                       owner_email=store.config.calendar_owner)
    catalog = {s['id']: s['content_hash'] for s in snapshot['source_catalog']}
    used = {sid for entry in items for sid in entry['sources']}
    other = [s['id'] for s in snapshot['sources'] if s['id'] not in used]
    if other:
        items = [*items, _item(other, None, operation='ignore', reason='Brak nowych zobowiązań.')]
    complete = [dict(entry, sources=[dict(source_id=sid, source_hash=catalog[sid]) for sid in entry['sources']])
                for entry in items]
    data = dict(snapshot_hash=snapshot['snapshot_hash'], decision_reason='Plan demonstracyjny.', items=complete)
    return materialize_plan(store, snapshot, data, calendar, current=when, checkpoint=contract, preview=preview)['items']


def _execute(store, operation, *, result='applied', replay=False):
    """The mock provider returns an owned snapshot. Reconciliation is a read only."""
    oid = operation['operation_id']
    if not operation.get('reconcile_only') and not store.claim_operation(oid, expected_operation=operation):
        raise AssertionError('A demo operation failed the real claim checks.')
    eid = operation.get('event_id') or 'demo-' + oid
    if operation['action'] == 'cancel':
        snapshot = dict(_calendar(store)[eid], status='cancelled')
    else:
        snapshot = dict(operation['event'], id=eid)
    proof = dict(status=result, event_id=eid, snapshot=snapshot,
                 fingerprint=event_fingerprint(snapshot, store.config.calendar_owner))
    if result == 'unknown':
        store.demo_unconfirmed[oid] = proof['snapshot']
        proof = dict(status=result, error='Nie otrzymano potwierdzenia.')
    elif result == 'review':
        proof = dict(status=result, error='Wpis zmienił się w kalendarzu. Sprawdź proponowany termin.')
    if operation.get('reconcile_only'):
        # No second attempt to write. Require the earlier fake provider response.
        observed = store.demo_unconfirmed.pop(oid)
        if observed != snapshot:
            raise AssertionError('The reconciliation target changed.')
        proof.update(snapshot=observed, reconciled=True)
    store.record_result(oid, proof)
    if replay:
        store.record_result(oid, proof)


def _deliver(store, when, *, unknown=None, conflict=None, hold=None):
    if store.status()['writes_paused']:
        return
    for op in store.reconcile_operations():
        _execute(store, op)
    store.queue_operations(when)
    for op in store.pending_operations(limit=500):
        pid = op['proposal_id']
        if pid != hold:
            _execute(store, op, result='unknown' if pid == unknown else 'review' if pid == conflict else 'applied')


def _options(sid, day, key, title='Próba chóru'):
    return [_item([sid], _term(title, day + timedelta(days=i), scope='extracurricular'),
                  operation='review', change='create', offer=key,
                  reason='Można wybrać jeden termin albo odrzucić całą ofertę.') for i in (0, 2)]


def _audit(store, now):
    """Six owned events, five open actions, four choices, 52 source rows."""
    day = now.date()
    start = now.replace(hour=16, minute=0, second=0)
    with fixed_time(now - timedelta(days=33)):
        _message(store, now - timedelta(days=33), 'demo-expired', 'Stare przypomnienie', 'Minęły już zajęcia.')
        store.save_proposals('demo-expired', [], current=now - timedelta(days=33))
    with fixed_time(now - timedelta(hours=3)):
        prune_state(store, apply=True, current=now)
        receipt = store.path.with_suffix('.boundary.json')
        write_private_json(receipt, dict(kind='administrative_bulk_cleanup',
                           created_at=(now - timedelta(days=2)).isoformat(), excluded_from_preference_learning=True,
                           preexisting_proposal_ids_excluded_from_future_examples=[],
                           preexisting_group_ids_excluded_from_future_examples=[]))
        enable_preferences(store, receipt)

    def school(n, label):
        return _source(store, now - timedelta(hours=6, minutes=n), 'school_event', f'event-{n}',
                       'Terminarz · ' + label, f'Pozycja {n}. {label}. Szczegóły w terminarzu klasy.')

    def announcement(n, label, *, old=False):
        stamp = now - timedelta(days=40 if old else 0, hours=5, minutes=n)
        return _source(store, stamp, 'announcement', f'notice-{n}', 'Ogłoszenie · ' + label,
                       f'Ogłoszenie {n}. {label}. Prosimy o sprawdzenie informacji.')

    def message(n, title, body):
        return _message(store, now - timedelta(hours=5, minutes=n), f'audit-{n}', title, body)

    with _run(store, now.replace(hour=7, minute=15, second=0)):
        sid1 = school(1, 'Warsztaty ceramiczne 30 grudnia')
        sid2 = school(2, 'Warsztaty ceramiczne 31 grudnia')
        notice = announcement(1, 'Materiały na warsztaty ceramiczne')
        letter = message(1, 'Ceramika · potwierdzenie', 'Zajęcia 30 grudnia w pracowni ceramicznej.')
        first = _plan(store, now, [_item(refs, _term('Warsztaty ceramiczne', start + timedelta(days=i),
                              scope='extracurricular'), operation='review', change='create')
                              for i, refs in enumerate(([sid1, notice, letter], [sid2]), 1)])
        for entry in first[:2]:
            store.resolve_proposal(entry['proposal_id'], 'approve', current=now)
        _deliver(store, now)

    with _run(store, now.replace(hour=8, minute=15, second=0)):
        examples = preference_snapshot(store.db)['examples']
        basis = dict(outcome='accept', example_ids=[entry['id'] for entry in examples])
        sid3 = school(3, 'Warsztaty ceramiczne 2 stycznia')
        sid4 = school(4, 'Spotkanie z autorem 3 stycznia')
        sid5 = school(5, 'Próba chóru 4 stycznia')
        consent = announcement(2, 'Zgoda do 10:00')
        undated = announcement(3, 'Koło językowe, datę ustalimy później', old=True)
        option = message(2, 'Próba chóru · wybór', 'Wybierz jedną z dwóch prób w styczniu.')
        waiting = message(3, 'Wystawa prac', 'Wystawa odbędzie się w galerii uczniowskiej.')
        uncertain = message(4, 'Spotkanie zespołu', 'Zebranie zespołu klasowego w bibliotece.')
        second = _plan(store, now, [
            _item([sid3], _term('Warsztaty ceramiczne', start + timedelta(days=4), scope='extracurricular'), basis=basis),
            _item([sid4], _term('Spotkanie z autorem', start + timedelta(days=5))),
            _item([sid5], _term('Próba chóru', start + timedelta(days=6))),
            _item([consent], _term('Dostarczyć zgodę', day, due=now + timedelta(seconds=1))),
            _item([undated], None, operation='review', change='create', reason='W ogłoszeniu nie podano daty zajęć.'),
            *_options(option, start + timedelta(days=7), 'choir'),
            _item([waiting], _term('Wystawa prac', day + timedelta(days=3))),
            _item([uncertain], _term('Spotkanie zespołu', day + timedelta(days=10))),
        ])
        hold = second[7]['proposal_id']
        # Wait to simulate an uncertain result until all planned changes have been admitted.
        store.queue_operations(now)
        for op in store.pending_operations():
            if op['proposal_id'] not in (hold, second[8]['proposal_id']):
                _execute(store, op)

    with _run(store, now.replace(hour=9, minute=15, second=0)) as rid:
        programme = '\n'.join(f'Grupa {i} przygotowuje plakat. Prosimy zabrać podpisane prace po wystawie.'
                              for i in range(1, 41))
        sid = message(5, 'Zmiana godziny i odwołanie próby',
                      'Spotkanie z autorem przeniesiono na 17:00. Odwołano próbę chóru 4 stycznia.\n' + programme)
        changes = _plan(store, now, [
            _item([sid, sid4], _term('Spotkanie z autorem', start + timedelta(days=5, hours=1)),
                  operation='update', target=second[1]['action_id']),
            _item([sid, sid5], None, operation='review', change='cancel', target=second[2]['action_id'],
                  reason='Szkoła odwołała próbę 4 stycznia.'),
        ])
        _deliver(store, now, unknown=second[8]['proposal_id'], conflict=changes[0]['proposal_id'], hold=hold)
        _diagnostics(store, rid)

    with fixed_time(now - timedelta(minutes=4)):
        # Each date has independent meaning: ten substitutions have no publication date.
        for n in range(6, 14):
            school(n, f'Informacja organizacyjna {n}')
        for n in range(4, 15):
            announcement(n, f'Informacja dla rodziców {n}')
        for n in range(10):
            _source(store, now, 'substitution', f'change-{n}', f'Zastępstwo {n + 1}',
                    'Zmiana sali lekcyjnej. Prosimy sprawdzić plan.')
        # A long letter includes short lines and blank paragraphs between activities.
        sections = [f'Zajęcia {i + 1}.\n' + 'Zażółć gęślą jaźń. Przeczytaj cały opis zajęć. ' * (2 + i % 4)
                    + '\nWróć do instrukcji.' for i in range(36)]
        message(6, 'Zbiórka w świetlicy · ' + 'przygotowania do wystawy ' * 6,
                'Początek wiadomości.\n' + '\n\n'.join(sections) + '\nKoniec wiadomości.')
        message(7, 'Brak treści', '  ')
        _message(store, now - timedelta(minutes=9), 'audit-8', 'Tylko załącznik', '', attachments=1)
        store.save_message(dict(id='audit-9', subject='Treść niedostępna', sent_at=now.isoformat(),
                                partial_fields=['text']))
        store.fail_message('audit-9', 'fetch', 'fetch_failed')
        for n in range(10, 15):
            mid = f'audit-{n}'
            message(n, f'Informacja klasy {n}', 'Zwykła wiadomość informacyjna bez terminu.')
            store.save_proposals(mid, [], now)
        # Match the original retention boundary: the technical mirror may expire
        # while the current announcement and its active undated review must survive.
        prune_state(store, apply=True, current=now)


def _history(store, now):
    for fold in (0, 1):
        with _run(store, datetime(2030, 10, 27, 2, 15, tzinfo=WARSAW, fold=fold)):
            pass
    with _run(store, now - timedelta(days=30), result='paused'):
        pass

    start = now.replace(hour=11, minute=0, second=0)
    with _run(store, now - timedelta(days=20)):
        lesson = _message(store, now - timedelta(days=20), 'lessons', 'Zajęcia otwarte', 'Zajęcia według planu.')
        # The closest event is deliberately older than a hundred later entries.
        _source(store, now, 'announcement', 'archive', 'Pracownia', 'Zajęcia w pracowni.')
        _plan(store, now, [_item([lesson], _term('Pierwsza próba', start))])
        _deliver(store, now)

    with _run(store, now - timedelta(days=16)):
        sheet = _message(store, now - timedelta(days=16), 'sheet', 'Plan semestru', 'Plan zajęć w pracowni.')
        items = [_item([sheet], _term(f'Zajęcia {i + 1:03}', now.date() + timedelta(days=i + 2)))
                 for i in reversed(range(101))]
        for i in range(101):
            topic = f'zajecia-{i + 1:03}'
            sid = _message(store, now - timedelta(days=16), topic, f'Klub · grupa {i + 1}',
                           f'Grupa {i + 1} czeka na potwierdzenie udziału.')
            # Identical titles and tied starts are intentional, including across pages.
            items.append(_item([sid], _term('Spotkanie koła', start + timedelta(days=2 + i // 2)),
                               operation='review', change='create'))
        _plan(store, now, items)
        _deliver(store, now)

    with _run(store, now - timedelta(days=7), result='interrupted', error='worker_interrupted'):
        pass
    with _run(store, now - timedelta(days=2)):
        _message(store, now - timedelta(days=2), 'backlog', 'Zaległa wiadomość', 'Informacja o zajęciach.')
    with _run(store, now - timedelta(hours=24), result='partial', error='messages_pending'):
        _plan(store, now, [])

    for index in range(24):
        when = now.replace(minute=MINUTE) - timedelta(hours=23 - index)
        if index == 23:
            when += timedelta(minutes=1)  # Manual success is not a timer receipt.
        with _run(store, when, trigger='manual' if index == 23 else 'timer') as rid:
            if index == 1:
                letter = _message(store, when, 'a3-trip', 'Wyjście grupy', 'Wyjście o 12:00.')
                second = _message(store, when, 'a3-note', 'Konkurs', 'Konkurs w piątek.')
                _message(store, when, 'a3-info', 'Praca świetlicy', 'Świetlica działa bez zmian.')
                notice = _source(store, when, 'announcement', 'a3-notice', 'Konkurs', 'Ogłoszenie o konkursie.')
                items = _plan(store, now, [
                    _item([letter], _term('Wyjście grupy', start + timedelta(days=1, hours=1))),
                    _item([second, notice], _term('Konkurs', start + timedelta(days=5, hours=2))),
                ])
                trip = items[0]['action_id']
                _deliver(store, now)
            elif index == 12:
                letter = _message(store, when, 'a3-trip', 'Wyjście grupy', 'Zmieniamy godzinę wyjścia na 13:00.')
                _plan(store, now, [_item([letter], _term('Wyjście grupy', start + timedelta(days=1, hours=2)),
                                         operation='update', target=trip)])
                op, = store.queue_operations(now)
                _execute(store, op, replay=True)
            elif index == 23:
                _diagnostics(store, rid)


def _failure(store, now):
    day = now.date()
    start = now.replace(hour=16, minute=0)
    with _run(store, now - timedelta(days=3)):
        old = _source(store, now - timedelta(days=3), 'announcement', 'trip', 'Wycieczka',
                      'Wyjazd niepewny. Organizator czeka na potwierdzenie.')
        trip, = _plan(store, now, [
            _item([old], _term('Wycieczka klasy', day + timedelta(days=9), scope='unknown'),
                  operation='review', change='create', reason='Wyjazd czeka na potwierdzenie.')
        ])
        store.resolve_proposal(trip['proposal_id'], 'ignore', current=now)
    with _run(store, now - timedelta(hours=4)):
        sid = _message(store, now, 'to-cancel', 'Próba zespołu', 'Zajęcia zespołu o 16:00.')
        old = _message(store, now, 'to-update', 'Turniej', 'Turniej o 16:00.')
        unconfirmed = _message(store, now, 'uncertain', 'Obserwacja', 'Obserwacja w ogrodzie.')
        created = _plan(store, now, [
            _item([sid], _term('Próba zespołu', start + timedelta(days=1))),
            _item([old], _term('Turniej', start + timedelta(days=2))),
            _item([unconfirmed], _term('Obserwacja w ogrodzie', start + timedelta(days=3))),
        ])
        _deliver(store, now, unknown=created[2]['proposal_id'])
    with _run(store, now - timedelta(hours=3), result='partial', error='operations_unknown'):
        changed = _source(store, now, 'announcement', 'trip', 'Wycieczka potwierdzona',
                          'Potwierdzamy wyjazd klasy w nowym terminie, 16 marca o 9:00.')
        alter = _message(store, now, 'correction', 'Zmieniony harmonogram',
                         'Odwołano próbę zespołu. Turniej przełożono na 17:00.')
        items = [
            _item([changed], _term('Wycieczka klasy', start.replace(hour=9) + timedelta(days=10)),
                  operation='review', change='update', target=trip['action_id'],
                  reason='Organizator potwierdził wycieczkę w nowym terminie.'),
            _item([alter], None, operation='review', change='cancel', target=created[0]['action_id'],
                  reason='Organizator odwołał próbę.'),
            _item([alter], _term('Turniej', start + timedelta(days=2, hours=1)), operation='review',
                  change='update', target=created[1]['action_id'], reason='Turniej rozpocznie się godzinę później.'),
        ]
        for i, (mid, title) in enumerate((('demo-decision', 'Zajęcia plastyczne'), ('demo-reject', 'Wystawa'),
                                          ('demo-deadline', 'Oddać kartę'), ('demo-all-day', 'Dni otwarte'))):
            sid = _message(store, now, mid, title, 'Zajęcia szkoły demonstracyjnej. Sprawdź termin i udział.')
            stamp = start + timedelta(days=10 + i)
            term = (_term(title, stamp.date(), due=stamp) if mid == 'demo-deadline' else _term(title, stamp))
            items.append(_item([sid], term, operation='review', change='create'))
        for i, title in enumerate(('Pracownia A', 'Pracownia B')):
            sid = _message(store, now, f'offer-{i}', title, 'Wybierz jedną z dwóch grup w pracowni.')
            items.extend(_options(sid, start + timedelta(days=15 + i), f'group-{i}', title))
        _plan(store, now, items, preview=True)
        _plan(store, now, items)
    with _run(store, now - timedelta(hours=2), result='running'):
        pass  # The next attempt closes this interrupted worker in the real journal.
    with _run(store, now - timedelta(minutes=2), result='failed', error='login_failed',
              collection_close={'impact': 'librus_login'}) as rid:
        _diagnostics(store, rid)


def seed_acceptance(store: AppStore, scenario: str, now: datetime) -> None:
    if scenario not in SCENARIOS:
        raise ValueError('Unknown demo scenario')
    store.demo_unconfirmed = {}
    store.set_writes_paused(False)
    if scenario in ('audit','evaluation'):
        _audit(store, now)
    elif scenario == 'history':
        _history(store, now)
    elif scenario == 'failure':
        _failure(store, now)
    elif scenario == 'empty':
        for hour in reversed(range(24)):
            with _run(store, now - timedelta(hours=hour, minutes=1)):
                pass


def make_synthetic_sync(store: AppStore, scenario: str, now: datetime) -> Callable[[], None]:
    def run():
        if scenario == 'default':
            return
        with store.lock:
            run.now += timedelta(seconds=1)
            with fixed_time(run.now):
                rid = store.start_sync_run(trigger='manual')
                with run_context(rid, preview=False):
                    conflict = None
                    if scenario == 'failure' and not run.conflict_sent and not store.status()['writes_paused']:
                        selected = store.list_proposal_groups(message_id='offer-0', status='selected', current=run.now)
                        if selected:
                            conflict = selected[0]['selected_proposal_id']
                            run.conflict_sent = True
                    _deliver(store, run.now, conflict=conflict)
                recovery = {'recovery': 'librus_login'} if scenario == 'failure' else None
                store.finish_sync_run(rid, 'ok', collection_close=recovery)

    run.now = now
    run.conflict_sent = False
    return run


class SyntheticEvaluation:
    """Fictional captures and failures, real scorer and independent ratings journal."""
    def __init__(self, store, scenario):
        from app.evaluation_history import attach_capture
        from app.evaluation_state import Workspace
        self.empty = scenario == 'evaluation-empty'
        self.workspace = Workspace(store.path.parent.parent / ('eval-' + store.path.stem), store.path)
        attach_capture(store, self.workspace)

    def available(self):
        return True

    def list(self):
        return [] if self.empty else [self.report(n*32)['progress'] for n in ('3','1','2','4')]

    def report(self, run_id):
        from app.evaluation_compare import compare, Labels
        if self.empty or run_id not in {n*32 for n in '1234'}:
            raise ValueError('missing')
        state = {'1':'running', '2':'interrupted', '3':'complete', '4':'complete'}[run_id[0]]
        at = '2030-03-02T09:00:00+01:00'
        key = 'demo-school-message-' + run_id[0]
        def fact(i, hour, name):
            start = f'2030-03-{3+i:02}T{hour:02}:00:00+01:00'
            end = f'2030-03-{3+i:02}T{hour+1:02}:00:00+01:00'
            entry = dict(id=str(i)+name, title='Wyjście do planetarium' if i==0 else f'Zajęcia w ogrodzie {i}',
                         start=start, end=end, sources=[[key+str(i), 'd'*64]], state='active')
            return dict(entry, changes=[dict(entry, action='create', at=at),
                                       dict(entry, action='update', at='2030-03-02T10:00:00+01:00')])
        events = [fact(i, 9,'PROD') for i in range(10)]
        ref = dict(events=events, gaps=[dict(id='fictional-reference',reason='missing_change_snapshot',count=2)]
                   if run_id[0]=='4' else [])
        results, profiles, choices = {}, {}, {}
        for name in 'ABC':
            decision = dict(key='demo-choice', stamp='2030-03-02T09:42:00+01:00', verified=True, decision='approve',
                            effect='applied', status='matched', recommendation='review', action=events[0])
            choices[name] = decision
            profiles[name] = dict(status=state, dataset='e'*64, hours=288, ticks=288 if state=='complete' else 47,
                                  model='model-testowy' if name!='C' else 'mniejszy-model-testowy',
                                  context='pełny' if name=='A' else 'zwarty', effort='high', prompt_version='test-v1',
                                  redaction_version='fictional', calls=4, unknown_calls=0, reused=0,
                                  seconds=12, instant=at, usd='0.0123', known_usd='0.0123',
                                  input_tokens=10000 if name=='A' else 3950, cached_tokens=124, output_tokens=124,
                                  cache_write_tokens=0, same_state_count=4, same_state_bytes_a=29000,
                                  same_state_bytes_b=10000)
            items = [fact(i, 10 if name=='B' and i in (0,7) else 9, name) for i in range(10)]
            history = []
            for i in range(profiles[name]['ticks']):
                instant = datetime(2030,3,1,tzinfo=WARSAW)+timedelta(hours=i)
                called = 33<=i<=36
                history.append(dict(instant=instant.isoformat(),model_calls=int(called),actions=[],
                                    observations=[dict(id=key+'0',version=2)] if i==33 else [],
                                    receipt=dict(usd='0.003075',usage=dict(input_tokens=2500,output_tokens=31))
                                            if called else None))
            results[name] = dict(profiles[name], events=items, decisions=[decision], history=history,
                                 interventions=3, offers=1)
        progress = dict(profiles=profiles, start='2030-03-01', end='2030-03-13', head='f'*40, dataset='e'*64,
                        current='B', run_id=run_id, status=state, hours=288, created_at=at, panel='/evaluation/'+run_id,
                        reason='evaluation_worker_stopped' if state=='interrupted' else None)
        gap = dict(kind='message', reason='unread', start='2030-03-01', end='2030-03-03')
        undated = dict(kind='school_event', reason='unknown_publication', start='2030-03-01T00:00:00+01:00',
                       end='2030-03-02T09:27:04+00:00')
        manifest = dict(gaps=[gap,undated] if run_id[0]=='4' else [], choices=[choices['A']], coverage={'2030-03-02':{'message':10}},
                        versions=[], reference_id='f'*64)
        report = compare(results, ref, Labels(self.workspace).latest())
        for i, case in enumerate(report['cases']):
            text = 'Uwaga: zbiórka pod zegarem. <script>fikcja</script>\n' + 'Prosimy o punktualność. '*80 + 'X'*420
            source = dict(kind='message', id=key+str(i), title='Informacja o zajęciach', text=text, sender='Sekretariat',
                          published_at=at, deleted=False)
            version = dict(visible_at=at, observed_at=at, precision='provider', version=2, source=source)
            manifest['versions'].append(version)
            case.update(sources=[version], unresolved_sources=0)
        report['cases'][0]['choices']=[dict(variants=choices)]
        return dict(report, progress=progress, manifest=manifest, reference=ref, results=results)
