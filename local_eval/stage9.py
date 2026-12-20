"""Private protocol and independent workspaces for the compact context trial."""

import json
from pathlib import Path
from collections import Counter
from app.core import digest
from app.runtime_contract import SCHEMAS
from .comparison import compare, check_review
from .frozen import load, publish
from .full_replay import candidate
from .results import current
from .storage import local
from .timeline import verify


def validate_owner(owner, review, pin, keys):
    check_review(review, pin, keys)
    grades = {k: v["grade"] for k, v in review["assessments"].items()}
    if (
        owner["status"] != "accepted"
        or owner["pin"] != pin
        or len(review["checks"]) < 11
        or grades.get(owner["case"]) != owner["original"]
        or owner["accepted"] != "equivalent"
    ):
        raise ValueError("control not accepted")
    grades[owner["case"]] = owner["accepted"]
    return grades


def receipts(target):
    _, run = current(target)
    with run.transaction(readonly=True) as db:
        return [
            (local(row[0]), json.loads(row[1]))
            for row in db.execute(
                "SELECT instant,result FROM steps WHERE kind='model' AND state='received' ORDER BY instant"
            )
        ]


def fingerprint():
    folder = Path(__file__).parent
    return digest(
        {
            p.name: p.read_text()
            for p in [
                *folder.glob("stage9*.py"),
                folder / "baseline.py",
                folder / "bridge.py",
                folder / "dev_client.py",
                SCHEMAS.parent / "evaluation_context.py",
                SCHEMAS.parent / "agenda.py",
            ]
        }
    )


def check_identity(expected, actual):
    if not expected or any(not v or actual.get(k) != v for k, v in expected.items()):
        raise ValueError("execution identity changed")


def prepare(root: Path, expected: str) -> dict:
    summary = verify(root, expected)
    d = root / "stage8"
    saved = compare(root)
    pin = saved["pin"]
    owner = load("owner-review", d)
    o = owner["data"]
    load("comparison", d, o["comparison"])
    review = load("assessment", d, o["assessment"])["data"]
    grades = validate_owner(o, review, pin, [p["key"] for p in saved["pairs"]])
    exp = load("experiment", d)["data"]
    prev = root / "stage7.1"
    decision = load("reviewed-report-fiction-held-known-novel", prev, exp["decision"])[
        "data"
    ]
    proto = load("protocol", prev, decision["protocol"])["data"]
    load("owner-review", prev, decision["owner_review"])
    policy = load("rules", prev, proto["rules"])["data"]["candidate"]
    records = receipts(d)
    original = saved["stop"]["answers"]
    count = sum(proto["counts"][key] for key in ("known", "held"))
    stats = saved["new"]["stats"]
    if (
        not expected
        or exp["cohort"] != expected
        or proto["cohort"] != expected
        or decision["result"] != "advance"
        or policy != exp["instructions"]
        or digest(candidate().read_text()) != policy
        or exp["schema"]
        != digest(json.loads((SCHEMAS / "agenda_plan.json").read_text()))
        or count != 11
        or len(review["checks"]) != count + 3
        or not original
        or [digest(r["answer"]) for _, r in records[: len(original)]] != original
        or not records[len(original) - 1][1].get("reused")
        or stats["input_tokens"] != sum(r["usage"]["input_tokens"] for _, r in records)
        or stats["model"] != "gpt-6.1-sol"
        or stats["effort"] != "high"
    ):
        raise ValueError("control evidence mismatch")
    result = dict(
        cohort=expected,
        control=pin["result"],
        gaps=load("inputs", d, summary["input_id"])["data"]["gaps"],
        identity={
            k: stats[k]
            for k in (
                "model",
                "effort",
                "provider",
                "redaction_version",
                "projection_digest",
                "prompt_version",
                "schema_digest",
            )
        },
        reference_cases=[
            dict(
                grade=grades[pair["key"]],
                reason=o["reason"]
                if pair["key"] == o["case"]
                else review["assessments"][pair["key"]]["reason"],
                prod=pair["prod"],
                sources=(pair["sol"] or pair["prod"])["sources"],
            )
            for pair in saved["pairs"]
        ],
        accepted_case=o["case"],
        accepted_reason=o["reason"],
        owner=owner["id"],
        instructions=policy,
        schema=exp["schema"],
        code=fingerprint(),
        summary=summary,
        since=pin["since"],
        checks=count,
        expectations=review["checks"],
        grades=grades,
        days=sorted(
            {
                day
                for row in saved["rows"]
                for day in (row["source"].get("metadata") or {}).get("event_dates", [])
                if day >= pin["since"]
            }
        ),
        questions=dict(
            Counter(
                "dated" if i["start"] else "undated" for i in saved["new"]["pending"]
            )
        ),
        tokens=sum(
            r["usage"]["input_tokens"]
            for t, r in records
            if t.date().isoformat() >= pin["since"]
        ),
        criteria=dict(
            minimum_percent=70,
            regressions=0,
            unexplained=0,
            unnecessary_questions=0,
            allowed=[
                "equivalent",
                "improved",
                "regression",
                "technical",
                "preference",
                "unknown",
            ],
        ),
    )
    dst = root / "stage9"
    dst.mkdir(mode=0o700, exist_ok=True)
    publish("protocol", result, dst)
    return result


def select_arm(root: Path, arm: str, expected: str) -> Path:
    if arm not in ("B", "C"):
        raise ValueError("invalid trial")
    p = prepare(root, expected)
    dst = root / "stage9" / arm
    dst.mkdir(mode=0o700, exist_ok=True)
    index = load("baseline", root, expected)
    for key in ("sources", "inputs", "reference", "baseline"):
        publish(
            key,
            load(key, root, expected if key == "baseline" else index["data"][key])[
                "data"
            ],
            dst,
        )
    verify(dst, expected)
    publish(
        "experiment",
        dict(
            arm=arm,
            protocol=digest(p),
            **{k: p[k] for k in ("cohort", "instructions", "schema", "code")},
        ),
        dst,
    )
    return dst


def validate_scope(info, exp):
    scope = dict(arm=exp["data"]["arm"], code=exp["data"]["code"], experiment=exp["id"])
    if info.get("scope") != scope or info.get("experiment") != exp["id"]:
        raise ValueError("different context trial")


def run_arm(root: Path, arm: str, expected: str, action: str) -> dict:
    from .baseline import run_baseline
    from .full_replay import isolated
    from .bridge import DevBridge
    from .results import seal, snapshot

    if arm not in ("B", "C"):
        raise ValueError("trial")
    dst = root / "stage9" / arm
    if action in ("progress", "report"):
        status = snapshot(dst)
        if action == "report" and status["status"] == "complete":
            return dict(result=seal(dst))
        return {
            k: status.get(k)
            for k in (
                "status",
                "ticks",
                "hours",
                "calls",
                "reason",
                "unresolved_dispatch",
                "unknown_calls",
                "completed",
                "known_usd",
                "input_tokens",
                "output_tokens",
            )
        }
    if not expected:
        raise ValueError("expected cohort required")
    if action == "retire":
        exp = load("experiment", dst)
        if exp["data"]["cohort"] != expected or exp["data"]["arm"] != arm:
            raise ValueError("retirement scope")
        info = load("consent", dst / "sol")["data"]
        validate_scope(info, exp)
        isolated(dst)
        with DevBridge(dict(info, retire=True), dst, compare_policy=True):
            return dict(retired=True)
    if action not in ("baseline", "preflight"):
        raise ValueError("invalid trial action")
    dst = select_arm(root, arm, expected)
    isolated(dst)
    state = run_baseline(
        expected, root=dst, preflight=action == "preflight", candidate=True
    )
    return {k: state.get(k) for k in ("status", "ticks", "calls", "reason")}


def command(args, root):
    if args.experiment != "stage9":
        return run_arm(root, args.experiment[-1], args.expected, args.action)
    if args.action in ("review", "score"):
        from .stage9_review import blind_cases, evaluate

        if args.action == "review":
            return dict(cases=len(blind_cases(root)))
        grades = json.loads((root / "stage9/grades.json").read_text())
        return dict(recommendation=evaluate(root, grades)["recommendation"])
    if args.action == "prepare":
        p = prepare(root, args.expected)
        for arm in "BC":
            (select_arm(root, arm, args.expected) / "sol").mkdir(
                mode=0o700, exist_ok=True
            )
        return dict(
            checks=p["checks"],
            tokens=p["tokens"],
            days=len(p["days"]),
            questions=p["questions"],
        )
    if args.action == "probe":
        from .stage9_probe import probe

        return probe(root, args.expected)
    raise ValueError("invalid stage9 action")
