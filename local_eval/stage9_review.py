"""Private source-by-source assessment with a separate, sealed reveal."""

from collections import Counter
from datetime import date
from decimal import Decimal
import json, secrets
from pathlib import Path
from app.core import digest
from .comparison import coverage, school_period, last_day
from .frozen import load, publish
from .results import pair_events, action_sources, seal
from .stage9 import receipts, check_identity
from .storage import ROOT, local


def savings_pass(control: int, trial: int) -> bool | None:
    if not control or trial is None:
        return None
    return 10 * trial <= 3 * control


def recommend(results: dict) -> str:
    ok = [
        a for a in "BC" if results[a]["quality"] == "pass" and results[a]["efficient"]
    ]
    if len(ok) == 2 and set(results["B"]["improvements"]) < set(
        results["C"]["improvements"]
    ):
        return "C"
    return ok[0] if ok else "A"


def trace(result, refs, numbers):
    records = []
    pending = {p["id"] for p in result["pending"]}

    def labels(links):
        return sorted(numbers.get(tuple(k), "?") for k in links)

    targets = {}
    for h in result["history"]:
        for i in h["actions"]:
            links = action_sources(i)
            a = i.get("action") or {}
            if a.get("title"):
                targets[i.get("action_id")] = a["title"]
            if not refs.intersection(map(tuple, links)):
                continue
            records.append(
                dict(
                    at=h["stamp"],
                    kind=i["operation"],
                    status=i.get("status"),
                    open=i.get("proposal_id") in pending,
                    title=a.get("title") or targets.get(i.get("action_id")) or "",
                    start=a.get("start"),
                    end=a.get("end"),
                    due=a.get("due_at"),
                    description=a.get("description"),
                    sources=labels(links),
                    reason=i.get("reason"),
                )
            )
    for e in result["events"]:
        if refs.intersection(map(tuple, e["sources"])):
            records.append(
                dict(
                    at=e["changed_at"],
                    kind="calendar",
                    title=e["title"],
                    start=e["start"],
                    end=e["end"],
                    status=e["state"],
                    sources=labels(e["sources"]),
                )
            )
    for change in result.get("execution", []):
        if refs.intersection(map(tuple, change["sources"])):
            records.append(dict(change, sources=labels(change["sources"])))
    return sorted(records, key=lambda i: i["at"])


def execution(target, r):
    """Join the virtual write log and the source ledger, including superseded questions."""
    from .results import current, database

    _, run = current(target)
    out = []
    with database(run.state_path, "simulation:" + run.run_id, readonly=True) as db:
        proposals = {
            pid: json.loads(payload)
            for pid, payload in db.execute("SELECT id,payload FROM proposals")
        }
        versions = {(i["id"], i["content_hash"]) for i in r["observations"]}
        ledger = set()
        for sid, version, at in db.execute(
            "SELECT source_id,version,processed_at FROM agenda_processed_sources"
        ):
            key = (sid, json.loads(version)["content_hash"])
            ledger.add(key)
            out.append(
                dict(
                    at=at,
                    kind="ledger",
                    status="processed",
                    title="Obsłużona wersja",
                    sources=[list(key)],
                )
            )
        if ledger != versions:
            raise ValueError("source ledger mismatch")
        for (
            sid,
            signature,
            at,
            title,
            relation,
        ) in db.execute("""SELECT s.source_id,s.source_hash,s.updated_at,
                    json_extract(a.payload,'$.title'),s.relation FROM action_sources s JOIN canonical_actions a ON s.action_id=a.id
                    ORDER BY s.action_id,s.source_id"""):
            out.append(
                dict(
                    at=at,
                    kind="binding",
                    status=relation,
                    title=title,
                    sources=[[sid, signature]],
                )
            )
        for pid, status, at in db.execute(
            "SELECT id,status,updated_at FROM proposals WHERE status!='applied'"
        ):
            payload = proposals[pid]
            out.append(
                dict(
                    at=at,
                    kind="proposal",
                    title=payload.get("title"),
                    status=status,
                    sources=action_sources(dict(sources=payload["agenda_sources"])),
                )
            )
        rows = db.execute("""SELECT o.proposal_id,o.status,v.instant,v.action,v.snapshot,o.result
                         FROM operations o LEFT JOIN virtual_changes v ON o.id=v.operation_id ORDER BY v.rowid""")
        for pid, status, at, op, body, result in rows:
            if (
                status != "applied"
                or not body
                or json.loads(body) != json.loads(result)["snapshot"]
            ):
                raise ValueError("unreconciled calendar operation")
            snapshot = json.loads(body)

            def boundary(k):
                val = snapshot.get(k, {})
                return val.get("date") or val.get("dateTime")

            desc = snapshot.get("description", "").split("Źródło: Librus, ")[0].strip()
            out.append(
                dict(
                    at=at,
                    kind="write-" + op,
                    status=status,
                    title=snapshot.get("summary"),
                    description=desc,
                    start=boundary("start"),
                    end=boundary("end"),
                    sources=action_sources(
                        dict(sources=proposals[pid]["agenda_sources"])
                    ),
                )
            )
    return out


def inputs(root):
    d = root / "stage9"
    p = load("protocol", d)
    data = p["data"]
    results = {}
    for a in "ABC":
        target = root / "stage8" if a == "A" else d / a
        if a != "A":
            exp = load("experiment", target)
            if exp["data"]["protocol"] != p["id"] or exp["data"]["arm"] != a:
                raise ValueError("trial changed")
        saved = load("result", target / "sol", data["control"] if a == "A" else None)
        r = saved["data"]
        if (
            seal(target) != saved["id"]
            or r["session"]["cohort"] != data["cohort"]
            or r["stats"]["status"] != "complete"
            or r["stats"]["ticks"] != data["summary"]["hours"]
            or r["stats"]["model"] != "gpt-6.1-sol"
            or r["stats"]["effort"] != "high"
        ):
            raise ValueError("incomplete trial")
        if a != "A" and (
            r["session"]["experiment"] != exp["id"]
            or r["observations"] != results["A"]["observations"]
            or [i["key"] for i in r["decisions"]]
            != [i["key"] for i in results["A"]["decisions"]]
        ):
            raise ValueError("incomparable results")
        check_identity(data["identity"], r["stats"])
        results[a] = dict(r, execution=execution(target, r))
    bundle = load("baseline", root, data["cohort"])["data"]
    return data, results, load("sources", root, bundle["sources"])["data"]["rows"]


def blind_cases(root: Path) -> dict:
    d = root / "stage9"
    p, results, rows = inputs(root)
    rows = sorted(rows, key=lambda r: r["visible"])
    numbers = {(r["sid"], r["signature"]): f"{i:03d}" for i, r in enumerate(rows, 1)}
    if len(numbers) != len(rows):
        raise ValueError("duplicate evidence")
    index = {(r["key"], r["signature"]): (r["sid"], r["signature"]) for r in rows}
    cases = {}
    pin = dict(
        protocol=digest(p),
        results={
            k: digest({n: x for n, x in v.items() if n != "execution"})
            for k, v in results.items()
        },
        executions={k: digest(v.get("execution", [])) for k, v in results.items()},
    )

    def add(key, title, refs, checks, outputs, included=True):
        cases[key] = dict(
            title=title,
            reference=[
                c
                for c in p["reference_cases"]
                if set(refs).intersection(map(tuple, c["sources"]))
            ],
            sources=sorted(numbers[r] for r in refs),
            checks=checks,
            included=included,
            outputs=outputs,
        )

    for r in rows:
        ref = (r["sid"], r["signature"])
        out = {a: trace(x, {ref}, numbers) for a, x in results.items()}
        since = p["since"]
        include = local(r["visible"]).date().isoformat() >= since or any(
            local(i["at"]).date().isoformat() >= since
            or (i.get("end") or "")[:10] >= since
            or i.get("open")
            for seq in out.values()
            for i in seq
        )
        add(numbers[ref], r["source"]["title"], [ref], [], out, include)
    for n, ch in enumerate(p["expectations"], 1):
        refs = {index[tuple(k)] for k in ch["sources"]}
        add(
            f"K{n:02d}",
            ch["name"],
            refs,
            [ch["reason"]],
            {a: trace(x, refs, numbers) for a, x in results.items()},
        )
    for i, decision in enumerate(results["A"]["decisions"]):
        refs = set(map(tuple, decision.get("sources", []))) & numbers.keys()
        add(
            "D" + str(i + 1),
            "Decyzja historyczna",
            refs,
            [],
            {
                a: [
                    dict(
                        at=v["stamp"],
                        kind="decision",
                        title=v["decision"],
                        status=v["status"],
                        description=v["effect"],
                    )
                ]
                for a, x in results.items()
                for v in [x["decisions"][i]]
            },
        )
    if (d / "mapping.json").exists():
        mapping = load("mapping", d)["data"]
        if mapping["pin"] != pin:
            raise ValueError("changed results")
    else:
        mapping = dict(
            pin=pin,
            order={
                k: dict(zip("XYZ", secrets.SystemRandom().sample("ABC", 3)))
                for k in cases
            },
        )
        publish("mapping", mapping, d)
    grades = []
    for key, c in cases.items():
        c["outputs"] = {
            label: c["outputs"][arm] for label, arm in mapping["order"][key].items()
        }
        for label in "XYZ":
            grades.append(
                dict(
                    case=key,
                    variant=label,
                    grade="",
                    effect="",
                    reason="",
                    evidence=key,
                )
            )
    publish("cases", cases, d)
    if not (d / "grades.json").exists():
        with (d / "grades.json").open("x") as file:
            json.dump(grades, file, ensure_ascii=False, indent=2)
    return cases


def validate_grades(cases, grades, allowed):
    expected = {(k, a) for k in cases for a in "XYZ"}
    for row in grades:
        key = row["case"], row["variant"]
        if (
            key not in expected
            or row["grade"] not in allowed
            or row["evidence"] != key[0]
            or not all(
                isinstance(row[k], str) and row[k].strip() for k in ("effect", "reason")
            )
        ):
            raise ValueError("incomplete or invalid review")
        expected.remove(key)
    if expected:
        raise ValueError("missing review")


def grade_rows(cases, grades, mapping, arm):
    by = {(r["case"], mapping[r["case"]][r["variant"]]): r for r in grades}
    result = {
        k: []
        for k in (
            "regressions",
            "unknown",
            "technical",
            "improvements",
            "common",
            "preferences",
            "checks_failed",
        )
    }
    for k, c in cases.items():
        if not c["included"]:
            continue
        grade = by[k, arm]["grade"]
        base = by[k, "A"]["grade"]
        if c["checks"] and grade in ("regression", "unknown", "preference"):
            result["checks_failed"].append(k)
        if (
            grade == "regression"
            and grade == base
            and len({digest(s) for s in c["outputs"].values()}) == 1
        ):
            result["common"].append(k)
        elif grade in ("unknown", "regression", "technical", "preference"):
            result[
                dict(
                    unknown="unknown",
                    regression="regressions",
                    technical="technical",
                    preference="preferences",
                )[grade]
            ].append(k)
        elif (
            grade == "improved"
            and base != "improved"
            or base == "regression"
            and grade == "equivalent"
        ):
            result["improvements"].append(k)
    return result


def usage(records, since):
    rows = [(t, r) for t, r in records if t.date() >= since]
    known = all(
        isinstance((r.get("usage") or {}).get("input_tokens"), int) for _, r in rows
    )
    return dict(
        calls=len(rows),
        input=sum(r["usage"]["input_tokens"] for _, r in rows) if known else None,
        cached=sum(
            (r.get("usage") or {})
            .get("input_tokens_details", {})
            .get("cached_tokens", 0)
            for _, r in rows
        ),
        output=sum((r.get("usage") or {}).get("output_tokens", 0) for _, r in rows),
        usd=str(sum(Decimal(r["usd"]) for _, r in rows))
        if all(r.get("usd") for _, r in rows)
        else None,
        seconds=round(sum(r["answer"]["seconds"] for _, r in rows), 2),
        timeline=[
            dict(at=t.isoformat(), tokens=(r.get("usage") or {}).get("input_tokens"))
            for t, r in rows
        ],
    )


def evaluate(root: Path, grades: list) -> dict:
    d = root / "stage9"
    p, results, rows = inputs(root)
    cases = blind_cases(root)
    validate_grades(cases, grades, p["criteria"]["allowed"])
    publish("grades-final", grades, d)
    mapping = load("mapping", d)["data"]
    since = date.fromisoformat(p["since"])
    scored = {}
    for a, r in results.items():
        records = receipts(root / "stage8" if a == "A" else d / a)
        totals = usage(records, since)
        all_usage = usage(records, date.min)
        stats = r["stats"]
        if (
            len(records) != stats["calls"]
            or all_usage["input"] != stats["input_tokens"]
        ):
            raise ValueError("usage mismatch")
        if a == "A" and totals["input"] != p["tokens"]:
            raise ValueError("control changed")
        cov = coverage([], r["events"], rows, since)["sol"]
        gradeset = grade_rows(cases, grades, mapping["order"], a)
        issues = [
            key
            for key in (
                "unknown_calls",
                "deferred_hours",
                "validation_errors",
                "unhandled",
            )
            if stats[key]
        ]
        issues.extend(k for k in ("missing", "extra", "repeated") if cov[k])
        quality = (
            "fail"
            if issues or gradeset["regressions"]
            else "unknown"
            if gradeset["unknown"] or gradeset["checks_failed"]
            else "pass"
        )
        scored[a] = dict(
            **gradeset,
            quality=quality,
            issues=issues,
            coverage=cov,
            efficient=savings_pass(p["tokens"], totals["input"]),
            usage=totals,
            full=all_usage,
            warmup=usage([(t, r) for t, r in records if t.date() < since], date.min),
            period=school_period(r, since),
            questions=r["interventions"],
            repeated=r["repeated_interventions"],
            open=len(r["pending"]),
        )
    pairs = {
        pair: pair_events(
            *[[e for e in results[a]["events"] if last_day(e) >= since] for a in pair]
        )
        for pair in ("AB", "AC", "BC")
    }
    probe = load("probe", d)
    outcome = dict(
        **scored,
        pairs=pairs,
        recommendation=recommend(scored),
        pin=mapping["pin"],
        cases=digest(cases),
        grades=digest(grades),
        mapping=digest(mapping),
        probe=probe["id"],
    )
    publish("comparison", outcome, d)
    report = [
        "# Etap 9 · Ocena jakości",
        f"Rekomendacja **{outcome['recommendation']}**. [Sprawy i dowody](http://127.0.0.1:8765/?page=stage9)",
    ]
    for a, v in scored.items():
        u = v["usage"]
        report.append(
            f"## {a} · {v['quality']}\n\nOd września {u['input']} tokenów wejścia, {u['calls']} wywołań. Pełny koszt {v['full']['usd']} USD. Regresje {len(v['regressions'])}, niewyjaśnione {len(v['unknown'])}, różnice techniczne {len(v['technical'])}."
        )
        for key in v["regressions"] + v["unknown"] + v["technical"]:
            report.append(
                f"[Sprawa {key}](http://127.0.0.1:8765/?page=stage9&case={key})"
            )
    report.append(
        "Jedna seria na wariant. Instrukcje 7.1 zakładają pełną agendę. Wynik dotyczy zamrożenia i wspólnej legendy. Koszt według stawek w repo, bez potwierdzenia wykorzystania kredytów."
    )
    (d / "ODBIOR.md").write_text("\n\n".join(report) + "\n")
    return outcome


def stage9_view(query: dict, root: Path = ROOT) -> dict:
    d = root / "stage9"
    if not (d / "cases.json").exists():
        return dict(status="pending")
    cases = load("cases", d)["data"]
    scored = (d / "comparison.json").exists()
    labels = dict(
        equivalent="Równoważne",
        improved="Poprawa",
        technical="Techniczne",
        preference="Preferencja",
        unknown="Brak dowodów",
        regression="Regresja",
    )
    pair = query.get("pair", "AB")
    if pair not in ("AB", "AC", "BC"):
        pair = "AB"
    grade = query.get("grade", "")
    key = query.get("case", "")
    if key and key not in cases:
        raise ValueError("unknown case")
    data = dict(
        status="scored" if scored else "blind",
        selected=key,
        labels=labels,
        grade=grade,
        pair=pair if scored else "",
        cases=cases,
        grades={},
    )
    if scored:
        score = load("comparison", d)["data"]
        if digest(cases) != score["cases"]:
            raise ValueError("cases changed")
        order = load("mapping", d, score["mapping"])["data"]["order"]
        for r in load("grades-final", d, score["grades"])["data"]:
            k = r["case"]
            data["grades"].setdefault(k, {})[order[k][r["variant"]]] = r
        for k, c in cases.items():
            c["outputs"] = {order[k][label]: v for label, v in c["outputs"].items()}
        data.update(score=score, usage={a: score[a]["usage"] for a in "ABC"})
        p = load("protocol", d, score["pin"]["protocol"])["data"]
        forecast = load("probe", d, score["probe"])["data"]
        data["forecast"] = {
            a: sum(i[a] for i in forecast if i["stamp"][:10] >= p["since"])
            for a in "BC"
        }
        data["cases"] = {
            k: c
            for k, c in cases.items()
            if not grade or any(data["grades"][k][a]["grade"] == grade for a in pair)
        }
    if key:
        data["case"] = cases[key]
    return data
