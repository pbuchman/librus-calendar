"""Owner expectations sit beside a frozen comparison, never inside a replay."""

import re
from collections import Counter

from .frozen import load, publish
from .results import evaluate
from .storage import ROOT
from .timeline import comparison_reference


def _latest(root):
    revisions = sorted(
        int(p.stem.split("-")[1])
        for p in root.glob("assessment-*.json")
        if re.fullmatch(r"assessment-[1-9][0-9]*", p.stem)
    )
    if revisions and revisions[-1] != len(revisions):
        raise ValueError("assessment revision missing")
    return len(revisions)


def _check(report, root):
    bundle = load("baseline", root, report["cohort"])["data"]
    result = load("result", root / "sol", report["result"])["data"]
    if (
        result["session"]["cohort"] != report["cohort"]
        or result["stats"]["status"] != "complete"
    ):
        raise ValueError("different assessment cohort")
    rows = load("sources", root, bundle["sources"])["data"]["rows"]
    lookup = {(r["key"], r["signature"]): r for r in rows}
    pairs = {
        p["key"]: p
        for p in evaluate(result, comparison_reference(root, report["cohort"]))
    }
    keys = set()
    for case in report["cases"]:
        key = case["key"]
        if (
            key not in pairs
            or key in keys
            or any(x["key"] not in pairs for x in case["related"])
        ):
            raise ValueError("invalid assessment case")
        keys.add(key)
        if not case["sources"] or any(
            tuple(ref) not in lookup for ref in case["sources"]
        ):
            raise ValueError("assessment source mismatch")
        refs = {(lookup[tuple(ref)]["sid"], ref[1]) for ref in case["sources"]}
        anchor = pairs[key]["prod"] or pairs[key]["sol"]
        if not refs.intersection(map(tuple, anchor["sources"])):
            raise ValueError("unrelated assessment source")
        expected = case["expected"]
        if expected is not None and (
            expected["behavior"]
            not in ("create", "review", "ignore", "covered", "conditional")
            or expected["calendar"] not in ("event", "none", "covered", "conditional")
            or not expected["detail"].strip()
        ):
            raise ValueError("invalid expectation")
        for side in ("prod", "sol"):
            for dimension in ("behavior", "event"):
                grade = case[side][dimension]
                if grade not in ("ok", "wrong", "unknown") or (
                    expected is None and grade != "unknown"
                ):
                    raise ValueError("unverified assessment")
    if not keys:
        raise ValueError("empty assessment")
    return lookup


def record(data, *, previous, root=ROOT):
    """Call only after owner review. None for an expectation means undecided."""
    revision = _latest(root)
    if previous != (load(f"assessment-{revision}", root)["id"] if revision else None):
        raise ValueError("stale assessment revision")
    report = dict(data, revision=revision + 1, previous=previous, format=1)
    _check(report, root)
    return publish(f"assessment-{revision + 1}", report, root)


def assessment_view(query, root=ROOT):
    latest = _latest(root)
    requested = query.get("rev")
    if not latest and not requested:
        return dict(report=None)
    number = int(requested or latest)
    if not 1 <= number <= latest:
        raise ValueError("unknown assessment")
    parent = None
    for i in range(1, number + 1):
        saved = load(f"assessment-{i}", root)
        report = saved["data"]
        if (
            report["format"] != 1
            or report["revision"] != i
            or report["previous"] != parent
        ):
            raise ValueError("broken assessment history")
        parent = saved["id"]
    lookup = _check(report, root)
    cases = [
        dict(c, rows=[lookup[tuple(ref)] for ref in c["sources"]])
        for c in report["cases"]
    ]
    scores = {
        side: {
            dim: Counter(c[side][dim] for c in cases) for dim in ("behavior", "event")
        }
        for side in ("prod", "sol")
    }
    return dict(
        report=report, assessment_id=parent, cases=cases, scores=scores, latest=latest
    )
