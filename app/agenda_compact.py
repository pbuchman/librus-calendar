"""Compact B agenda wire shared by direct planning and Calendar replay."""

from dataclasses import replace
import json
from datetime import datetime, date, UTC
from app import agenda, evaluation_context as ec
from app.runtime_contract import normalize_event
from app.runtime_contract import RuntimeFailure
from app.core import WARSAW

_restore = ec.restore
CALENDAR_WIRE_VERSION = 'agenda-compact-b-v2'
PROJECTION_POSITION = '_projection_position'
SCOPE = (
    "Compact v2 wire scope: agenda contains the full retained entries. "
    "Finished entries outside this scope are absent or represented in optional past_index "
    "by id, title, start, end and source_ids. Catalog and link objects use the layouts below. "
)
# This module is loaded in memory against both application revisions.
LEGEND = (
    "current.sameAction means copy the parent action title and both endpoints "
    "(date or dateTime in Europe/Warsaw). Structured descriptions separate the original "
    "note from generated source, sender, sent, syncWarsaw and private tag. "
    "In flatAgenda only, dotted fields denote paths and [0] a singleton list. "
    + SCOPE
    + 'Compact v2: data is the same inert agenda snapshot. Each {"#n":[values]} is an object: '
    'zip layouts["#n"].fields with values and add its fixed fields. {"#n*":[rows]} applies that layout '
    "to each row in order. Short references are exact within this request. Use IDs only in reference fields.\n"
)


def eligible(entry: dict, instant: datetime, protected: set[str]) -> bool:
    a = entry["action"]
    if (
        entry["id"] in protected
        or entry.get("status") != "applied"
        or len(entry["calendar"]) != 1
        or entry.get("decisions")
        or entry.get("current_decision")
        or not entry.get("links")
        or not all(a.get(k) for k in ("title", "start", "end"))
        or any(
            a.get(k)
            for k in (
                "user_edited",
                "user_approved",
                "user_rejected",
                "alternative_group_id",
                "blocked_by_offer_group",
                "deletion_approved",
                "needs_review",
                "deferred_unknown_operation",
                "expired_without_authority",
            )
        )
    ):
        return False
    event = entry["calendar"][0]
    if (
        event.get("state") != "active"
        or event.get("externally_changed") is not False
        or not event.get("marker")
        or not event.get("current")
        or instant.tzinfo is None
    ):
        return False
    try:
        if a.get("due_at"):
            due = datetime.fromisoformat(a["due_at"])
            if not due.tzinfo or due.astimezone(UTC) > instant.astimezone(UTC):
                return False
        if a.get("all_day"):
            return date.fromisoformat(a["end"]) <= instant.astimezone(WARSAW).date()
        end = datetime.fromisoformat(a["end"])
        return end.tzinfo is not None and end.astimezone(UTC) <= instant.astimezone(UTC)
    except (TypeError, ValueError):
        return False


def split(view, instant, protected):
    sources = {s["id"] for s in view["sources"]} | set(
        view.get("unavailable_source_ids", [])
    )
    members = {
        m["proposal_id"]
        for g in view.get("offer_groups", [])
        for m in g.get("members", [])
    }
    keep, index = [], []
    for e in view["agenda"]:
        ids = [l["source_id"] for l in e["links"]]
        if (
            sources.isdisjoint(ids)
            and e.get("proposal_id") not in members
            and eligible(e, instant, protected)
        ):
            index.append(
                dict(
                    id=e["id"],
                    source_ids=ids,
                    **{k: e["action"][k] for k in ("title", "start", "end")},
                )
            )
        else:
            keep.append(e)
    return dict(view, agenda=keep), index


def pack(
    view: dict, arm: str, instant: datetime, protected: set[str], *, report_budget=False
) -> tuple[str, ec.References]:
    if arm not in ("B", "C"):
        raise ValueError("unknown context variant")
    core, index = split(view, instant, protected)
    # Include excluded strings in collision detection only. They are never aliased
    # or exposed through the core. Choose one layout before adding any index.
    validated = agenda._agenda_wire_snapshot(core)
    short, refs = ec._reference_map(dict(core, _scope_text=agenda._input_json(view)))
    del short["_scope_text"]
    ec._calendar(short, refs)
    record = ec._layout(short)
    if len(short["agenda"]) >= 3 and (flat := ec._flatten(short["agenda"])):
        other = dict(ec._layout(dict(short, agenda=flat)), flatAgenda=True)
        if len(agenda._input_json(other).encode()) + len(ec._FLAT_GUIDE) < len(
            agenda._input_json(record).encode()
        ):
            record = other
    refs.index = set()
    if arm == "B" and index:
        short = ec._substitute(index, refs.alias)
        refs.index = {r["id"] for r in short}
        record["data"]["past_index"] = short
    wire = agenda.agenda_policy(core, compact=True) + LEGEND + agenda._input_json(record)
    size = len(wire.encode())
    error = None
    if size > agenda.MAX_INPUT_BYTES:
        error = agenda.AgendaContextOverflow(size, validated)
    if report_budget:
        from app.incidents import active, emit, observe

        sections = agenda._input_section_bytes(size, record['data'])
        if error is not None:
            error.section_bytes = sections
        if active():
            evidence = agenda._input_budget_evidence(validated, size, sections)
            if error is None:
                observe('planner', 'input_budget', 'fits', 'accepted', **evidence)
            else:
                emit('planner', 'input_budget', 'overflow', 'blocked', **evidence)
    if error is not None:
        raise error
    expected = dict(core, past_index=index) if arm == "B" and index else core
    if agenda._input_json(unpack(wire, refs)) != agenda._input_json(expected):
        raise ValueError("compact context roundtrip")
    return wire, refs


def unpack(wire: str, refs: ec.References) -> dict:
    return ec.expand(wire, refs)


def restore_plan(plan: dict, refs: ec.References) -> dict:
    for item in plan["items"]:
        if refs.index.intersection(item["candidate_action_ids"]) or (
            item["action_id"] in refs.index
            and (
                item["operation"] != "link"
                or not item["sources"]
                or item["candidate_action_ids"]
                or any(
                    item.get(k) is not None
                    for k in (
                        "action",
                        "review_change",
                        "offer_group_id",
                        "new_offer_key",
                        "preference_basis",
                        "day_evidence",
                    )
                )
            )
        ):
            raise RuntimeFailure("planner_projection_reference_invalid")
    allowed = dict(refs.allowed, actions=refs.allowed["actions"] | refs.index)
    return _restore(plan, replace(refs, allowed=allowed))


def protection(snapshot, db):
    """Calculate journal and Calendar protection before masking local state."""
    locked = set()
    for pid, payload, canonical in db.execute(
        """SELECT o.proposal_id,o.payload,json_extract(p.payload,'$.canonical_action_id')
           FROM operations o LEFT JOIN proposals p ON p.id=o.proposal_id
           WHERE o.status IN ('pending','review','unknown','inflight')"""
    ):
        if canonical:
            locked.add(canonical)
        op = json.loads(payload)
        locked.update(
            v for v in (pid, op.get("canonical_action_id"), op.get("event_id")) if v
        )
    for (
        pid,
        plan,
    ) in db.execute("""SELECT p.id,a.payload FROM proposals p JOIN agenda_plans a
       ON a.id=json_extract(p.payload,'$.agenda_plan_id') WHERE p.status IN ('pending','review')"""):
        for item in json.loads(plan)["items"]:
            if item.get("proposal_id") == pid:
                locked.update(item.get("candidate_action_ids", []))
    for row in snapshot["agenda"]:
        action = row["action"]
        for event in row["calendar"]:
            current = event.get("current") or {}
            marker = event.get("marker")
            if (
                not marker
                or not current.get("description", "").endswith(marker)
                or current.get("summary") != action.get("title")
                or any(
                    current.get(k) != normalize_event(action)[k]
                    for k in ("start", "end")
                )
            ):
                locked.add(row["id"])
        if action.get("blocked_by_group_decision") or action.get("preference_decision"):
            locked.add(row["id"])
        locked.update(action.get("candidate_action_ids", []))
    return [
        i
        for i, row in enumerate(snapshot["agenda"])
        if locked.intersection(
            (row["id"], row.get("proposal_id"), row["action"].get("event_id"))
        )
    ]


def local_protected_ids(snapshot, db):
    locked = agenda.protected_ids(snapshot)
    locked.update(snapshot['agenda'][i]['id'] for i in protection(snapshot, db))
    return locked


def pack_projected(snapshot, view, arm, positions, *, report_budget=False):
    entries = view["agenda"]
    original = snapshot["agenda"]
    tagged = any(PROJECTION_POSITION in row for row in original)
    if len(entries) != len(original) or any(
        x.get("status") != y.get("status") or set(x) != set(y)
        or (tagged and (x.get(PROJECTION_POSITION) != i or y.get(PROJECTION_POSITION) != i))
        for i, (x, y) in enumerate(zip(entries, original))
    ) or len({row["id"] for row in entries}) != len(entries):
        raise ValueError("projection order")
    if (any(type(i) is not int or not 0 <= i < len(entries) for i in positions)
            or positions != sorted(set(positions))):
        raise ValueError("projection positions")
    instant = datetime.fromisoformat(snapshot["observation"]["assembled_at"])
    return pack(without_position_tags(view), arm, instant, {entries[i]["id"] for i in positions},
                report_budget=report_budget)


def with_position_tags(view):
    return dict(view, agenda=[{**row, PROJECTION_POSITION: i} for i, row in enumerate(view['agenda'])])


def without_position_tags(view):
    return dict(view, agenda=[{key: value for key, value in row.items() if key != PROJECTION_POSITION}
                              for row in view["agenda"]])


def project_calendar(view, projection, protected):
    tagged = with_position_tags(view)
    projected, restore_private = projection(tagged)
    positions = [i for i, row in enumerate(view['agenda']) if row['id'] in protected]
    prompt, references = pack_projected(tagged, projected, 'B', positions, report_budget=True)
    return without_position_tags(projected), restore_private, prompt, references
