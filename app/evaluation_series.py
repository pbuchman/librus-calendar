"""Series ownership is a private process lease, not a second application timer."""
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import sys

from .core import utcnow
from .evaluation_history import load_manifest
from .evaluation_replay import replay, UncertainDispatch
from .evaluation_state import (RunBusy, database, identifier, owner_lock, private_directory,
                               private_file, create_run, resume_run)


def _path(workspace, sid, *, create=False):
    return workspace.directory('experiments', create=create) / identifier(sid)


def _record(path, *, write=False, create=False, sid=None):
    return database(path/'series.sqlite3', 'series:'+(sid or path.name), create=create, readonly=not write)


def _read(path):
    with _record(path) as db:
        return dict(db.execute('SELECT * FROM series').fetchone())


def _stage(path, state, reason=None, variant=None):
    with _record(path, write=True) as db:
        db.execute("""UPDATE series SET status=?,reason=?,current=COALESCE(?,current),updated_at=?""",
                   (state, reason, variant, utcnow()))


def _head():
    return next((p.name for p in Path(__file__).resolve().parents
                 if re.fullmatch('[a-f0-9]{40}', p.name)), None)


@contextmanager
def _lease(workspace, *, create=False):
    path = workspace.directory('experiments', create=create)/'.series-owner'
    private_file(path,create=create)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RunBusy('evaluation_in_progress') from None
        yield fd
    finally:
        os.close(fd)


def _busy(workspace):
    try:
        with _lease(workspace):
            return False
    except RunBusy:
        return True


def _spawn(sid, fd):
    # The child inherits the open lease before the launching terminal can disappear.
    if not _head() or not sys.flags.isolated:
        raise ValueError('evaluation_installed_release_required')
    from .instance import DEV_DIRECTORY
    # Use only the same canonical protected configuration. Do not copy arbitrary
    # shell settings, credentials or state overrides into the detached process.
    env = dict(HOME=str(Path.home()), PATH=os.defpath, LANG='C.UTF-8',
               LIBRUS_CONFIG_FILE=str(Path.home()/DEV_DIRECTORY/'config.json'),
               LIBRUS_REQUIRE_CALENDAR_PIN='1')
    subprocess.Popen([sys.executable,'-I','-B','-m','app.evaluation_cli',sid,str(fd)],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     cwd='/', env=env, pass_fds=(fd,), start_new_session=True, close_fds=True)


def launch(workspace, manifest, profiles, sid, *, spawn=_spawn, resume=False):
    path = _path(workspace,sid,create=not resume)
    if not profiles or sorted(set(profiles))!=profiles or not set(profiles)<={'A','B','C'}:
        raise ValueError('evaluation_profile_invalid')
    with _lease(workspace,create=not resume) as fd:
        if resume:
            private_directory(path)
            record = _read(path)
            if (record['status'] not in ('running','starting','interrupted') or record['head']!=_head()
                    or record['dataset']!=manifest['dataset_id'] or list(json.loads(record['runs']))!=profiles):
                raise ValueError('evaluation_resume_not_allowed')
            for vid in json.loads(record['runs']).values():
                run=resume_run(workspace,vid)
                with run.transaction(readonly=True) as db:
                    if (db.execute("SELECT 1 FROM run WHERE status IN ('failed','uncertain')").fetchone()
                            or db.execute("SELECT 1 FROM steps WHERE state='dispatching'").fetchone()):
                        raise ValueError('evaluation_resume_not_allowed')
            _stage(path,'starting')
        else:
            if path.exists() or path.is_symlink():
                raise ValueError('evaluation_series_already_started')
            # Never claim the only permitted series id before a complete, resumable
            # journal exists. A crash here precedes the first provider dispatch.
            variants = {name:create_run(workspace,manifest,name).run_id for name in profiles}
            staging = Path(tempfile.mkdtemp(dir=path.parent, prefix='.preparing-'))
            with _record(staging,write=True,create=True,sid=sid) as db:
                db.execute('''CREATE TABLE series(id PRIMARY KEY,dataset TEXT,runs TEXT,status TEXT,current TEXT,
                    reason TEXT,head TEXT,created_at TEXT,updated_at TEXT,start TEXT,end TEXT)''')
                db.execute("INSERT INTO series VALUES(?,?,?,'starting',NULL,NULL,?,?,?,?,?)",
                           (sid,manifest['dataset_id'],json.dumps(variants),_head(),utcnow(),utcnow(),
                            manifest['start'],manifest['end']))
            if path.exists() or path.is_symlink():
                raise ValueError('evaluation_series_already_started')
            staging.rename(path)
        try:
            spawn(sid,fd)
        except BaseException:
            _stage(path,'interrupted','evaluation_launch_interrupted')
            raise
        return dict(run_id=sid,dataset_id=manifest['dataset_id'],panel='/evaluation/'+sid,
                    start=manifest['start'],end=manifest['end'],status='starting')


def run_series(workspace,sid,engine,*,lease=None):
    if lease is None:
        with _lease(workspace) as fd:
            return run_series(workspace,sid,engine,lease=fd)
    if not os.path.samestat(os.fstat(lease), (workspace.directory('experiments')/'.series-owner').lstat()):
        raise ValueError('evaluation_lease_required')
    fcntl.flock(lease,fcntl.LOCK_EX | fcntl.LOCK_NB)
    path=private_directory(_path(workspace,sid))
    record=_read(path)
    if record['status']!='starting' or record['head']!=_head():
        raise ValueError('evaluation_start_not_allowed')
    try:
        manifest=load_manifest(workspace,record['dataset'])
        for name,vid in json.loads(record['runs']).items():
            run=resume_run(workspace,vid)
            if run.read()['status']=='complete':
                continue
            _stage(path,'running',variant=name)
            adapter=engine(name)
            if getattr(adapter,'series_id',sid)!=sid:
                raise ValueError('evaluation_series_mismatch')
            replay(run,manifest,adapter)
        _stage(path,'complete')
    except UncertainDispatch:
        _stage(path,'uncertain','evaluation_dispatch_unresolved')
        raise
    except (KeyboardInterrupt,SystemExit):
        _stage(path,'interrupted','evaluation_interrupted')
        raise
    except Exception as exc:
        _stage(path,'failed',getattr(exc,'code','evaluation_step_failed'))
        raise


def _variant(run, hours):
    with run.transaction(readonly=True) as db:
        state=dict(db.execute('SELECT * FROM run').fetchone())
        if state['reason']=='dataset_expired':
            saved=db.execute("SELECT result FROM steps WHERE id='totals'").fetchone()
            if saved:
                state.update(json.loads(saved[0]))
            state.update(status='expired',hours=hours)
            return state
        identity=db.execute("SELECT result FROM steps WHERE id='planner'").fetchone()
        identity=json.loads(identity[0]) if identity else {}
        rows=db.execute("SELECT state,result FROM steps WHERE kind='model' ORDER BY instant").fetchall()
        receipts = [json.loads(r['result']) for r in rows]
        answered = [r for r in receipts if r.get('usage') or r.get('answer')]
        def tokens(r, name):
            return (r.get('usage') or r['answer'])[name]
        if any(r['state']=='dispatching' for r in rows):
            state['unresolved_dispatch']=True
        costs=[Decimal(a['usd']) for a in answered if a.get('usd') is not None]
        def component(key):
            entries = [(a.get('usage') or {}).get('input_tokens_details',{}).get(key) for a in answered]
            return sum(entries) if len(entries)==len(rows) and None not in entries else None
        pairs=[a['same_state_bytes'] for a in answered if a.get('same_state_bytes') and
               a['same_state_bytes'].get('A') is not None and a['same_state_bytes'].get('B') is not None]
        state.update(hours=hours,model=identity.get('model'),effort=identity.get('effort'),
                     returned_models=sorted({a['returned_model'] for a in receipts if a.get('returned_model')}),
                     price_dates=sorted({a['price_date'] for a in answered if a.get('price_date')}),
                     schema_digest=identity.get('schema_digest'),projection_digest=identity.get('projection_digest'),
                     provider=identity.get('provider'),redaction_version=identity.get('redaction_version'),
                     same_state_count=len(pairs),same_state_bytes_a=sum(x['A'] for x in pairs),
                     same_state_bytes_b=sum(x['B'] for x in pairs),
                     prompt_version=identity.get('prompt_version'),context=identity.get('input_version'),
                     input_tokens=sum(tokens(a,'input_tokens') for a in answered),
                     output_tokens=sum(tokens(a,'output_tokens') for a in answered),
                     cached_tokens=component('cached_tokens'),cache_write_tokens=component('cache_write_tokens'),
                     unknown_calls=len(rows)-len(answered),calls=len(rows),reused=sum(bool(a.get('reused')) for a in receipts),
                     seconds=round(sum(a.get('seconds',a.get('answer',{}).get('seconds',0)) for a in receipts),3),
                     known_usd=str(sum(costs)) if costs else None,usd=str(sum(costs)) if len(costs)==len(rows) else None,
                     covered_by_credits=None, confirmed_charge=None)
        if identity.get('calendar_trial') is True:
            state['request_bytes'] = sum((receipt.get('same_state_bytes') or {}).get('A', 0)
                                         for receipt in receipts)
        return state


def status(workspace,sid):
    path=private_directory(_path(workspace,sid))
    record=_read(path)
    start,end=record['start'],record['end']
    from .core import WARSAW
    hours=int((datetime.fromisoformat(end).replace(tzinfo=WARSAW).timestamp()
               -datetime.fromisoformat(start).replace(tzinfo=WARSAW).timestamp())/3600)
    variants={name:_variant(resume_run(workspace,vid),hours) for name,vid in json.loads(record['runs']).items()}
    if record['status'] in ('starting','running') and not _busy(workspace):
        # Re-read after the lease check to avoid racing normal completion.
        record=_read(path)
        if record['status'] in ('starting','running'):
            uncertain=any(v.get('unresolved_dispatch') for v in variants.values())
            record.update(status='uncertain' if uncertain else 'interrupted',
                          reason='evaluation_dispatch_unresolved' if uncertain else 'evaluation_worker_stopped')
    if any(v['status']=='expired' for v in variants.values()):
        record.update(status='expired', reason='dataset_expired')
    record.pop('runs')
    return dict(record,run_id=sid,panel='/evaluation/'+sid,profiles=variants,hours=hours)


def list_series(workspace):
    if not (workspace.root/'experiments').is_dir():
        return []
    items=[]
    for path in workspace.directory('experiments').iterdir():
        if re.fullmatch('[0-9a-f]{32}',path.name) and (path/'series.sqlite3').is_file():
            items.append(status(workspace,path.name))
    return sorted(items,key=lambda r:r['created_at'],reverse=True)
