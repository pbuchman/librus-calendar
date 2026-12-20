"""Pure incremental input selection and its explicit checkpoint contract.

Selection accepts an existing read-only SQLite connection, never initializes
a database and never calls a provider or Calendar. The explicit commit helper
is used only inside the planner materialization transaction. The complete local state remains the CAS authority;
only the model request replaces already processed bodies with a source catalog.
"""
from __future__ import annotations

import copy
import hashlib
import json
from contextlib import nullcontext

from .agenda import AGENDA_VERSION, CATALOG_COLUMNS, assemble_agenda_snapshot, agenda_prompt, model_snapshot, reject_stale_agenda
from .core import digest
from .source_store import available_source_text

INCREMENTAL_VERSION = AGENDA_VERSION
COMPATIBLE_FULL_VERSIONS = frozenset({'simple-agenda-v4-shared-learner'})
LEDGER_TABLE = 'agenda_processed_sources'
LEDGER_SCHEMA = '''CREATE TABLE IF NOT EXISTS agenda_processed_sources(
 source_id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, version TEXT NOT NULL,
 plan_id TEXT NOT NULL, processed_at TEXT NOT NULL)'''


def source_version(source):
    """Retention/deletion are changes even if a provider keeps content_hash."""
    retained = source['status'] == 'retained' or bool(source.get('metadata', {}).get('retained'))
    result = {'source_id': source['id'], 'content_hash': source['content_hash'],
              'deleted': bool(source['deleted']), 'retained': retained,
              'body_available': not retained and not source['deleted'] and bool(available_source_text(source))}
    partial_fields = source.get('metadata', {}).get('partial_fields', [])
    if partial_fields:
        result['partial_fields'] = sorted(set(partial_fields))
    return result


def processed_version(row):
    return {key: value for key, value in json.loads(row['version']).items() if key != 'last_complete'}


def _rows(db, statement):
    cursor = db.execute(statement)
    names = [field[0] for field in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def _compatible_full_plan(metadata):
    return (metadata.get('prompt_version') in COMPATIBLE_FULL_VERSIONS
            and metadata.get('model') == 'gpt-6.1-sol' and metadata.get('effort') == 'high')


def _bootstrap_versions(db, sources, analyzed):
    """Only the preceding compatible full planner proves historical coverage.

    Its applied transaction marked *all* then-current rows at its created_at.
    A source must still be analyzed with that exact stamp. Pending, failed,
    retained and deleted rows never qualify: pruning preserves the old stamp. An older content version cannot be
    inferred from an arbitrary action link or a successful sync timestamp.
    """
    compatible = {}
    for row in _rows(db, "SELECT id,created_at,metadata FROM agenda_plans WHERE status='applied'"):
        metadata = json.loads(row['metadata'])
        if _compatible_full_plan(metadata):
            compatible[row['created_at']] = row['id']
    return {source['id']: {'version': source_version(source),
                            'plan_id': compatible[analyzed[source['id']]]}
            for source in sources if source['status'] == 'analyzed'
            and not source_version(source)['retained'] and not source['deleted'] and analyzed.get(source['id']) in compatible}


def assemble_incremental_snapshot(database, calendar_events, *, current=None, owner_email='', enforce_budget=True,
                                  compact_protection=False):
    """Return (model_snapshot, contract), with no writes and one coherent read.

    A normal sqlite3 read-only connection works even before the additive ledger
    exists. `contract` is local only and must never be sent as model input. Live
    integration commits processed_versions together with local materialization,
    after comparing local_state_hash under BEGIN IMMEDIATE. Preview/failure never
    commits either bootstrap_versions or processed_versions.
    """
    db = getattr(database, 'db', database)
    lock = getattr(database, 'lock', None)
    with lock if lock is not None else nullcontext():
        own_transaction = not db.in_transaction
        if own_transaction:
            db.execute('BEGIN')
        try:
            full = assemble_agenda_snapshot(database, calendar_events, current=current,
                                            owner_email=owner_email, enforce_budget=False)
            names = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            ledger = {row['source_id']: row for row in _rows(db, 'SELECT * FROM ' + LEDGER_TABLE)} if LEDGER_TABLE in names else {}
            settings = dict(db.execute('SELECT key,value FROM settings'))
            authority_baseline = json.loads(settings.get('agenda_authority_baseline', '{}'))
            deferred_versions = json.loads(settings.get('agenda_deferred_source_versions', '[]'))
            source_rows = _rows(db, 'SELECT id,upstream_id,analyzed_at FROM sources')
            analyzed = {row['id']: row['analyzed_at'] for row in source_rows}
            bootstrap = _bootstrap_versions(db, full['sources'], analyzed)
            operations = _rows(db, """SELECT o.id,o.proposal_id,o.status,o.attempts,o.payload,o.result,
                json_extract(p.payload,'$.canonical_action_id') AS canonical_action_id
                FROM operations o LEFT JOIN proposals p ON p.id=o.proposal_id
                WHERE COALESCE(json_extract(p.payload,'$.local_origin'),'')!='alarm_summary' AND (o.status IN ('pending','review','unknown','inflight'))
                ORDER BY o.id""")
            decision_stamps = {table: [tuple(row) for row in db.execute(f"SELECT {key},updated_at FROM {table} ORDER BY 1")]
                               for table, key in (('canonical_decisions', 'action_id'), ('decision_intents', 'id'))}
            versions = {source['id']: source_version(source) for source in full['sources']}
            # Ledger changes are included in the local CAS, never in byte-budgeted
            # input. A concurrent checkpoint invalidates this selected request.
            local_state = {'snapshot': {key: value for key, value in full.items()
                                        if key not in ('observation', 'snapshot_hash')},
                           'ledger': ledger, 'bootstrap': bootstrap, 'operations': operations, 'decision_stamps': decision_stamps,
                           'incremental_version': INCREMENTAL_VERSION, 'authority_baseline': authority_baseline,
                           'deferred_versions': deferred_versions}
            local_hash = digest(local_state)
            selected, reasons, restorations = [], {}, {}
            affected, authority_versions = set(), {}
            for entry in full['agenda']:
                calendar = digest(entry['calendar'])
                authority_versions[entry['id']] = {'calendar': calendar}
                before = authority_baseline.get(entry['id'])
                # Old baselines hashed human and Calendar state together.
                # Only a current external edit can select their linked bodies.
                changed = (before.get('calendar') != calendar if isinstance(before, dict)
                           else any(event['externally_changed'] for event in entry['calendar']))
                if changed:
                    affected.update(link['source_id'] for link in entry['links'])
                    if entry.get('origin', {}).get('message_id'):
                        affected.add('message:' + entry['origin']['message_id'])
            for source in full['sources']:
                sid, version = source['id'], versions[source['id']]
                prior = ledger.get(sid)
                prior_version = processed_version(prior) if prior else bootstrap.get(sid, {}).get('version')
                last_complete = json.loads(prior['version']).get('last_complete') if prior else None
                available = not source.get('observation_unavailable')
                if last_complete and last_complete['version'] == version and available:
                    # A transient partial observation does not revoke exact prior
                    # processing. New Calendar context can still select it.
                    restorations[sid], prior_version = last_complete, version
                elif (prior and prior_version == version and available and version['body_available']
                      and source['status'] in ('pending', 'failed')):
                    # The partial variant was deferred and left the prior
                    # processed version in place. Restore its analyzed flag.
                    restorations[sid] = {'version': version, 'plan_id': prior['plan_id']}
                why = []
                if prior_version != version:
                    why.append('new_or_changed')
                if sid in affected and version['body_available']:
                    why.append('calendar_context')
                if why and not source.get('observation_unavailable'):
                    selected.append({**copy.deepcopy(source), 'body_available': version['body_available'],
                                     'source_role': 'changed' if 'new_or_changed' in why else 'context'})
                    reasons[sid] = why
            projected = {key: copy.deepcopy(value) for key, value in full.items()
                         if key not in ('sources', 'snapshot_hash')}
            projected.update(planner_version=INCREMENTAL_VERSION, snapshot_hash=local_hash,
                sources=selected, source_catalog=[{'id': source['id'], 'kind': source['kind'],
                    **{key: versions[source['id']][key] for key in CATALOG_COLUMNS[2:]}}
                    for source in full['sources']], unsettled_operations=operations)
            unavailable = {source['id'] for source in full['sources'] if source.get('observation_unavailable')}
            if unavailable:
                projected['unavailable_source_ids'] = sorted(unavailable)
                for source in projected['source_catalog']:
                    if source['id'] in unavailable:
                        source['body_available'] = False
            # request_hash hashes the ACTUAL serialized request, not local bodies.
            prompt = agenda_prompt(model_snapshot(projected)) if enforce_budget else None
            contract = {'local_state_hash': local_hash, 'full_snapshot_hash': content_baseline_hash(full),
                'agenda_context_hash': agenda_context_hash(full),
                'request_hash': hashlib.sha256(prompt.encode('utf-8')).hexdigest() if prompt else None,
                'processed_versions': [versions[source['id']] for source in selected],
                'bootstrap_versions': bootstrap, 'selection_reasons': reasons, 'authority_versions': authority_versions,
                'deferred_versions': deferred_versions, 'restorations': restorations,
                'message_versions': {row['id']: row['upstream_id'] for row in source_rows},
                'catalog_count': len(versions), 'source_count': len(selected),
                'input_bytes': len(prompt.encode('utf-8')) if prompt else None}
            if compact_protection:
                from .agenda_compact import local_protected_ids

                contract['compact_protected_ids'] = sorted(local_protected_ids(projected, db))
            return projected, contract
        finally:
            if own_transaction:
                db.rollback()


def content_baseline_hash(snapshot):
    """Reuse excludes observation/day clocks; CAS and requests retain the day."""
    content = {key: value for key, value in snapshot.items()
               if key not in ('observation', 'snapshot_hash', 'as_of_date')}
    content['sources'] = [{**source, 'metadata': {
        key: value for key, value in source.get('metadata', {}).items()
        if key not in ('window_start', 'window_end')}} for source in snapshot['sources']]
    return digest(content)


def agenda_context_hash(snapshot):
    """The non-source context may change even with no bodies to select."""
    return digest({key: value for key, value in snapshot.items() if key not in
                   ('observation', 'snapshot_hash', 'as_of_date', 'sources', 'collection_health')})


def commit_processed_sources(store, snapshot, contract, plan_id, stamp, *, deferred_ids=()):
    """Called only inside materialization's checked write transaction."""
    versions = {source['source_id']: source for source in contract['processed_versions']}
    selected = {source['id']: source_version(source) for source in snapshot['sources']}
    failed = []
    if versions != selected:
        failed.append('ledger_contract_versions')
    if contract['local_state_hash'] != snapshot['snapshot_hash']:
        failed.append('ledger_contract_hash')
    if failed:
        reject_stale_agenda(*failed)
    records = {sid: {'version': version, 'plan_id': plan_id} for sid, version in versions.items() if sid not in deferred_ids}
    records.update({sid: value for sid, value in contract['bootstrap_versions'].items()
                    if sid not in records and sid not in deferred_ids})
    for sid, value in contract['restorations'].items():
        if sid not in records and sid not in deferred_ids:
            records[sid] = value
    for position, (sid, record) in enumerate(records.items(), 1):
        source = store.get_source(sid)
        if not source or source_version(source) != record['version']:
            reject_stale_agenda('ledger_source_version' if source else 'ledger_source_present', source_position=position)
        version = record['version']
        if (sid in versions and sid not in contract['restorations']
                and 'new_or_changed' in contract['selection_reasons'].get(sid, ())
                and not version['deleted'] and not version['retained']):
            from .activity import source_fact
            source_fact(store.db, source, kind='processed', version=version, plan_id=plan_id, stamp=stamp)
        saved = version
        if version.get('partial_fields') and not version['deleted'] and not version['retained']:
            prior = store.db.execute('SELECT plan_id,version FROM agenda_processed_sources WHERE source_id=?', (sid,)).fetchone()
            if prior:
                prior_version = processed_version(prior)
                last_complete = json.loads(prior['version']).get('last_complete')
                if not prior_version.get('partial_fields') and prior_version['body_available']:
                    last_complete = {'version': prior_version, 'plan_id': prior['plan_id']}
                if last_complete:
                    saved = dict(version, last_complete=last_complete)
        store.db.execute('INSERT OR REPLACE INTO agenda_processed_sources VALUES (?,?,?,?,?)',
            (sid, digest(version), json.dumps(saved, sort_keys=True), record['plan_id'], stamp))
        if sid not in versions and sid not in contract['restorations']:
            continue  # Bootstrap records prior proof without rewriting history.
        store.db.execute("UPDATE sources SET status=CASE WHEN status='retained' THEN status WHEN deleted=1 THEN 'deleted' ELSE 'analyzed' END,analyzed_at=?,last_error=NULL WHERE id=? AND content_hash=?",
                         (stamp, sid, version['content_hash']))
        if source['kind'] == 'message':
            # Exact real message ID AND mirrored payload hash. Never synthetic
            # messages, unrelated pending fetches, or a newer message version.
            store.db.execute("UPDATE messages SET analyzed_hash=payload_hash,status='analyzed',last_error=NULL,pending_since=NULL,analyzed_at=? WHERE id=? AND payload_hash=? AND status<>'retained'",
                             (stamp, source['upstream_id'], version['content_hash']))
