"""Separate verified owner expectations from reference differences and process timing."""
from collections import Counter, defaultdict
from datetime import datetime
import json
import re
import unicodedata

from .core import WARSAW, digest, utcnow
from .evaluation_state import database, identifier


class LabelConflict(ValueError):
    pass


class Labels:
    def __init__(self, workspace):
        self.workspace = workspace

    def _session(self, *, write=False):
        path = self.workspace.directory('labels', create=write) / 'ratings.sqlite3'
        return database(path, 'ratings-v1', create=write, readonly=not write)

    def history(self, case_id=None):
        if case_id is not None:
            identifier(case_id, 64)
        if not (self.workspace.root / 'labels' / 'ratings.sqlite3').exists():
            return []
        with self._session() as db:
            rows = db.execute("""SELECT * FROM ratings WHERE ? IS NULL OR case_id=?
                                 ORDER BY revision,case_id""", (case_id, case_id))
            return [dict(row) | {'expected': json.loads(row['expected'])} for row in rows]

    def latest(self):
        return {row['case_id']: row for row in self.history()}

    def save_label(self, case_id, revision, expected):
        identifier(case_id, 64)
        if type(revision) is not int or revision < 0:
            raise ValueError('evaluation_revision_invalid')
        if revision and not (self.workspace.root/'labels'/'ratings.sqlite3').exists():
            raise LabelConflict('evaluation_revision_conflict')
        kind = expected.get('kind')
        clean = {'kind': kind}
        if kind == 'event':
            event = expected.get('event') or {}
            clean['event'] = {k: event[k] for k in ('title','start','end','state','sources')}
            if (not event['title'] or not event['sources'] or event['state'] not in ('active', 'cancelled')
                    or _instant(event['start']) >= _instant(event['end'])):
                raise ValueError('evaluation_expectation_invalid')
        elif kind == 'exclude' and expected.get('reason') in ('unknown', 'outside_window', 'insufficient_evidence'):
            clean['reason'] = expected['reason']
        elif kind != 'none':
            raise ValueError('evaluation_expectation_invalid')
        if expected.get('selected') in ('A','B','C','PROD','manual'):
            clean['selected'] = expected['selected']
        with self._session(write=True) as db:
            db.execute('''CREATE TABLE IF NOT EXISTS ratings(
                case_id TEXT, revision INTEGER, stamp TEXT, expected TEXT, PRIMARY KEY(case_id,revision))''')
            old = db.execute("SELECT COALESCE(MAX(revision),0) FROM ratings WHERE case_id=?", (case_id,)).fetchone()[0]
            if revision != old:
                raise LabelConflict('evaluation_revision_conflict')
            db.execute("INSERT INTO ratings VALUES(?,?,?,?)", (case_id, revision+1, utcnow(), json.dumps(clean)))
        return revision+1

    def expire(self, before):
        if (self.workspace.root/'labels'/'ratings.sqlite3').exists():
            with self._session(write=True) as db:
                db.execute("DELETE FROM ratings WHERE stamp<?", (before,))


def _instant(value):
    obj = datetime.fromisoformat(value)
    return (obj if obj.tzinfo else obj.replace(tzinfo=WARSAW)).astimezone(WARSAW)


def _title(event):
    title = re.sub(r'^\[Librus\]\s*', '', event['title'], flags=re.I)
    return ' '.join(unicodedata.normalize('NFKC', title).casefold().split())


def _ids(event):
    return {ref[0] for ref in event.get('sources', [])}


def _versions(event):
    return sorted(map(tuple, event.get('sources', [])))


def _time(event):
    return tuple((_instant(event[k]).timestamp(), len(event[k])==10) for k in ('start', 'end'))


def _identity(event):
    return _title(event), _versions(event), _time(event), event.get('state')


def _score(left, right):
    shared = _ids(left) & _ids(right)
    title = _title(left) == _title(right)
    time = _time(left) == _time(right)
    if not shared and not (title and time and _ids(left) and _ids(right)):
        return 0
    if not (title or time) and _ids(left) != _ids(right):
        return 0
    return (8*bool(shared) + 4*title + 2*time + bool(_versions(left)==_versions(right)))


def _case(event, *, reference=False):
    key = digest(['evaluation-case-v1', _identity(event)])
    return dict(id=key, anchor=event, reference=event if reference else None, profiles={},
                ambiguous=[], duplicates={}, findings={}, verified={})


def _align(cases, name, events):
    """Match mutually unique strongest evidence. Equal scores remain unresolved."""
    buckets = defaultdict(list)
    for event in events:
        buckets[digest(_identity(event))].append(event)
    candidates = {key: values[0] for key, values in buckets.items()}
    active = {case['id']:case for case in cases}
    remaining = set(candidates)
    while active and remaining:
        scores = {(key, eid):score for key, case in active.items() for eid in remaining
                  if (score := _score(case['anchor'], candidates[eid]))}
        if not scores:
            break
        left, right = defaultdict(list), defaultdict(list)
        for (key, eid), score in scores.items():
            left[key].append((score,eid))
            right[eid].append((score,key))

        def unique(rows):
            ordered = sorted(rows, reverse=True)
            return ordered[0][1] if len(rows)==1 or ordered[0][0] > ordered[1][0] else None
        matched = [(key, eid) for key, rows in left.items()
                   if (eid := unique(rows)) is not None and unique(right[eid]) == key]
        if not matched:
            for key, rows in left.items():
                active[key]['ambiguous'].append(name)
                active[key].setdefault('alternatives', {})[name] = [candidates[eid] for _,eid in sorted(rows)]
            remaining.difference_update(right)
            break
        for key, eid in matched:
            case = active.pop(key)
            case['profiles'][name] = candidates[eid]
            case['duplicates'][name] = len(buckets[eid])-1
            remaining.remove(eid)
    for eid in sorted(remaining):
        new = _case(candidates[eid])
        new['profiles'][name] = candidates[eid]
        new['duplicates'][name] = len(buckets[eid])-1
        cases.append(new)


def _differences(expected, actual):
    if not expected:
        return ['extra'] if actual else []
    if not actual:
        return ['missing']
    problems = []
    if _ids(expected) != _ids(actual):
        problems.append('wrong_source')
    elif _versions(expected) != _versions(actual):
        problems.append('wrong_version')
    if _title(expected) != _title(actual):
        problems.append('wrong_title')
    if _time(expected) != _time(actual):
        key = 'wrong_date' if any(_instant(expected[k]).date() != _instant(actual[k]).date()
                                  for k in ('start','end')) else 'wrong_time'
        problems.append(key)
    if expected['state'] != actual['state']:
        problems.append('cancellation')
    return problems


def metric(count, total, excluded=None):
    return dict(count=count, denominator=total, rate=count/total if total else None,
                excluded=dict(excluded or {}))


def _complete_change(change):
    # A timestamp or matching date alone says nothing about the first correct
    # source, revision, title, end, or cancellation. Never infer it from the final row.
    return all(change.get(k) for k in ('action', 'at', 'title', 'state', 'start', 'end', 'sources'))


def _path(expected, actual):
    if not (expected and actual):
        return None

    def first(event):
        candidates = [_instant(h['at']) for h in event.get('changes', [])
                      if _complete_change(h) and _identity(h) == _identity(expected)
                      and (h['action']=='cancel') == (expected['state']=='cancelled')]
        return min(candidates, key=lambda dt: dt.timestamp()) if candidates else None
    left, right = first(expected), first(actual)
    return int(right.timestamp()-left.timestamp()) if left and right else None


def _updates(event):
    changes = event.get('changes', [])
    if not changes or not all(_complete_change(h) for h in changes):
        return None
    return [_identity(h) for h in changes if h['action']=='update']


def _prediction(d):
    if d['status'] != 'matched' or d.get('recommendation') not in ('ignored', 'pending', 'applied'):
        return None
    return (d['recommendation'] == 'ignored') == (d['decision'] in ('ignore','reject'))


def _preferences(decisions):
    bad = Counter()
    comparable = correct = verified = abstain = missing = 0
    for d in decisions:
        if not d['verified']:
            bad[d['status']] += 1
            continue
        verified += 1
        if d['status'] != 'matched':
            missing += int(d['status'] == 'missing')
            bad[d['status']] += 1
            continue
        prediction = _prediction(d)
        if prediction is None:
            abstain += 1
            bad['abstention'] += 1
            continue
        comparable += 1
        correct += int(prediction)
    return dict(accuracy=metric(correct, comparable, bad), coverage=metric(comparable, verified, bad),
                abstentions=metric(abstain, verified), omissions=metric(missing, verified))


ERRORS = ('missing','extra','duplicate','wrong_time','wrong_date','wrong_source','wrong_version',
          'wrong_title','cancellation','wrong_updates')


def _score_profile(cases, variant, result, reference):
    totals, verified = Counter(), Counter()
    excluded, no_label = Counter(), Counter()
    possible = reviewed = extra_bases = changes = 0
    lags = []
    for case in cases:
        target = case['reference']
        actual = case['profiles'].get(variant)
        absent = ((target or actual or {}).get('unavailable')
                  or case.get('reference_exclusions', {}).get(variant))
        if variant in case['ambiguous']:
            absent = 'ambiguous'
        elif not target and (not reference or reference.get('unavailable')):
            absent = (reference or {}).get('unavailable', 'no_reference')
        elif not actual and result['status'] != 'complete':
            absent = 'incomplete'
        if absent:
            excluded[absent]+=1
            case['findings'][variant] = {'unavailable':absent,'differences':[]}
        elif target or actual:
            possible += int(bool(target))
            extra_bases += int(bool(actual))
            problems = _differences(target, actual)
            duplicates = case['duplicates'].get(variant,0)
            if duplicates:
                problems.append('duplicate')
            delay = _path(target, actual) if target and actual and not _differences(target, actual) else None
            if delay is not None:
                lags.append(delay)
            if actual and target:
                old, new = _updates(target), _updates(actual)
                if old is not None and new is not None:
                    changes += 1
                    if old != new:
                        problems.append('wrong_updates')
            totals.update(problems)
            case['findings'][variant] = {'differences':problems,'delay_seconds':delay,'duplicates':duplicates}
        label = case.get('label')
        if not label or label['expected']['kind']=='exclude' or variant in case['ambiguous']:
            reason = ('ambiguous' if variant in case['ambiguous'] else
                      label['expected'].get('reason','excluded') if label else 'not_adjudicated')
            no_label[reason] += 1
            continue
        reviewed += 1
        errors = _differences(label['expected'].get('event'), actual)
        if case['duplicates'].get(variant):
            errors.append('duplicate')
        case['verified'][variant] = errors
        verified.update(errors)
        verified['correct'] += int(not errors)
    metrics = {k:metric(totals[k],extra_bases if k in ('extra','duplicate') else changes if k=='wrong_updates'
                        else possible, excluded) for k in ERRORS}
    metrics['late'] = metric(sum(v>0 for v in lags),len(lags),
                             excluded | Counter(no_comparable_path=possible-len(lags)))
    metrics['delays_seconds'] = lags
    metrics['wrong_updates'] = metric(totals['wrong_updates'], changes,
                                      excluded | Counter(no_comparable_path=possible-changes))
    checked = {k: metric(verified[k], reviewed, no_label) for k in ('correct', *ERRORS)}
    # Owner labels concern final events only, not a series of intermediate edits.
    checked['wrong_updates'] = metric(0, 0, no_label | Counter(no_comparable_path=reviewed))
    return dict(reference=metrics,verified=checked,
                preferences=_preferences(result.get('decisions',[])),
                interventions=result['interventions'], binding_violations=result.get('binding_violations',0),
                repeated=metric(result.get('repeated_interventions',0), result['interventions']))


def _coverage(result):
    if 'history' not in result:
        return None
    return [(row['instant'], sorted((s['id'], s['version']) for s in row.get('observations', [])))
            for row in result['history']]


def _target(results, cases):
    a,b = results.get('A'),results.get('B')
    if not a or not b:
        return dict(reduction=None, passed=False, reasons=['missing_variant'])
    reasons = []
    at,bt = a.get('input_tokens'),b.get('input_tokens')
    reduction = 100*(at-bt)/at if at and bt and not (a['unknown_calls'] or b['unknown_calls']) else None
    if reduction is None or reduction<60:
        reasons.append('token_target')
    if (not a['dataset'] or a['dataset']!=b['dataset'] or a['hours']!=b['hours']
            or _coverage(a) != _coverage(b)):
        reasons.append('different_dataset')
    if any(v['status']!='complete' or not v['calls'] or v['ticks']!=v['hours'] or v['unknown_calls']
           or 'history' in v and len(v['history']) != v['hours']
           or v.get('incomplete_output') or v.get('skipped_steps') for v in (a,b)):
        reasons.append('incomplete')
    pairs = [case['verified'] for case in cases if case['verified'].keys() >= {'A','B'}]
    if not pairs:
        reasons.append('not_adjudicated')
    if any(not set(item['B']).issubset(item['A']) for item in pairs):
        reasons.append('regression')
    if any('A' in c['verified'] and 'B' not in c['verified'] for c in cases):
        reasons.append('lost_coverage')
    before, after = ({d['key']:_prediction(d) for d in variant['decisions'] if d['verified']}
                     for variant in (a, b))
    if (before.keys() != after.keys() or any(value is not None and after.get(key) is None
                                             for key, value in before.items())):
        reasons.append('lost_coverage')
    if any(value is True and after.get(key) is not True for key, value in before.items()):
        reasons.append('regression')
    if b.get('binding_violations'):
        reasons.append('binding_violation')
    if (b['interventions'] > a['interventions'] or
            b.get('repeated_interventions',0) > a.get('repeated_interventions',0)):
        reasons.append('more_interventions')
    if _preferences(b['decisions'])['omissions']['count'] > _preferences(a['decisions'])['omissions']['count']:
        reasons.append('omission')
    return dict(reduction=reduction, passed=not reasons, reasons=list(dict.fromkeys(reasons)), verified_cases=len(pairs),
                input_a=at,input_b=bt,calls_a=a['calls'],calls_b=b['calls'])


def compare(results, reference, labels, *, owner_facts=None):
    cases = []
    seen = set()
    for event in (reference or {}).get('events', []):
        case = _case(event, reference=True)
        if case['id'] not in seen:
            cases.append(case)
            seen.add(case['id'])
        else:
            original = next(row for row in cases if row['id']==case['id'])
            original['ambiguous'] = list(results)
    for name in sorted(results):
        _align(cases, name, results[name]['events'])
    if owner_facts:
        owner_facts(cases,results)
    for case in cases:
        seen_versions = {tuple(ref) for item in [case['anchor'],*case['profiles'].values()]
                         for ref in item.get('sources', [])}
        revisions = sorted((v['source']['id'], v['version'], v['fingerprint']) for v in case.get('sources', []))
        case['id'] = digest(['evaluation-case-v3', case['id'], sorted(seen_versions), revisions])
        case['label'] = labels.get(case['id'])
        if not case['label'] and case.get('choice_expected'):
            case['label']=dict(origin='verified_choice',revision=0,expected=case['choice_expected'])
    scores = {name:_score_profile(cases,name,result,reference) for name,result in results.items()}
    cases.sort(key=lambda c: (_time(c['anchor']), c['id']))
    return dict(cases=cases,profiles=scores,
                labels_version=digest(sorted((key, row['revision']) for key,row in labels.items())),
                target=_target(results,cases))
