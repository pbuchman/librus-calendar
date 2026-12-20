"""One-time rollout. Bind the existing writer queue to a private future-only preview."""
from datetime import date, datetime, time, timedelta
from .core import WARSAW, digest, hydrated_operation
from .runtime_contract import event_fingerprint, marker_present


def future(value, now, through):
    if isinstance(value, dict):
        value = value.get('dateTime') or value.get('date')
    if not isinstance(value, str):
        return False
    try:
        start = (datetime.combine(date.fromisoformat(value), time(), WARSAW)
                 if len(value) == 10 else datetime.fromisoformat(value))
        return (start.utcoffset() is not None and start.timestamp() > now.timestamp()
                and start.astimezone(WARSAW).date() <= through)
    except (ValueError, OverflowError):
        return False


def preview(operations, calendar_id, observed, now, through, owner='', *, delivering=False):
    rows = {}
    targets = set()
    for op in operations:
        kind, oid = op['action'], op['operation_id']
        event = op['event']
        if (op['calendar_id'] != calendar_id or not op.get('source_ids')
                or kind not in ('create', 'update') or op.get('deletion_approved') or op.get('school_cancelled')
                or not future(event.get('start'), now, through)):
            raise ValueError('Ineligible migration operation')
        target = op.get('event_id') if kind == 'update' else op.get('planned_event_id')
        if not target or target in targets or oid in rows:
            raise ValueError('Ambiguous migration target')
        targets.add(target)
        prior = observed.get(target)
        if kind == 'update':
            if (not prior or prior.get('id') != target or prior.get('status') != 'confirmed'
                    or not prior.get('etag') or prior.get('recurringEventId') or prior.get('recurrence')
                    or prior.get('attendees') or prior.get('locked')
                    or not future(prior.get('start'), now, through)
                    or op['marker'] != op.get('prior_marker')
                    or not marker_present(prior.get('description'), op['marker'])
                    or event_fingerprint(prior, owner) != op['expected_fingerprint']):
                raise ValueError('Unverified migration target')
            saved = op.get('prior_snapshot') or {}
            if not delivering and (saved.get('_content_pruned') or not {'status', 'visibility', 'organizer'} <= saved.keys()):
                op = hydrated_operation(op, prior)
                event = op['event']
        elif prior is not None or op.get('event_id'):
            raise ValueError('Existing migration target')
        rows[oid] = dict(action=kind, start=event['start'], end=event.get('end'),
                         title=event.get('summary'), sources=op['source_ids'], reminders=event.get('reminders'),
                         alarm=op.get('alarm_mode'),
                         fingerprint=digest([op, prior and prior['etag']]))
    return dict(calendar=digest(calendar_id), through=through.isoformat(), rows=rows)


def verify(plan, operations, calendar_id, observed, now, through, owner='', *, delivering=False):
    actual = preview(operations, calendar_id, observed, now, through, owner, delivering=delivering)
    if (actual['calendar'] != plan['calendar'] or actual['through'] != plan['through']
            or any(plan['rows'].get(k) != v for k, v in actual['rows'].items())):
        raise ValueError('Migration preview is stale')


def validate_horizon(current, through):
    today = current.astimezone(WARSAW).date()
    first = today - timedelta(days=30)
    months = (through.year - first.year) * 12 + through.month - first.month + 1
    if not 60 <= (through - today).days <= 335 or months > 12:
        raise ValueError('Invalid migration horizon')
    return today


def collect(client, current, through):
    today = validate_horizon(current, through)
    return client.history_sources(datetime.combine(today - timedelta(days=30), time(), WARSAW),
                                  datetime.combine(through + timedelta(days=1), time(), WARSAW))


def observed_targets(runtime, operations):
    return runtime.read_events({op.get('event_id') or op.get('planned_event_id'): op.get('prior_snapshot')
                                for op in operations})


def inventory(store, runtime, now, through):
    if not store.status()['writes_paused']:
        raise ValueError('Pause Calendar writes first')
    validate_horizon(now, through)
    if store._setting('migration_until') != through.isoformat() or store.pending_operations(1, summaries=True):
        raise ValueError('Collect the exact horizon and settle technical entries first')
    todo = store.pending_operations(101, summaries=False)
    if len(todo) > 100 or store.db.execute(
            "SELECT 1 FROM operations WHERE status IN ('unknown','inflight')").fetchone():
        raise ValueError('Settle outstanding operations first')
    observed = observed_targets(runtime, todo)
    return preview(todo, store.calendar_id, observed, now, through, store.config.calendar_owner)


def complete(store, plan):
    """Keep normal sync fenced across crashes until all previewed writes are accounted for."""
    with store.lock, store.db:
        for oid in plan['rows']:
            if not store.db.execute("SELECT 1 FROM operations WHERE id=? AND status='applied'", (oid,)).fetchone():
                raise ValueError('Migration item not delivered')
        if store.db.execute("SELECT 1 FROM operations WHERE status IN ('pending','inflight','unknown')").fetchone():
            raise ValueError('Migration journal not settled')
        store.db.execute("DELETE FROM settings WHERE key='migration_until'")
