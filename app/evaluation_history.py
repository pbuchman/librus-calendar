"""A separate text-only archive with immutable, content-addressed replay inputs."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
import json
import re
import sqlite3

from .core import WARSAW, as_datetime, digest, utcnow
from .evaluation_choices import ChoiceStream
from .evaluation_state import database, identifier, resume_run, school_year_start
from .source_store import KINDS, source_identity

UTC = timezone.utc
PAGE = 10
Manifest = dict
SOURCE_FIELDS = ('kind', 'upstream_id', 'learner_id', 'title', 'sender', 'published_at', 'updated_at',
                 'text', 'url', 'metadata', 'deleted')
SCHEMA = (
    '''CREATE TABLE IF NOT EXISTS versions(
        source_id TEXT, version INTEGER, fingerprint TEXT, observed TEXT, visible TEXT,
        precision TEXT, payload TEXT, PRIMARY KEY(source_id,version))''',
    'CREATE TABLE IF NOT EXISTS gaps(id TEXT PRIMARY KEY, payload TEXT)',
    'CREATE TABLE IF NOT EXISTS properties(name TEXT PRIMARY KEY, payload TEXT)',
    'CREATE TABLE IF NOT EXISTS manifests(id TEXT PRIMARY KEY, start TEXT, payload TEXT)',
)


def _stamp(value):
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValueError('evaluation_time_invalid')
    return value.astimezone(UTC).isoformat(timespec='microseconds')


def _time(value):
    if not value:
        return None
    try:
        if len(value) == 10:
            return datetime.combine(date.fromisoformat(value), time.max, WARSAW)
        return as_datetime(value)
    except (TypeError, ValueError):
        return None


def _intersect_gap(gap, start, end):
    """Report only the affected portion, preserving the original archive record."""
    def seconds(text):
        value = datetime.fromisoformat(text)
        return (value if value.tzinfo else value.replace(tzinfo=WARSAW)).timestamp()
    left = seconds(gap['start']) if gap['start'] else start.timestamp()
    right = seconds(gap['end']) if gap['end'] else end.timestamp()
    if max(left, start.timestamp()) >= min(right, end.timestamp()):
        return None
    return dict(gap, start=start.isoformat() if left < start.timestamp() else gap['start'],
                end=end.isoformat() if right > end.timestamp() else gap['end'])


def _visibility(source, observed_at, first):
    # A provider edit cannot prove what the original body said.
    raw = source.get('updated_at') or (source.get('published_at') if first else None)
    moment = _time(raw)
    if (source.get('original_proven') is True and first and not source.get('deleted')
            and moment and moment.timestamp() <= observed_at.timestamp()):
        return _stamp(moment), ('end_of_day' if len(raw) == 10 else 'provider')
    return _stamp(observed_at), 'observation'


def _last_tick(end):
    return _stamp(end.astimezone(UTC) - timedelta(hours=1))


def has_replay_input(manifest):
    end = datetime.combine(date.fromisoformat(manifest['end']), time.min, WARSAW)
    last = _last_tick(end)
    return any(v['visible_at'] <= last and not v['source']['deleted'] for v in manifest['versions'])


def _payload(source):
    row = {key: source.get(key) for key in SOURCE_FIELDS}
    for key in ('title', 'sender', 'text', 'url'):
        row[key] = str(row[key] or '')
    row['metadata'] = {k: v for k, v in (row['metadata'] or {}).items() if k not in
                       {'html', 'raw_html', 'attachments', 'images', 'last_confirmed', 'page', 'fetched_at'}}
    row['deleted'] = row['deleted'] is True
    row['id'] = source_identity(row['kind'], row['upstream_id'], row['learner_id'])
    if row['deleted']:
        row['text'] = ''
    return row


def message_source(message, learner):
    metadata = {'attachment_count': message.get('attachment_count', 0)}
    if message.get('partial_fields'):
        metadata['partial_fields'] = message['partial_fields']
    return dict(kind='message', upstream_id=message.get('message_id') or message.get('id'),
                learner_id=learner['id'], title=message.get('subject'), sender=message.get('sender'),
                published_at=message.get('sent_at'), text=message.get('text'), metadata=metadata,
                original_proven=message.get('original_proven') is True)


class Archive:
    def __init__(self, workspace, *, learner, create=True):
        self.workspace = workspace
        self.path = workspace.directory('archive', create=create) / 'history.sqlite3'
        self.learner = learner
        if not learner.get('id') or not learner.get('class_id'):
            raise ValueError('evaluation_learner_unverified')
        with self.session(create=create, readonly=not create) as db:
            if create:
                for query in SCHEMA:
                    db.execute(query)
            pin = self._get(db, 'learner')
            if pin and pin != [learner['id'], learner['class_id']]:
                raise ValueError('evaluation_learner_mismatch')
            if not pin and create:
                self._put(db, 'learner', [learner['id'], learner['class_id']])

    def session(self, **kw):
        return database(self.path, 'archive-v1', **kw)

    @staticmethod
    def _get(db, key):
        row = db.execute('SELECT payload FROM properties WHERE name=?', (key,)).fetchone()
        return json.loads(row[0]) if row else None

    @staticmethod
    def _put(db, key, value):
        db.execute('INSERT OR REPLACE INTO properties VALUES(?,?)', (key, json.dumps(value)))

    def checkpoint(self):
        with self.session(readonly=True) as db:
            return self._get(db, 'checkpoint') or {'page': 1}

    def gap(self, kind, reason, *, sid='', start=None, end=None):
        value = dict(kind=kind, source_id=sid, reason=reason, start=start, end=end)
        with self.session() as db:
            db.execute('INSERT OR IGNORE INTO gaps VALUES(?,?)', (digest(value), json.dumps(value)))

    def capture_version(self, source, observed_at):
        with self.session() as db:
            return self._capture(db, source, observed_at)

    def _capture(self, db, source, observed_at):
        row = _payload(source)
        if self.learner['id'] != row['learner_id']:
            raise ValueError('evaluation_learner_mismatch')
        last = db.execute('SELECT * FROM versions WHERE source_id=? ORDER BY version DESC LIMIT 1',
                          (row['id'],)).fetchone()
        stable = dict(row, metadata={k: v for k, v in row['metadata'].items()
                                     if k not in {'window_start', 'window_end'}})
        fingerprint = digest(stable)
        if last and last['fingerprint'] == fingerprint:
            return last['version']
        if last and _stamp(observed_at) < last['observed']:
            raise ValueError('evaluation_observation_order')
        visible, precision = _visibility(source, observed_at, last is None)
        number = last['version'] + 1 if last else 1
        db.execute('INSERT INTO versions VALUES(?,?,?,?,?,?,?)',
                   (row['id'], number, fingerprint, _stamp(observed_at), visible, precision,
                    json.dumps(row, ensure_ascii=False)))
        return number

    def capture_store(self, connection, current):
        """Read only source projections; never copy live state or an entire database."""
        first = school_year_start(current.astimezone(WARSAW).date())
        with self.session() as db:
            pending = connection.execute("SELECT value FROM settings WHERE key='evaluation_archive_error_since'").fetchone()
            if pending and _time(pending[0]) and _time(pending[0]).timestamp() < current.timestamp():
                gap = dict(kind='all',source_id='',reason='archive_gap',start=pending[0],end=_stamp(current))
                db.execute('INSERT OR IGNORE INTO gaps VALUES(?,?)', (digest(gap), json.dumps(gap)))
            for row in connection.execute('''SELECT id,payload,status,learner_id,content_since,fetched_at,content_hash
                                             FROM sources ORDER BY id'''):
                source = json.loads(row['payload'])
                published = _time(source.get('published_at'))
                observed = _time(row['content_since'] or row['fetched_at'])
                if not observed or observed.astimezone(WARSAW).date() < first or (
                        published and published.astimezone(WARSAW).date() < first):
                    continue
                if row['status'] == 'retained':
                    continue
                if row['learner_id'] != self.learner['id']:
                    day = observed.astimezone(WARSAW).date()
                    gap = dict(kind=source['kind'],source_id='',reason='learner_unverified',
                               start=str(day),end=str(day+timedelta(days=1)))
                    db.execute('INSERT OR IGNORE INTO gaps VALUES(?,?)', (digest(gap), json.dumps(gap)))
                    continue
                source['learner_id'] = row['learner_id']
                if source['kind'] != 'message':
                    from .agenda_incremental import source_version
                    # content_since precedes the request for calendar/notice sources.
                    evidence = connection.execute("""SELECT version,stamp FROM activity_facts
                        WHERE subject=? AND kind IN ('new','changed') ORDER BY stamp DESC LIMIT 1""",
                        (row['id'],)).fetchone()
                    proof = source_version(dict(source, status=row['status'], content_hash=row['content_hash']))
                    if evidence and evidence['version'] == digest(proof) and _time(evidence['stamp']) >= observed:
                        observed = _time(evidence['stamp'])
                    else:
                        # Without an acceptance timestamp, never use the time the request started.
                        observed = max((current,datetime.fromisoformat(utcnow())),key=lambda t:t.timestamp())
                last = db.execute('SELECT MAX(observed) FROM versions WHERE source_id=?', (row['id'],)).fetchone()[0]
                if not last or last <= _stamp(observed):
                    self._capture(db, source, observed)
            for k, value in connection.execute("""SELECT key,value FROM settings WHERE key IN
                    ('message_collection_gaps','source_collection_gaps')"""):
                for item in json.loads(value):
                    gap = dict(kind=item['kind'], source_id=item.get('source_id', ''),
                               reason=item.get('code', 'incomplete'), start=str(current.date()),
                               end=str(current.date() + timedelta(days=1)))
                    db.execute('INSERT OR IGNORE INTO gaps VALUES(?,?)', (digest(gap), json.dumps(gap)))

    def freeze(self, start, end, *, choices=(), reference_id=None):
        if _stamp(start) >= _stamp(end):
            raise ValueError('evaluation_range_invalid')
        with self.session() as db:
            versions, prior = [], set()
            coverage = {str(start.date() + timedelta(days=i)): {kind: 0 for kind in sorted(KINDS)}
                        for i in range((end.date() - start.date()).days)}
            gaps = [json.loads(row[0]) for row in db.execute('SELECT payload FROM gaps ORDER BY id')]
            gaps = [part for g in gaps if (part := _intersect_gap(g, start, end))]
            records = db.execute('SELECT * FROM versions ORDER BY visible,source_id,version')
            for row in records:
                source = json.loads(row['payload'])
                published = _time(source.get('published_at'))
                if row['version'] == 1 and published and _stamp(published) < row['visible']:
                    left = max(_stamp(start), _stamp(published))
                    right = min(_stamp(end), row['visible'])
                    if left < right:
                        gaps.append(dict(kind=source['kind'], source_id=source['id'],
                                         reason='first_observed_later', start=left, end=right))
                if row['version'] == 1 and not published and row['visible'] > _stamp(start):
                    # An event date can indicate relevant missing history, never availability.
                    event = _time(source['metadata'].get('event_start'))
                    relevant = event and start.timestamp() <= event.timestamp() < end.timestamp()
                    if row['visible'] < _stamp(end) or relevant:
                        gaps.append(dict(kind=source['kind'], source_id=source['id'],
                                         reason='unknown_publication', start=start.isoformat(),
                                         end=min(row['visible'], _stamp(end))))
                if row['visible'] < _stamp(start):
                    prior.add(source['id'])
                    continue
                if row['visible'] >= _stamp(end):
                    continue
                if row['visible'] > _last_tick(end):
                    # It belongs to the archive, but the next scheduled cycle lies outside this period.
                    gaps.append(dict(kind=source['kind'], source_id=source['id'],
                                     reason='next_tick_outside_window', start=row['visible'], end=_stamp(end)))
                day = str(datetime.fromisoformat(row['visible']).astimezone(WARSAW).date())
                coverage[day][source['kind']] += 1
                versions.append(dict(source=source, version=row['version'], fingerprint=row['fingerprint'],
                                     visible_at=row['visible'], observed_at=row['observed'], precision=row['precision']))
            decisions = [fact for fact in choices if _stamp(start) <= _stamp(datetime.fromisoformat(fact['stamp'])) < _stamp(end)]
            data = dict(start=str(start.date()), end=str(end.date()), timezone='Europe/Warsaw', learner=self.learner,
                        versions=versions, gaps=gaps, coverage=coverage, choices=decisions, choice_id=digest(decisions),
                        reference_id=reference_id, prior_sources=sorted(prior), prior_context=False, format=1)
            key = digest(data)
            db.execute('INSERT OR IGNORE INTO manifests VALUES(?,?,?)',
                       (key, data['start'], json.dumps(data, ensure_ascii=False)))
            return dict(data, dataset_id=key)

    def load(self, dataset_id):
        return load_manifest(self.workspace, dataset_id)

    def expire_before(self, cutoff):
        if cutoff.month != 9 or cutoff.day != 1:
            raise ValueError('evaluation_school_year_required')
        expires = _stamp(datetime.combine(cutoff, time.min, WARSAW))
        with self.session() as db:
            result = db.execute('UPDATE manifests SET payload=NULL WHERE start<? AND payload IS NOT NULL',
                                (str(cutoff),)).rowcount
            db.execute('DELETE FROM versions WHERE visible<?', (expires,))
            db.execute("DELETE FROM gaps WHERE json_extract(payload,'$.start')<?", (str(cutoff),))
            checkpoint = self._get(db, 'checkpoint')
            if checkpoint and checkpoint['start'] < str(cutoff):
                db.execute("DELETE FROM properties WHERE name='checkpoint'")
        from .evaluation_compare import Labels
        Labels(self.workspace).expire(expires)
        reference = self.workspace.root / 'reference' / 'reference.sqlite3'
        if reference.exists():
            with database(self.workspace.directory('reference') / reference.name, 'reference-v1') as db:
                db.execute('DELETE FROM snapshots WHERE julianday(stop)<=julianday(?)',(expires,))
        runs = self.workspace.root / 'runs'
        if runs.is_dir():
            for path in self.workspace.directory('runs').iterdir():
                if not re.fullmatch('[a-f0-9]{32}', path.name):
                    continue
                run = resume_run(self.workspace, path.name)
                state=run.read()
                if state['start'] >= str(cutoff) or state['reason']=='dataset_expired':
                    continue
                with run.owner():
                    from .evaluation_series import _variant
                    summary = _variant(run, 0)
                    totals = {k:summary.get(k) for k in (
                        'input_tokens','output_tokens','cached_tokens','cache_write_tokens','known_usd','usd',
                        'seconds','calls','reused','unknown_calls','same_state_count','same_state_bytes_a',
                        'same_state_bytes_b')}
                    if run.state_path.exists():
                        with database(run.state_path, 'simulation:' + run.run_id) as db:
                            _erase_private_rows(db, {'simulation_scope'})
                    with run.transaction() as db:
                        _erase_private_rows(db, {'simulation_scope', 'run'})
                        db.execute("INSERT INTO steps VALUES('totals','','aggregate','saved','',?)",
                                   (json.dumps(totals),))
                        db.execute("UPDATE run SET status='failed', reason='dataset_expired'")
        return {'expired': result}


def _erase_private_rows(db, preserve):
    # Only an owner-locked, purpose-checked simulation may reach here.
    names = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    for name in names:
        if name not in preserve and not name.startswith('sqlite_') and re.fullmatch('[a-z_]+', name):
            db.execute('DELETE FROM ' + name)


def load_manifest(workspace, dataset_id):
    path = workspace.directory('archive') / 'history.sqlite3'
    with database(path, 'archive-v1', readonly=True) as db:
        row = db.execute('SELECT payload FROM manifests WHERE id=?', (identifier(dataset_id, 64),)).fetchone()
        if not row or not row[0]:
            raise ValueError('evaluation_dataset_expired_or_missing')
        data = json.loads(row[0])
        if digest(data) != dataset_id:
            raise ValueError('evaluation_dataset_changed')
        return dict(data, dataset_id=dataset_id)


def backfill(reader, start, end, checkpoint):
    """Independent metadata pagination. Revalidate the head before resuming a partial scan."""
    archive = checkpoint
    cp = archive.checkpoint()
    if cp.get('start') != str(start.date()):
        cp = {'page': 1, 'start': str(start.date()), 'seen': []}
    if cp.get('done'):
        return cp
    observed = reader.history_learner()
    if any((observed or {}).get(k) != archive.learner[k] for k in ('id', 'class_id')):
        raise ValueError('evaluation_learner_mismatch')
    if cp['page'] > 1:
        head, total = reader.messages(limit=PAGE, page=1)
        if digest([head, total]) != cp['head']:
            cp = {'page': 1, 'start': str(start.date()), 'seen': []}
    while True:
        page, total = reader.messages(limit=PAGE, page=cp['page'])
        if type(total) is not int or total < 0 or len(page) > PAGE or (not page and len(cp['seen']) < total):
            archive.gap('message', 'page_incomplete', start=str(start.date()), end=str(end.date()))
            raise ValueError('evaluation_page_incomplete')
        if cp['page'] == 1:
            cp.update(head=digest([page, total]), total=total)
        if total != cp['total']:
            raise ValueError('evaluation_page_changed')
        for snippet in page:
            identity = snippet.get('messageId', snippet.get('id'))
            if type(identity) not in (int, str) or not str(identity).strip() or str(identity) in cp['seen']:
                archive.gap('message', 'page_identity_ambiguous', start=str(start.date()), end=str(end.date()))
                raise ValueError('evaluation_page_identity_ambiguous')
            mid = str(identity)
            cp['seen'].append(mid)
            sent = _time(snippet.get('sendDate'))
            if not sent:
                archive.gap('message', 'unknown_message_date', sid=source_identity('message',mid),
                            start=str(start.date()), end=str(end.date()))
                continue
            if not start.timestamp() <= sent.timestamp() < end.timestamp():
                continue
            sid = source_identity('message', mid)
            with archive.session(readonly=True) as db:
                if db.execute('SELECT 1 FROM versions WHERE source_id=?', (sid,)).fetchone():
                    continue
            day = sent.astimezone(WARSAW).date()
            window = dict(start=str(day), end=str(day + timedelta(days=1)))
            read = _time(snippet.get('readDate'))
            if not read or not sent.timestamp() <= read.timestamp() <= end.timestamp():
                archive.gap('message', 'unread_risk', sid=sid, **window)
                continue
            try:
                message = reader.message(mid)
                if str(message.get('message_id')) != mid or (sent and _time(message.get('sent_at')) != sent):
                    raise ValueError()
            except Exception:
                archive.gap('message', 'body_unavailable', sid=sid, **window)
                continue
            archive.capture_version(message_source(message, archive.learner), datetime.fromisoformat(utcnow()))
        cp['page'] += 1
        finished = len(cp['seen']) == total
        if len(cp['seen']) > total or not finished and len(page) < PAGE:
            raise ValueError('evaluation_page_incomplete')
        if finished:
            break
        with archive.session() as db:
            archive._put(db, 'checkpoint', cp)
    # A stable count does not prove that page boundaries stayed put.
    head, total = reader.messages(limit=PAGE, page=1)
    if digest([head, total]) != cp['head']:
        raise ValueError('evaluation_page_changed')
    batch = reader.history_sources(start, end)
    if any((batch.get('learner') or {}).get(k) != archive.learner[k] for k in ('id', 'class_id')):
        raise ValueError('evaluation_learner_mismatch')
    for source in batch['sources']:
        archive.capture_version(source, datetime.fromisoformat(utcnow()))
    for gap in batch.get('gaps', []):
        archive.gap(gap['kind'], gap['code'], sid=gap.get('source_id', ''),
                    start=str(start.date()), end=str(end.date()))
    cp.update(done=True, end=str(end.date()))
    with archive.session() as db:
        archive._put(db, 'checkpoint', cp)
    return cp


def attach_capture(store, workspace):
    if store.simulation:
        raise ValueError('evaluation_capture_runtime_invalid')
    store.evaluation_workspace = workspace
    ChoiceStream.enable(store)


def capture_before_retention(store, current):
    if store.evaluation_workspace is None:
        return None
    try:
        learner = json.loads(store._setting('source_learner_context', '{}'))
        archive = Archive(store.evaluation_workspace, learner=learner)
        archive.expire_before(school_year_start(current.astimezone(WARSAW).date()))
        with store.lock:
            archive.capture_store(store.db, current)
            if store._setting('evaluation_archive_error_since'):
                with store.db:
                    store.db.execute("DELETE FROM settings WHERE key IN ('evaluation_archive_error_since',"
                                     "'evaluation_archive_error')")
        return 'ok'
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error, RuntimeError):
        try:
            with store.lock, store.db:
                store.db.execute("INSERT OR REPLACE INTO settings VALUES ('evaluation_archive_error','archive_gap')")
                store.db.execute("INSERT OR IGNORE INTO settings VALUES ('evaluation_archive_error_since',?)",
                                 (_stamp(current),))
        except sqlite3.Error:
            pass
        return 'archive_gap'
