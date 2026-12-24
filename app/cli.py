"""Service entrypoint; emits sanitized counts, never credentials/bodies."""
import argparse
from datetime import date, datetime
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from .core import AppStore, WARSAW
from .config import ConfigurationError, load_config


def sync_trigger(scheduled, unit):
    """Attribute only a proven trigger, never an approximate wall-clock slot."""
    if not scheduled:
        return 'unknown'
    if unit == 'librus-sync.timer':
        return 'timer'
    base = 'librus-calendar-dev-sync'
    origins = {base + '.timer': 'timer', base + '.path': 'manual'}
    if unit not in origins:
        return 'unknown'

    # systemd can retain a previous activation's TRIGGER_UNIT on the shared
    # oneshot. While its start job runs, check which trigger is actually running.
    # Missing or simultaneous signals cannot establish the origin of this run.
    try:
        output = subprocess.check_output(
            ['/usr/bin/systemctl', '--system', '--no-pager', '--no-ask-password', 'show',
             '--property=Id,Unit,LoadState,ActiveState,SubState', *origins],
            stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True, timeout=2,
            env={'LANG': 'C', 'PATH': '/usr/bin:/bin'})
        running = []
        for block in output.strip().split('\n\n'):
            lines = block.splitlines()
            row = dict(line.split('=', 1) for line in lines)
            if (len(row) != len(lines) or row['LoadState'] != 'loaded'
                    or row['Unit'] != base + '.service'):
                return 'unknown'
            origin = origins.pop(row['Id'])
            state = (row['ActiveState'], row['SubState'])
            if state == ('active', 'running'):
                running.append(origin)
            elif state not in {('active', 'waiting'), ('inactive', 'dead')}:
                return 'unknown'
        return running[0] if not origins and len(running) == 1 else 'unknown'
    except (OSError, subprocess.SubprocessError, KeyError, ValueError):
        return 'unknown'


def main(argv=None, *, config=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path)
    parser.add_argument('--state', type=Path)
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('status')
    from . import evaluation_cli
    evaluation_cli.commands(sub.add_parser('evaluation',help='Owner-only isolated DEV history evaluation.'))
    diagnostic = sub.add_parser('sync-diagnostics', help='Read a sanitized incident report from local sync history.')
    selection = diagnostic.add_mutually_exclusive_group()
    selection.add_argument('--run', help='Exact sync run ID.')
    selection.add_argument('--at', help='Last incident at or before this ISO timestamp with UTC offset.')
    preview_help = (
        'Preview the agenda from sources available in SQLite, including data saved during partial collections. '
        'May read Google Calendar and call a paid model. Results stay in the local preview.'
    )
    sub.add_parser('agenda-preview', help=preview_help, description=preview_help)
    backup = sub.add_parser('backup')
    backup.add_argument('--destination', type=Path)
    migrate = sub.add_parser('migrate-decisions', help='Transfer minimal decisions directly from a read-only old database; never copy message history.')
    migrate.add_argument('--from', dest='source', type=Path, required=True)
    migrate.add_argument('--allow-legacy-binding', action='store_true', help='Explicitly accept an unbound legacy source only after a read-only Calendar owner probe and exact event-calendar match.')
    rebuild = sub.add_parser('rebuild', help='Reconstruct recent local state from Librus and read-only Calendar discovery.')
    rebuild.add_argument('--days', type=int, default=30, choices=range(1, 31))
    rebuild.add_argument('--credentials', type=Path)
    prune = sub.add_parser('prune', help='Preview old message-content removal; --apply retains all write safety state.')
    prune.add_argument('--days', type=int, default=30, choices=range(1, 31))
    prune.add_argument('--apply', action='store_true')
    run = sub.add_parser('sync')
    migration = run.add_mutually_exclusive_group()
    migration.add_argument('--collect-through', type=date.fromisoformat, help='Extend collection once with writes paused.')
    migration.add_argument('--migration-apply', type=Path, help='Restrict this run to a private future-only preview.')
    inventory = sub.add_parser('migration-preview')
    inventory.add_argument('--through', required=True, type=date.fromisoformat)
    inventory.add_argument('--plan-file', required=True, type=Path)
    run.add_argument('--dry-run', action='store_true')
    run.add_argument('--scheduled', action='store_true', help=argparse.SUPPRESS)
    run.add_argument('--limit', type=int, default=100, choices=range(1, 101))
    run.add_argument('--credentials', type=Path)
    retired_analysis_help = (
        'Retired. Use agenda-preview to preview the whole agenda from stored sources. '
        'It may read Google Calendar and call a paid model.'
    )
    reanalysis = sub.add_parser('reanalyze', help=retired_analysis_help, description=retired_analysis_help)
    reanalysis.add_argument('--message-id', action='append', required=True)
    reanalysis.add_argument('--apply', action='store_true')
    metadata = sub.add_parser('metadata-refresh', help='Preview title/timestamp updates to explicit existing event IDs.')
    metadata.add_argument('--event-id', action='append', required=True)
    metadata.add_argument('--apply', action='store_true')
    grouping = sub.add_parser('group-existing', help='Preview an explicit private alternative grouping request; apply its fingerprint-bound private plan without Calendar writes.')
    grouping.add_argument('--request-file', type=Path, help='Private JSON containing message_id, proposal_ids and source_evidence; preview only.')
    grouping.add_argument('--plan-file', type=Path, required=True)
    grouping.add_argument('--apply', action='store_true')
    activation = sub.add_parser('source-activate', help=retired_analysis_help, description=retired_analysis_help)
    activation.add_argument('--plan-file', type=Path, required=True)
    activation.add_argument('--apply', action='store_true')
    cleanup = sub.add_parser('cleanup-existing', help='Retire explicit stale local proposals using a private snapshot-bound plan; no Calendar changes.')
    cleanup.add_argument('--request-file', type=Path)
    cleanup.add_argument('--plan-file', type=Path, required=True)
    cleanup.add_argument('--apply', action='store_true')
    pause = sub.add_parser('pause-writes')
    pause.add_argument('--resume', action='store_true')
    args = parser.parse_args(argv)
    os.umask(0o077)
    if args.command=='evaluation':
        return evaluation_cli.main(args,config=config)
    store = None
    startup_stage = 'configuration'
    sentrybox = controller = None
    sync_completed = False

    def report_startup(code, error):
        if sentrybox is not None and not sync_completed:
            sentrybox.capture('sync', code, stage=getattr(controller, 'stage', startup_stage),
                              run_id=getattr(controller, 'run_id', None), error=error)

    try:
        if args.command == 'sync-diagnostics':
            from .incidents import read_incident
            path = args.state
            if path is None:
                path = (config or load_config(args.config)).state_path
            try:
                report = read_incident(path, run=args.run, at=args.at)
            except sqlite3.Error:
                print(json.dumps({'status': 'unavailable', 'stage': 'incident_read'}))
                return 1
            except (ValueError, TypeError, KeyError, RecursionError):
                print(json.dumps({'status': 'invalid_diagnostic_request_or_evidence'}))
                return 2
            print(json.dumps(report, ensure_ascii=True, indent=2))
            return 0
        from .instance import build_runtime, instance_directory, load_instance
        if args.command == 'sync' and not args.dry_run and os.environ.get('LIBRUS_INSTANCE', 'production') == 'production':
            from .sentrybox import load_reporter
            sentrybox = load_reporter(instance_directory(args.config))
        instance = load_instance(args.config, config=config)
        config = instance.config
        if args.command == 'migration-preview' or (args.command == 'sync' and
                (args.collect_through or args.migration_apply)):
            if (instance.is_dev or args.state or getattr(args, 'dry_run', False)
                    or getattr(args, 'scheduled', False) or getattr(args, 'credentials', None)
                    or getattr(args, 'limit', 100) != 100):
                raise ValueError('Migration requires the configured production instance.')
        if args.command in ('reanalyze', 'metadata-refresh'):
            state_path = args.state or config.state_path
            if args.command == 'reanalyze':
                from .sync import reanalyze_cached
                result = reanalyze_cached(state_path, args.message_id, apply=args.apply, config=config)
            else:
                from .metadata_refresh import refresh_metadata
                result = refresh_metadata(state_path, args.event_id, apply=args.apply, config=config,
                    runtime_builder=lambda state: build_runtime(instance, state, read_only=not args.apply))
            print(json.dumps(result, ensure_ascii=True, indent=2))
            return 1 if result.get('status') in ('partial', 'failed', 'interrupted', 'refused', 'already_running') else 0
        startup_stage = 'state_open'
        store = AppStore(args.state, config=config)
        startup_stage = 'worker'
        if args.command == 'status':
            result = store.status()
        elif args.command == 'backup':
            result = {'status': 'backed_up', 'path': store.backup(args.destination)}
        elif args.command == 'pause-writes':
            if args.resume:
                result = instance.resume_writes(store)
            else:
                result = store.set_writes_paused(True)
        elif args.command in ('migration-preview', 'migrate-decisions', 'prune', 'group-existing','source-activate','cleanup-existing'):
            from .data_admin import migrate_decisions, prune_state
            from .sync import sync_lock
            with sync_lock(store.path) as acquired:
                if not acquired:
                    result = {'status': 'already_running', 'calendar_writes': 0}
                elif args.command == 'migration-preview':
                    from .future_migration import inventory
                    from .source_admin import write_private_json
                    plan = inventory(store, build_runtime(instance, store, read_only=True), datetime.now(WARSAW), args.through)
                    write_private_json(args.plan_file, plan)
                    result = {'status': 'ok', 'operations': len(plan['rows']), 'calendar_writes': 0}
                elif args.command in ('source-activate','cleanup-existing'):
                    from .source_admin import activate_sources, cleanup_existing, read_private_json
                    if args.command=='source-activate':
                        result=activate_sources(store,None,plan_path=args.plan_file,apply=args.apply)
                    else:
                        if args.apply and args.request_file:
                            raise ValueError('Cleanup apply accepts only the exact saved plan.')
                        request=read_private_json(args.request_file) if args.request_file and not args.apply else None
                        result=cleanup_existing(store,plan_path=args.plan_file,request=request,apply=args.apply)
                elif args.command == 'group-existing':
                    from .offer_groups import group_existing, read_private_json
                    if args.apply:
                        if args.request_file:
                            raise ValueError('Apply uses only the exact saved plan.')
                        request = {}
                    else:
                        if not args.request_file:
                            raise ValueError('Preview requires a private explicit grouping request.')
                        request = read_private_json(args.request_file)
                        if set(request) != {'message_id','proposal_ids','source_evidence'}:
                            raise ValueError('Unexpected grouping request fields.')
                    result = group_existing(store, plan_path=args.plan_file, apply=args.apply, **request)
                elif args.command == 'migrate-decisions':
                    probe = None
                    if args.allow_legacy_binding:
                        probe = build_runtime(instance, store, read_only=True).probe()
                    result = migrate_decisions(store, args.source, allow_legacy_binding=args.allow_legacy_binding, verified_calendar=probe)
                else:
                    result = prune_state(store, days=args.days, apply=args.apply)
        else:
            from .sync import SyncController
            runtime = None
            def initialize_runtime():
                nonlocal runtime
                if runtime is None:
                    runtime = build_runtime(instance, store,
                        read_only=args.command in ('rebuild', 'agenda-preview') or getattr(args, 'dry_run', False),
                        needs_planner=args.command != 'rebuild')
                return runtime

            def initialize_client(stage):
                from .librus_client import LibrusClient, load_credentials
                # Check that the selected binding is configured before Librus
                # collection can mark messages read. No legacy connector check.
                initialize_runtime()
                credentials = load_credentials(args.credentials or config.credentials_path)
                account = hashlib.sha256(credentials['login'].encode()).hexdigest()
                old = store._setting('librus_account_hash')
                if old and old != account:
                    from .runtime_contract import RuntimeFailure
                    raise RuntimeFailure('account_mismatch')
                stage('login')
                client = LibrusClient(credentials['login'], credentials['password'])
                store.set_setting('librus_account_hash', account)
                return client
            if args.command == 'rebuild':
                from .data_admin import RebuildController
                result = RebuildController(store, client_factory=initialize_client, runtime_factory=initialize_runtime,
                                           days=args.days).run()
            else:
                trigger = sync_trigger(getattr(args, 'scheduled', False), os.environ.get('TRIGGER_UNIT'))
                controller = SyncController(store, client_factory=initialize_client, runtime_factory=initialize_runtime,
                                            max_messages=getattr(args, 'limit', 100),
                                            failure_observer=sentrybox.observe_sync_failure if sentrybox is not None else None)
                if args.command == 'sync':
                    controller.collect_through = args.collect_through
                    if args.migration_apply:
                        from .source_admin import read_private_json
                        controller.migration_plan = read_private_json(args.migration_apply)
                        controller.collect_through = date.fromisoformat(controller.migration_plan['through'])
                result = controller.run(dry_run=args.command == 'agenda-preview' or args.dry_run,
                                        scheduled=trigger == 'timer', trigger=trigger)
                sync_completed = True
                if sentrybox is not None:
                    sentrybox.capture_sync(result, stage=getattr(controller, 'stage', None),
                                           collection=getattr(controller, 'collection', None),
                                           impact=getattr(controller, 'impact', ()))
        print(json.dumps(result, ensure_ascii=True, indent=2))
        return 1 if result.get('status') in ('partial', 'failed', 'interrupted', 'review', 'already_running') else 0
    except ConfigurationError as error:
        report_startup('configuration_required', error)
        print(json.dumps({'status': 'configuration_required', 'stage': startup_stage, 'private_response_logged': False}))
        return 2
    except FileNotFoundError as error:
        report_startup('missing_private_file', error)
        print(json.dumps({'status': 'missing_required_private_file', 'stage': startup_stage, 'credentials_logged': False}))
        return 2
    except Exception as error:
        report_startup('operation_failed', error)
        print(json.dumps({'status': 'failed', 'stage': startup_stage, 'error_type': type(error).__name__ if type(error) in (ValueError, OSError, RuntimeError) else 'other', 'private_response_logged': False}))
        return 1
    finally:
        if store is not None:
            store.close()


if __name__ == '__main__':
    raise SystemExit(main())
