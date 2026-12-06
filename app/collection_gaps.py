"""Durable, scoped collection and delivery diagnostics for actual sync runs."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from itertools import chain
import json
import re

from .health_state import ERROR_CODES, SOURCE_ERROR_CODES, SOURCE_KINDS, timestamp


OUTAGES = frozenset(('librus_login', 'librus_read', 'calendar_read', 'delivery', 'planner'))
GAP_CODES = ERROR_CODES | SOURCE_ERROR_CODES | {'message_identity_missing'}
GAP_FIELDS = frozenset(('id', 'identity', 'learner', 'title', 'text', 'body', 'message', 'subject', 'author',
                        'sender', 'date', 'day', 'sent_at', 'published_at', 'start', 'end', 'start_time', 'end_time',
                        'time', 'hours', 'type', 'category', 'audience', 'group', 'room', 'description', 'href',
                        'detail', 'list', 'pagination', 'row', 'month', 'year', 'fields', 'event_range',
                        'event_start', 'event_end', 'scope', 'lesson', 'attachment_count'))
COUNTS = ('complete', 'partial', 'skipped')
TABLES = {'collection_gap_runs', 'collection_gaps', 'collection_gap_events'}
REPORT_LIMIT = 8192
MAX_REPORT_ROWS = 50


def ensure_schema(db):
    db.execute('''CREATE TABLE IF NOT EXISTS collection_gap_runs(
        run_id TEXT PRIMARY KEY, observed_at TEXT NOT NULL, coverage TEXT NOT NULL,
        observation TEXT, finished INTEGER NOT NULL DEFAULT 0)''')
    db.execute('''CREATE TABLE IF NOT EXISTS collection_gaps(
        id INTEGER PRIMARY KEY, kind TEXT NOT NULL, identity TEXT NOT NULL, scope TEXT NOT NULL,
        first_at TEXT NOT NULL, first_run TEXT NOT NULL, last_at TEXT NOT NULL, last_run TEXT NOT NULL,
        code TEXT NOT NULL, fields TEXT NOT NULL, blocking INTEGER NOT NULL, attempts INTEGER NOT NULL,
        consecutive INTEGER NOT NULL, last_hour INTEGER, alerting INTEGER NOT NULL,
        recovered_at TEXT, recovered_run TEXT)''')
    db.execute('''CREATE UNIQUE INDEX IF NOT EXISTS collection_gaps_one_open
        ON collection_gaps(kind,identity) WHERE recovered_at IS NULL''')
    db.execute('''CREATE TABLE IF NOT EXISTS collection_gap_events(
        run_id TEXT NOT NULL, gap_id INTEGER NOT NULL, at TEXT NOT NULL, event TEXT NOT NULL,
        code TEXT NOT NULL, fields TEXT NOT NULL, blocking INTEGER NOT NULL,
        attempts INTEGER NOT NULL, consecutive INTEGER NOT NULL, alerting INTEGER NOT NULL,
        PRIMARY KEY(run_id,gap_id))''')
    db.execute('CREATE INDEX IF NOT EXISTS collection_gap_events_history ON collection_gap_events(gap_id,at)')
    db.execute('CREATE INDEX IF NOT EXISTS collection_gap_events_at ON collection_gap_events(at)')
    db.execute('CREATE INDEX IF NOT EXISTS collection_gap_runs_history ON collection_gap_runs(observed_at)')


def _stamp(current):
    return timestamp(current or datetime.now(timezone.utc))


def _code(value, fallback):
    return value if isinstance(value, str) and value in GAP_CODES else fallback


def _fields(value):
    return sorted({field for field in value if isinstance(field, str) and field in GAP_FIELDS}) if isinstance(value, (tuple, list)) else []


def _coverage(value):
    if not isinstance(value, dict):
        return {}
    result = {}
    for kind in SOURCE_KINDS:
        item = value.get(kind)
        if (isinstance(item, dict) and type(item.get('list_complete')) is bool
                and all(type(item.get(field)) is int and 0 <= item[field] <= 2**31 - 1 for field in COUNTS)):
            result[kind] = {field: item[field] for field in (*COUNTS, 'list_complete')}
    return result


def _identity(value):
    return sha256(value.encode()).hexdigest() if value else ''


def _observations(batch):
    gaps, proofs = {}, {}
    for item in batch.get('gaps', ()):
        kind, source = item.get('kind'), item.get('source_id')
        if kind not in SOURCE_KINDS or not isinstance(source, str):
            continue
        code = _code(item.get('code'), 'source_collection_failed')
        scope = 'item' if source else 'list'
        source = _identity(source)
        fields = _fields(item.get('fields'))
        key = (kind, source, tuple(fields))
        past = gaps.get(key)
        blocking = item.get('blocking') is True
        if past is None or blocking or not past['blocking']:
            gaps[key] = dict(kind=kind, source=source, scope=scope, code=code, fields=fields, blocking=blocking)
    for item in batch.get('gap_proofs', ()):
        kind, source = item.get('kind'), item.get('source_id')
        if kind not in SOURCE_KINDS or not isinstance(source, str) or not source or 'fields' not in item:
            continue
        key = (kind, _identity(source))
        fields = None if item['fields'] is None else _fields(item['fields'])
        if key not in proofs or fields is None:
            proofs[key] = fields
        elif proofs[key] is not None:
            proofs[key] = sorted(set(proofs[key]) | set(fields))
    return {'gaps': list(gaps.values()), 'proofs': [[*key, fields] for key, fields in proofs.items()]}


def record_collection(db, run_id, batch, *, current=None):
    """Record one merged actual collection. Source identity stays local and hashed."""
    coverage = _coverage(batch.get('coverage'))
    observation = _observations(batch)
    if not coverage and not any(observation.values()):
        return
    db.execute('''INSERT INTO collection_gap_runs(run_id,observed_at,coverage,observation) VALUES (?,?,?,?)
        ON CONFLICT(run_id) DO UPDATE SET observed_at=excluded.observed_at,coverage=excluded.coverage,
            observation=excluded.observation WHERE collection_gap_runs.finished=0''',
        (run_id, _stamp(current), json.dumps(coverage), json.dumps(observation)))


def _rows(db, statement, params=()):
    cursor = db.execute(statement, params)
    columns = [column[0] for column in cursor.description]
    return (dict(zip(columns, row)) for row in cursor)


def _observe_gap(db, run_id, at, hour, item, existing):
    blocking = item['blocking']
    attempts, consecutive, last_hour = 1, 0, None
    if existing is not None:
        attempts = existing['attempts'] + 1
        if blocking and existing['blocking']:
            consecutive, last_hour = existing['consecutive'], existing['last_hour']
    if blocking and hour is not None and (last_hour is None or hour > last_hour):
        consecutive = consecutive + 1 if last_hour == hour - 1 else 1
        last_hour = hour
    alerting = blocking and (consecutive >= 3 or bool(existing and existing['alerting']))
    fields = json.dumps(item['fields'])
    values = (at, run_id, item['code'], fields, blocking, attempts, consecutive, last_hour, alerting)
    if existing is None:
        gap_id = db.execute('''INSERT INTO collection_gaps(kind,identity,scope,first_at,first_run,
            last_at,last_run,code,fields,blocking,attempts,consecutive,last_hour,alerting)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
            (item['kind'], item['identity'], item['scope'], at, run_id, *values)).lastrowid
    else:
        gap_id = existing['id']
        db.execute('''UPDATE collection_gaps SET last_at=?,last_run=?,code=?,fields=?,blocking=?,attempts=?,
            consecutive=?,last_hour=?,alerting=? WHERE id=?''', (*values, gap_id))
    db.execute('INSERT INTO collection_gap_events VALUES (?,?,?,?,?,?,?,?,?,?)',
               (run_id, gap_id, at, 'observed', item['code'], fields, blocking, attempts, consecutive, alerting))


def _recover_gap(db, run_id, at, gap):
    db.execute('UPDATE collection_gaps SET recovered_at=?,recovered_run=? WHERE id=?', (at, run_id, gap['id']))
    db.execute('INSERT INTO collection_gap_events VALUES (?,?,?,?,?,?,?,?,?,?)',
               (run_id, gap['id'], at, 'recovered', gap['code'], gap['fields'], gap['blocking'],
                gap['attempts'], gap['consecutive'], False))


def _outages(values):
    if isinstance(values, str):
        values = (values,)
    return {value for value in (values or ()) if isinstance(value, str) and value in OUTAGES}


def finish_run(db, run_id, *, current=None, scheduled=False, result, stage, error_code=None,
               impact=None, recovery=()):
    """Complete coverage history and apply only explicit scope-specific recovery."""
    if result == 'dry_run':
        db.execute('DELETE FROM collection_gap_runs WHERE run_id=? AND finished=0', (run_id,))
        return
    impact, recovery = _outages(impact), _outages(recovery)
    recorded = db.execute('SELECT coverage,observation,finished FROM collection_gap_runs WHERE run_id=?', (run_id,)).fetchone()
    if (recorded and recorded[2]) or not (recorded or impact or recovery):
        return
    run = db.execute('SELECT started_at,finished_at FROM sync_runs WHERE id=?', (run_id,)).fetchone()
    at = timestamp(run[1]) if run is not None and run[1] else _stamp(current)
    hour = None
    if scheduled:
        hour = int(datetime.fromisoformat(timestamp(run[0]) if run else at).timestamp()) // 3600
    coverage, observation = (json.loads(recorded[0]), json.loads(recorded[1])) if recorded else ({}, {'gaps': [], 'proofs': []})
    proofs = {(kind, source): fields for kind, source, fields in observation['proofs']}
    seen_items = {(item['kind'], item['source']) for item in observation['gaps']}
    observed = {}
    for item in observation['gaps']:
        item['identity'] = item['source'] + ':' + ','.join(item['fields'])
        observed[item['kind'], item['identity']] = item
    for kind in sorted(impact):
        code = _code(error_code, 'operation_failed')
        observed[kind, ''] = dict(kind=kind, identity='', scope='run', code=code, fields=[], blocking=True)
    existing = {(row['kind'], row['identity']): row for row in
                _rows(db, 'SELECT * FROM collection_gaps WHERE recovered_at IS NULL')}
    for key, item in observed.items():
        _observe_gap(db, run_id, at, hour, item, existing.get(key))
    for key in existing.keys() - observed.keys():
        gap = existing[key]
        if gap['scope'] == 'run':
            proved = gap['kind'] in recovery
        elif gap['scope'] == 'list':
            proved = (gap['kind'], '') not in seen_items and coverage.get(gap['kind'], {}).get('list_complete') is True
        else:
            source, _, _ = gap['identity'].partition(':')
            item_key = (gap['kind'], source)
            fields = json.loads(gap['fields'])
            provided = proofs.get(item_key)
            proved = item_key in proofs and (provided is None or bool(fields) and set(fields).issubset(provided))
        if proved:
            _recover_gap(db, run_id, at, gap)
    db.execute('''INSERT INTO collection_gap_runs(run_id,observed_at,coverage,finished) VALUES (?,?,?,1)
        ON CONFLICT(run_id) DO UPDATE SET observed_at=excluded.observed_at,finished=1,observation=NULL''',
        (run_id, at, json.dumps(coverage)))


def prune_history(db, current=None):
    """Release expired evidence while retaining unresolved diagnostics."""
    cutoff = (datetime.fromisoformat(_stamp(current)) - timedelta(days=90)).isoformat()
    # Keep the operational baseline at the start of the remaining window.
    # The retired run itself remains unavailable after its history row expires.
    db.execute('''DELETE FROM collection_gap_events WHERE at<? AND rowid NOT IN (
        SELECT MAX(e.rowid) FROM collection_gap_events e JOIN collection_gaps g ON g.id=e.gap_id
        WHERE e.at<? AND (g.recovered_at IS NULL OR g.recovered_at>=?) GROUP BY e.gap_id
    )''', (cutoff, cutoff, cutoff))
    db.execute('DELETE FROM collection_gaps WHERE recovered_at<?', (cutoff,))
    db.execute('DELETE FROM collection_gap_runs WHERE observed_at<?', (cutoff,))


def _run_id(value):
    return value if isinstance(value, str) and re.fullmatch('[a-f0-9]{32}', value) else None


def _gap_info(row):
    return dict(kind=row['kind'] if row['kind'] in {*SOURCE_KINDS, *OUTAGES} else 'other',
                scope=row['scope'] if row['scope'] in {'item', 'list', 'run'} else 'other',
                code=_code(row['code'], 'source_collection_failed'), fields=_fields(json.loads(row['fields'])),
                blocking=bool(row['blocking']), attempts=int(row['attempts']), consecutive=int(row['consecutive']),
                alerting=bool(row['alerting']), first_at=timestamp(row['first_at']), last_at=timestamp(row['last_at']),
                first_run=_run_id(row['first_run']), last_run=_run_id(row['last_run']),
                recovered_at=timestamp(row['recovered_at']), recovered_run=_run_id(row['recovered_run']))


def _panel_gap(row, include_identity):
    gap = _gap_info(row)
    if include_identity and gap['scope'] == 'item':
        gap['source_digest'] = row['identity'].partition(':')[0]
    return gap


def read_open_gaps(db, *, limit=100, include_identity=False):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='collection_gaps'").fetchone():
        return []
    return [_panel_gap(row, include_identity) for row in _rows(db, '''SELECT identity,kind,scope,code,fields,blocking,attempts,
        consecutive,alerting,first_at,last_at,first_run,last_run,recovered_at,recovered_run FROM collection_gaps
        WHERE recovered_at IS NULL ORDER BY alerting DESC,blocking DESC,first_at,id LIMIT ?''', (limit,))]


def read_recent_recoveries(db, *, limit=10, include_identity=False):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='collection_gaps'").fetchone():
        return []
    return [_panel_gap(row, include_identity) for row in _rows(db, '''SELECT identity,kind,scope,code,fields,blocking,attempts,
        consecutive,0 AS alerting,first_at,last_at,first_run,last_run,recovered_at,recovered_run
        FROM collection_gaps WHERE recovered_at IS NOT NULL ORDER BY recovered_at DESC,id DESC LIMIT ?''', (limit,))]


def read_collection_health(db, tables):
    if not TABLES.issubset(tables):
        return None
    last = db.execute('''SELECT coverage FROM collection_gap_runs WHERE finished=1
        ORDER BY observed_at DESC,rowid DESC LIMIT 1''').fetchone()
    if last is None:
        return None
    count, blocking, alerting, oldest = db.execute('''SELECT COUNT(*),SUM(blocking),SUM(alerting),MIN(first_at)
        FROM collection_gaps WHERE recovered_at IS NULL''').fetchone()
    return dict(open=count, blocking=blocking or 0, alerting=alerting or 0, oldest_open_at=timestamp(oldest),
                coverage=_coverage(json.loads(last[0])))


def read_run_collection(db, tables, run_id):
    if not TABLES.issubset(tables):
        return None
    run = db.execute('SELECT observed_at,coverage,rowid FROM collection_gap_runs WHERE run_id=? AND finished=1', (run_id,)).fetchone()
    if run is None:
        return None
    at, coverage, run_row = run
    rows = _rows(db, '''WITH latest AS (
        SELECT gap_id,MAX(rowid) AS event_row FROM collection_gap_events
        WHERE at<? OR (at=? AND run_id IN (SELECT run_id FROM collection_gap_runs WHERE rowid<=?))
        GROUP BY gap_id
    ) SELECT g.kind,g.scope,g.first_at,g.first_run,g.recovered_at,g.recovered_run,
        CASE e.event WHEN 'recovered' THEN g.last_at ELSE e.at END AS last_at,
        CASE e.event WHEN 'recovered' THEN g.last_run ELSE e.run_id END AS last_run,
        e.code,e.fields,e.blocking,e.attempts,e.consecutive,e.alerting,
        COUNT(*) OVER () AS total_count,
        SUM(e.event='observed') OVER () AS open_count,
        SUM(e.event='observed' AND e.blocking) OVER () AS blocking_count,
        SUM(e.event='observed' AND e.alerting) OVER () AS alerting_count,
        MIN(CASE WHEN e.event='observed' THEN g.first_at END) OVER () AS oldest
    FROM latest l JOIN collection_gap_events e ON e.rowid=l.event_row
    JOIN collection_gaps g ON g.id=e.gap_id
    WHERE e.event='observed' OR e.run_id=?
    ORDER BY e.alerting DESC,(e.event='recovered') DESC,e.blocking DESC,g.first_at,g.id LIMIT ?''',
        (at, at, run_row, run_id, MAX_REPORT_ROWS))
    first = next(rows, None)
    collection = dict(open=0, blocking=0, alerting=0, oldest_open_at=None,
                      coverage=_coverage(json.loads(coverage)), gaps=[], omitted_count=0)
    if first is None:
        return collection
    collection.update(open=first['open_count'], blocking=first['blocking_count'], alerting=first['alerting_count'],
                      oldest_open_at=timestamp(first['oldest']), omitted_count=first['total_count'])
    remaining = REPORT_LIMIT - len(json.dumps(collection, separators=(',', ':')))
    for row in chain((first,), rows):
        gap = _gap_info(row)
        remaining -= len(json.dumps(gap, separators=(',', ':'))) + 1
        if remaining < 0:
            break
        collection['gaps'].append(gap)
        collection['omitted_count'] -= 1
    return collection


def panel_history(db):
    history = {'open': read_open_gaps(db, include_identity=True),
               'recovered': read_recent_recoveries(db, include_identity=True)}
    items = [gap for gaps in history.values() for gap in gaps if 'source_digest' in gap]
    if items:
        sources = {_identity(sid): sid for sid, in db.execute('SELECT id FROM sources')}
        for gap in items:
            gap['source_id'] = sources.get(gap.pop('source_digest'))
    return history
