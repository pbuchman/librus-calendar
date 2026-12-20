"""PROD is evidence only. Keep the provider's state separate from the app projection."""

import calendar
import json
from collections import Counter
from datetime import date, timedelta

from app.core import digest
from app.evaluation_history import _stamp, _time

from .frozen import load, publish
from .storage import ROOT, local


def freeze_reference(root=ROOT):
    data = json.loads((root / "prod.jsonl").read_text())
    source = load("sources", root)
    for subset in (data["google"], data["reference"]["events"]):
        ids = [e["id"] for e in subset]
        if len(set(ids)) != len(ids) or set(ids) - set(data["ids"]):
            raise ValueError("invalid managed events")
    cutoff = source["data"]["cutoff"]
    if any(
        _stamp(_time(e["updated"])) > cutoff for e in data["google"] if e["updated"]
    ) or any(_stamp(_time(op["at"])) > cutoff for op in data["operations"]):
        raise ValueError("reference moved past cutoff")
    return publish("reference", dict(data, source_id=source["id"]), root)


def resolve(rows, refs):
    result = []
    for sid, sha in refs:
        versions = [r for r in rows if r["sid"] == sid]
        exact = [r for r in versions if r["signature"] == sha]
        if len(exact) == 1:
            row, status = exact[0], "zgodna wersja"
        elif not exact and len(versions) == 1:
            row, status = versions[0], "inna wersja"
        else:
            row, status = None, "niejednoznaczne" if versions else "poza zbiorem"
        result.append(
            dict(status=status, row=row, kind=sid.partition(":")[0], key=digest(sid))
        )
    return result


def compare(data, rows):
    google = {e["id"]: e for e in data["google"]}
    db = {e["id"]: e for e in data["reference"]["events"]}
    events = []
    for key in data["ids"]:
        live, saved = google.get(key), db.get(key)
        if live and saved:
            diff = [
                f for f in ("state", "title", "start", "end") if live[f] != saved[f]
            ]
        else:
            diff = ["brak Google" if not live else "brak bazy"]
        item = saved or {}
        refs = resolve(rows, item.get("sources", []))
        ops = [op for op in data["operations"] if op["id"] == key]
        changes = item.get("changes", [])
        history = []
        for op in ops:
            versions = [
                c
                for c in changes
                if c["at"] == op["at"] and c["action"] == op["action"]
            ]
            history.append(
                dict(op, version=versions[0] if len(versions) == 1 else None)
            )
        fields = {
            k: (live or {}).get(k) or item.get(k) or ""
            for k in ("title", "start", "end", "state")
        }
        events.append(
            dict(
                fields,
                key=digest(key),
                google=live,
                db=saved,
                links=refs,
                complete=bool(refs)
                and all(x["status"] == "zgodna wersja" for x in refs),
                history=history,
                diff=diff,
            )
        )
    return sorted(events, key=lambda e: (e["start"], e["key"]))


def reference_view(pin, query):
    ref = load("reference", expected=load("baseline")["data"]["reference"])
    if ref["data"]["source_id"] != pin["id"]:
        raise ValueError("different source cohort")
    events = compare(ref["data"], pin["data"]["rows"])
    months = sorted({e["start"][:7] for e in events if e["start"]})
    default = local(pin["data"]["cutoff"]).strftime("%Y-%m")
    month = query.get("month") or (
        default if default in months or not months else months[-1]
    )
    first = date.fromisoformat(month + "-01")
    if month not in months and month != default:
        raise ValueError("month")
    selected = next((e for e in events if e["key"] == query.get("event")), None)

    def matches(e):
        flags = {
            "diff": bool(e["diff"]),
            "missing": not e["complete"],
            "exact": e["complete"],
            "many": len(e["links"]) > 1,
            "active": e["state"] == "active",
            "cancelled": e["state"] == "cancelled",
        }
        return (
            flags.get(query.get("filter"), True)
            and query.get("q", "").casefold() in e["title"].casefold()
        )

    results = list(filter(matches, events))
    grid = []
    for d in calendar.Calendar().itermonthdates(first.year, first.month):
        items = []
        for e in results:
            if not e["start"]:
                continue
            begin = local(e["start"]).date()
            end = e["end"]
            last = begin
            if end:
                last = (
                    date.fromisoformat(end) - timedelta(days=1)
                    if len(end) == 10
                    else (local(end) - timedelta(microseconds=1)).date()
                )
            if begin <= d <= max(last, begin):
                items.append(e)
        grid.append((d, items))
    return dict(
        ref=ref,
        events=events,
        results=results,
        selected=selected,
        month=month,
        months=months,
        grid=grid,
        totals=Counter(e["state"] for e in ref["data"]["google"]),
        missing=sum(not e["complete"] for e in events),
        diffs=sum(bool(e["diff"]) for e in events),
        many=sum(len(e["links"]) > 1 for e in events),
        incomplete=sum(g.get("count", 1) for g in ref["data"]["reference"]["gaps"]),
    )
