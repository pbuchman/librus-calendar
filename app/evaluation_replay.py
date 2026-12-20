"""One chronological, restartable experiment. The live runtime never enters this module."""
from collections import Counter
from dataclasses import asdict
from datetime import datetime, time, date, timezone
import json

from .agenda import AgendaPlanner, read_calendar
from .calendar_plan import SCHEMA
from .core import WARSAW, digest
from .evaluation_calendar import VirtualCalendar
from .evaluation_choices import CUTOFF, _revision, match_choice, row_candidate
from .evaluation_decisions import proposal_fact_failure, strict_proposal_result
from .evaluation_state import IsolationError, hour_ticks, simulated_time
from .planner import PlannerOutput
from .runtime_contract import RuntimeFailure


class UncertainDispatch(RuntimeError):
    """External acceptance cannot be disproved. Do not retry."""


_REQUEST_MISMATCH = 'evaluation_request_mismatch'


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
        if getattr(self.engine, 'calendar_trial', False) is True:
            prompt, _ = self.engine.packed
            self.sizes = {'A': len(self.engine.request_body(PlannerInput(prompt, instructions, schema)))}
            return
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
        from .responses_planner import MAX_REPLY, provider_error_code, response_body_failure, response_diagnostic
        from base64 import b64encode, b64decode
        stamp = _stamp(self.instant)
        fingerprint = self.engine.wire_hash(request)
        key = digest([self.profile, asdict(self.identity), stamp, fingerprint, 'model'])
        cached = parsed = None
        with self.run.transaction() as db:
            previous = db.execute("SELECT * FROM steps WHERE kind='model' AND instant=?", (stamp,)).fetchone()
            if previous:
                if previous['state'] == 'dispatching':
                    raise UncertainDispatch('evaluation_dispatch_unresolved')
                if previous['id'] != key:
                    raise ValueError('evaluation_input_changed')
                record = json.loads(previous['result'])
                if previous['state'] == 'received':
                    parsed = record
                elif previous['state'] == 'rejected':
                    raise RuntimeFailure(record['error'])
                elif previous['state'] == 'answered':
                    cached = record
                else:
                    raise ValueError('evaluation_response_state_invalid')
            else:
                self.check_admission()
                _save(db, key, stamp, 'model', {'usage': None, 'same_state_bytes': self.sizes},
                      state='dispatching', fingerprint=fingerprint)

        def receive(status, raw, elapsed):
            # Private, temporary response only. Never persist headers, request or error body.
            if status != 200:
                state, record = 'rejected', dict(error=provider_error_code(status, raw), usage=None, seconds=elapsed)
            elif not isinstance(raw, bytes) or len(raw) > MAX_REPLY:
                failure = response_body_failure(raw)
                state, record = 'rejected', dict(error=failure.code, usage=None, seconds=elapsed,
                                                 response_diagnostic=response_diagnostic(failure))
            else:
                record = _meter(raw, self.identity.model, self.evaluation_profile)
                record.update(raw=b64encode(raw).decode('ascii'), seconds=elapsed)
                state = 'answered'
            record['same_state_bytes'] = self.sizes
            with self.run.transaction() as db:
                _save(db, key, stamp, 'model', record, state=state, fingerprint=fingerprint)

        try:
            if parsed is not None:
                answer = PlannerOutput(**parsed['answer'])
            elif cached is not None:
                answer = self.engine.recover_response(request, b64decode(cached['raw'], validate=True), cached['seconds'])
            elif hasattr(self.engine, 'plan_recorded'):
                answer = self.engine.plan_recorded(request, receive)
            else:
                answer = self.engine.plan(request)
            if answer.request_hash != fingerprint:
                # The staged bytes have no independent request binding. A
                # recovered decode would attribute them to its current request.
                with self.run.transaction() as db:
                    result = db.execute('SELECT result FROM steps WHERE id=?', (key,)).fetchone()[0]
                    rejected = json.loads(result)
                    for field in ('raw', 'answer', 'reused'):
                        rejected.pop(field, None)
                    rejected['error'] = _REQUEST_MISMATCH
                    _save(db, key, stamp, 'model', rejected, state='rejected', fingerprint=fingerprint)
                    db.execute("UPDATE run SET status='failed', reason=?", (_REQUEST_MISMATCH,))
                raise RuntimeFailure(_REQUEST_MISMATCH)
            if parsed is not None:
                with self.run.transaction() as db:
                    _save(db, key, stamp, 'model', dict(parsed, reused=True), state='received', fingerprint=fingerprint)
                return answer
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
                    row = db.execute('SELECT state,result FROM steps WHERE id=?', (key,)).fetchone()
                    diagnostic = response_diagnostic(exc)
                    if row and row['state'] == 'answered':
                        record = json.loads(row['result'])
                        staged = record.pop('raw', None)
                        if diagnostic is None and staged is not None:
                            try:
                                raw = b64decode(staged, validate=True)
                            except (ValueError, TypeError):
                                raw = None
                            diagnostic = response_diagnostic(exc, raw=raw, request=request, model=self.identity.model)
                    elif row and row['state'] == 'dispatching' and diagnostic == {'category': 'limit', 'code': 'response_bytes'}:
                        # The bounded HTTP reader observed a 200 response that could not be staged.
                        record = json.loads(row['result'])
                    else:
                        record = None
                    if record is not None:
                        record['error'] = exc.code
                        if diagnostic is not None:
                            record['response_diagnostic'] = diagnostic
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
                                    attachment_count=meta.get('attachment_count', 0)),
                               source_deleted=src['deleted'])


def _operations(store, calendar, instant, before):
    def execute_pending(summaries):
        for operation in store.pending_operations(100000, summaries=summaries):
            oid = operation['operation_id']
            if store.claim_operation(oid, expected_operation=operation, current=instant):
                result = calendar.execute(operation)
                store.record_result(oid, result, agenda_calendar=before, current=instant)

    store.queue_operations(instant, direct_calendar=True)
    execute_pending(False)
    store.queue_alarm_summary(instant, observed=before)
    execute_pending(True)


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
    if choice.get('verified') is not True:
        return {'status': 'missing_revision', 'recommendation': None}
    if choice.get('kind') not in ('proposal', 'offer'):
        return {'status': 'blocked', 'recommendation': None}
    if choice['kind'] == 'proposal':
        if failure := proposal_fact_failure(choice, instant, tied=False):
            return {'status': failure, 'recommendation': None}
    if choice.get('replayable', True) is not True:
        return {'status': 'source_unavailable', 'recommendation': None}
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
        else:
            candidate['proposal_revision'] = _revision(row)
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
    is_offer = 'group' in candidate
    if not is_offer and (result := strict_proposal_result(store, candidate, choice, instant)):
        return result
    if candidate['status'] == 'applied' and choice['decision'] == 'approve' and not choice['edits']:
        return 'already_applied'
    if is_offer and store.db.execute("""SELECT 1 FROM activity_facts WHERE kind='human_decision'
                           AND subject=? AND related=? AND stamp=?""",
                        (target, choice['decision'], instant.astimezone(timezone.utc).isoformat())).fetchone():
        return 'applied'
    try:
        if is_offer:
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


def _simulate(run, manifest, provider, calendar, clock, store, events=_events):
    agenda = AgendaPlanner(store, calendar, provider=provider, projection=provider.engine.projection)
    with run.transaction(readonly=True) as db:
        saved = {r[0] for r in db.execute("SELECT id FROM steps WHERE kind IN ('hour','choice')")}
    for stamp, instant, fact, tied, versions in events(manifest):
        step = 'choice:' + fact['key'] if fact else 'hour:' + stamp
        if step in saved:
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
            else:
                provider.instant, provider.sizes = instant, None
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
                observations = [dict(id=sid, version=v['version'], content_hash=store.get_source(sid)['content_hash'])
                                for sid, v in last.items()]
                result = dict(versions=len(versions), status=output.get('status'), plan_id=output.get('plan_id'),
                              observations=observations, same_state_bytes=provider.sizes)
                if output.get('error'):
                    result['error'] = output['error']
            with run.transaction() as db:
                if not fact:
                    result['model_calls'] = db.execute(
                        "SELECT count(*) FROM steps WHERE kind='model' AND instant=?", (stamp,)).fetchone()[0]
                _save(db, step, stamp, 'choice' if fact else 'hour', result)
                db.execute("UPDATE run SET instant=?,ticks=ticks+?", (stamp, int(not fact)))


def replay(run, manifest, planner, calendar=VirtualCalendar, clock=simulated_time, *, events=_events):
    """The experiment receives its own provider and projection, never a live runtime."""
    if calendar is not VirtualCalendar or clock is not simulated_time:
        raise IsolationError('evaluation_virtual_only')
    calendar_trial = getattr(planner, 'calendar_trial', False) is True
    if calendar_trial and getattr(getattr(planner, 'profile', None), 'name', None) != 'A':
        raise ValueError('evaluation_profile_changed')
    identity = dict(asdict(planner.identity), schema_digest=digest(SCHEMA),
                    projection_digest=planner.projection.policy_fingerprint)
    if calendar_trial:
        identity['calendar_trial'] = True
    setup = digest(identity)
    with run.owner():
        state = run.read()
        if (digest({k: v for k, v in manifest.items() if k != 'dataset_id'}) != state['dataset']
                or manifest['dataset_id'] != state['dataset']):
            raise ValueError('evaluation_dataset_changed')
        if getattr(planner, 'development', False) and (
                getattr(planner, 'dataset', None) != state['dataset']
                or getattr(getattr(planner, 'profile', None), 'name', None) != state['profile']):
            raise ValueError('evaluation_profile_changed')
        if calendar_trial and state['profile'] != 'A':
            raise ValueError('evaluation_profile_changed')
        if state['status'] == 'complete':
            with run.transaction(readonly=True) as db:
                previous = db.execute("SELECT input_hash FROM steps WHERE id='planner'").fetchone()
            if previous is None or previous[0] != setup:
                raise ValueError('evaluation_profile_changed')
            return state
        if state['status'] == 'uncertain':
            raise UncertainDispatch('evaluation_dispatch_unresolved')
        if state['reason'] == 'dataset_expired':
            raise ValueError('evaluation_dataset_expired_or_missing')
        with run.transaction(readonly=True) as db:
            sent = db.execute("SELECT 1 FROM steps WHERE state='dispatching'").fetchone()
        if sent:
            _status(run, 'uncertain', 'evaluation_dispatch_unresolved')
            raise UncertainDispatch('evaluation_dispatch_unresolved')
        with run.transaction() as db:
            old = db.execute("SELECT input_hash FROM steps WHERE id='planner'").fetchone()
            if old and old[0] != setup:
                raise ValueError('evaluation_profile_changed')
            if state['reason'] == _REQUEST_MISMATCH:
                raise RuntimeFailure(_REQUEST_MISMATCH)
            _save(db, 'planner', '', 'planner', identity, fingerprint=setup)
            db.execute("UPDATE run SET status='running',reason=NULL")
        try:
            provider = JournalPlanner(run, planner, state['profile'])
            with run.store() as store:
                _simulate(run, manifest, provider, calendar(store), clock, store, events)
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
