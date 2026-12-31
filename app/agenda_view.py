"""Read the parent's agenda, evidence and decision targets from a single snapshot."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
import json

from .agenda_incremental import source_version
from .core import (PREPARED_DESCRIPTION, WARSAW, as_datetime, calendar_content_expired,
                   calendar_description, calendar_point, decision_cutoff, digest)
from .runtime_contract import ends_day
from .source_store import source_identity


def _instant(value):
    try:
        return as_datetime(value).astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError):
        return None


def _confirmed(event, owner, operation, conflict, *, expired):
    snap = json.loads(event['snapshot'])
    observed_at = event['updated_at']
    # An unresolved journal can retain its evidence after content expires.
    # Never use it to restore an expired description to the panel.
    expired = expired or snap.get('_content_pruned')
    if conflict:
        snap, _, observed_at = conflict
    elif operation and operation['status'] != 'applied' and operation['reviewed_create']:
        # The registry can hold the attempted baseline for a verified create.
        review = json.loads(operation['reviewed_create'])
        observed = review.get('result', {}).get('snapshot') or {}
        if observed.get('id') == event['id']:
            snap = observed
    content = calendar_description(snap, event['marker'], (operation or {}).get('prepared'), expired=expired)
    start = calendar_point(snap, 'start')
    # A pending correction must never lend its proposed deadline to an older entry.
    due = owner.get('due_at') if owner.get('start') == start else None
    end = calendar_point(snap, 'end')
    return dict(title=snap.get('summary') or snap.get('title') or 'Wpis w kalendarzu',
                start=start, end=end, default_duration=bool(owner.get("default_duration") and end == owner.get("end")),
                all_day=len(str(start)) == 10, due_at=due,
                temporal_kind=owner.get('temporal_kind'), observed_at=observed_at,
                state=event['state'], event_id=event['id'], description=content.text, calendar_note=content.note,
                description_policy=content.policy,
                description_blocked=bool(conflict and operation and content.policy == 'preserve'),
                reminders=snap.get('reminders'),
                alarm_issue=(operation or {}).get('last_error') if (operation or {}).get('status') == 'applied' else None)


def _timing(entry, at):
    due = _instant(entry.get('due_at'))
    start = due or _instant(entry.get('start'))
    if not start:
        return dict(day=None, instant=None, ongoing=False, past=False, date_only=False)
    local = start.astimezone(WARSAW)
    date_only = bool(entry.get('all_day') and not due)
    end = _instant(entry.get('end'))
    if date_only and not end:
        end = (local + timedelta(days=1)).astimezone(timezone.utc)
    # End-of-day midnight is an exclusive boundary on the following date.
    # Ordinary exact times remain visible at the stated instant.
    day = local.date().isoformat()
    past = at >= end if end and not due else at > start
    if due and entry.get('all_day') and entry.get('start'):
        task_day = _instant(entry['start'])
        if task_day and ends_day(task_day.astimezone(WARSAW).date(), local):
            day, past = entry['start'], at >= due
    return dict(day=day, instant=start, date_only=date_only,
                ongoing=bool(not due and start <= at and not past), past=past)


def _sources(db):
    observed = defaultdict(list)
    for row in db.execute("SELECT subject,kind,stamp FROM activity_facts WHERE kind IN ('new','changed') "
                          "ORDER BY stamp,rowid"):
        observed[row['subject']].append((row['kind'], row['stamp']))
    sources = {}
    for row in db.execute('SELECT * FROM sources ORDER BY id'):
        data = json.loads(row['payload'])
        data.update({k: row[k] for k in ('id', 'kind', 'upstream_id', 'content_hash', 'published_at',
                                         'updated_at', 'analyzed_at', 'status', 'outcome', 'reason')})
        data['deleted'] = bool(row['deleted'])
        data['version'] = digest(source_version(data))
        data['retained'] = row['status'] == 'retained' or bool((data.get('metadata') or {}).get('retained'))
        data['attachment_count'] = (data.get('metadata') or {}).get('attachment_count') or 0
        changes = observed[row['id']]
        data['observed'] = changes[-1][0] if changes else None
        data['first_seen'] = changes[0][1] if changes and changes[0][0] == 'new' else row['content_since']
        sources[row['id']] = data
    by_message = {}
    for row in db.execute('SELECT id,payload,status,sent_at,discovered_at FROM messages ORDER BY id'):
        mid = row['id']
        if mid in sources and sources[mid]['kind'] != 'message':
            by_message[mid] = mid
            continue
        sid = source_identity('message', mid)
        by_message[mid] = sid
        if sid not in sources:  # Discovered, still waiting for a successful body fetch.
            snippet = json.loads(row['payload'])
            sources[sid] = dict(id=sid, kind='message', upstream_id=mid, title=snippet.get('subject'),
                                sender=snippet.get('sender'), published_at=row['sent_at'], text='',
                                status=row['status'], attachment_count=0, metadata={}, deleted=False,
                                retained=row['status'] == 'retained', first_seen=row['discovered_at'],
                                observed=None, version=None, content_hash=None)
        else:
            # Sent dates and the mirror's fetch date have different clocks.
            # A retained message must not reappear through a newer mirror.
            if row['status'] == 'retained':
                sources[sid].update(retained=True, status='retained')
            if row['discovered_at']:
                sources[sid]['first_seen'] = row['discovered_at']
            # A failed retry only updates messages. The mirrored row may
            # still say pending or analyzed from the last successful fetch.
            if row['status'] in ('fetch_failed', 'analysis_failed') and not sources[sid]['retained']:
                sources[sid]['status'] = row['status']
    for source in sources.values():
        if source['retained'] or source['deleted']:
            source.update(text='', title='', sender='', reason=None)
        source['date'] = source.get('published_at') or source['first_seen']
        source['date_label'] = ('Opublikowano' if source.get('published_at') else
                                'Zarejestrowano' if source['first_seen'] else 'Brak daty publikacji')
        source['action_ids'] = []
    return sources, by_message


def _source_order(source):
    instant = _instant(source['date'])
    return (not instant, -instant.timestamp() if instant else 0, source['id'])


def _revision_links(item, by_message):
    refs = {ref['source_id']: dict(ref, relation='supports') for ref in item.get('agenda_sources') or ()}
    sid = item.get('source_id') or by_message.get(item['message_id'])
    if sid:
        refs[sid] = dict(source_hash=item.get('source_hash') or item['message_hash'],
                         source_quote=item.get('source_quote'), relation='origin')
    return refs


def _links(db, proposals, owners, by_message):
    links = defaultdict(dict)
    for row in db.execute('SELECT * FROM action_sources ORDER BY action_id, source_id'):
        links[row['action_id']][row['source_id']] = dict(row)
    for pid, item in proposals.items():
        aid = owners[pid]
        for sid, ref in _revision_links(item, by_message).items():
            links[aid].setdefault(sid, ref)
    for row in db.execute("SELECT subject,related,version FROM activity_facts WHERE kind='supports' ORDER BY stamp,rowid"):
        link = links[row['related']].setdefault(row['subject'], dict(relation='supports'))
        link['version'] = row['version']
    return links


def _evidence(item, links, sources):
    versions = {v['source_id']: digest(v) for v in item.get('agenda_source_versions') or ()}
    refs = {r['source_id']: r.get('source_hash') for r in item.get('agenda_sources') or ()}
    materials = []
    for sid, link in links.items():
        source = sources.get(sid)
        if not source:
            materials.append(dict(id=sid, kind='missing', title='Niedostępny materiał', version_matches=False,
                                  text='', quote='', missing=True))
            continue
        expected = versions.get(sid) or link.get('version')
        matches = (expected == source['version'] if expected else
                   refs.get(sid, link.get('source_hash')) == source['content_hash'])
        matches = bool(matches and not source['deleted'] and not source['retained'])
        quote = (link.get('source_quote') or '').strip()
        if not quote and (sid == item.get('source_id') or len(links) == 1):
            quote = (item.get('source_quote') or '').strip()
        if source['retained'] or source['deleted']:
            quote = ''
        materials.append(dict(id=sid, kind=source['kind'], title=source.get('title'),
                              published_at=source.get('published_at'), date=source['date'],
                              date_label=source['date_label'], retained=source['retained'], deleted=source['deleted'],
                              version_matches=matches, text=source.get('text') if matches else '',
                              quote=quote, quote_current=matches and link.get('source_hash') == source['content_hash'],
                              relation=link.get('relation')))
    return materials


def _decision(value):
    data = value.get('proposal') or value
    for flag, name in (('user_rejected', 'ignore'), ('deletion_approved', 'confirm_cancel'),
                       ('user_edited', 'edit'), ('user_approved', 'approve')):
        if data.get(flag) is True:
            return name
    if value.get('action') or value.get('decision'):
        return value.get('decision') or value.get('action')
    return None


def _delivery(item, current, operation, group, paused, missing):
    if missing:
        return 'missing'
    if operation:
        if operation['status'] in ('unknown', 'inflight'):
            return 'unknown'
        if operation['status'] == 'review' and item.get('status') == 'review':
            return 'conflict'
        if operation['status'] == 'pending' and operation['last_error']:
            return 'error'
    if group and group['status'] == 'open':
        if item.get('status') in ('ignored', 'superseded', 'rejected'):
            return 'ignored'
        return 'missing' if group['stale'] else 'offer'
    if item.get('status') == 'review':
        return 'review'
    if item.get('status') == 'pending':
        return 'paused' if paused else 'pending'
    if current:
        return 'cancelled' if current['state'] == 'cancelled' else 'confirmed'
    if item.get('status') in ('ignored', 'superseded', 'rejected'):
        return 'ignored'
    return 'unconfirmed'


def _card(kind, key, aids, **data):
    return dict(type=kind, id=key, action_ids=aids, anchor='decision-' + kind + '-' + digest(key)[:24], **data)


def _priority(decisions):
    # min keeps the first card on ties, preserving the existing review queue.
    card = min(decisions, key=lambda entry: entry['cutoff'], default=None)
    if card is None:
        return None
    cutoff = card['cutoff'].astimezone(WARSAW)
    timing = card['timing']
    start = _instant(timing.get('start'))
    start_day = start.astimezone(WARSAW).date() if start else cutoff.date()
    end_of_day = timing.get('all_day') and ends_day(start_day, cutoff)
    day = start_day if end_of_day else cutoff.date()
    return dict(card, deadline=cutoff.isoformat(), deadline_day=day.isoformat(), end_of_day=end_of_day)


def decision_target(view: dict, action_id: str, page_size: int) -> tuple[int, str] | None:
    index = view['positions'].get(action_id)
    if index is None:
        return None
    return index // page_size * page_size, view['decisions'][index]['anchor']


def case_detail(view: dict, action_id: str) -> dict:
    return view['by_action'][action_id]


def read_agenda(store, *, at: datetime) -> dict:
    if at.tzinfo is None:
        raise ValueError('Use an absolute reference time.')
    with store.lock, store._group_snapshot():
        point = at.astimezone(timezone.utc)
        return _project(store, point)


def _project(store, at):
    from .reminder_schedule import owned_summary

    db = store.db
    sources, by_message = _sources(db)
    groups = store.list_proposal_groups(current=at)
    membership = {m['id']: group for group in groups for m in group['members']}
    paused = store._setting('writes_paused', 'true') == 'true'
    canonical = {r['id']: dict(r) for r in db.execute('SELECT * FROM canonical_actions ORDER BY id')}
    current_ids = {aid: row['proposal_id'] for aid, row in canonical.items()}
    owners = {pid: aid for aid, pid in current_ids.items()}
    proposals = {}
    revisions = defaultdict(list)
    summaries = {}
    for row in db.execute('SELECT * FROM proposals ORDER BY created_at,id'):
        if owned_summary(row):
            pid = row['id']
            summaries[pid] = row
            current_ids.pop(owners.pop(pid, pid), None)
            continue
        item = dict(store._proposal(row), message_hash=row['source_hash'],
                    created_at=row['created_at'], updated_at=row['updated_at'])
        pid = row['id']
        aid = owners.setdefault(pid, item.get('canonical_action_id') or pid)
        current_ids.setdefault(aid, pid)
        proposals[pid] = item
        revisions[aid].append(item)
    operations = {r['proposal_id']: dict(r) for r in db.execute(
        "SELECT proposal_id,status,last_error,json_extract(payload,'$.reviewed_create') AS reviewed_create, "
        "json_extract(payload,'$.preserve_description') AS preserve_description, "
        f"{PREPARED_DESCRIPTION} AS prepared FROM operations")}
    reasons = {}
    for row in db.execute("SELECT payload FROM agenda_plans WHERE status='applied' ORDER BY created_at,rowid"):
        for entry in json.loads(row['payload']).get('items', []):
            if entry.get('proposal_id') and entry.get('reason') and entry.get('operation') not in ('ignore', 'link'):
                reasons[entry['proposal_id']] = entry['reason']
    choices = {r['action_id']: _decision(json.loads(r['payload']))
               for r in db.execute('SELECT action_id,payload FROM canonical_decisions')}
    intents = {r['id']: _decision(json.loads(r['payload'])) for r in db.execute('SELECT id,payload FROM decision_intents')}
    links = _links(db, proposals, owners, by_message)
    events, events_by_id = {}, {}
    targets = defaultdict(list)
    for aid, pid in current_ids.items():
        item = proposals.get(pid) or {}
        if item.get('event_id') and item['status'] in ('pending', 'review'):
            targets[item['event_id']].append(aid)
    for row in db.execute('SELECT * FROM events ORDER BY id'):
        pid = row['proposal_id']
        if owned_summary(summaries.get(pid), row):
            continue
        aid = owners.get(pid, pid)
        # Old standalone changes may have their own proposal ID and an exact
        # event reference. Attach an unambiguous open change to that entry.
        candidates = targets[row['id']]
        if len(candidates) == 1 and candidates[0] != aid:
            new = candidates[0]
            links[new] = {**links[aid], **links[new]}
            revisions[new] = revisions[aid] + revisions[new]
            if current_ids.get(aid) == pid and proposals.get(pid, {}).get('status') not in ('pending', 'review'):
                current_ids.pop(aid)
            aid = new
        if aid in events:
            # A second independently owned inventory entry must remain visible.
            aid = 'inventory-' + digest(row['id'])[:32]
        current_ids.setdefault(aid, pid)
        events[aid] = events_by_id[row['id']] = row
        sid = by_message.get(row['message_id'])
        if sid:
            links[aid].setdefault(sid, dict(relation='origin'))

    upcoming, past, undated, issues = [], [], [], []
    by_action = {}
    for aid, pid in current_ids.items():
        active = proposals.get(pid)
        event = events.get(aid)
        conflict = current = None
        row = canonical.get(aid, {})
        item = active or dict(json.loads(row.get('payload', '{}')), status=row.get('status'))
        group = membership.get(pid)
        operation = operations.get(pid)
        if active and item['status'] == 'review' and operation and operation['status'] == 'review':
            # The registry still holds the last accepted baseline. A manual
            # edit is observed on the correction, not necessarily its owner.
            try:
                conflict = store._reviewed_conflict(item)
            except ValueError:
                conflict = None  # Unverified evidence cannot replace the baseline or be approved.
            if conflict:
                event = events_by_id[item['event_id']]
        if event:
            owner = proposals.get(event['proposal_id'], {})
            expired = calendar_content_expired(event, owner, sources.get)
            current = _confirmed(event, owner, operations.get(event['proposal_id']), conflict, expired=expired)
            # Restoring the source cannot widen an approved time adjustment
            # or a frozen pre-upgrade retry. A fresh review uses live scope.
            if (item['status'] == 'pending' and item.get('kind') == 'update'
                    and (item.get('description_policy') == 'preserve'
                         or (operation and operation['preserve_description']))):
                current['description_policy'] = 'preserve'
        missing = not active and item['status'] in ('pending', 'review')
        delivery = _delivery(item, current, operation, group, paused, missing)
        # A correction has its own proposal ID. Follow its exact predecessor
        # until the writer can establish the outcome of that operation.
        deferred = item.get('deferred_unknown_operation')
        if deferred and store.write_needs_reconciliation(deferred):
            delivery = 'unknown'
        materials = _evidence(item, links[aid], sources)
        for src in materials:
            if src['id'] in sources:
                sources[src['id']]['action_ids'].append(aid)
        proposed = item if item['status'] in ('pending', 'review') and not missing else None
        display = current or proposed or item
        timing = _timing(display, at)
        computed_end = display.get('end')
        if current is None and item.get('default_duration'):
            computed_end = None
        changes = [k for k in ('title', 'start', 'end', 'due_at', 'all_day')
                   if current and proposed and proposed.get(k) != current.get(k)]
        proposed_day = _timing(proposed, at)['day'] if changes else None
        decision = choices.get(aid) or intents.get(pid) or _decision(item)
        if group and group['status'] == 'rejected':
            decision = 'reject_group'
        elif group and group['status'] == 'selected':
            if group['selected_proposal_id'] != pid:
                decision = 'not_selected'
            elif decision in (None, 'approve'):
                # Selection sets user_approved. Later edits or a rejection
                # concern this one option and take precedence over selection.
                decision = 'select'
        case = dict(id=aid, proposal_id=pid, event_id=current['event_id'] if current else None,
                    title=display.get('title') or item.get('title') or 'Termin do ustalenia',
                    start=display.get('start'), end=computed_end, due_at=display.get('due_at'),
                    all_day=display.get('all_day'), kind=item.get('kind'), current=current, proposed=proposed,
                    delivery=delivery, changes=changes, proposed_day=proposed_day, decision=decision, sources=materials,
                    evidence=[src['quote'] for src in materials if src.get('quote')],
                    reason=reasons.get(pid) or item.get('review_reason'), status=item['status'],
                    group_id=group['id'] if group else None,
                    optional=item.get('optional'), confidence=item.get('confidence'),
                    automatic=bool(item.get('agenda_plan_id') and not _decision(item)
                                   and item['status'] in ('pending', 'applied')),
                    history=[dict(id=p['id'], title=p.get('title'), start=p.get('start'), end=None if p.get('default_duration') else p.get('end'),
                                  status=p['status'], decision=intents.get(p['id']) or _decision(p),
                                  reason=reasons.get(p['id']),
                                  sources=_evidence(p, _revision_links(p, by_message), sources))
                             for p in revisions[aid] if p['id'] != pid],
                    **timing)
        by_action[aid] = case
        if missing:
            issues.append(case)
        if delivery in ('cancelled', 'ignored') or timing['past']:
            past.append(case)
        elif not timing['instant']:
            undated.append(case)
        else:
            upcoming.append(case)

    decisions = []
    for group in groups:
        if group['status'] != 'open':
            continue
        aids = [owners[m['id']] for m in group['members'] if m['id'] in owners]
        if group['stale'] or len(aids) < 2:
            for aid in aids:
                issues.append(by_action[aid])
            continue
        eligible = [member for member in group['members'] if member['id'] in owners and member['eligible']]
        expired = [member for member in group['members'] if member['ineligible_reason'] == 'past']
        for member in expired:
            if member['id'] in owners:
                by_action[owners[member['id']]]['offer_expired'] = 'option' if eligible else 'group'
        if eligible:
            cutoffs = [(decision_cutoff(member), member) for member in eligible]
            cutoff, option = min(cutoffs, key=lambda entry: entry[0])
            decisions.append(_card('group', group['id'], [owners[m['id']] for m in eligible],
                                   group=dict(group, members=eligible), created_at=group['created_at'],
                                   cutoff=cutoff, timing=option, previous_options_expired=bool(expired),
                                   later_option=any(value > cutoff for value, _ in cutoffs)))
    for aid, case in by_action.items():
        pid = case['proposal_id']
        item = proposals.get(pid)
        if not item or item['status'] != 'review':
            continue
        group = membership.get(pid)
        if group and (group['status'] != 'selected' or group['selected_proposal_id'] != pid):
            continue
        review = store.review_snapshot(pid)
        if not review or review.get('_stale') or case['delivery'] == 'unknown':
            if case['delivery'] != 'unknown':
                case['delivery'] = 'missing'
            issues.append(case)
            continue
        timing = review
        if item.get('kind') == 'cancel':
            target = case['current'] or {}
            timing = target if (target.get('event_id') == item.get('event_id')
                                and target.get('state') == 'active') else {}
        cutoff = decision_cutoff(timing)
        if cutoff is None or at >= cutoff:
            if not _instant(timing.get('due_at') or timing.get('start')):
                issues.append(case)
            continue
        decisions.append(_card('proposal', pid, [aid], proposal=review, case=case, created_at=item['created_at'],
                               cutoff=cutoff, timing=timing, selected_for_offer=bool(group)))
    decisions.sort(key=lambda c: c['id'])
    decisions.sort(key=lambda c: _instant(c['created_at']) or at, reverse=True)
    positions = {aid: index for index, card in enumerate(decisions) for aid in card['action_ids']}
    upcoming.sort(key=lambda c: (not c['ongoing'], c['day'], not c['date_only'], c['instant'], c['id']))
    past.sort(key=lambda c: (c['instant'] or datetime.min.replace(tzinfo=timezone.utc), c['id']), reverse=True)
    undated.sort(key=lambda c: c['id'])
    ordered = sorted(sources.values(), key=_source_order)
    return dict(today=at.astimezone(WARSAW).date().isoformat(), upcoming=upcoming, past=past, undated=undated, issues=issues,
                decisions=decisions, priority=_priority(decisions), positions=positions, by_action=by_action,
                by_source={s['id']: s['action_ids'] for s in ordered}, by_message=by_message,
                by_event={case['event_id']: case['id'] for case in by_action.values() if case['event_id']},
                by_proposal=owners, sources=ordered, source_by_id=sources, groups=groups,
                messages=[s for s in ordered if s['kind'] == 'message'])
