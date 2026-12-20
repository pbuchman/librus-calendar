"""The local Calendar port has no transport, OAuth object, or cloud fallback."""
import json

from .core import as_datetime, digest, utcnow
from .evaluation_state import IsolationError
from .google_calendar import deterministic_event_id
from .runtime_contract import RuntimeFailure, event_fingerprint, marker_present, normalize_event
from .reminder_schedule import SUMMARY_ORIGIN, owned_reminder_change, stale_alarm, valid_summary


class VirtualCalendar:
    direct_calendar = True

    def __init__(self, store):
        if not store.simulation or store.calendar_id != 'simulation':
            raise IsolationError('evaluation_store_required')
        self.store = store
        with store.db:
            store.db.execute('''CREATE TABLE IF NOT EXISTS virtual_changes(
                operation_id TEXT PRIMARY KEY, intent TEXT, instant TEXT, action TEXT, event_id TEXT, snapshot TEXT)''')
            store.db.execute('CREATE INDEX IF NOT EXISTS virtual_target ON virtual_changes(event_id)')

    def history(self):
        return [dict(row) | {'snapshot': json.loads(row['snapshot'])}
                for row in self.store.db.execute('SELECT * FROM virtual_changes ORDER BY rowid')]

    def _latest(self, eid):
        row = self.store.db.execute('SELECT snapshot FROM virtual_changes WHERE event_id=? ORDER BY rowid DESC LIMIT 1',
                                    (eid,)).fetchone()
        return json.loads(row[0]) if row else None

    def read_event(self, eid, expected=None):
        event = self._latest(eid)
        if event is None:
            raise RuntimeFailure('calendar_event_not_found')
        return event

    def read_events(self, expected):
        return {eid: self._latest(eid) for eid in expected}

    @staticmethod
    def _result(event, reconciled=False):
        return dict(status='applied', event_id=event['id'], snapshot=event,
                    fingerprint=event_fingerprint(event), reconciled=reconciled)

    def reconcile(self, operation):
        return self.execute(dict(operation, reconcile_only=True))

    def _review_before_write(self, operation, previous):
        return None

    def _record_snapshot(self, db, operation, saved):
        pass

    def execute(self, operation):
        oid, action = operation['operation_id'], operation['action']
        signature = digest({k: v for k, v in operation.items() if k != 'reconcile_only'})
        invalid = dict(status='review', error='virtual_intent_conflict')
        if operation['calendar_id'] != self.store.calendar_id or action not in {'create', 'update', 'cancel'}:
            return invalid
        with self.store.db as db:
            db.execute('BEGIN IMMEDIATE')
            prior = db.execute('SELECT intent,snapshot FROM virtual_changes WHERE operation_id=?', (oid,)).fetchone()
            if prior:
                return self._result(json.loads(prior[1]), True) if prior[0] == signature else invalid
            if operation.get('reconcile_only'):
                return {'status': 'unknown', 'error': 'virtual_receipt_missing'}
            marker, event = operation['marker'], operation['event']
            technical = operation.get('local_origin') == SUMMARY_ORIGIN
            if (technical and not valid_summary(operation) or not technical and 'transparency' in event
                    or stale_alarm(operation, as_datetime(utcnow()))):
                return invalid
            eid = operation.get('planned_event_id') if action == 'create' else operation.get('event_id')
            old = self._latest(eid)
            if action == 'create':
                if eid != deterministic_event_id(oid) or old or marker != 'librus-calendar:' + oid:
                    return invalid
            elif (not old or old['status'] == 'cancelled' or not marker_present(old['description'], marker)
                  or event_fingerprint(old) != operation.get('expected_fingerprint')):
                return invalid
            if action == 'update' and not operation.get('school_cancelled'):
                before = normalize_event(old)
                after = normalize_event(event)
                if before['reminders'] != after['reminders'] and not owned_reminder_change(operation, before):
                    return invalid
            if action == 'cancel':
                if operation.get('deletion_approved') is not True:
                    return invalid
                saved = dict(old, status='cancelled')
            else:
                if not marker_present(event.get('description'), marker) or event.get('attendees'):
                    return invalid
                saved = dict(event, id=eid, status='confirmed', visibility='private',
                             organizer={'email': self.store.config.calendar_owner, 'self': True})
            review = self._review_before_write(operation, old)
            if review:
                return dict(status='review', error=review)
            db.execute('INSERT INTO virtual_changes VALUES (?,?,?,?,?,?)',
                       (oid, signature, utcnow(), action, eid, json.dumps(saved, ensure_ascii=False)))
            self._record_snapshot(db, operation, saved)
            return self._result(self.read_event(eid))
