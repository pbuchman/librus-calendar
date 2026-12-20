"""Calendar reminder timing and the local provenance of grouped late alarms."""
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
import json
from zoneinfo import ZoneInfo


WARSAW = ZoneInfo('Europe/Warsaw')
UTC = timezone.utc
QUIET_START = time(23, 10)
QUIET_END = time(6)
SUMMARY_ORIGIN = 'alarm_summary'
SUMMARY_TITLE = '🔔 Librus — sprawdź kalendarz'
SILENT = {'useDefault': False, 'overrides': []}


def _deadline(day, due_at):
    return due_at or datetime.combine(day + timedelta(days=1), time(), WARSAW)


def all_day_alarm(day: date, now: datetime, *, due_at: datetime | None = None) -> tuple[str, datetime | None]:
    start = datetime.combine(day, time(), WARSAW)
    standard = start - timedelta(hours=6)
    now = now.astimezone(UTC)
    if standard.astimezone(UTC) > now:
        candidate = standard
    else:
        candidate = now + timedelta(minutes=5)
        if candidate.second or candidate.microsecond:
            candidate = candidate.replace(second=0, microsecond=0) + timedelta(minutes=1)
        candidate = candidate.astimezone(WARSAW)
        candidate_time = candidate.time()
        if candidate_time >= QUIET_START:
            candidate = datetime.combine(candidate.date() + timedelta(days=1), QUIET_END, WARSAW)
        elif candidate_time < QUIET_END:
            candidate = datetime.combine(candidate.date(), QUIET_END, WARSAW)
    if candidate.astimezone(UTC) >= _deadline(day, due_at).astimezone(UTC):
        return 'no_window', None
    return ('native' if candidate.astimezone(UTC) <= start.astimezone(UTC) else 'summary'), candidate


def native_minutes(day, alarm):
    start = datetime.combine(day, time(), WARSAW).astimezone(UTC)
    return int((start - alarm.astimezone(UTC)).total_seconds() // 60)


def popup(*minutes):
    return {'useDefault': False, 'overrides': [{'method': 'popup', 'minutes': value} for value in minutes]}


def schedule(proposal, event, current, group, calendar_zone):
    if proposal.get('school_cancelled'):
        return {}
    if proposal['all_day']:
        day = date.fromisoformat(proposal['start'])
        due = datetime.fromisoformat(proposal['due_at']) if proposal.get('due_at') else None
        mode, alarm = all_day_alarm(day, current, due_at=due)
        issue = None
        if mode == 'native' and calendar_zone != WARSAW.key:
            mode, alarm, issue = 'no_window', None, 'calendar_zone_unverified'
        event['reminders'] = popup(native_minutes(day, alarm)) if mode == 'native' else popup()
        return {'alarm_mode': mode, 'alarm_at': alarm.isoformat() if alarm else None,
                **({'alarm_issue': issue} if issue else {}),
                'alarm_day': day.isoformat(), 'alarm_due_at': due.isoformat() if due else None,
                'alarm_group': group}
    start = datetime.fromisoformat(proposal['start']).astimezone(UTC)
    alarms = [(minutes, start - timedelta(minutes=minutes)) for minutes in (1440, 60)]
    future = [(minutes, instant) for minutes, instant in alarms if instant > current.astimezone(UTC)]
    event['reminders'] = popup(*(minutes for minutes, _ in future))
    return {'alarm_at': future[0][1].isoformat()} if future else {}


def owned_summary(proposal, saved=None):
    if not proposal or json.loads(proposal['payload']).get('local_origin') != SUMMARY_ORIGIN:
        return False
    if saved is None:
        return True
    from .runtime_contract import marker_present
    snapshot = json.loads(saved['snapshot'])
    return (snapshot.get('summary') == SUMMARY_TITLE
            and marker_present(snapshot.get('description'), saved['marker']))


def summary_event(event):
    return (event.get('summary') == SUMMARY_TITLE
            and str(event.get('description', '')).strip().startswith('librus-calendar:'))


def valid_summary(operation):
    if operation.get('local_origin') != SUMMARY_ORIGIN:
        return False
    event = operation['event']
    rearmed = operation.get('alarm_rearmed') is True
    expected = popup(0) if operation['action'] == 'create' or rearmed else SILENT
    return (operation['action'] in ('create', 'update')
            and (not rearmed or operation['action'] == 'update' and operation.get('owned_alarm_before') == SILENT)
            and event['summary'] == SUMMARY_TITLE
            and event['description'] == operation['marker']
            and not event.get('location') and event.get('transparency') == 'transparent'
            and event['reminders'] == expected
            and datetime.fromisoformat(event['end']['dateTime']).astimezone(UTC)
            - datetime.fromisoformat(event['start']['dateTime']).astimezone(UTC) == timedelta(minutes=1))


def stale_alarm(operation, current):
    if (not operation.get('reviewed_create') and operation.get('alarm_mode') not in ('summary', 'no_window')
            and operation.get('alarm_at')):
        return datetime.fromisoformat(operation['alarm_at']).astimezone(UTC) <= current.astimezone(UTC)
    return False


def owned_reminder_change(operation, before):
    """Only allow alarm changes backed by an exact prior owned projection."""
    proof = operation.get('owned_alarm_before')
    return proof is not None and before['reminders'] == proof


class AlarmSummaryMixin:
    def _confirmed_summary_alarm(self, group, day, due_at):
        saved = self.db.execute("""SELECT p.payload,e.snapshot,e.marker FROM operations o
            JOIN events e ON e.id=json_extract(o.result,'$.event_id')
            JOIN proposals p ON p.id=o.proposal_id
            WHERE o.status='applied' AND e.state='active' AND json_extract(o.payload,'$.action')='create'
                AND json_extract(p.payload,'$.local_origin')=? AND json_extract(o.payload,'$.alarm_group')=?
                AND e.calendar_id=?""", (SUMMARY_ORIGIN, group, self.calendar_id)).fetchone()
        if not saved or not owned_summary(saved, saved):
            return None
        snapshot = json.loads(saved['snapshot'])
        if snapshot.get('reminders') != popup(0):
            return None
        alarm = datetime.fromisoformat(snapshot['start']['dateTime'])
        cutoff = _deadline(date.fromisoformat(day), datetime.fromisoformat(due_at) if due_at else None)
        return alarm.isoformat() if alarm.astimezone(UTC) < cutoff.astimezone(UTC) else None

    def queue_alarm_summary(self, current: datetime, *, observed=None) -> list[str]:
        from .core import PREFIX, digest, utcnow
        from .google_calendar import deterministic_event_id
        from .runtime_contract import event_fingerprint

        queued = []
        with self.lock, self.db:
            if not self.db.in_transaction:
                self.db.execute('BEGIN IMMEDIATE')
            existing = self.db.execute("""SELECT o.* FROM operations o
                JOIN proposals p ON p.id=o.proposal_id
                WHERE json_extract(p.payload,'$.local_origin')=?
                AND json_extract(o.payload,'$.action')='create'""", (SUMMARY_ORIGIN,)).fetchall()
            by_group = {json.loads(row['payload'])['alarm_group']: row for row in existing}

            candidates = defaultdict(list)
            support = defaultdict(list)
            rows = self.db.execute("""SELECT o.id,o.payload,e.id AS event_id,e.snapshot
                FROM operations o JOIN events e ON e.id=json_extract(o.result,'$.event_id')
                JOIN proposals p ON p.id=o.proposal_id
                WHERE o.status='applied' AND e.proposal_id=o.proposal_id AND e.state='active'
                    AND p.status='applied' AND COALESCE(json_extract(p.payload,'$.user_rejected'),0)=0
                    AND json_extract(o.payload,'$.alarm_mode')='summary'
                    AND json_extract(o.payload,'$.reviewed_create') IS NULL
                ORDER BY o.id""")
            for row in rows:
                operation = json.loads(row['payload'])
                if operation.get('local_origin') or not operation.get('alarm_group'):
                    continue
                group = operation['alarm_group']
                eid = row['event_id']
                if not eid:
                    continue
                snapshot = observed.get(eid) if observed is not None else json.loads(row['snapshot'])
                if not snapshot or snapshot.get('status') == 'cancelled':
                    continue
                if snapshot.get('summary', '').startswith(('[Librus] [ODWOŁANE] ', '[Szkoła] [ODWOŁANE] ')):
                    continue
                if event_fingerprint(snapshot, self.config.calendar_owner) != event_fingerprint(operation['event'], self.config.calendar_owner):
                    continue
                day = date.fromisoformat(operation['alarm_day'])
                due = datetime.fromisoformat(operation['alarm_due_at']) if operation.get('alarm_due_at') else None
                previous = by_group.get(group)
                if previous and previous['status'] == 'applied':
                    scheduled = datetime.fromisoformat(json.loads(previous['payload'])['alarm_at'])
                    if scheduled.astimezone(UTC) < _deadline(day, due).astimezone(UTC):
                        support[group].append((scheduled, row['id']))
                        continue
                mode, alarm = all_day_alarm(day, current, due_at=due)
                if mode == 'summary':
                    candidates[group].append((alarm, row['id']))
                elif mode == 'no_window':
                    self.db.execute("UPDATE operations SET last_error='no_window' WHERE id=? AND COALESCE(last_error,'')=''",
                                    (row['id'],))

            for group, members in candidates.items():
                previous = by_group.get(group)
                if previous and (previous['status'] != 'pending' or previous['attempts'] or previous['result']):
                    continue
                pid = previous['proposal_id'] if previous else digest([SUMMARY_ORIGIN, self.calendar_id, group])[:32]
                oid = previous['id'] if previous else digest(['operation', pid])[:32]
                marker = PREFIX + oid
                alarm = min(value for value, _ in members)
                end = (alarm.astimezone(UTC) + timedelta(minutes=1)).astimezone(WARSAW)
                event = {'summary': SUMMARY_TITLE, 'description': marker, 'transparency': 'transparent',
                         'start': {'dateTime': alarm.isoformat(), 'timeZone': WARSAW.key},
                         'end': {'dateTime': end.isoformat(), 'timeZone': WARSAW.key}, 'reminders': popup(0)}
                payload = {'planned_event_id': deterministic_event_id(oid), 'alarm_at': alarm.isoformat()}
                self._put_alarm_summary(pid, oid, marker, group, event, members, payload)
                queued.append(oid)

            for group, previous in by_group.items():
                if (not candidates[group] and previous['status'] == 'pending'
                        and not previous['attempts'] and not previous['result']):
                    self.db.execute("UPDATE operations SET status='superseded',updated_at=? WHERE id=?", (utcnow(), previous['id']))
                    self.db.execute("UPDATE proposals SET status='superseded',pending_since=NULL,updated_at=? WHERE id=?",
                                    (utcnow(), previous['proposal_id']))
                if previous['status'] == 'applied':
                    oid = self._queue_alarm_adjustment(previous, group, support[group], current, observed)
                    if oid:
                        queued.append(oid)
        return queued

    def _queue_alarm_adjustment(self, original, group, members, current, observed):
        from .core import digest, utcnow
        from .runtime_contract import event_fingerprint

        initial = json.loads(original['payload'])
        alarm_at = initial['alarm_at']
        if datetime.fromisoformat(alarm_at).astimezone(UTC) <= current.astimezone(UTC):
            return None
        eid = json.loads(original['result'])['event_id']
        owner = self.db.execute("""SELECT e.snapshot,e.marker,e.fingerprint,p.id,p.payload,o.result
            FROM events e JOIN proposals p ON p.id=e.proposal_id
            JOIN operations o ON o.proposal_id=p.id
            WHERE e.id=? AND e.calendar_id=? AND e.state='active' AND o.status='applied'""",
            (eid, self.calendar_id)).fetchone()
        if not owner or not owned_summary(owner, owner):
            return None
        saved = json.loads(owner['snapshot'])
        settings = saved.get('reminders')
        if settings not in (SILENT, popup(0)):
            return None
        enabled = settings == popup(0)
        desired = bool(members)
        change = 'silence' if enabled else 'rearm'
        pid = digest([SUMMARY_ORIGIN, change, owner['id']])[:32]
        pending = self.db.execute('SELECT id,status,attempts,result FROM operations WHERE proposal_id=?', (pid,)).fetchone()
        if enabled == desired:
            if pending and pending['status'] == 'pending' and not pending['attempts'] and not pending['result']:
                self.db.execute("UPDATE operations SET status='superseded',updated_at=? WHERE id=?", (utcnow(), pending['id']))
                self.db.execute("UPDATE proposals SET status='superseded',pending_since=NULL,updated_at=? WHERE id=?", (utcnow(), pid))
            return None
        snapshot = observed.get(eid) if observed is not None else saved
        expected = owner['fingerprint']
        if (not snapshot or snapshot.get('status') == 'cancelled'
                or event_fingerprint(snapshot, self.config.calendar_owner) != expected):
            return None
        if pending and (pending['status'] != 'superseded' or pending['attempts'] or pending['result']):
            return None
        if pending:
            stamp = utcnow()
            self.db.execute("UPDATE operations SET status='pending',updated_at=? WHERE id=?", (stamp, pending['id']))
            self.db.execute("UPDATE proposals SET status='pending',pending_since=?,updated_at=? WHERE id=?", (stamp, stamp, pid))
        oid = digest(['operation', pid])[:32]
        event = dict(initial['event'], reminders=popup(0) if desired else popup())
        payload = {'event_id': eid, 'expected_fingerprint': expected, 'prior_snapshot': snapshot,
                   'prior_fingerprint': expected, 'prior_marker': initial['marker'], 'owned_alarm_before': settings}
        if desired:
            payload.update(alarm_at=alarm_at, alarm_rearmed=True)
        self._put_alarm_summary(pid, oid, initial['marker'], group, event, members, payload)
        return oid

    def _put_alarm_summary(self, pid, oid, marker, group, event, members, payload):
        from .core import utcnow

        stamp = utcnow()
        target = payload.get('event_id')
        action = 'update' if target else 'create'
        proposal = {'id': pid, 'message_id': '', 'event_id': target, 'kind': action,
                    'local_origin': SUMMARY_ORIGIN, 'title': SUMMARY_TITLE}
        operation = {'operation_id': oid, 'proposal_id': pid, 'event_id': target, 'action': action,
                     'message_id': '', 'calendar_id': self.calendar_id, 'marker': marker,
                     'event': event, 'transport_contract': 'google-rest-v1',
                     'local_origin': SUMMARY_ORIGIN, 'alarm_group': group,
                     'alarm_members': sorted(oid for _, oid in members), **payload}
        self.db.execute("INSERT OR IGNORE INTO proposals VALUES (?,?,?,?,?,?,?,?)",
                        (pid, '', '', json.dumps(proposal), 'pending', stamp, stamp, stamp))
        self.db.execute("""INSERT INTO operations(id,proposal_id,payload,status,created_at,updated_at)
            VALUES (?,?,?,'pending',?,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload,updated_at=excluded.updated_at
            WHERE operations.status='pending' AND operations.attempts=0 AND operations.result IS NULL""",
                        (oid, pid, json.dumps(operation, ensure_ascii=False), stamp, stamp))
