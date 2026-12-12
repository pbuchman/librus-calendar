"""Minimal, transactional history for the panel. Never used to authorize work."""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from uuid import uuid4

_run = ContextVar('activity_run', default=(None, False))


def utc(stamp: str) -> str:
    value = datetime.fromisoformat(stamp)
    if value.tzinfo is None:
        raise ValueError('Activity needs an absolute time.')
    return value.astimezone(timezone.utc).isoformat()


def install(db, stamp: str) -> None:
    # execute(), not executescript(): initialization belongs to the caller.
    db.execute('''CREATE TABLE IF NOT EXISTS activity_facts(
        key TEXT PRIMARY KEY, run_id TEXT, kind TEXT NOT NULL, subject TEXT NOT NULL,
        stamp TEXT NOT NULL, version TEXT, related TEXT, source_kind TEXT)''')
    db.execute('CREATE INDEX IF NOT EXISTS activity_stamp ON activity_facts(stamp)')
    db.execute('CREATE INDEX IF NOT EXISTS activity_run ON activity_facts(run_id)')
    db.execute('''CREATE TABLE IF NOT EXISTS activity_runs(
        run_id TEXT PRIMARY KEY, trigger TEXT NOT NULL, preview INTEGER NOT NULL)''')
    db.execute('CREATE TABLE IF NOT EXISTS activity_coverage(metric TEXT PRIMARY KEY, since TEXT NOT NULL)')
    db.executemany('INSERT OR IGNORE INTO activity_coverage VALUES (?,?)',
                   [(metric, utc(stamp)) for metric in ('origins', 'sources', 'processed', 'effects', 'decisions')])


def start(db, run_id: str, trigger: str, preview: bool, cutoff: str) -> None:
    if trigger not in ('timer', 'manual', 'unknown'):
        raise ValueError('Unknown sync trigger.')
    # A late confirmation can be younger than the attempt it belongs to.
    db.execute('DELETE FROM activity_facts WHERE stamp<?', (utc(cutoff),))
    db.execute('DELETE FROM activity_runs WHERE run_id NOT IN (SELECT id FROM sync_runs)')
    db.execute('INSERT INTO activity_runs VALUES (?,?,?)', (run_id, trigger, int(preview)))


@contextmanager
def run_context(run_id: str, *, preview: bool):
    token = _run.set((run_id, preview))
    try:
        yield
    finally:
        _run.reset(token)


def record(db, *, kind: str, subject: str, stamp: str, key: str, version: str | None = None,
           related: str | None = None, source_kind: str | None = None) -> None:
    run_id, preview = _run.get()
    if preview:
        return
    db.execute('''INSERT INTO activity_facts(key,run_id,kind,subject,stamp,version,related,source_kind)
                  VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(key) DO NOTHING''',
               (key, run_id, kind, subject, utc(stamp), version, related, source_kind))


def observed(db, source: dict, *, first: bool, stamp: str) -> None:
    """Called only on accepted content changes, including a return to an older version."""
    from .agenda_incremental import source_version
    from .core import digest
    version = source_version(source)
    if version['deleted'] or version['retained']:
        return
    record(db, kind='new' if first else 'changed', subject=source['id'], source_kind=source['kind'],
           stamp=stamp, key='observed:' + uuid4().hex, version=digest(version))
