"""Counts and their members, computed from one SQLite snapshot at a UTC instant."""
from datetime import datetime, timedelta, timezone

from .activity import utc

PERIODS = {'24h': 24, '7d': 168, '30d': 720, 'all': 2160}
RESULTS = ('ok', 'partial', 'failed', 'interrupted', 'running', 'paused')
SOURCES = ('message', 'announcement', 'school_event', 'substitution')
EFFECTS = ('create', 'update', 'cancel', 'external')
METRICS = ('attempts', *RESULTS, *(f'{kind}_{metric}' for kind in SOURCES
                                 for metric in ('new', 'changed', 'processed')),
           'message_handled_new', 'message_waiting', *EFFECTS, 'human_decision')


def _domain(metric):
    if metric in EFFECTS:
        return 'effects'
    if metric == 'human_decision':
        return 'decisions'
    if metric.endswith('_processed'):
        return 'processed'
    if metric in ('attempts', *RESULTS):
        return 'runs'
    return 'sources'


def _read(store, end):
    with store.lock, store._group_snapshot():
        since = dict(store.db.execute('SELECT metric,since FROM activity_coverage'))
        status = store.status()
        attempts = store.db.execute("""
            SELECT s.id, s.started_at, s.finished_at, s.result, s.duration_seconds, s.error_code,
                   COALESCE(a.trigger,'unknown') AS trigger
              FROM sync_runs s LEFT JOIN activity_runs a ON a.run_id=s.id
             WHERE COALESCE(a.preview,0)=0 AND s.result<>'dry_run'""").fetchall()
        facts = [dict(row) for row in store.db.execute(
            'SELECT * FROM activity_facts WHERE stamp<=? ORDER BY stamp,rowid', (end,))]
    return since, status, attempts, facts


def _attempts(attempts, end):
    runs = {}
    for row in attempts:
        started = utc(row['started_at'])
        if started > end:
            continue
        finish = utc(row['finished_at']) if row['finished_at'] else None
        complete = finish is not None and finish <= end
        runs[row['id']] = dict(id=row['id'], started_at=started, finished_at=finish if complete else None,
                               trigger=row['trigger'], result=row['result'] if complete else 'running',
                               duration_seconds=row['duration_seconds'] if complete else None,
                               error_code=row['error_code'] if complete else None, facts=[])
    return runs


def _members(runs, facts):
    members = {key: {} for key in METRICS}
    for run in runs:
        members['attempts'][run['id']] = run
        members[run['result']][run['id']] = run

    def add(metric, identity, fact):
        member = members[metric].setdefault(identity, dict(id=identity, facts=[]))
        member['facts'].append(fact)
        member['stamp'] = fact['stamp']

    # Insertion order breaks ties when an observation and processing share a stamp.
    handled_versions = {}
    for fact in facts:
        kind, subject, source = fact['kind'], fact['subject'], fact['source_kind']
        if kind in EFFECTS:
            add(kind, subject, fact)
        elif kind == 'human_decision':
            add(kind, fact['key'], fact)
        elif kind in ('new', 'changed', 'processed') and source in SOURCES:
            if source == 'message':
                if kind == 'processed':
                    handled_versions[subject] = fact['version']
                else:
                    handled_versions.pop(subject, None)
            # Group a later correction with its first observation in this period.
            if kind == 'changed' and subject in members[source + '_new']:
                kind = 'new'
            add(source + '_' + kind, subject, fact)
    for mid, member in members['message_new'].items():
        latest = member['facts'][-1]
        handled = mid in handled_versions and handled_versions[mid] == latest['version']
        members['message_handled_new' if handled else 'message_waiting'][mid] = member
    return members


def _coverage(since, start, end):
    boundaries, coverage = {}, {}
    for metric in METRICS:
        first = since.get(_domain(metric))
        if metric in ('message_waiting', 'message_handled_new'):
            first = max(first, since['processed']) if first and since.get('processed') else None
        boundaries[metric] = max(first, start) if first else None
        coverage[metric] = ('unknown' if not first or first > end else
                            'partial' if first > start else 'full')
    return boundaries, coverage


def _freshness(status, runs, at, warnings):
    successes = [row['finished_at'] for row in runs if row['result'] == 'ok']
    stored = status.get('last_successful_sync')
    if stored and utc(stored) <= at.isoformat():
        successes.append(utc(stored))
    last_ok = max(successes, default=None)
    stale = bool(last_ok and at - datetime.fromisoformat(last_ok) > timedelta(minutes=90))
    state = 'never' if not last_ok else 'stale' if stale else 'current'
    failures = {'partial', 'failed', 'interrupted'}
    latest = runs[0]['result'] if runs else None
    recovered = latest == 'ok' and len(runs) > 1 and runs[1]['result'] in failures
    enabled = status.get('fetch_enabled')
    fetch = 'disabled' if enabled is False else 'enabled' if enabled is True else 'unknown'
    if latest in failures:
        warnings.append(latest)
    if stale:
        warnings.append('stale')
    if fetch == 'disabled':
        warnings.append('fetch_disabled')
    if status.get('writes_paused'):
        warnings.append('writes_paused')
    if status.get('operations_unknown'):
        warnings.append('unknown_write')
    source_status = status.get('sources') or {}
    health = source_status.get('health', {})
    sources = {kind: {k: health.get(kind, {}).get(k) for k in ('last_result', 'last_successful_fetch')}
               for kind in SOURCES}
    return last_ok, dict(state=state, stale=stale, recovered=recovered, fetch=fetch,
                         sources=sources, pending=source_status.get('active_pending'),
                         writes_paused=status.get('writes_paused'))


def activity_view(store, *, at: datetime, period: str, sync_minute: int,
                  metric: str | None = None, run_id: str | None = None) -> dict:
    if (at.tzinfo is None or period not in PERIODS or not 0 <= sync_minute < 60
            or metric is not None and metric not in METRICS):
        raise ValueError('Invalid activity window.')
    at = at.astimezone(timezone.utc)
    start = (at - timedelta(hours=PERIODS[period])).isoformat()
    end = at.isoformat()
    since, status, attempts, facts = _read(store, end)
    by_id = _attempts(attempts, end)
    all_runs = sorted(by_id.values(), key=lambda r: (r['started_at'], r['id']), reverse=True)
    since['runs'] = min(filter(None, (since.get('origins'), all_runs[-1]['started_at'] if all_runs else None)),
                        default=None)

    def included(stamp):
        return stamp >= start if period == 'all' else stamp > start

    runs = [row for row in all_runs if included(row['started_at'])]
    window = []
    for fact in facts:
        run = by_id.get(fact['run_id'])
        if run:
            run['facts'].append(fact)
        if included(fact['stamp']):
            window.append(fact)
    members = _members(runs, window)
    boundaries, coverage = _coverage(since, start, end)
    selected = None
    if run_id:
        if run_id in by_id and (run_id in members['attempts'] or any(f['run_id'] == run_id for f in window)):
            run = by_id[run_id]
            selected = dict(run, outside=not included(run['started_at']), expired=False)
        elif any(f['run_id'] == run_id for f in window):
            selected = dict(id=run_id, expired=True, outside=True,
                            facts=[f for f in window if f['run_id'] == run_id])
    rows = list(members[metric or 'attempts'].values())
    if metric and metric not in ('attempts', *RESULTS):
        rows.sort(key=lambda r: (r['stamp'], r['id']), reverse=True)

    due = at.replace(minute=sync_minute, second=0, microsecond=0)
    if due > at:
        due -= timedelta(hours=1)
    timer_seen = any(run['trigger'] == 'timer' and run['started_at'] >= due.isoformat() for run in runs)
    tracked = since.get('origins') and since['origins'] <= due.isoformat()
    warnings = ['timer_unconfirmed'] if tracked and not timer_seen and at > due else []
    last_ok, freshness = _freshness(status, all_runs, at, warnings)
    return dict(at=end, start=start, period=period, metric=metric, runs=runs, rows=rows,
                last_ok=last_ok, freshness=freshness,
                counts={key: len(entries) for key, entries in members.items()},
                coverage=coverage[metric or 'message_new'], coverage_by_metric=coverage, since=boundaries,
                selected_run=selected, last_attempt=all_runs[0] if all_runs else None,
                timer='confirmed' if timer_seen else 'unconfirmed' if tracked else 'unknown',
                planned=due.isoformat(), next_planned=(due + timedelta(hours=1)).isoformat(), warnings=warnings)
