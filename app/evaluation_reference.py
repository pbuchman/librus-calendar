"""Narrow, read-only view of confirmed managed events. No OAuth, messages or human choices."""
from collections import defaultdict
from datetime import date, datetime
import json

from .core import digest, utcnow
from .evaluation_state import database, identifier


def _snapshot(prefix):
    # prefix is one of two constant JSON expressions; never a supplied path.
    return ','.join("json_extract("+prefix+", '$."+key+"') AS "+name for name,key in
                    (('title','summary'),('start','start'),('finish','end'),('state','status'),
                     ('reminders','reminders'),('transparency','transparency')))


_PROVENANCE = """json_extract(p.payload,'$.agenda_sources') AS origins,
    json_extract(p.payload,'$.source_id') AS source_id,
    json_extract(p.payload,'$.source_hash') AS source_hash, p.message_id, p.source_hash AS message_hash,
    json_extract(p.payload,'$.local_origin') AS local_origin"""


def _time(value):
    # SQLite json_extract returns a JSON object as text but removes the
    # quotation marks of ISO strings in historical Calendar snapshots.
    if not isinstance(value, str) or not value:
        return None
    try:
        if value.startswith('{'):
            data = json.loads(value)
            value = data.get('date') or data.get('dateTime')
        if not isinstance(value, str):
            return None
        if len(value) == 10 and date.fromisoformat(value).isoformat() == value:
            return value
        if len(value) > 10 and value[10] == 'T' and datetime.fromisoformat(value).utcoffset() is not None:
            return value
    except (ValueError, RecursionError):
        pass
    return None


def _facts(row):
    origins = json.loads(row['origins'] or '[]')
    if not origins and row['message_id']:
        origins = [dict(source_id=row['source_id'] or 'message:'+row['message_id'],
                        source_hash=row['source_hash'] or row['message_hash'])]
    refs = sorted([s['source_id'],s['source_hash']] for s in origins if s.get('source_id') and s.get('source_hash'))
    facts = dict(id=row['id'],title=row['title'] or '',start=_time(row['start']),end=_time(row['finish']),
                state='cancelled' if row['state']=='cancelled' else 'active',
                changed_at=row['changed_at'],sources=refs)
    if row['local_origin'] == 'alarm_summary':
        facts.update(local_origin=row['local_origin'], sources=[],
                     reminders=json.loads(row['reminders'] or '{}'), transparency=row['transparency'])
    return facts


def _usable(entry):
    return bool(isinstance(entry['title'], str) and entry['title'] and entry['start'] and entry['end'])


def managed_reference(db, calendar_id, end):
    if db.execute('PRAGMA query_only').fetchone()[0] != 1 or not calendar_id:
        raise ValueError('evaluation_read_only_required')
    stop = datetime.fromisoformat(end)
    if stop.tzinfo is None:
        raise ValueError('evaluation_time_invalid')
    history, later, incomplete = defaultdict(list), defaultdict(int), defaultdict(list)
    # Only an applied result linked to a managed event on this exact calendar.
    # Do not SELECT proposal payloads, descriptions, reasons or decision flags.
    sql = """SELECT e.id,o.updated_at AS changed_at,json_extract(o.payload,'$.action') AS action,
             """ + _snapshot("json_extract(o.result,'$.snapshot')") + ',' + _PROVENANCE + """
             FROM operations o JOIN events e ON e.id=json_extract(o.result,'$.event_id')
             LEFT JOIN proposals p ON p.id=o.proposal_id
             WHERE e.calendar_id=? AND o.status='applied' ORDER BY o.updated_at,o.id"""
    for row in db.execute(sql,(calendar_id,)):
        stamp = datetime.fromisoformat(row['changed_at'])
        if stamp >= stop:
            later[row['id']]+=1
            continue
        entry = _facts(row)
        if _usable(entry):
            history[row['id']].append(dict(entry, at=row['changed_at'], action=row['action']))
        else:
            incomplete[row['id']].append(stamp)
    events = []
    gaps = [dict(id=key,reason='missing_change_snapshot',count=len(stamps))
            for key,stamps in sorted(incomplete.items())]
    sql = """SELECT e.id,e.updated_at AS changed_at,e.state AS saved_state,
             """ + _snapshot('e.snapshot') + ',' + _PROVENANCE + """
             FROM events e LEFT JOIN proposals p ON p.id=e.proposal_id
             WHERE e.calendar_id=? ORDER BY e.id"""
    for row in db.execute(sql,(calendar_id,)):
        changes = sorted(history[row['id']], key=lambda c: datetime.fromisoformat(c['at']))
        if datetime.fromisoformat(row['changed_at']) < stop:
            event = _facts(row)
            event['state'] = row['saved_state']
        elif changes and all(datetime.fromisoformat(changes[-1]['at']) > stamp for stamp in incomplete.get(row['id'], ())):
            event = {k:v for k,v in changes[-1].items() if k not in ('at','action')}
        else:
            gaps.append(dict(id=row['id'],reason='missing_snapshot' if row['id'] in incomplete else 'changed_after_end'))
            continue
        if not _usable(event):
            gaps.append(dict(id=row['id'],reason='missing_snapshot'))
            continue
        if not event['sources'] and not event.get('local_origin'):
            event['unavailable'] = 'missing_origin'
        event.update(changes=changes,later_changes=later[row['id']])
        events.append(event)
    return dict(events=events,gaps=gaps,end_at=end,collected_at=utcnow())


def freeze_reference(workspace, payload):
    """Call only with the narrow output of managed_reference over the authorized read channel."""
    path = workspace.directory('reference', create=True) / 'reference.sqlite3'
    key = digest(payload)
    with database(path,'reference-v1',create=True) as db:
        db.execute('CREATE TABLE IF NOT EXISTS snapshots(id PRIMARY KEY,stop TEXT,payload TEXT)')
        db.execute('INSERT OR IGNORE INTO snapshots VALUES(?,?,?)',
                   (key,payload['end_at'],json.dumps(payload,ensure_ascii=False)))
    return key


def reference_for(workspace, end):
    if not (workspace.root/'reference'/'reference.sqlite3').exists():
        return None
    with database(workspace.directory('reference')/'reference.sqlite3','reference-v1',readonly=True) as db:
        row=db.execute('SELECT id FROM snapshots WHERE stop=? ORDER BY rowid DESC LIMIT 1',(end.isoformat(),)).fetchone()
        return row[0] if row else None


def load_reference(workspace, manifest):
    key = manifest.get('reference_id')
    if not key:
        return dict(events=[],gaps=[],unavailable='reference_missing')
    with database(workspace.directory('reference')/'reference.sqlite3','reference-v1',readonly=True) as db:
        row=db.execute('SELECT payload FROM snapshots WHERE id=?',(identifier(key,64),)).fetchone()
        if not row or digest(json.loads(row[0])) != key:
            raise ValueError('evaluation_reference_changed')
        reference = json.loads(row[0])
    in_window = {v['source']['id'] for v in manifest['versions']}
    missing = {g.get('source_id') for g in manifest['gaps']}
    for event in reference['events']:
        ids={ref[0] for ref in event['sources']}
        if ids and not ids & in_window:
            event['unavailable']=('outside_window' if ids.issubset(set(manifest.get('prior_sources', [])))
                                  else 'missing_evidence' if ids & missing else 'origin_not_observed')
    return reference
