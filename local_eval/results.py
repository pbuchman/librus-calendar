"""Read-only comparison of a sealed SOL result with the frozen reference."""

import calendar
import json
from collections import Counter, defaultdict
from datetime import timedelta
from decimal import Decimal

from app.core import digest
from app.evaluation_compare import _differences, _score, _time, _title, _versions
from app.evaluation_history import _stamp
from app.evaluation_history import _time as parse_time
from app.evaluation_reference import managed_reference
from app.evaluation_report import interventions
from app.evaluation_series import _variant
from app.evaluation_state import database, resume_run

from .baseline import manifest_for, workspace
from .frozen import load, publish
from .reference import resolve
from .storage import ROOT, local
from .timeline import comparison_reference, verify


def evidence(event, seen, at=None):
    if not event:
        return "no_snapshot"
    refs = _versions(event)
    if not refs or any(ref not in seen for ref in refs):
        return "missing_version"
    if at and any(seen[ref] > _stamp(parse_time(at)) for ref in refs):
        return "late"
    return "available"


def pair_events(before, after):
    """Report each real ID once. Require a reciprocal, unique best match."""
    left = {e["id"]: e for e in before}
    right = {e["id"]: e for e in after}
    if len(left) != len(before) or len(right) != len(after):
        raise ValueError("repeated event ID")
    pairs = []

    def record(a, b, ambiguous=False):
        diff = _differences(a, b)
        pairs.append(
            dict(
                prod=a,
                sol=b,
                diff=diff,
                ambiguous=ambiguous,
                key=digest([a and a["id"], b and b["id"]]),
                outcome="ambiguous"
                if ambiguous
                else "extra"
                if not a
                else "missing"
                if not b
                else "different"
                if diff
                else "same",
            )
        )

    while left and right:
        scores = defaultdict(list)
        inverse = defaultdict(list)
        for i, a in left.items():
            for j, b in right.items():
                if a.get("local_origin") != b.get("local_origin"):
                    continue
                score = (_time(a) == _time(b)) if a.get("local_origin") == "alarm_summary" else _score(a, b)
                if score and (_title(a) == _title(b) or _time(a) == _time(b)):
                    scores[i].append((score, j))
                    inverse[j].append((score, i))

        def best(items):
            top = sorted(items, reverse=True)
            return top[0][1] if len(top) == 1 or top[0][0] > top[1][0] else None

        matched = [
            (i, j)
            for i, options in scores.items()
            if (j := best(options)) and best(inverse[j]) == i
        ]
        if not matched:
            break
        for i, j in matched:
            record(left.pop(i), right.pop(j))
    # Retain unmatched same-source alternatives as unresolved, never silently merge.
    for a in left.values():
        record(a, None, any(_score(a, b) for b in right.values()))
    for b in right.values():
        record(None, b, any(_score(a, b) for a in left.values()))
    return sorted(pairs, key=lambda p: ((p["prod"] or p["sol"])["start"], p["key"]))


def current(root=ROOT):
    w = workspace(root)
    if not (w.root / "session.json").exists():
        return None, None
    index = load("session", w.root)["data"]
    if index["cohort"] != load("baseline", root)["id"]:
        raise ValueError("different cohort")
    run = resume_run(w, index["id"])
    if run.read()["dataset"] != index["dataset"]:
        raise ValueError("different input")
    return index, run


def progress(run, hours):
    state = _variant(run, hours)
    with run.transaction(readonly=True) as db:
        completed = db.execute(
            "SELECT COUNT(*) FROM steps WHERE kind='model' AND state='received'"
        ).fetchone()[0]
        for key, status in (
            ("validation_errors", "invalid"),
            ("deferred_hours", "deferred"),
        ):
            state[key] = db.execute(
                "SELECT COUNT(*) FROM steps WHERE kind='hour' AND json_extract(result,'$.status')=?",
                (status,),
            ).fetchone()[0]
        first = [
            json.loads(r[0])
            for r in db.execute(
                "SELECT result FROM steps WHERE kind='model' AND state='received' ORDER BY instant LIMIT 10"
            )
        ]
    state["completed"] = completed
    if len(first) == 10 and all(r.get("usd") for r in first):
        state["first10"] = str(sum(Decimal(r["usd"]) for r in first))
    with database(run.state_path, "simulation:" + run.run_id, readonly=True) as db:
        state["sources"] = db.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
        state["unhandled"] = db.execute(
            "SELECT COUNT(*) FROM sources WHERE status='pending'"
        ).fetchone()[0]
        state["events"] = db.execute(
            "SELECT COUNT(*) FROM events e LEFT JOIN proposals p ON p.id=e.proposal_id "
            "WHERE e.state='active' AND COALESCE(json_extract(p.payload,'$.local_origin'),'')!='alarm_summary'"
        ).fetchone()[0]
    return state


def alarm_evidence(db):
    """Seal the actual virtual writes and alarm outcomes without storing free text."""
    for row in db.execute("""SELECT v.event_id,v.operation_id,v.instant,v.snapshot,o.payload,o.last_error
                             FROM virtual_changes v LEFT JOIN operations o ON o.id=v.operation_id
                             ORDER BY v.rowid"""):
        event = json.loads(row['snapshot'])
        op = json.loads(row['payload'])
        yield dict(event=row['event_id'], operation=row['operation_id'], stamp=row['instant'],
                   reminders=event.get('reminders'), mode=op.get('alarm_mode'),
                   scheduled=op.get('alarm_at'), due=op.get('alarm_due_at'),
                   group=op.get('alarm_group'), members=op.get('alarm_members', []),
                   issue=row['last_error'] if row['last_error'] in ('no_window', 'calendar_zone_unverified') else None)


def validate_forward(data, hours, observations):
    from .baseline import replay_events

    expected, versions = [], []
    for stamp, _, _, _, new in replay_events(data, replay_choices=False):
        expected.append(stamp)
        versions.extend((stamp, v['source']['id'], v['version'], v['fingerprint']) for v in new)
    actual = [(o['stamp'], o['id'], o['version'], o['content_hash']) for o in observations]
    if hours != expected or Counter(versions) != Counter(actual):
        raise ValueError("inconsistent hourly history")


def collect(run, data, stats, *, replay_choices=True):
    if (
        stats["status"] != "complete"
        or stats["ticks"] != stats["hours"]
        or stats["unknown_calls"]
    ):
        raise ValueError("incomplete run")
    with database(run.state_path, "simulation:" + run.run_id, readonly=True) as db:
        evidence = {} if replay_choices else dict(alarms=list(alarm_evidence(db)))
        events = managed_reference(db, "simulation", data["cutoff"])
        if (
            len(events["events"])
            != db.execute("SELECT count(*) FROM events").fetchone()[0]
        ):
            raise ValueError("incomplete simulated calendar")
        plans = {
            row[0]: json.loads(row[1])["items"]
            for row in db.execute(
                "SELECT id,payload FROM agenda_plans WHERE status='applied' ORDER BY created_at"
            )
        }
        proposals = [
            dict(r)
            for r in db.execute("""SELECT id,status,json_extract(payload,'$.title') AS title,
                   json_extract(payload,'$.start') AS start FROM proposals WHERE status IN ('review','pending')
                       AND COALESCE(json_extract(payload,'$.local_origin'),'')!='alarm_summary' ORDER BY created_at,id""")
        ]
    hours = []
    facts = {c["key"]: c for c in data["choices"]} if replay_choices else {}
    predictions = {}
    decisions = []
    history = []
    observations = []
    with run.transaction(readonly=True) as db:
        for row in db.execute(
            "SELECT id,kind,instant,result FROM steps WHERE kind IN ('hour','prediction','choice') ORDER BY rowid"
        ):
            if not replay_choices and row["kind"] != "hour":
                raise ValueError("unexpected historical choice or prediction")
            hours.append(row["instant"])
            body = json.loads(row["result"])
            if row["kind"] == "prediction":
                predictions[row["id"].split(":", 1)[1]] = body
            elif row["kind"] == "choice":
                key = body["evidence"]
                forecast = predictions[key]
                decisions.append(
                    dict(
                        facts[key],
                        status=forecast["status"],
                        recommendation=forecast.get("recommendation"),
                        effect=body["effect"],
                    )
                )
            else:
                for v in body["observations"]:
                    observations.append(dict(v, stamp=row["instant"]))
                if (
                    body["versions"]
                    or body["model_calls"]
                    or body.get("plan_id")
                    or body.get("status") == "deferred"
                ):
                    history.append(
                        dict(
                            stamp=row["instant"],
                            calls=body["model_calls"],
                            status=body["status"],
                            error=body.get("error"),
                            new=body["observations"],
                            actions=plans.get(body.get("plan_id"), []),
                        )
                    )
    if Counter(
        (o["id"], o["version"], o["content_hash"]) for o in observations
    ) != Counter(
        (v["source"]["id"], v["version"], v["fingerprint"]) for v in data["versions"]
    ):
        raise ValueError("missing source versions")
    if not replay_choices:
        validate_forward(data, hours, observations)
    if set(facts) != {d["key"] for d in decisions} or len(facts) != len(decisions):
        raise ValueError("missing choices")
    return dict(
        stats=stats,
        events=events["events"],
        history=history,
        observations=observations,
        decisions=decisions,
        pending=proposals,
        **evidence,
        **interventions(plans.values()),
    )


def seal(root=ROOT):
    index, run = current(root)
    summary = verify(root, index["cohort"])
    data = manifest_for(root, index["cohort"])
    if index["dataset"] != data["dataset_id"]:
        raise ValueError("inconsistent manifest")
    choices = index.get("replay_choices", True)
    if index.get("experiment"):
        experiment = load("experiment", root, index["experiment"])["data"]
        if experiment.get("replay_choices", True) is not choices:
            raise ValueError("wrong replay mode")
    if (root / "sol" / "result.json").exists():
        existing = load("result", root / "sol")
        if existing["data"]["session"] != index:
            raise ValueError("result mismatch")
        if not choices:
            checked = collect(run, data, progress(run, summary["hours"]), replay_choices=False)
            if checked != {k:v for k,v in existing["data"].items() if k != "session"}:
                raise ValueError("sealed history differs")
        return existing["id"]
    stats = progress(run, summary["hours"])
    return publish(
        "result", dict(session=index, **collect(run, data, stats, replay_choices=choices)), root / "sol"
    )


def evaluate(result, reference):
    seen = {}
    for o in result["observations"]:
        seen.setdefault((o["id"], o["content_hash"]), o["stamp"])
    ref = reference["reference"]["events"]
    calendar_by_id = {v["id"]: v for v in reference["google"]}
    prod = [
        dict(
            e,
            **{
                k: calendar_by_id[e["id"]][k]
                for k in ("title", "start", "end", "state")
            },
        )
        for e in ref
    ]
    if set(calendar_by_id) != {p["id"] for p in prod} or len(prod) != len(
        reference["ids"]
    ):
        raise ValueError("incomplete production reference")
    pairs = pair_events(prod, result["events"])
    by_id = {p["prod"]["id"]: p for p in pairs if p["prod"]}
    for p in pairs:
        event = p["prod"] or p["sol"]
        if event.get("local_origin") == "alarm_summary":
            p["local_origin"] = event["local_origin"]
            p["evidence"] = "alarm_summary"
        else:
            p["evidence"] = evidence(event, seen)
        p["history"] = []
    for op in reference["operations"]:
        p = by_id[op["id"]]
        if p.get("local_origin") == "alarm_summary":
            continue
        snapshots = [
            e
            for e in p["prod"]["changes"]
            if e["at"] == op["at"] and e["action"] == op["action"]
        ]
        snap = snapshots[0] if len(snapshots) == 1 else None
        status = evidence(snap, seen, op["at"])
        delay = None
        if status == "available" and p["sol"]:
            dates = [
                parse_time(c["at"])
                for c in p["sol"]["changes"]
                if c["action"] == op["action"] and not _differences(snap, c)
            ]
            if dates:
                delay = int((min(dates) - parse_time(op["at"])).total_seconds())
        p["history"].append(
            dict(at=op["at"], action=op["action"], evidence=status, delay=delay)
        )
    return pairs


def forecast(data, first10):
    """Scale only the remaining scenarios, allowing for the growing calendar."""
    from app.evaluation_profiles import estimate, resolve_profile

    from .baseline import replay_events

    hours = [stamp for stamp, _, fact, _, new in replay_events(data) if new]
    if len(hours) < 10:
        return None
    short = dict(
        data,
        versions=[v for v in data["versions"] if v["visible_at"] <= hours[9]],
        choices=[
            c for c in data["choices"] if _stamp(parse_time(c["stamp"])) <= hours[9]
        ],
    )
    profile = [resolve_profile("A")]
    prefix = estimate(short, profile)
    total = estimate(data, profile)
    return sorted(
        round(float(Decimal(first10) * total[k] / prefix[k]), 2)
        for k in ("low", "high")
    )


def snapshot(root=ROOT):
    index, run = current(root)
    if not run:
        return {"status": "absent"}
    check = verify(root, index["cohort"])
    stats = progress(run, check["hours"])
    if stats.get("first10"):
        stats["forecast"] = forecast(
            manifest_for(root, index["cohort"]), stats["first10"]
        )
    return stats


def action_sources(action):
    return [[v["source_id"], v["source_hash"]] for v in action.get("sources", [])]


def display_view(result, ref, rows, query):
    pairs = evaluate(result, ref)
    for pair in pairs:
        pair["links"] = {
            key: resolve(rows, pair[key]["sources"])
            for key in ("prod", "sol")
            if pair[key]
        }
    selected = next((p for p in pairs if p["key"] == query.get("case")), None)
    outcomes = Counter(p["outcome"] for p in pairs if not p.get("local_origin"))
    timing = Counter(op["evidence"] for p in pairs for op in p["history"])
    status = query.get("filter")
    term = query.get("q", "").strip().casefold()
    found = [
        p
        for p in pairs
        if (
            not status
            or p["outcome"] == status
            or (status == "gap" and p["evidence"] not in ("available", "alarm_summary"))
        )
        and any(term in e["title"].casefold() for e in (p["prod"], p["sol"]) if e)
    ]
    months = sorted({local(e["start"]).strftime("%Y-%m") for e in result["events"]})
    default = local(ref["observed"]).strftime("%Y-%m")
    month = query.get("month") or (
        default if default in months or not months else months[-1]
    )
    if month not in months and month != default:
        raise ValueError("month")
    year, number = map(int, month.split("-"))
    grid = []
    for d in calendar.Calendar().itermonthdates(year, number):
        items = []
        for p in pairs:
            e = p["sol"]
            if (
                e
                and local(e["start"]).date()
                <= d
                <= (
                    local(e["end"]) - timedelta(days=1)
                    if len(e["end"]) == 10
                    else local(e["end"]) - timedelta(microseconds=1)
                ).date()
            ):
                items.append(p)
        grid.append((d, items))
    history = []
    for hour in result["history"]:
        if (
            hour.get("status") == "deferred"
            and history
            and history[-1].get("status") == "deferred"
        ):
            history[-1]["until"] = hour["stamp"]
            history[-1]["hours"] += 1
            continue
        actions = []
        for action in hour["actions"]:
            links = resolve(rows, action_sources(action))
            actions.append(dict(action, links=links))
        inputs = (
            resolve(rows, [(v["id"], v["content_hash"]) for v in hour["new"]])
            if hour.get("error")
            else []
        )
        history.append(
            dict(hour, actions=actions, inputs=inputs, hours=1, until=hour["stamp"])
        )
    choices = [
        dict(d, links=resolve(rows, d.get("sources", []))) for d in result["decisions"]
    ]
    if selected:
        refs = {
            tuple(r)
            for side in ("prod", "sol")
            if selected[side]
            for r in selected[side]["sources"]
        }
        selected["actions"] = [
            dict(stamp=h["stamp"], item=a)
            for h in history
            for a in h["actions"]
            if refs.intersection(map(tuple, action_sources(a)))
        ]
        selected["choices"] = [
            d for d in choices if refs.intersection(map(tuple, d.get("sources", [])))
        ]
    for d in choices:
        refs = set(map(tuple, d.get("sources", [])))
        d["related"] = [
            p
            for p in pairs
            if any(
                refs.intersection(_versions(p[side]))
                for side in ("prod", "sol")
                if p[side]
            )
        ]
    return dict(
        result=result,
        pairs=pairs,
        found=found,
        selected=selected,
        outcomes=outcomes,
        timing=timing,
        exact=sum(p["evidence"] == "available" and bool(p["prod"]) for p in pairs),
        months=months,
        month=month,
        grid=grid,
        hist=history,
        choices=choices,
    )


def baseline_view(pin, query, root=ROOT):
    view = dict(ready=False)
    if (root / "sol" / "result.json").exists():
        sealed = load("result", root / "sol")
        result = sealed["data"]
        if (
            result["session"] != load("session", root / "sol")["data"]
            or result["stats"]["status"] != "complete"
            or result["session"]["dataset"]
            != manifest_for(root, result["session"]["cohort"])["dataset_id"]
        ):
            raise ValueError("result mismatch")
        ref = comparison_reference(root, result["session"]["cohort"])
        view.update(
            ready=True,
            stats=result["stats"],
            result_id=sealed["id"],
            **display_view(result, ref, pin["data"]["rows"], query),
        )
    else:
        view["stats"] = snapshot(root)
    return view
