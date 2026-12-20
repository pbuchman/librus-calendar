"""Offline inspection of the cumulative candidate, the earlier SOL and frozen PROD."""

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, UTC
import calendar
from urllib.parse import urlencode

from .frozen import load, publish
from .reference import resolve
from .results import evaluate, pair_events, action_sources, snapshot, current
from .storage import ROOT, local, WARSAW
from .timeline import verify

GRADES = {
    "regression": "Regresja",
    "problem": "Błąd",
    "decision": "Decyzja rodzica",
    "gap": "Brak dowodów",
    "improved": "Poprawa",
    "equivalent": "Równoważne",
    "extension": "Potwierdzone tylko w SOL",
    "same": "Zgodne",
    "pending": "Do oceny",
}
OUTCOMES = {
    "same": "Zgodne",
    "different": "Zmienione",
    "missing": "Tylko po lewej",
    "extra": "Tylko SOL 7.1",
    "ambiguous": "Niejednoznaczne",
}
FIELDS = {
    "wrong_date": "data",
    "wrong_time": "godzina",
    "wrong_title": "tytuł",
    "wrong_source": "źródła",
    "wrong_version": "wersja źródła",
    "cancellation": "status",
}
SIDES = ("prod", "sol")


def school_start(cutoff):
    day = local(cutoff).date()
    return date(day.year - (day.month < 9), 9, 1)


def last_day(e):
    return (
        date.fromisoformat(e["end"]) - timedelta(days=1)
        if len(e["end"]) == 10
        else (local(e["end"]) - timedelta(microseconds=1)).date()
    )


def calendar_days(e, since=date.min):
    if e["state"] != "active":
        return []
    start = max(since, local(e["start"]).date())
    last = last_day(e)
    return [
        (start + timedelta(days=i)).isoformat() for i in range((last - start).days + 1)
    ]


def span(e):
    if len(e["start"]) == 10:
        first = local(e["start"]).date()
        end = local(e["end"]).date() - timedelta(days=1)
        return first.strftime("%d.%m.%Y") + (
            " – " + end.strftime("%d.%m.%Y") if first != end else ""
        )
    first, last = local(e["start"]), local(e["end"])
    return (
        first.strftime("%d.%m.%Y · %H:%M")
        + " – "
        + last.strftime("%H:%M" if first.date() == last.date() else "%d.%m.%Y · %H:%M")
    )


def school_reference(ref, since):
    # Filter by the calendar date, never by the date of the message or first write.
    google = [e for e in ref["google"] if last_day(e) >= since]
    ids = {e["id"] for e in google}
    if set(ref["ids"]) != {e["id"] for e in ref["google"]} or set(ref["ids"]) != {
        e["id"] for e in ref["reference"]["events"]
    }:
        raise ValueError("incomplete reference")
    return dict(
        ref,
        google=google,
        ids=sorted(ids),
        reference=dict(
            ref["reference"],
            events=[e for e in ref["reference"]["events"] if e["id"] in ids],
        ),
        operations=[
            op
            for op in ref["operations"]
            if op["id"] in ids and local(op["at"]).date() >= since
        ],
    )


def school_period(result, since):
    stats = result["stats"]
    start = max(date.fromisoformat(stats["start"]), since)
    offset = datetime.combine(start, datetime.min.time(), WARSAW).astimezone(UTC)
    end = local(stats["end"]).astimezone(UTC)
    return dict(
        hours=int((end - offset).total_seconds() // 3600) + 1,
        calls=sum(
            h["calls"] for h in result["history"] if local(h["stamp"]).date() >= since
        ),
        versions=sum(local(o["stamp"]).date() >= since for o in result["observations"]),
        active=sum(
            e["state"] == "active" and last_day(e) >= since for e in result["events"]
        ),
    )


def coverage(prod, sol, rows, since=date.min):
    """Compare exact holiday references and covered days without altering one-to-one pairs."""
    sources = {
        (r["sid"], r["signature"]): r["source"]["metadata"]["event_dates"]
        for r in rows
        if (r["source"].get("metadata") or {}).get("event_dates")
    }
    expected = {
        d for dates in sources.values() for d in dates if d >= since.isoformat()
    }
    groups = []
    result = dict(expected=len(expected), groups=groups)
    for side, events in zip(SIDES, (prod, sol)):
        counts = Counter()
        for e in events:
            refs = set(map(tuple, e["sources"]))
            if (
                not refs
                or not refs <= sources.keys()
                or len(e["start"]) != 10
                or e["state"] != "active"
            ):
                continue
            days = set(calendar_days(e, since))
            counts.update(days)
            related = [g for g in groups if g["refs"] & refs]
            group = dict(prod=[], sol=[], refs=refs)
            for other in related:
                groups.remove(other)
                group["refs"] |= other["refs"]
                for key in SIDES:
                    group[key].extend(other[key])
            group[side].append(e)
            groups.append(group)
        result[side] = dict(
            covered=len(counts),
            missing=sorted(expected - counts.keys()),
            extra=sorted(counts.keys() - expected),
            repeated=sorted(d for d, n in counts.items() if n > 1),
        )
    result["groups"] = []
    for group in groups:
        a, b = len(group["prod"]), len(group["sol"])
        if a and b and a != b:
            group["kind"] = "merge" if a > b else "split"
            result["groups"].append(group)
    return result


def check_review(review, pin, keys):
    for check in review.get("checks", []):
        if (
            (check.get("key") and check["key"] not in keys)
            or check["grade"] not in GRADES
            or not check["reason"].strip()
        ):
            raise ValueError("invalid verification")
    if any(review.get(k) != v for k, v in pin.items()) or set(keys) != set(
        review["assessments"]
    ):
        raise ValueError("assessment belongs to another comparison")
    for item in review["assessments"].values():
        if (
            item["grade"] not in GRADES
            or item["grade"] == "pending"
            or not item["reason"].strip()
        ):
            raise ValueError("missing assessment")


def compare(root=ROOT):
    target = root / "stage8"
    run = load("experiment", target)
    cohort = run["data"]["cohort"]
    summary = verify(root, cohort)
    verify(target, cohort)
    bundle = load("baseline", root, cohort)["data"]
    saved = load("result", target / "sol")
    new = saved["data"]
    if (
        new["session"] != load("session", target / "sol")["data"]
        or new["session"]["experiment"] != run["id"]
        or new["session"]["cohort"] != cohort
        or new["stats"]["status"] != "complete"
    ):
        raise ValueError("different experiment")
    old = load("result", root / "sol", run["data"]["previous"])["data"]
    for result in (old, new):
        stats = result["stats"]
        if (
            stats["status"] != "complete"
            or stats["ticks"] != summary["hours"]
            or stats["unknown_calls"]
            or len(result["observations"]) != summary["versions"]
            or len(result["decisions"]) != summary["choices"]
        ):
            raise ValueError("incomplete replay")
    if (
        new["observations"] != old["observations"]
        or [d["key"] for d in new["decisions"]] != [d["key"] for d in old["decisions"]]
        or old["session"]["cohort"] != cohort
        or old["session"]["dataset"] != new["session"]["dataset"]
    ):
        raise ValueError("different cohort")
    ref = load("reference", root, bundle["reference"])["data"]
    rows = load("sources", root, bundle["sources"])["data"]["rows"]
    pin = dict(
        result=saved["id"],
        previous=run["data"]["previous"],
        reference=bundle["reference"],
    )
    since = school_start(bundle["cutoff"])
    pin["since"] = since.isoformat()
    stop = None
    if (target / "first-stop.json").exists():
        interruption = load("first-stop", target)
        stop = interruption["data"]
        if stop["experiment"] != run["id"]:
            raise ValueError("unrelated interruption")
        pin["first_stop"] = interruption["id"]
    after = [e for e in new["events"] if last_day(e) >= since]
    before = [e for e in old["events"] if last_day(e) >= since]
    pairs = evaluate(dict(new, events=after), school_reference(ref, since))
    oldpairs = pair_events(before, after)
    prod = [p["prod"] for p in pairs if p["prod"]]
    kinds = {}
    if (target / "comparison.json").exists():
        audit = load("comparison", target)["data"]
        if (
            audit["pin"] != pin
            or audit["pairs"] != pair_index(pairs)
            or audit["previous_pairs"] != pair_index(oldpairs)
        ):
            raise ValueError("comparison changed")
        kinds = audit["kinds"]
    return dict(
        stop=stop,
        pairs=pairs,
        oldpairs=oldpairs,
        prod=prod,
        old=old,
        new=new,
        rows=rows,
        pin=pin,
        kinds=kinds,
        coverage=coverage(prod, after, rows, since),
    )


def pair_index(pairs):
    return [dict(key=p["key"], outcome=p["outcome"], diff=p["diff"]) for p in pairs]


def simulated_kinds(path, result):
    """Read only the two local simulations. PROD has no reliable type information."""
    from app.evaluation_reference import managed_reference
    from app.evaluation_state import database

    session, run = current(path)
    if result["session"] != session:
        raise ValueError("unexpected simulation")
    with database(run.state_path, "simulation:" + run.run_id, readonly=True) as db:
        events = managed_reference(db, "simulation", result["stats"]["end"])
        if events["events"] != result["events"]:
            raise ValueError("simulation changed")
        return {
            r[0]: dict(kind=r[1] or "unknown", due=r[2])
            for r in db.execute("""
            SELECT e.id,json_extract(p.payload,'$.temporal_kind'),json_extract(p.payload,'$.due_at')
            FROM events e LEFT JOIN proposals p ON e.proposal_id=p.id
            WHERE e.calendar_id='simulation' AND e.state='active'""")
        }


def seal_comparison(root=ROOT):
    data = compare(root)
    target = root / "stage8"
    if (target / "comparison.json").exists():
        return load("comparison", target)["id"]
    if data["stop"]:
        from app.core import digest

        _, run = current(target)
        with run.transaction(readonly=True) as db:
            import json

            expected = data["stop"]["answers"]
            records = [
                json.loads(r[0])
                for r in db.execute(
                    "SELECT result FROM steps WHERE kind='model' AND state='received' ORDER BY instant LIMIT ?",
                    (len(expected),),
                )
            ]
            if (
                not records
                or not records[-1]["reused"]
                or [digest(r["answer"]) for r in records] != expected
            ):
                raise ValueError("changed answer after recovery")
    kinds = dict(
        old=simulated_kinds(root, data["old"]), sol=simulated_kinds(target, data["new"])
    )
    return publish(
        "comparison",
        dict(
            pin=data["pin"],
            kinds=kinds,
            pairs=pair_index(data["pairs"]),
            previous_pairs=pair_index(data["oldpairs"]),
        ),
        target,
    )


def facts(item):
    return {tuple(s) for s in item.get("sources", [])}


def trace(result, refs):
    return [
        dict(a, stamp=h["stamp"])
        for h in result["history"]
        for a in h["actions"]
        if refs.intersection(map(tuple, action_sources(a)))
    ]


def evidence(pair, rows):
    links = {}
    for side in SIDES:
        e = pair[side]
        if e:
            for ref, link in zip(e["sources"], resolve(rows, e["sources"])):
                item = links.setdefault(tuple(ref), dict(link, sides=[]))
                item["sides"].append(side)
    return links


def stages(stats):
    return dict(ready=False, stats=stats)


def progress_view(target):
    stats = snapshot(target)
    if stats["status"] != "absent":
        from app.evaluation_state import database

        _, run = current(target)
        with database(run.state_path, "simulation:" + run.run_id, readonly=True) as db:
            stats["reviews"] = db.execute(
                "SELECT COUNT(*) FROM proposals WHERE status='review'"
            ).fetchone()[0]
    return stages(stats)


MONTHS = "styczeń luty marzec kwiecień maj czerwiec lipiec sierpień wrzesień październik listopad grudzień".split()
DAYS = "pon. wt. śr. czw. pt. sob. niedz.".split()


def month_label(value):
    return MONTHS[int(value[5:7]) - 1] + " " + value[:4]


def calendar_view(pairs, q, default, since=date.min):
    """Expand all occupied dates including months without a start."""
    entries = defaultdict(list)
    mode = q.get("show", "both")
    if mode not in (*SIDES, "both"):
        raise ValueError("invalid calendar mode")
    for p in pairs:
        for side in SIDES:
            e = p[side]
            if not e or mode not in ("both", side):
                continue
            if mode == "both" and side == "sol" and p["outcome"] == "same":
                continue
            for day in calendar_days(e, since):
                entries[day].append((p, side, e))
    months = sorted({d[:7] for d in entries})
    current = q.get("month") or default
    if current not in months:
        current = months[0] if months else default
    year, month = map(int, current.split("-"))
    grid = []
    for d in calendar.Calendar().itermonthdates(year, month):
        items = (
            sorted(entries.get(d.isoformat(), []), key=lambda x: x[2]["start"])
            if d.month == month
            else []
        )
        grid.append((d, items))
    return dict(
        months=months,
        month=current,
        grid=grid,
        mode=mode,
        month_label=month_label,
        days=DAYS,
    )


def case_detail(selected, pairs, new, rows, old):
    links = evidence(selected, rows)
    refs = set(links)
    related = [
        p
        for p in pairs
        if p != selected and any(p[k] and refs & facts(p[k]) for k in SIDES)
    ]
    return dict(
        links=list(links.values()),
        related=related,
        steps=trace(new, refs),
        previous_steps=trace(old, refs),
        choices=[d for d in new["decisions"] if refs & facts(d)],
    )


def annotations(data, review=None):
    pairs = data["pairs"]
    if review:
        check_review(review, data["pin"], [p["key"] for p in pairs])
    for p in pairs:
        p["assessment"] = (
            review["assessments"][p["key"]]
            if review
            else dict(grade="pending", reason="")
        )
    return Counter(p["assessment"]["grade"] for p in pairs)


def view(data, q, review=None):
    grade_counts = annotations(data, review)
    base = q.get("base", "prod")
    if base not in ("prod", "old"):
        raise ValueError("unknown reference")
    prod = base == "prod"
    left = "PROD" if prod else "Pierwszy SOL"
    pairs = data["pairs" if prod else "oldpairs"]
    key = q.get("case")
    selected = next((p for p in pairs if p["key"] == key), None)
    if key and not selected:
        raise ValueError("unknown case")
    detail = (
        case_detail(selected, pairs, data["new"], data["rows"], data["old"])
        if selected
        else None
    )

    def url(**kw):
        params = {
            k: q[k]
            for k in ("tab", "base", "month", "show", "grade", "filter", "q")
            if k in q
        }
        params.update(kw)
        return "?" + urlencode(
            dict(page="stage8", **{k: v for k, v in params.items() if v})
        )

    needle = q.get("q", "").casefold().strip()
    found = [
        p
        for p in pairs
        if (
            not q.get("filter")
            or p["outcome"] == q["filter"]
            or (q["filter"] == "gap" and prod and p["evidence"] != "available")
        )
        and (not prod or not q.get("grade") or p["assessment"]["grade"] == q["grade"])
        and any(p[k] and needle in p[k]["title"].casefold() for k in SIDES)
    ]
    order = list(GRADES)
    if prod:
        found.sort(key=lambda p: order.index(p["assessment"]["grade"]))
    index = {
        side: {p[side]["id"]: p for p in data["pairs"] if p[side]} for side in SIDES
    }
    new = data["new"]
    ops = [h for p in data["pairs"] for h in p["history"]]
    since = school_start(new["stats"]["end"])
    calendars = calendar_view(
        pairs, q, local(new["stats"]["end"]).strftime("%Y-%m"), since
    )
    checks = []
    if review:
        lookup = {(r["key"], r["signature"]): r for r in data["rows"]}
        for check in review.get("checks", []):
            refs = [lookup[tuple(s)] for s in check.get("sources", [])]
            checks.append(dict(check, links=refs))
    types = data.get("kinds", {})
    results = {"old": data["old"], "sol": new}
    periods = {k: school_period(r, since) for k, r in results.items()}
    totals = {
        k: Counter(
            v[e["id"]]["kind"]
            for e in results[k]["events"]
            if e["state"] == "active" and last_day(e) >= since
        )
        for k, v in types.items()
    }
    return dict(
        ready=True,
        stop=data.get("stop"),
        types=types,
        totals=totals,
        since=since,
        periods=periods,
        stats=new["stats"],
        new=new,
        old=data["old"],
        cases=pairs,
        found=found,
        checks=checks,
        decision=review.get("decision", "") if review else "",
        counts=grade_counts,
        grades=GRADES,
        labels=dict(OUTCOMES, missing="Tylko " + left),
        diff_names=FIELDS,
        outcomes=Counter(p["outcome"] for p in pairs),
        left=left,
        is_prod=prod,
        record=selected,
        detail=detail,
        index=index,
        days_off=data["coverage"],
        active=Counter(e["state"] for e in data["prod"]),
        evidence_count=sum(
            bool(p["prod"]) and p["evidence"] == "available" for p in data["pairs"]
        ),
        ops=len(ops),
        complete_ops=sum(h["evidence"] == "available" for h in ops),
        span=span,
        link=url,
        **calendars,
    )


def stage8_view(query, root=ROOT):
    target = root / "stage8"
    if not (target / "sol/session.json").exists():
        return stages(dict(status="absent"))
    if not (target / "sol/result.json").exists():
        return progress_view(target)
    review = (
        load("assessment", target)["data"]
        if (target / "assessment.json").exists()
        else None
    )
    return view(compare(root), query, review)
