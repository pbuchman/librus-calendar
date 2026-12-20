"""Private, paired, fixed-state policy trials. No live calendar or label in model input."""

from collections import Counter


def check_protocol(protocol: dict) -> None:
    """Only score versions actually available at one of the selected steps."""
    groups = {}
    seen = set()
    for case in protocol["cases"]:
        group, family = case["group"], case["family"]
        if (
            group not in {"known", "fiction", "novel", "held"}
            or not family
            or not case["sources"]
            or not case["steps"]
        ):
            raise ValueError("invalid trial")
        if family in seen:
            raise ValueError("duplicate family")
        seen.add(family)
        for key in case["sources"]:
            if groups.setdefault(key, group) != group:
                raise ValueError("source crosses partitions")
            signature = protocol["versions"].get(key)
            if not signature or not any(
                protocol["steps"][step].get(key) == signature for step in case["steps"]
            ):
                raise ValueError("missing source version")
        if any(
            not isinstance(case["expected"].get(k), list)
            for k in ("decision", "calendar")
        ):
            raise ValueError("unscored expectation")
    if not seen:
        raise ValueError("empty trial")


def score_case(expected: dict, observed: dict | None) -> dict:
    """Compare adjudicated facts, preserving duplicate writes, never title spelling."""
    scores = {}
    for key in ("decision", "calendar"):
        facts = (observed or {}).get(key)
        if facts is None or expected.get(key) is None:
            scores[key] = "unknown"
        else:
            scores[key] = "ok" if Counter(facts) == Counter(expected[key]) else "wrong"
    issues = [key for key, grade in scores.items() if grade != "ok"]
    return dict(
        scores, reason=(observed or {}).get("reason") or ",".join(issues) or "matched"
    )


def facts_hash(snapshot: dict) -> str:
    """Compare before projection. Only these two root hashes depend on the prompt."""
    from app.core import digest

    def check(value):
        if isinstance(value, dict):
            if {"expected", "assessment", "reference", "prod", "grade"} & value.keys():
                raise ValueError("assessment data in snapshot")
            for child in value.values():
                check(child)
        elif isinstance(value, list):
            for child in value:
                check(child)

    check(snapshot)
    return digest(
        {k: v for k, v in snapshot.items() if k not in ("snapshot_hash", "policy_hash")}
    )


def verify_pair(control: dict, candidate: dict) -> None:
    for side in (control, candidate):
        if (side["model"], side["effort"]) != ("gpt-6.1-sol", "high"):
            raise ValueError("wrong planner")
    for field in ("schema", "projection", "facts"):
        if not control[field] or control[field] != candidate[field]:
            raise ValueError("incomparable " + field)
    for field in ("instructions", "wire", "series"):
        if (
            not control[field]
            or not candidate[field]
            or control[field] == candidate[field]
        ):
            raise ValueError("reused " + field)


def selected(protocol, group):
    return sorted(
        {
            key
            for case in protocol["cases"]
            if case["group"] == group
            for key in case["steps"]
        }
    )


def verdict(scores, counts=None):
    counts = counts or {"known": 5, "fiction": 20, "held": 6}
    if any(s.get("invalid") for s in scores):
        return "invalid"
    if any(
        s["candidate"] == "wrong"
        and (s["group"] != "held" or s["control"] == "ok" or s.get("unsafe"))
        for s in scores
    ):
        return "reject"
    if Counter(s["group"] for s in scores) != Counter(counts) or any(
        "unknown" in (s["control"], s["candidate"]) for s in scores
    ):
        return "partial"
    if any(
        s["group"] == "held" and s["control"] == "wrong" and s["candidate"] == "ok"
        for s in scores
    ):
        return "advance"
    return "keep-control"


if __name__ == "__main__":
    from .policy_run import main

    main()
