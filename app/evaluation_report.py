"""Read-only UI composition. Only aggregate summary() may leave the private UI."""
from collections import Counter
from datetime import datetime
from .core import WARSAW, digest
import json

from .evaluation_compare import Labels, compare, _case, _identity, _versions, _title, _differences
from .evaluation_history import load_manifest
from .evaluation_reference import load_reference, managed_reference
from .evaluation_series import status
from .evaluation_state import database, resume_run


def interventions(plans):
    """Count the requests actually materialized. An offer key is local to one plan."""
    seen = set()
    count = offers = repeated = 0
    for items in plans:
        requests = {}
        for item in items:
            if item.get('operation') != 'review' and item.get('status') != 'review':
                continue
            group = item.get('offer_group_id') or item.get('new_offer_key')
            key = ('offer',group) if group else ('proposal',item.get('action_id') or item['proposal_id'])
            witness = digest([sorted((r['source_id'],r['source_hash']) for r in item['sources']),
                              item.get('review_change'),item.get('action'),
                              None if group else item.get('action_id')])
            requests.setdefault(key,[]).append(witness)
        for key, witnesses in requests.items():
            count += 1
            offers += int(key[0]=='offer')
            proof = digest([key[0],sorted(witnesses)])
            repeated += int(proof in seen)
            seen.add(proof)
    return dict(interventions=count,offers=offers,repeated_interventions=repeated)


def _variant(workspace, state, manifest):
    run=resume_run(workspace,state['id'])
    facts={c['key']:c for c in manifest['choices']}
    events,decisions,hours,plans=[],[],[],{}
    if run.state_path.exists():
        with database(run.state_path,'simulation:'+run.run_id,readonly=True) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='events'").fetchone():
                events=managed_reference(db,'simulation',datetime.fromisoformat(manifest['end']).replace(tzinfo=WARSAW).isoformat())['events']
                for plan in db.execute("SELECT id,payload FROM agenda_plans WHERE status='applied' ORDER BY created_at"):
                    plans[plan['id']] = json.loads(plan['payload'])['items']
    with run.transaction(readonly=True) as db:
        receipts = {}
        for row in db.execute("SELECT instant,state,result FROM steps WHERE kind='model'"):
            data = json.loads(row['result'])
            receipts[row['instant']] = dict(state=row['state'], usd=data.get('usd'),
                usage=data.get('usage'), reused=data.get('reused',False), error=data.get('error'))
        predictions={}
        for row in db.execute("""SELECT id,kind,instant,result FROM steps
                              WHERE kind IN ('hour','prediction','choice') ORDER BY instant,rowid"""):
            body=json.loads(row['result'])
            if row['kind']=='hour':
                actions = [dict(operation=i['operation'],reason=i.get('reason'),
                                title=(i.get('action') or {}).get('title'))
                           for i in plans.get(body.get('plan_id'), [])]
                hours.append(dict(body,instant=row['instant'],actions=actions,receipt=receipts.get(row['instant'])))
            elif row['kind']=='prediction':
                predictions[row['id'].split(':',1)[1]]=body
            else:
                key=body['evidence']
                fact=facts[key]
                pred=predictions[key]
                decisions.append(dict(fact, **{k:pred[k] for k in ('status','recommendation')},
                                      effect=body['effect'], candidate=pred.get('candidate')))
    return dict(state,events=events,decisions=decisions,history=hours,
                **interventions(plans.values()),binding_violations=sum(
                    d['verified'] and d['status']=='matched' and d['effect'] not in ('applied','already_applied') for d in decisions))


def _expected(fact):
    if not fact.get('verified') or fact.get('actor')!='human':
        return None
    action=fact['action']
    if fact['decision'] in ('ignore','reject'):
        return {'kind':'none'} if action.get('kind')=='create' else None
    if not action.get('start') or not action.get('end'):
        return None
    return dict(kind='event',event=dict(title=action['title'],start=action['start'],end=action['end'],
                sources=fact['sources'],state='cancelled' if fact['decision']=='confirm_cancel' else 'active'))


def attach_decisions(cases, results):
    """Match by source revisions and identity. An unresolved order never becomes a label."""
    facts={}
    for variant, data in results.items():
        for d in data['decisions']:
            facts.setdefault(d['key'],{})[variant]=d
    for key,by_variant in facts.items():
        fact=next(iter(by_variant.values()))
        if not fact.get('sources') or not fact.get('action'):
            continue
        action=fact['action']
        if not action.get('start') or not action.get('end'):
            continue
        anchor=dict(id=key,title=action.get('title',''),start=action['start'],end=action['end'],stamp=fact['stamp'],
                    sources=fact['sources'],state='active')
        matches=[c for c in cases if any(_versions(e)==_versions(anchor) and _title(e)==_title(anchor)
                 for e in [c['anchor'],*c['profiles'].values()])]
        if len(matches)>1:
            matches=[c for c in matches if _identity(c['anchor'])==_identity(anchor)]
        if len(matches)==1:
            case=matches[0]
        else:
            case=_case(anchor)
            cases.append(case)
        case.setdefault('choices',[]).append(dict(key=key,variants=by_variant))
        if (len(case['choices'])==1 and not case['ambiguous'] and
                all(x['status'] in ('matched','missing') for x in by_variant.values())):
            expected=_expected(fact)
            if expected:
                case['choice_expected']=expected
        else:
            case.pop('choice_expected',None)


def attach_sources(cases, results, manifest):
    """Use only the exact revision observed by the time of each calendar change."""
    from collections import defaultdict
    witnessed = defaultdict(set)
    available = defaultdict(set)
    for name, data in results.items():
        for hour in data['history']:
            for entry in hour.get('observations', []):
                witnessed[entry['id'],entry['content_hash']].add(entry['version'])
                available[name].add((entry['id'], entry['content_hash']))
    indexed = {(v['source']['id'], v['version']): v for v in manifest['versions']}
    for case in cases:
        target = case['reference']
        if target and not target.get('unavailable'):
            # The same upstream ID is not proof of the reference body. Score omissions
            # only for revisions actually seen in the corresponding replay.
            refs = {tuple(ref) for ref in target['sources']}
            case['reference_exclusions'] = {
                name: 'missing_revision' if data['status']=='complete' else 'incomplete'
                for name, data in results.items() if not refs or not refs <= available[name]}
        events = [case['anchor'], *case['profiles'].values()]
        for alternatives in case.get('alternatives', {}).values():
            events.extend(alternatives)
        for choice in case.get('choices', []):
            events.extend(choice['variants'].values())
        used, unknown = set(), set()
        for event in events:
            for step in [event, *event.get('changes', [])]:
                stamp = step.get('at') or step.get('changed_at') or step.get('stamp')
                moment = datetime.fromisoformat(stamp).timestamp() if stamp else None
                for sid, value in step.get('sources', []):
                    candidates = [version for version in witnessed[sid,value] if (sid,version) in indexed
                                  and (moment is None or
                                       datetime.fromisoformat(indexed[sid,version]['visible_at']).timestamp() <= moment)]
                    if candidates and (moment is not None or len(candidates)==1):
                        used.add((sid, max(candidates)))
                    else:
                        unknown.add((sid, value))
        case['sources'] = [v for k,v in indexed.items() if k in used]
        case['unresolved_sources'] = len(unknown)


def private_report(workspace,sid):
    progress=status(workspace,sid)
    if progress['status']=='expired':
        # No attempt to reconstruct purged cases from current data.
        return dict(progress=progress,cases=[],profiles={},labels_version=None,
                    target=dict(passed=False,reduction=None,reasons=['dataset_expired']))
    manifest=load_manifest(workspace,progress['dataset'])
    results={name:_variant(workspace,state,manifest) for name,state in progress['profiles'].items()}
    reference=load_reference(workspace,manifest)
    labels=Labels(workspace)
    def enrich(cases, variants):
        attach_decisions(cases,variants)
        attach_sources(cases,variants,manifest)
    report=compare(results,reference,labels.latest(),owner_facts=enrich)
    return dict(report,progress=progress,manifest=manifest,results=results,reference=reference)


def summary(report):
    """No titles, messages, source identifiers, account/profile names or raw receipts."""
    data=report['progress']
    if data['status']=='expired':
        return dict(data,cases=0,target=report['target'],replay_available=False)
    manifest=report['manifest']
    return dict(data,scores=report['profiles'],target=report['target'],labels_version=report['labels_version'],
                cases=len(report['cases']),source_versions=len(manifest['versions']),
                source_gaps=dict(Counter(g['reason'] for g in manifest['gaps'])),
                reference_events=len(report['reference']['events']),reference_gaps=len(report['reference']['gaps']),
                unresolved_decisions=sum(not c.get('verified') for c in manifest['choices']),
                verified_decisions=sum(bool(c.get('verified')) for c in manifest['choices']))
