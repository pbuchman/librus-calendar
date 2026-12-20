"""Private evaluation namespaces, single-writer run journals and Warsaw time."""
from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import dataclass, InitVar
from datetime import date, datetime, time, timedelta, timezone
import fcntl
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat

from .config import AppConfig
from .core import AppStore, WARSAW, _evaluation_time

UTC = timezone.utc
STATES = ('ready', 'running', 'interrupted', 'uncertain', 'failed', 'complete')


class IsolationError(ValueError):
    """No fallback to a live, foreign or damaged database."""


class RunBusy(RuntimeError):
    pass


@dataclass(frozen=True)
class Period:
    requested_start: date
    requested_end: date
    start: datetime
    end: datetime

    def summary(self):
        return dict(start=str(self.start.date()), end=str(self.end.date()),
                    requested_start=str(self.requested_start), requested_end=str(self.requested_end),
                    timezone='Europe/Warsaw', end_exclusive=True,
                    ticks=int((self.end.timestamp() - self.start.timestamp()) / 3600))


def school_year_start(today):
    return date(today.year - int(today.month < 9), 9, 1)


def period(now, *, last_days=None, start=None, end=None):
    if now.tzinfo is None or (start is None) == (last_days is None):
        raise ValueError('evaluation_range_invalid')
    today = now.astimezone(WARSAW).date()
    if last_days is not None:
        if end is not None or type(last_days) is not int or not 1 <= last_days < today.toordinal():
            raise ValueError('evaluation_range_invalid')
        start = today - timedelta(days=last_days)
    end = today if end is None else end
    if type(start) is not date or type(end) is not date or start >= end:
        raise ValueError('evaluation_range_invalid')
    left, right = max(start, school_year_start(today)), min(today, end)
    if left >= right:
        raise ValueError('evaluation_outside_school_year')
    return Period(start, end, datetime.combine(left, time.min, WARSAW),
                  datetime.combine(right, time.min, WARSAW))


def hour_ticks(start, end):
    if start.tzinfo is None or end.tzinfo is None:
        raise ValueError('evaluation_time_invalid')
    cursor, stop = start.astimezone(UTC), end.astimezone(UTC)
    if cursor >= stop:
        raise ValueError('evaluation_range_invalid')
    while cursor < stop:
        yield cursor.astimezone(WARSAW)
        cursor += timedelta(hours=1)


@contextmanager
def simulated_time(instant):
    if instant.tzinfo is None:
        raise ValueError('evaluation_time_invalid')
    token = _evaluation_time.set(instant.astimezone(UTC))
    try:
        yield
    finally:
        _evaluation_time.reset(token)


def private_directory(path, *, create=False):
    path = Path(path).absolute()
    if path.resolve() != path:
        raise IsolationError('evaluation_path_alias')
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise IsolationError('evaluation_directory_unsafe')
    return path


def private_file(path, *, create=False, exclusive=False):
    private_directory(path.parent)
    if create:
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        except FileExistsError:
            if exclusive:
                raise IsolationError('evaluation_file_collision') from None
        else:
            os.close(fd)
            return True
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600):
        raise IsolationError('evaluation_file_unsafe')
    return False


@contextmanager
def database(path, purpose, *, create=False, readonly=False):
    """Every evaluation SQLite file is purpose-bound before its first use."""
    fresh = private_file(path, create=create and not readonly)
    for suffix in ('-wal', '-journal', '-shm'):
        side = path.with_name(path.name + suffix)
        if side.exists() or side.is_symlink():
            private_file(side)
    uri = path.as_uri() + ('?mode=ro' if readonly else '?mode=rw')
    with closing(sqlite3.connect(uri, uri=True, timeout=15)) as db:
        db.row_factory = sqlite3.Row
        if readonly:
            db.execute('PRAGMA query_only=ON')
        if fresh:
            with db:
                db.execute('CREATE TABLE simulation_scope(purpose TEXT PRIMARY KEY)')
                db.execute('INSERT INTO simulation_scope VALUES (?)', (purpose,))
        try:
            marker = db.execute('SELECT purpose FROM simulation_scope').fetchall()
        except sqlite3.Error:
            raise IsolationError('evaluation_scope_missing') from None
        if [row[0] for row in marker] != [purpose]:
            raise IsolationError('evaluation_scope_mismatch')
        if not readonly:
            db.execute('PRAGMA secure_delete=ON')
        with db:
            db.execute('BEGIN' if readonly else 'BEGIN IMMEDIATE')
            yield db


@dataclass(frozen=True)
class Workspace:
    """Check separation once at composition; never pass the live path on to replay."""
    root: Path
    active: InitVar[Path]

    def __post_init__(self, active):
        root = Path(self.root).absolute()
        live = Path(active).expanduser().absolute()
        if (root.resolve() != root or live.resolve() != live or root.is_relative_to(live.parent)
                or live.is_relative_to(root) or root.is_relative_to(Path(__file__).resolve().parents[1])):
            raise IsolationError('evaluation_live_collision')
        object.__setattr__(self, 'root', root)

    def directory(self, kind, *, create=False):
        if kind not in {'runs', 'datasets', 'labels', 'archive', 'experiments', 'reference'}:
            raise IsolationError('evaluation_path_invalid')
        return private_directory(private_directory(self.root, create=create) / kind, create=create)


@contextmanager
def owner_lock(directory):
    path = directory / '.owner'
    private_file(path, create=True)
    fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RunBusy('evaluation_in_progress') from None
        yield
    finally:
        os.close(fd)


def identifier(value, size=32):
    if not isinstance(value, str) or not re.fullmatch(r'[a-f0-9]{%d}' % size, value):
        raise IsolationError('evaluation_id_invalid')
    return value


class Run:
    def __init__(self, workspace, run_id):
        self.run_id = identifier(run_id)
        self.directory = private_directory(workspace.directory('runs') / run_id)
        self.state_path = self.directory / 'agenda.sqlite3'
        self._owned = False

    @contextmanager
    def owner(self):
        with owner_lock(self.directory):
            self._owned = True
            try:
                yield self
            finally:
                self._owned = False

    def transaction(self, *, create=False, readonly=False):
        if not self._owned and not readonly:
            raise RunBusy('evaluation_lock_required')
        return database(self.directory / 'journal.sqlite3', 'journal:' + self.run_id,
                        create=create, readonly=readonly)

    def read(self):
        with self.transaction(readonly=True) as db:
            return dict(db.execute('SELECT * FROM run').fetchone())

    @contextmanager
    def store(self):
        if not self._owned:
            raise RunBusy('evaluation_lock_required')
        purpose = 'simulation:' + self.run_id
        with database(self.state_path, purpose, create=True):
            pass
        config = AppConfig(state_path=self.state_path, calendar_id='simulation',
                           calendar_owner='simulation@example.test',
                           credentials_path=self.directory / 'no-credentials')
        with closing(AppStore(config=config, _simulation=purpose)) as store:
            store.db.execute('PRAGMA secure_delete=ON')
            store.set_writes_paused(False)
            yield store


def create_run(root, manifest, profile):
    dataset_id = identifier(manifest['dataset_id'], 64)
    run_id = secrets.token_hex(16)
    (root.directory('runs', create=True) / run_id).mkdir(mode=0o700)
    run = Run(root, run_id)
    with run.owner(), run.transaction(create=True) as db:
        db.execute("""CREATE TABLE run(
            id TEXT PRIMARY KEY, dataset TEXT, profile TEXT, start TEXT, end TEXT,
            status TEXT CHECK(status IN ('ready','running','interrupted','uncertain','failed','complete')),
            ticks INTEGER DEFAULT 0, instant TEXT, reason TEXT)""")
        db.execute('''CREATE TABLE steps(
            id TEXT PRIMARY KEY, instant TEXT, kind TEXT, state TEXT, input_hash TEXT, result TEXT)''')
        db.execute("INSERT INTO run(id,dataset,profile,start,end,status) VALUES(?,?,?,?,?,'ready')",
                   (run_id, dataset_id, profile, manifest['start'], manifest['end']))
    return run


def resume_run(root, run_id):
    run = Run(root, run_id)
    if run.read()['id'] != run_id:
        raise IsolationError('evaluation_run_mismatch')
    return run
