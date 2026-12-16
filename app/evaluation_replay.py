"""One chronological, restartable experiment. The live runtime never enters this module."""
from collections import Counter
from dataclasses import asdict
from datetime import datetime, time, date, timezone
import json

from .agenda import AgendaPlanner, read_calendar
from .core import WARSAW, digest
from .evaluation_calendar import VirtualCalendar
from .evaluation_choices import CUTOFF, examples_until, match_choice, row_candidate
from .evaluation_state import IsolationError, hour_ticks, simulated_time
from .planner import PlannerOutput


class UncertainDispatch(RuntimeError):
    """External acceptance cannot be disproved. Do not retry."""


def _stamp(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _save(db, key, stamp, kind, value, *, state='saved', fingerprint=None):
    db.execute('INSERT OR REPLACE INTO steps VALUES(?,?,?,?,?,?)',
               (key, stamp, kind, state, fingerprint, json.dumps(value, ensure_ascii=False)))


def _meter(raw, model, profile):
    from .responses_planner import strict_json, reported_usage
    from .evaluation_profiles import usage_cost, CANDIDATES
    result = dict(requested_model=model, returned_model=None, usage=None,
                  covered_by_credits=None, confirmed_charge=None, usd=None)
    try:
        envelope = strict_json(raw)
        returned = envelope['model']
        if returned in (model, *CANDIDATES, 'gpt-6.1-sol'):
            result['returned_model'] = returned
        result['usage'] = reported_usage(envelope)
        if profile and returned == model:
            cost = usage_cost(result['usage'], profile.rates)
            result.update(usd=str(cost) if cost is not None else None, price_date=profile.price_date)
    except (ValueError, KeyError, TypeError, UnicodeError, AttributeError, RecursionError):
        pass
    return result


class JournalPlanner:
    def __init__(self, run, engine, profile):
        self.run, self.engine, self.profile = run, engine, profile
        self.identity = engine.identity
        self.evaluation_profile = getattr(engine, 'profile', None)
        self.activation_key = getattr(engine, 'activation_key', None)
        self.instant = None
        self.sizes = None

    def measure_inputs(self, view, instructions, schema):
        from .evaluation_context import encode
        from .evaluation_profiles import resolve_profile
        from .planner import PlannerInput
        from .runtime_contract import RuntimeFailure
        if not hasattr(self.engine, 'request_body'):
            return
        self.sizes = {'state': digest(view)}
        for name in ('A','B'):
            try:
                prompt,_ = encode(view,resolve_profile(name))
                self.sizes[name] = len(self.engine.request_body(PlannerInput(prompt,instructions,schema)))
            except RuntimeFailure as error:
                if error.code not in ('agenda_context_overflow','planner_input_budget_exceeded'):
                    raise
                self.sizes[name] = None

    def check_admission(self):
        if hasattr(self.engine, 'check_admission'):
            self.engine.check_admission()

    def plan(self, request):
        from .responses_planner import provider_error_code, MAX_REPLY
        from .runtime_contract import RuntimeFailure
        from base64 import b64encode, b64decode
        stamp = _stamp(self.instant)
        fingerprint = self.engine.wire_hash(request)
        key = digest([self.profile, asdict(self.identity), stamp, fingerprint, 'model'])
        cached = None
        with self.run.transaction() as db:
            previous = db.execute("SELECT * FROM steps WHERE kind='model' AND instant=?", (stamp,)).fetchone()
            if previous:
                if previous['state'] == 'dispatching':
                    raise UncertainDispatch('evaluation_dispatch_unresolved')
                if previous['id'] != key:
                    raise ValueError('evaluation_input_changed')
                record = json.loads(previous['result'])
                if previous['state'] == 'received':
                    record['reused'] = True
                    _save(db, key, stamp, 'model', record, state='received', fingerprint=fingerprint)
                    return PlannerOutput(**record['answer'])
                if previous['state'] == 'rejected':
                    raise RuntimeFailure(record['error'])
                if previous['state'] != 'answered':
                    raise ValueError('evaluation_response_state_invalid')
                cached = record
            else:
                self.check_admission()
                _save(db, key, stamp, 'model', {'usage': None}, state='dispatching', fingerprint=fingerprint)

        def receive(status, raw, elapsed):
            # Private, temporary response only. Never persist headers, request or error body.
            if status != 200:
                state, record = 'rejected', dict(error=provider_error_code(status, raw), usage=None, seconds=elapsed)
            elif not isinstance(raw, bytes) or len(raw) > MAX_REPLY:
                state, record = 'rejected', dict(error='planner_response_invalid', usage=None, seconds=elapsed)
            else:
                record = _meter(raw, self.identity.model, self.evaluation_profile)
                record.update(raw=b64encode(raw).decode('ascii'), seconds=elapsed, same_state_bytes=self.sizes)
                state = 'answered'
            with self.run.transaction() as db:
                _save(db, key, stamp, 'model', record, state=state, fingerprint=fingerprint)

        try:
            if cached:
                answer = self.engine.recover_response(request, b64decode(cached['raw'], validate=True), cached['seconds'])
            elif hasattr(self.engine, 'plan_recorded'):
                answer = self.engine.plan_recorded(request, receive)
            else:
                answer = self.engine.plan(request)
            if answer.request_hash != fingerprint:
                raise ValueError('evaluation_request_mismatch')
            record = dict(answer=asdict(answer), reused=cached is not None, usage=getattr(self.engine, 'last_usage', None),
                          requested_model=self.identity.model, returned_model=self.identity.model,
                          same_state_bytes=self.sizes)
            if hasattr(self.engine, 'profile'):
                from .evaluation_profiles import usage_cost
                profile = self.engine.profile
                cost = usage_cost(record['usage'], profile.rates)
                record.update(usd=str(cost) if cost is not None else None, price_date=profile.price_date,
                              covered_by_credits=None, confirmed_charge=None)
            with self.run.transaction() as db:
                _save(db, key, stamp, 'model', record, state='received', fingerprint=fingerprint)
        except Exception as exc:
            if isinstance(exc, RuntimeFailure) and exc.code in (
                    'planner_incomplete', 'planner_response_invalid', 'planner_refused', 'planner_model_mismatch'):
                with self.run.transaction() as db:
                    row = db.execute("SELECT result FROM steps WHERE id=? AND state='answered'", (key,)).fetchone()
                    if row:
                        record = json.loads(row[0])
                        record.pop('raw', None)
                        record['error'] = exc.code
                        _save(db, key, stamp, 'model', record, state='rejected', fingerprint=fingerprint)
            with self.run.transaction(readonly=True) as db:
                uncertain = db.execute("SELECT 1 FROM steps WHERE id=? AND state='dispatching'", (key,)).fetchone()
            if uncertain:
                raise UncertainDispatch('evaluation_dispatch_unresolved') from exc
            raise
        return answer

def _ingest(store, learner, rows, instant):
    newest = {v['source']['id']: v['source'] for v in rows}
    regular = [{k: v for k, v in src.items() if k != 'id'}
               for src in newest.values() if src['kind'] != 'message']
    if regular or not store._setting('source_learner_id'):
        store.ingest_sources(dict(learner=learner, sources=regular, complete_kinds=[]), instant)
    for src in newest.values():
        if src['kind'] == 'message':
            meta = src['metadata']
            store.save_message(dict(id=src['upstream_id'], subject=src['title'], sender=src['sender'],
                                    text=src['text'], sent_at=src['published_at'],
                                    partial_fields=meta.get('partial_fields', []),
                                    attachment_count=meta.get('attachment_count', 0)))
            with store.db:
                store.db.execute("UPDATE sources SET deleted=? WHERE id=?", (int(src['deleted']),src['id']))


def _operations(store, calendar, instant, before):
    store.queue_operations(instant, direct_calendar=True)
    for operation in store.pending_operations(100000):
        oid = operation['operation_id']
        if store.claim_operation(oid, expected_operation=operation):
            result = calendar.execute(operation)
            store.record_result(oid, result, agenda_calendar=before, current=instant)


def _reconcile(store, calendar, instant):
    # Rebuild the pre-write agenda baseline from the simulation's confirmed events.
    # An absent local receipt under the single-owner lock proves non-execution.
    before = {row['id']: json.loads(row['snapshot']) for row in
              store.db.execute("SELECT id,snapshot FROM events WHERE state='active'")}
    for operation in store.reconcile_operations():
        result = calendar.reconcile(operation)
        if result.get('error') == 'virtual_receipt_missing':
            result = calendar.execute(dict(operation, reconcile_only=False))
        if result['status'] != 'applied':
            raise ValueError('evaluation_calendar_unresolved')
        store.record_result(operation['operation_id'], result, current=instant, agenda_calendar=before)


def _foresee(store, choice, instant, tie, journal):
    if tie:
        return {'status': 'uncertain_order', 'recommendation': None}
    candidates = []
    groups = {}
    for group in store.list_proposal_groups(current=instant):
        for member in group['members']:
            groups[member['id']] = group
    for row in store.db.execute("SELECT * FROM proposals WHERE status!='superseded' ORDER BY id"):
        candidate = row_candidate(row)
        candidate['status'] = row['status']
        if group := groups.get(row['id']):
            alternatives = [row_candidate(store.db.execute('SELECT * FROM proposals WHERE id=?',
                            (m['id'],)).fetchone()) for m in group['members']]
            candidate.update(alternatives=sorted(m['identity'] for m in alternatives),
                             group=group['id'], revision=group['revision'])
        candidates.append(candidate)
    match = match_choice(choice, candidates)
    if match['status'] == 'missing':
        # No model can omit a proposal from a revision it has not yet been shown.
        # Read only completed hours strictly before the click, not the frozen future.
        seen = {(s['id'], s['content_hash']) for row in journal.execute(
            "SELECT result FROM steps WHERE kind='hour' AND instant<?", (_stamp(instant),))
            for s in json.loads(row[0]).get('observations', [])}
        if not choice['sources'] or not all(tuple(ref) in seen for ref in choice['sources']):
            match = {'status': 'source_unavailable'}
    recommendation = match.get('candidate', {}).get('status')
    return dict(match, recommendation=recommendation)


def _apply(store, forecast, choice, instant):
    if forecast['status'] != 'matched':
        return 'not_applied'
    candidate = forecast['candidate']
    target = candidate.get('group') or candidate['id']
    if (candidate['status']=='applied' and choice['decision']=='approve' and not choice['edits']
            or candidate['status']=='ignored' and choice['decision']=='ignore'):
        return 'already_applied'
    if store.db.execute("""SELECT 1 FROM activity_facts WHERE kind='human_decision'
                           AND subject=? AND related=? AND stamp=?""",
                        (target, choice['decision'], instant.astimezone(timezone.utc).isoformat())).fetchone():
        return 'applied'
    try:
        if 'group' in candidate:
            selected = candidate['id'] if choice['decision'] == 'select' else None
            store.resolve_proposal_group(target, choice['decision'], selected, candidate['revision'], instant)
        else:
            if set(choice['edits']) - {'title', 'start', 'end', 'all_day'}:
                return 'edit_unavailable'
            store.resolve_proposal(target, choice['decision'], choice['edits'], current=instant)
    except ValueError:
        return 'conflict'
    return 'applied'


def _events(manifest):
    start, end = [datetime.combine(date.fromisoformat(manifest[name]), time.min, WARSAW)
                  for name in ('start', 'end')]
    ticks = [(_stamp(t), 'hour', t, None) for t in hour_ticks(start, end)]
    other = []
    for fact in manifest['choices']:
        instant = datetime.fromisoformat(fact['stamp']).astimezone(WARSAW)
        if (fact.get('actor') == 'human' and instant >= CUTOFF
                and start.timestamp() <= instant.timestamp() < end.timestamp()):
            other.append((_stamp(instant), 'choice', instant, fact))
    schedule = sorted(ticks + other, key=lambda e: (e[0], e[1], (e[3] or {}).get('key')))
    duplicates = Counter(e[0] for e in schedule)
    versions = iter(sorted(manifest['versions'], key=lambda v: (v['visible_at'], v['version'])))
    upcoming = next(versions, None)
    for stamp, kind, instant, fact in schedule:
        selected = []
        if kind == 'hour':
            while upcoming and upcoming['visible_at'] <= stamp:
                if upcoming['visible_at'] >= _stamp(start):
                    selected.append(upcoming)
                upcoming = next(versions, None)
        yield stamp, instant, fact, duplicates[stamp] > 1, selected


def _status(run, status, reason=None):
    with run.transaction() as db:
        db.execute('UPDATE run SET status=?,reason=?', (status, reason))


def _simulate(run, manifest, provider, calendar, clock, store):
    agenda = AgendaPlanner(store, calendar, provider=provider, projection=provider.engine.projection)
    with run.transaction(readonly=True) as db:
        saved = {r[0] for r in db.execute("SELECT id FROM steps WHERE kind IN ('hour','choice')")}
    facts = []
    for stamp, instant, fact, tied, versions in _events(manifest):
        step = 'choice:' + fact['key'] if fact else 'hour:' + stamp
        if step in saved:
            if fact and not tied:
                facts.append(fact)
            continue
        with clock(instant):
            if fact:
                prediction = 'prediction:' + fact['key']
                with run.transaction() as db:
                    old = db.execute("SELECT result FROM steps WHERE id=?", (prediction,)).fetchone()
                    if old:
                        forecast = json.loads(old[0])
                    else:
                        forecast = _foresee(store, fact, instant, tied, db)
                        _save(db, prediction, stamp, 'prediction', forecast)
                result = dict(effect=_apply(store, forecast, fact, instant), evidence=fact['key'])
                if not tied:
                    facts.append(fact)
                store.set_setting('simulation_examples', json.dumps(examples_until(facts, instant)))
            else:
                provider.instant, provider.sizes = instant, None
                if not store._setting('simulation_examples'):
                    store.set_setting('simulation_examples', json.dumps(examples_until(facts, instant)))
                _ingest(store, manifest['learner'], versions, instant)
                store.recover_interrupted()
                _reconcile(store, calendar, instant)
                # Applied plan and proposals commit together. A local interruption
                # after materialization must not revisit this hour with new inputs.
                committed = store.db.execute("""SELECT id FROM agenda_plans
                    WHERE status='applied' AND created_at=?""", (instant.astimezone(timezone.utc).isoformat(),)).fetchone()
                if committed:
                    output = {'status': 'applied', 'plan_id': committed[0]}
                    agenda.calendar = read_calendar(store, calendar)
                else:
                    output = agenda.run(instant)
                _operations(store, calendar, instant, agenda.calendar)
                last = {v['source']['id']: v for v in versions}
                observations = [dict(id=sid,version=v['version'],content_hash=store.get_source(sid)['content_hash'])
                                for sid,v in last.items()]
                result = dict(versions=len(versions), status=output.get('status'), plan_id=output.get('plan_id'),
                              observations=observations, same_state_bytes=provider.sizes)
            with run.transaction() as db:
                if not fact:
                    result['model_calls'] = db.execute(
                        "SELECT count(*) FROM steps WHERE kind='model' AND instant=?", (stamp,)).fetchone()[0]
                _save(db, step, stamp, 'choice' if fact else 'hour', result)
                db.execute("UPDATE run SET instant=?,ticks=ticks+?", (stamp, int(not fact)))


def replay(run, manifest, planner, calendar=VirtualCalendar, clock=simulated_time):
    """The experiment receives its own provider and projection, never a live runtime."""
    if calendar is not VirtualCalendar or clock is not simulated_time:
        raise IsolationError('evaluation_virtual_only')
    with run.owner():
        state = run.read()
        if (digest({k: v for k, v in manifest.items() if k != 'dataset_id'}) != state['dataset']
                or manifest['dataset_id'] != state['dataset']):
            raise ValueError('evaluation_dataset_changed')
        if getattr(planner, 'development', False) and (
                getattr(planner, 'dataset', None) != state['dataset']
                or getattr(getattr(planner, 'profile', None), 'name', None) != state['profile']):
            raise ValueError('evaluation_profile_changed')
        if state['status'] == 'complete':
            return state
        if state['status'] == 'uncertain':
            raise UncertainDispatch('evaluation_dispatch_unresolved')
        if state['reason'] == 'dataset_expired':
            raise ValueError('evaluation_dataset_expired_or_missing')
        from .runtime_contract import SCHEMAS
        identity = dict(asdict(planner.identity), schema_digest=digest(json.loads(
                        (SCHEMAS/'agenda_plan.json').read_text())), projection_digest=planner.projection.policy_fingerprint)
        setup = digest(identity)
        with run.transaction(readonly=True) as db:
            sent = db.execute("SELECT 1 FROM steps WHERE state='dispatching'").fetchone()
        if sent:
            _status(run, 'uncertain', 'evaluation_dispatch_unresolved')
            raise UncertainDispatch('evaluation_dispatch_unresolved')
        with run.transaction() as db:
            old = db.execute("SELECT input_hash FROM steps WHERE id='planner'").fetchone()
            if old and old[0] != setup:
                raise ValueError('evaluation_profile_changed')
            _save(db, 'planner', '', 'planner', identity, fingerprint=setup)
            db.execute("UPDATE run SET status='running',reason=NULL")
        try:
            provider = JournalPlanner(run, planner, state['profile'])
            with run.store() as store:
                _simulate(run, manifest, provider, calendar(store), clock, store)
            _status(run, 'complete')
        except BaseException as exc:
            with run.transaction(readonly=True) as db:
                sent = db.execute("SELECT 1 FROM steps WHERE state='dispatching'").fetchone()
            if sent:
                _status(run, 'uncertain', 'evaluation_dispatch_unresolved')
            elif isinstance(exc, (KeyboardInterrupt, SystemExit)):
                _status(run, 'interrupted', 'evaluation_interrupted')
            else:
                _status(run, 'failed', getattr(exc, 'code', 'evaluation_step_failed'))
            raise
        return run.read()
