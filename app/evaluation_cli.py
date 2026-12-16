"""DEV-only operations. Dispatch before loading any live runtime."""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import date, datetime, time
import json
import os
from pathlib import Path
import sqlite3
import sys

from .core import WARSAW
from .evaluation_history import Archive, backfill, has_replay_input, load_manifest
from .evaluation_profiles import (choose_candidate, estimate, estimate_identity, experiment_pin, experiment_planner,
                                  live_binding, resolve_profile)
from .evaluation_series import launch, run_series, status
from .evaluation_state import Workspace, identifier, period, school_year_start


def commands(parser):
    sub=parser.add_subparsers(dest='operation',required=True)
    for action in ('preflight','import','estimate','run','status','resume','report'):
        tool=sub.add_parser(action,allow_abbrev=False)
        if action in ('preflight','import'):
            group=tool.add_mutually_exclusive_group(required=True)
            group.add_argument('--last-days',type=int)
            group.add_argument('--from',dest='start',type=date.fromisoformat)
            tool.add_argument('--until',dest='end',type=date.fromisoformat)
        if action in ('preflight','estimate','run'):
            group=tool.add_mutually_exclusive_group(required=True)
            group.add_argument('--profiles',help='A,B,C')
            group.add_argument('--profile',action='append',help='MODEL,EFFORT,PROMPT_VERSION,CONTEXT')
        if action in ('estimate','run'):
            tool.add_argument('--dataset',required=True)
        if action in ('status','resume','report'):
            tool.add_argument('--run',required=True)


def parse_request(args, now):
    if isinstance(args,list):
        parser=argparse.ArgumentParser(allow_abbrev=False)
        commands(parser)
        args=parser.parse_args(args)
    if getattr(args,'state',None):
        raise ValueError('evaluation_no_live_override')
    if args.operation in ('preflight','import'):
        args.period=period(now,last_days=args.last_days,start=args.start,end=args.end)
    if args.operation in ('status','resume','report'):
        identifier(args.run)
    if args.operation in ('estimate','run'):
        identifier(args.dataset,64)
    if args.operation in ('preflight','estimate','run'):
        names=[]
        args.custom_c=None
        if args.profiles:
            names=args.profiles.split(',')
        else:
            for spec in (args.profile or []):
                parts=spec.split(',')
                if len(parts)!=4 or parts[1]!='high':
                    raise ValueError('evaluation_profile_invalid')
                if parts[2:]==['original','v1'] and parts[0]=='gpt-6.1-sol':
                    names.append('A')
                elif parts[2:]==['compact','v2']:
                    key='B' if parts[0]=='gpt-6.1-sol' else 'C'
                    resolve_profile(key,approved_model=parts[0])
                    if key=='C':
                        args.custom_c=parts[0]
                    names.append(key)
                else:
                    raise ValueError('evaluation_profile_invalid')
        if not names or sorted(set(names))!=names or not set(names)<={'A','B','C'}:
            raise ValueError('evaluation_profile_invalid')
        args.profiles=names
    return args


def main(args, *, config=None):
    from .instance import load_instance
    from .librus_client import PocError
    now=datetime.now(WARSAW)
    try:
        args=parse_request(args,now)
        instance=load_instance(args.config,config=config)
        if not instance.is_dev:
            raise ValueError('evaluation_dev_required')
        result=dispatch(instance,args,now)
    except PocError:
        print(json.dumps({'status':'blocked','error':'evaluation_librus_unavailable'}))
        return 2
    except (ValueError,RuntimeError,sqlite3.Error,OSError) as exc:
        error=getattr(exc,'code',None)
        if not error:
            import re
            error=str(exc) if re.fullmatch('evaluation_[a-z_]+',str(exc)) else 'evaluation_unavailable'
        print(json.dumps({'status':'blocked','error':error}))
        return 2
    print(json.dumps(result,ensure_ascii=False,default=str))
    return 0


def _open(instance):
    path=instance.config.state_path
    db=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)
    db.row_factory=sqlite3.Row
    db.execute('PRAGMA query_only=ON')
    db.execute('BEGIN')
    return db


def _live_metadata(instance):
    with closing(_open(instance)) as db:
        fields=dict(db.execute("""SELECT key,value FROM settings WHERE key IN
                   ('source_learner_context','librus_account_hash','evaluation_archive_error')"""))
        learner=json.loads(fields.get('source_learner_context','{}'))
        if not learner.get('id') or not learner.get('class_id') or not fields.get('librus_account_hash'):
            raise ValueError('evaluation_source_identity_missing')
        return learner, fields


def _reader(instance, account):
    from .librus_client import LibrusClient, load_credentials
    import hashlib
    data=load_credentials(instance.config.credentials_path)
    if not account or hashlib.sha256(data['login'].encode()).hexdigest()!=account:
        raise ValueError('evaluation_account_mismatch')
    return LibrusClient(data['login'],data['password'])


def _import(instance, workspace, interval, now):
    from .evaluation_choices import migration_report
    from .evaluation_reference import reference_for
    from .evaluation_state import owner_lock
    learner, fields=_live_metadata(instance)
    archive=Archive(workspace,learner=learner)
    first=school_year_start(now.astimezone(WARSAW).date())
    with owner_lock(archive.path.parent):
        archive.expire_before(first)
        with closing(_open(instance)) as db:
            archive.capture_store(db,now)
            choices=migration_report(db)
        if not archive.checkpoint().get('done'):
            reader=_reader(instance,fields['librus_account_hash'])
            start=datetime.combine(first,time.min,WARSAW)
            backfill(reader,start,now.astimezone(WARSAW),archive)
        data=archive.freeze(interval.start,interval.end,choices=choices,
                            reference_id=reference_for(workspace,interval.end))
    return dict(interval.summary(),dataset_id=data['dataset_id'],versions=len(data['versions']),
                gaps=len(data['gaps']),coverage=data['coverage'],decisions=len(data['choices']),
                verified_decisions=sum(f['verified'] for f in data['choices']),reference=bool(data['reference_id']))


def _base(instance,binding):
    from types import SimpleNamespace
    from .instance import _planner
    if not instance.is_dev:
        raise ValueError('evaluation_dev_required')
    return _planner(instance,SimpleNamespace(config=instance.config),binding)[0]


def _profiles(names, *, custom=None, base=None, receipt=None):
    from .evaluation_profiles import CANDIDATES
    profiles=[]
    for name in names:
        if name!='C':
            profiles.append(resolve_profile(name))
            continue
        candidates=list(CANDIDATES)
        if receipt is not None:
            candidates=[m for m in candidates if experiment_pin(base,resolve_profile('C',approved_model=m))[1]
                        == receipt.get('profiles',{}).get('C')]
        if custom:
            if custom not in candidates:
                raise ValueError('evaluation_profile_unapproved')
            candidates=[custom]
        # All dated tiers strictly order these candidates identically.
        profiles.append(choose_candidate(candidates,[(1000,100)]))
    return profiles


def _approved(instance,binding,manifest,names,custom=None):
    from .instance import _private_doc
    receipt=_private_doc(instance.directory/'evaluation-approval.json')
    base=_base(instance,binding)
    chosen=_profiles(names,custom=custom,base=base,receipt=receipt)
    if set(names)!=set(receipt.get('profiles',{})):
        raise ValueError('evaluation_profile_unapproved')
    if receipt.get('estimate_id')!=estimate_identity(manifest,chosen,base,binding):
        raise ValueError('evaluation_estimate_changed')
    pinned = {}
    for profile in chosen:
        adapter=experiment_planner(instance,binding,profile,manifest['dataset_id'])
        if adapter.series_id!=receipt['series_id']:
            raise ValueError('evaluation_series_mismatch')
        pinned[profile.name] = adapter
    if receipt != _private_doc(instance.directory/'evaluation-approval.json'):
        raise ValueError('evaluation_authorization_changed')
    for adapter in pinned.values():
        adapter.check_admission()
    return receipt['series_id'],pinned


def _workspace(instance):
    return Workspace(instance.directory/'evaluation',instance.config.state_path)


def dispatch(instance,args,now):
    from .evaluation_report import private_report,summary
    binding=live_binding(instance)
    workspace=_workspace(instance)
    cmd=args.operation
    if cmd=='status':
        return status(workspace,args.run)
    if cmd=='report':
        return summary(private_report(workspace,args.run))
    if cmd=='import':
        return _import(instance,workspace,args.period,now)
    if cmd in ('preflight','estimate'):
        from .instance import calendar_binding_digest
        base=_base(instance,binding)
        profiles=_profiles(args.profiles,custom=args.custom_c)
        covered=dict(profiles={p.name:{'model':p.model,'effort':p.effort,'wire':p.wire,
                                      'fingerprint':experiment_pin(base,p)[1]} for p in profiles},
                     binding=calendar_binding_digest(binding),provider_access_confirmed=False)
        if cmd=='preflight':
            learner,fields=_live_metadata(instance)
            return dict(args.period.summary(),**covered,source_binding=True,archive_gap=bool(fields.get('evaluation_archive_error')))
        manifest=load_manifest(workspace,args.dataset)
        return dict(covered,dataset_id=args.dataset,start=manifest['start'],end=manifest['end'],
                    coverage=manifest['coverage'],gaps=len(manifest['gaps']),reference=bool(manifest['reference_id']),
                    estimate=estimate(manifest,profiles),estimate_id=estimate_identity(manifest,profiles,base,binding))
    if cmd=='resume':
        progress=status(workspace,args.run)
        if progress['status']!='interrupted':
            raise ValueError('evaluation_resume_not_allowed')
        names=list(progress['profiles'])
        manifest=load_manifest(workspace,progress['dataset'])
    else:
        names=args.profiles
        manifest=load_manifest(workspace,args.dataset)
    if not has_replay_input(manifest):
        raise ValueError('evaluation_no_comparable_source')
    sid,_=_approved(instance,binding,manifest,names,getattr(args,'custom_c',None))
    if cmd=='resume' and sid!=args.run:
        raise ValueError('evaluation_series_mismatch')
    return launch(workspace,manifest,names,sid,resume=cmd=='resume')


def _worker(sid,fd):
    from .instance import load_instance
    from .evaluation_series import _stage,_path
    os.umask(0o077)
    instance=load_instance()
    if not instance.is_dev or not sys.flags.isolated:
        raise ValueError('evaluation_dev_required')
    workspace=_workspace(instance)
    try:
        binding=live_binding(instance)
        progress=status(workspace,sid)
        manifest=load_manifest(workspace,progress['dataset'])
        expected,pinned=_approved(instance,binding,manifest,list(progress['profiles']))
        if expected!=sid:
            raise ValueError('evaluation_series_mismatch')
    except Exception:
        _stage(_path(workspace,sid),'failed','evaluation_authorization_changed')
        raise
    # Reuse the exact receipt-bound adapters across variants. A replacement
    # quote or withdrawal between A and B invalidates the pending callbacks.
    run_series(workspace,sid,pinned.__getitem__,lease=fd)


if __name__=='__main__':
    _worker(identifier(sys.argv[1]),int(sys.argv[2]))
