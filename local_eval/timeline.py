"""Chronological preview. No application store, provider, credentials or calendar writes."""

from datetime import date, datetime, time, timedelta

from app.core import WARSAW, digest
from app.evaluation_choices import CUTOFF
from app.evaluation_history import _stamp, _time
from app.evaluation_state import hour_ticks

from .frozen import load, publish
from .storage import ROOT, local, records


def midnight(day):
    return datetime.combine(day, time.min, WARSAW)


def decision_state(fact, known):
    if not fact["verified"]:
        return "brak rewizji"
    if not fact.get("sources") or any(sid not in known for sid, h in fact["sources"]):
        return "brak źródła"
    if any(known[sid] != h for sid, h in fact["sources"]):
        return "inna wersja"
    return "zgodne źródła"


def steps(left, right, versions, choices, *, include_cutoff=False):
    """Report new material once, at the first whole hour. A tie puts the decision first."""
    schedule = [(_stamp(t), "hour", "", None) for t in hour_ticks(left, right)]
    start, stop = _stamp(left), _stamp(right)

    def inside(t):
        return start <= t < stop or (include_cutoff and t == stop)

    for fact in choices:
        stamp = _stamp(_time(fact["stamp"]))
        if inside(stamp):
            schedule.append((stamp, "choice", fact["key"], fact))
    if include_cutoff:
        schedule.append((stop, "stop", "", None))
    stream = iter(
        sorted(
            (v for v in versions if inside(v["visible_at"])),
            key=lambda v: v["visible_at"],
        )
    )
    next_row = next(stream, None)
    result = []
    for stamp, kind, key, fact in sorted(schedule):
        new = []
        if kind != "choice":
            while next_row and next_row["visible_at"] <= stamp:
                new.append(next_row)
                next_row = next(stream, None)
        result.append(
            dict(
                stamp=stamp,
                kind=kind,
                time=local(stamp),
                choice=fact,
                new=new,
                index=len(result),
            )
        )
    return result


def freeze(root=ROOT):
    source = load("sources", root)
    ref = load("reference", root)
    data = source["data"]
    if ref["data"]["source_id"] != source["id"]:
        raise ValueError("wrong cohort")
    raw = list(records(root / "choices.jsonl"))
    if (
        not raw
        or raw[0]["record"] != "header"
        or raw[-1]["record"] != "end"
        or any(raw[0]["learner"][k] != data["learner"][k] for k in ("id", "class_id"))
        or _stamp(_time(raw[0]["observed"])) < data["cutoff"]
    ):
        raise ValueError("incomplete decision export")
    facts = []
    for item in raw[1:-1]:
        fact = item["fact"]
        t = _time(fact["stamp"])
        if item["record"] != "decision" or fact["actor"] != "human":
            raise ValueError("unexpected decision")
        if t >= CUTOFF and _stamp(t) <= data["cutoff"]:
            facts.append(fact)
    if len({f["key"] for f in facts}) != len(facts):
        raise ValueError("repeated decision")
    facts.sort(key=lambda f: (_stamp(_time(f["stamp"])), f["key"]))
    versions = []
    gaps = list(data["stats"]["gaps"])
    for row in data["rows"]:
        src = row["source"]
        versions.append(
            dict(
                source=src,
                version=row["version"],
                visible_at=row["visible"],
                observed_at=row["observed"],
                precision=row["precision"],
                fingerprint=row["signature"],
            )
        )
        for missing, reason in [
            (not src["published_at"], "unknown_publication"),
            (not src["text"] and not src["deleted"], "empty_body"),
        ]:
            if missing:
                gaps.append(dict(source_id=src["id"], kind=src["kind"], reason=reason))
    first = min(local(v["visible_at"]).date() for v in versions)
    manifest = dict(
        format="local-1",
        start=first.isoformat(),
        cutoff=data["cutoff"],
        timezone="Europe/Warsaw",
        learner=data["learner"],
        source_id=source["id"],
        versions=versions,
        gaps=gaps,
        choices=facts,
        choice_id=digest(facts),
    )
    key = publish("inputs", manifest, root)
    return publish(
        "baseline",
        dict(
            inputs=key,
            sources=source["id"],
            reference=ref["id"],
            cutoff=data["cutoff"],
            format=1,
        ),
        root,
    )


def comparison_inputs(root=ROOT, expected=None):
    """Only these inputs may enter a replay. The PROD projection is checked separately."""
    pin = load("baseline", root, expected)
    bundle = pin["data"]
    source = load("sources", root, bundle["sources"])
    data = load("inputs", root, bundle["inputs"])["data"]
    if data["source_id"] != source["id"] or data["cutoff"] != bundle["cutoff"]:
        raise ValueError("different source cutoff")
    return data


def comparison_reference(root=ROOT, expected=None):
    pin = load("baseline", root, expected)
    ref = load("reference", root, pin["data"]["reference"])["data"]
    if ref["source_id"] != pin["data"]["sources"]:
        raise ValueError("different source cohort")
    return ref


def schedule_for(data, q):
    stop = local(data["cutoff"])
    first = date.fromisoformat(data["start"])
    if q.get("range") == "60":
        begin = max(first, stop.date() - timedelta(days=60))
        end = stop.date()
    else:
        begin = date.fromisoformat(q.get("from") or data["start"])
        end = date.fromisoformat(q["until"]) if q.get("until") else None
    if not first <= begin <= stop.date() or (end and not begin < end <= stop.date()):
        raise ValueError("outside snapshot")
    left, right = midnight(begin), midnight(end) if end else stop
    return (
        left,
        right,
        steps(
            left, right, data["versions"], data["choices"], include_cutoff=end is None
        ),
    )


def inspect_steps(data, left, schedule):
    known = {}
    prior = {
        v["source"]["id"]: v for v in data["versions"] if v["visible_at"] < _stamp(left)
    }
    for step in schedule:
        for v in step["new"]:
            sid = v["source"]["id"]
            if v["source"]["deleted"]:
                known.pop(sid, None)
            else:
                known[sid] = v["fingerprint"]
        if step["choice"]:
            step["status"] = decision_state(step["choice"], known)
        step["count"] = len(known)
    return prior


def verify(root=ROOT, expected=None):
    pin = load("baseline", root, expected)
    data = comparison_inputs(root, pin["id"])
    ref = comparison_reference(root, pin["id"])
    left, right, seq = schedule_for(data, {})
    inspect_steps(data, left, seq)
    if [v for step in seq for v in step["new"]] != data["versions"]:
        raise ValueError("timeline failed to account for every version")
    if [s["choice"] for s in seq if s["choice"]] != data["choices"]:
        raise ValueError("incomplete choices")
    return dict(
        baseline=pin["id"],
        input_id=pin["data"]["inputs"],
        cutoff=data["cutoff"],
        versions=len(data["versions"]),
        hours=sum(s["kind"] == "hour" for s in seq),
        choices=len(data["choices"]),
        matched_sources=sum(s.get("status") == "zgodne źródła" for s in seq),
        managed=len(ref["ids"]),
        pending=len(seq[-1]["new"]),
    )


def timeline_view(pin, q):
    from .reference import compare, resolve

    bundle = load("baseline")
    data = comparison_inputs(expected=bundle["id"])
    if data["source_id"] != pin["id"]:
        raise ValueError("wrong sources")
    left, right, seq = schedule_for(data, q)
    prior = inspect_steps(data, left, seq)
    reference = comparison_reference(expected=bundle["id"])
    events = compare(reference, pin["data"]["rows"])
    prod = sorted(
        [
            dict(at=_stamp(_time(op["at"])), action=op["action"], event=e)
            for e in events
            for op in e["history"]
            if _stamp(left) <= _stamp(_time(op["at"])) < _stamp(right)
        ],
        key=lambda op: op["at"],
    )
    control = {
        "page": "timeline",
        "from": str(left.date()),
        "until": str(right.date()) if _stamp(right) != data["cutoff"] else "",
    }
    from urllib.parse import urlencode

    def link(i):
        return "?" + urlencode(dict(control, step=i))

    marks = [s for s in seq if s["choice"] or s["new"]]
    if q.get("on"):
        day = date.fromisoformat(q["on"])
        i = next((s["index"] for s in seq if s["time"].date() == day), -1)
    else:
        i = int(q.get("step", len(seq) - 1))
    if not 0 <= i < len(seq):
        raise ValueError("outside range")
    selected = seq[i]
    known = {v["source"]["id"]: v for step in seq[: i + 1] for v in step["new"]}
    facts = [s for s in seq if s["choice"]]
    for s in facts:
        f = s["choice"]
        s["links"] = resolve(pin["data"]["rows"], f.get("sources", []))
        s["related"] = [
            e
            for e in events
            if e["db"]
            and any(ref in f.get("sources", []) for ref in e["db"]["sources"])
        ]
    days = sorted({local(v["visible_at"]).date() for s in seq for v in s["new"]})
    prev = next((s for s in reversed(marks) if s["index"] < i), None)
    following = next((s for s in marks if s["index"] > i), None)
    last_hour = next((s for s in reversed(seq[: i + 1]) if s["kind"] == "hour"), None)
    return dict(
        bundle=bundle,
        control=control,
        first=data["start"],
        last=str(local(data["cutoff"]).date()),
        end_day=str((right - timedelta(microseconds=1)).date()),
        left=left,
        right=right,
        ticks=sum(s["kind"] == "hour" for s in seq),
        total=sum(len(s["new"]) for s in seq),
        dates=len(days),
        prior=prior,
        seq=seq,
        step=selected,
        link=link,
        prev=prev,
        following=following,
        hours=[s for s in seq if s["time"].date() == selected["time"].date()],
        last_hour=last_hour,
        choices=facts,
        past_choices=[s for s in facts if s["index"] <= i],
        known=known,
        prod=[op for op in prod if op["at"] <= selected["stamp"]],
        gaps=data["gaps"],
        pending=[
            v
            for v in data["versions"]
            if seq[-1]["stamp"] < v["visible_at"] < _stamp(right)
        ],
    )


def rehearse(root=ROOT, expected=None):
    """Feed the pinned hours through the real ingestion code without any planner."""
    from pathlib import Path
    from tempfile import TemporaryDirectory

    from app.config import AppConfig
    from app.evaluation_replay import _ingest
    from app.evaluation_state import Workspace, create_run, simulated_time

    summary = verify(root, expected)
    data = comparison_inputs(root, summary["baseline"])
    left, right, seq = schedule_for(data, {})
    with TemporaryDirectory(dir=root) as folder:
        workspace = Workspace(Path(folder), AppConfig.state_path)
        run = create_run(
            workspace,
            dict(
                dataset_id=summary["input_id"], start=data["start"], end=data["cutoff"]
            ),
            "offline",
        )
        expected_sources = {}
        with run.owner(), run.store() as store:
            for step in seq:
                if step["kind"] != "hour":
                    continue
                with simulated_time(step["time"]):
                    _ingest(store, data["learner"], step["new"], step["time"])
                for v in step["new"]:
                    expected_sources[v["source"]["id"]] = v["fingerprint"]
                if step["new"]:
                    actual = dict(
                        store.db.execute("SELECT id,content_hash FROM sources")
                    )
                    if actual != expected_sources:
                        raise ValueError("replayed content differs")
            if any(
                store.db.execute("SELECT COUNT(*) FROM " + table).fetchone()[0]
                for table in ("events", "operations", "proposals")
            ):
                raise ValueError("unexpected side effect")
        return dict(summary, ingested=len(expected_sources))
