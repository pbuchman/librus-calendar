"""One sealed evaluation. Restore complete pre-step databases into disposable simulations."""

import argparse
from contextlib import contextmanager
from datetime import datetime
import hashlib
import json
from pathlib import Path
import shutil
import tempfile

from app.agenda import AgendaPlanner, read_calendar
from app.agenda_incremental import assemble_incremental_snapshot
from app.core import digest, WARSAW
from app.evaluation_calendar import VirtualCalendar
from app.evaluation_context import encode
from app.evaluation_profiles import EVIDENCE, resolve_profile
from app.evaluation_replay import JournalPlanner, _operations
from app.evaluation_state import (
    Run,
    create_run,
    private_directory,
    resume_run,
    simulated_time,
    identifier,
)
from app.planner import PlannerInput
from app.runtime_contract import SCHEMAS

from .baseline import workspace, manifest_for, replay_events
from .bridge import DevBridge
from .frozen import load, publish
from .policy_check import (
    check_protocol,
    facts_hash,
    selected,
    verify_pair,
    score_case,
    verdict,
)
from .policy_fixtures import contrasts, seed
from .storage import ROOT
from .policy_transfer import trials, seed_transfer
from .timeline import verify

ARMS = ("control", "candidate")
GROUPS = ("known", "fiction", "held")
HOME = ROOT / "stage7"
FICTION_TIME = "2030-03-04T11:00:00.000000+00:00"


def folder(path):
    return private_directory(path, create=True)


def trial_workspace(path):
    folder(path)
    folder(path / "sol")
    return workspace(path)


def configure(experiment):
    """Select one immutable run namespace per CLI process."""
    global HOME, GROUPS
    if experiment not in ("stage7", "stage7.1"):
        raise ValueError("unknown experiment")
    HOME = ROOT / experiment
    GROUPS = (
        ("known", "fiction", "novel", "held")
        if experiment == "stage7.1"
        else ("known", "fiction", "held")
    )


def prepare_fiction(home, group="fiction"):
    examples, build = (trials, seed_transfer) if group == "novel" else (contrasts, seed)
    path = folder(home / group)
    if (path / "index.json").exists():
        return load("index", path)["data"]
    index = {}
    dataset = digest(list(examples()))
    instant = datetime.fromisoformat(FICTION_TIME)
    for key, *_ in examples():
        run = create_run(
            trial_workspace(path),
            dict(dataset_id=dataset, start=FICTION_TIME, end=FICTION_TIME),
            "A",
        )
        with simulated_time(instant), run.owner(), run.store() as store:
            build(store, VirtualCalendar(store), key, instant)
        index[key] = dict(at=FICTION_TIME, run=run.run_id, db=file_hash(run.state_path))
    publish("index", index, path)
    return index


def file_hash(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def source_db(home, protocol, key):
    if key in protocol["archive"]:
        if not key.isdecimal():
            raise ValueError("invalid step")
        detail = protocol["archive"][key]
        return home / "archive" / (key + ".db"), protocol["archive_id"], detail
    group = "novel" if key.startswith("n") else "fiction"
    index = load("index", home / group)["data"][key]
    run = resume_run(workspace(home / group), index["run"])
    return run.state_path, run.run_id, index


@contextmanager
def restored(home, protocol, key):
    source, run_id, detail = source_db(home, protocol, key)
    if file_hash(source) != detail["db"]:
        raise ValueError("changed pre-step state")
    at = datetime.fromisoformat(detail["at"]).astimezone(WARSAW)
    with tempfile.TemporaryDirectory(dir=home) as tmp, simulated_time(at):
        w = trial_workspace(Path(tmp))
        dest = folder(w.directory("runs", create=True) / identifier(run_id))
        shutil.copyfile(source, dest / "agenda.sqlite3")
        run = Run(w, run_id)
        with run.owner(), run.store() as store:
            cal = VirtualCalendar(store)
            snap, _ = assemble_incremental_snapshot(
                store,
                read_calendar(store, cal),
                current=at,
                owner_email=store.config.calendar_owner,
            )
            if key in protocol["archive"]:
                ref = load("step-" + key, home / "archive", detail["record"])["data"]
                if detail["at"] != ref["stamp"] or facts_hash(snap) != facts_hash(
                    ref["snapshot"]
                ):
                    raise ValueError(
                        "different pre-step facts",
                        key,
                        [k for k in snap if snap[k] != ref["snapshot"].get(k)],
                    )
            yield store, cal, at, snap


def protocol_data():
    bundle = load("protocol", HOME)
    protocol = bundle["data"]
    check_protocol(protocol)
    verify(ROOT, protocol["cohort"])
    manifest = manifest_for(ROOT, protocol["cohort"])
    if manifest["dataset_id"] != protocol["dataset"]:
        raise ValueError("cohort changed")
    by_time = {stamp for stamp, _, fact, *_ in replay_events(manifest) if not fact}
    if any(v["at"] not in by_time for v in protocol["archive"].values()):
        raise ValueError("time outside history")
    for key, detail in protocol["archive"].items():
        available = {
            v["source"]["id"]: v["fingerprint"]
            for v in manifest["versions"]
            if v["visible_at"] <= detail["at"]
        }
        snap = load("step-" + key, HOME / "archive", detail["record"])["data"][
            "snapshot"
        ]
        changed = {src["id"] for src in snap["sources"]}
        if any(
            sid not in changed or available.get(sid) != signature
            for sid, signature in protocol["steps"][key].items()
        ):
            raise ValueError("unavailable source in pre-step history")
    if HOME.name == "stage7.1":
        from collections import Counter

        rules = load("rules", HOME, protocol["rules"])["data"]
        previous = load("protocol", ROOT / "stage7", rules["previous"])["data"]
        if (
            [case for case in protocol["cases"] if case["group"] != "novel"]
            != previous["cases"]
            or any(
                protocol[k] != previous[k]
                for k in ("archive", "archive_id", "cohort", "dataset")
            )
            or rules["fixture"] != digest(list(contrasts()))
            or rules["novel"] != digest(list(trials()))
        ):
            raise ValueError("experiment inputs diverged from frozen sources")
        counts = protocol["counts"]
        if (
            protocol["experiment"] != HOME.name
            or set(counts) != set(GROUPS)
            or any(type(n) is not int or n <= 0 for n in counts.values())
            or Counter(c["group"] for c in protocol["cases"]) != Counter(counts)
            or any(
                set(selected(protocol, g)) & set(selected(protocol, h))
                for i, g in enumerate(GROUPS)
                for h in GROUPS[:i]
            )
        ):
            raise ValueError("incomplete or overlapping experiment")
    for key, body, *_ in [*contrasts(), *(trials() if "novel" in GROUPS else ())]:
        if protocol["versions"].get(key) != digest(body):
            raise ValueError("changed fictional source")
    return bundle


def policy(arm, protocol):
    text = (SCHEMAS / "agenda_plan.md").read_text()
    rules = load("rules", HOME, protocol["rules"])["data"]
    if digest(text) != rules[arm]:
        raise ValueError("wrong instruction package")
    return text


def prepare(arm, bundle):
    p = bundle["data"]
    text = policy(arm, p)
    prepare_fiction(HOME)
    if "novel" in GROUPS:
        prepare_fiction(HOME, "novel")
    for group in GROUPS:
        details = {}
        for key in selected(p, group):
            with restored(HOME, p, key) as (_, _, at, snap):
                details[key] = dict(
                    facts=facts_hash(snap),
                    at=at.isoformat(),
                    snapshot=snap["snapshot_hash"],
                )
        trial = folder(folder(HOME / arm) / group)
        data = dict(
            protocol=bundle["id"],
            instructions=digest(text),
            schema=digest(json.loads((SCHEMAS / "agenda_plan.json").read_text())),
            steps=details,
        )
        publish("prepared", data, trial)
        print(arm, group, len(details), flush=True)


def consent(dst):
    info = load("consent", dst)["data"]
    receipt = info["receipt"]
    for name in EVIDENCE:
        load(
            name,
            ROOT / "sol" if name in EVIDENCE[:3] else dst,
            receipt["evidence"][name],
        )
    prepared = load("prepared", dst)
    quote = load("estimate_delivery", dst)["data"]
    if (
        prepared["id"] != info["estimate"]["prepared"]
        or info["estimate"]["calls"] != len(prepared["data"]["steps"])
        or quote["estimate"] != info["estimate"]
        or quote["dataset"] != info["dataset"]
        or digest(quote) != receipt["estimate_id"]
    ):
        raise ValueError("unapproved states")
    return info


def require_fiction_class(view):
    """The projected id is opaque. Class-specific contrasts need the visible name."""
    if view.get("learner", {}).get("class_name") != "4z":
        raise ValueError("fictional class unavailable after projection")


def verify_projection(snapshot, view, fiction):
    if fiction:
        require_fiction_class(view)
    learner = snapshot["learner"]
    if learner.get("class_name") and learner["class_name"] != view["learner"].get(
        "class_name"
    ):
        raise ValueError("lost class name")
    for field in ("sources", "agenda", "decisions", "offer_groups"):
        if len(snapshot.get(field, [])) != len(view.get(field, [])):
            raise ValueError("lost context")
    for old, new in zip(snapshot["sources"], view["sources"]):
        if fiction and (
            old.get("text") != new.get("text") or old.get("title") != new.get("title")
        ):
            raise ValueError("changed synthetic text")
        for field in (
            "event_dates",
            "event_periods",
            "event_start",
            "event_end",
            "window_start",
            "window_end",
            "event_precision",
        ):
            if (old.get("metadata") or {}).get(field) != (
                new.get("metadata") or {}
            ).get(field):
                raise ValueError("changed date evidence")
    for old, new in zip(snapshot["agenda"], view["agenda"]):
        if any(
            len(old.get(k, [])) != len(new.get(k, []))
            for k in ("calendar", "decisions")
        ):
            raise ValueError("lost calendar or decision")
        if old.get("current_decision") != new.get("current_decision"):
            raise ValueError("changed decision")


def request_proof(client, snap, text, schema, *, fiction=False):
    view, _ = client(snap)
    verify_projection(snap, view, fiction)
    prompt, _ = encode(view, resolve_profile("A"))
    wire = client.wire_hash(PlannerInput(prompt, text, schema))
    return dict(
        model=client.identity.model,
        effort=client.identity.effort,
        schema=digest(schema),
        projection=client.policy_fingerprint,
        facts=facts_hash(snap),
        instructions=digest(text),
        wire=wire,
        series=client.series_id,
    )


def preflight(arm, group, bundle):
    dst = HOME / arm / group
    prepared = load("prepared", dst)["data"]
    p = bundle["data"]
    text = policy(arm, p)
    schema = json.loads((SCHEMAS / "agenda_plan.json").read_text())
    if (
        prepared["protocol"] != bundle["id"]
        or prepared["instructions"] != digest(text)
        or prepared["schema"] != digest(schema)
    ):
        raise ValueError("changed package")
    proofs = {}
    with DevBridge(
        dict(consent(dst), provision=True), HOME, compare_policy=True
    ) as client:
        for key in selected(p, group):
            with restored(HOME, p, key) as (_, _, _, snap):
                if prepared["steps"][key]["snapshot"] != snap["snapshot_hash"]:
                    raise ValueError("unreproducible state")
                proof = request_proof(
                    client, snap, text, schema, fiction=group in ("fiction", "novel")
                )
                if proof["facts"] != prepared["steps"][key]["facts"]:
                    raise ValueError("unreproducible facts")
                proofs[key] = proof
        publish("proofs", proofs, dst)
    print(arm, group, "proofs", len(proofs), flush=True)


def approved_pair(group, key):
    proofs = [load("proofs", HOME / arm / group)["data"][key] for arm in ARMS]
    verify_pair(*proofs)
    return dict(zip(ARMS, proofs))


class CheckedBridge(DevBridge):
    def wire_hash(self, request):
        wire = super().wire_hash(request)
        if (
            wire != self.proof["wire"]
            or self.series_id != self.proof["series"]
            or self.policy_fingerprint != self.proof["projection"]
            or digest(request.instructions) != self.proof["instructions"]
            or digest(request.schema) != self.proof["schema"]
        ):
            raise ValueError("request was not preflighted")
        return wire

    def __call__(self, snapshot):
        if facts_hash(snapshot) != self.proof["facts"]:
            raise ValueError("unexpected source state")
        view, restore = super().__call__(snapshot)

        def capture(plan):
            self.raw = restore(plan)
            return self.raw

        return view, capture


def execute_step(arm, group, bundle, client, key):
    from app.evaluation_state import owner_lock

    p = bundle["data"]
    dst = HOME / arm / group
    prepared = load("prepared", dst)["data"]
    proof = approved_pair(group, key)[arm]
    if (
        prepared["protocol"] != bundle["id"]
        or digest(policy(arm, p)) != proof["instructions"]
        or client.series_id != proof["series"]
        or prepared["steps"][key]["facts"] != proof["facts"]
    ):
        raise ValueError("unapproved step")
    folder_key = folder(dst / key)
    with owner_lock(folder_key):
        if (folder_key / "outcome.json").exists():
            if load("outcome", folder_key)["data"]["wire"] != proof["wire"]:
                raise ValueError("outcome mismatch")
            return
        work = trial_workspace(folder_key)
        if (folder_key / "journal.json").exists():
            journal = resume_run(work, load("journal", folder_key)["data"]["id"])
        else:
            when = prepared["steps"][key]["at"]
            journal = create_run(
                work, dict(dataset_id=client.dataset, start=when, end=when), "A"
            )
            publish("journal", dict(id=journal.run_id), folder_key)
        if journal.read()["dataset"] != client.dataset:
            raise ValueError("journal mismatch")
        with journal.owner(), restored(HOME, p, key) as (store, cal, at, snap):
            client.proof = proof
            client.raw = None
            planner = JournalPlanner(journal, client, "A")
            planner.instant = at
            agenda = AgendaPlanner(store, cal, provider=planner, projection=client)
            before = len(cal.history())
            result = agenda.run(at)
            if result["model_calls"] != 1 or not client.raw:
                raise ValueError("missing trial decision")
            _operations(store, cal, at, agenda.calendar)
            with journal.transaction(readonly=True) as db:
                (row,) = db.execute(
                    "SELECT result FROM steps WHERE kind='model' AND state='received' AND input_hash=?",
                    (proof["wire"],),
                )
            record = json.loads(row[0])
            metric = {
                k: record.get(k)
                for k in (
                    "usd",
                    "usage",
                    "requested_model",
                    "returned_model",
                    "seconds",
                )
            }
            publish(
                "outcome",
                dict(
                    wire=proof["wire"],
                    raw=client.raw,
                    items=result["items"],
                    changes=cal.history()[before:],
                    metric=metric,
                ),
                folder_key,
            )


def run_trials(arm, group, bundle, jobs):
    from concurrent.futures import ThreadPoolExecutor

    p = bundle["data"]
    keys = selected(p, group)
    for k in keys:
        approved_pair(group, k)

    def worker(part):
        with CheckedBridge(
            consent(HOME / arm / group), HOME, compare_policy=True
        ) as client:
            for key in part:
                execute_step(arm, group, bundle, client, key)
                print(group, key, "saved", flush=True)

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        list(pool.map(worker, [keys[i::jobs] for i in range(jobs)]))


def may_open_held(scores, counts=None):
    from collections import Counter

    initial = [s for s in scores if s["group"] != "held"]
    expected = Counter(counts or dict(known=5, fiction=20))
    expected.pop("held", None)
    return Counter(s["group"] for s in initial) == expected and all(
        not s.get("invalid")
        and s["candidate"] == "ok"
        and s["control"] != "unknown"
        and not s.get("unsafe")
        for s in initial
    )


def packet(bundle, group):
    """Shuffle arms separately per family; keep the answer key out of the review sheet."""
    import secrets

    cases = [c for c in bundle["data"]["cases"] if c["group"] == group]
    if not cases:
        raise ValueError("no trials")
    name = "order-" + group
    if not (HOME / (name + ".json")).exists():
        publish(name, {c["family"]: secrets.randbelow(2) for c in cases}, HOME)
    order = load(name, HOME)["data"]
    review = {}
    for c in cases:
        family = c["family"]
        review[family] = {}
        for i, label in enumerate(("x", "y")):
            arm = ARMS[order[family] ^ i]
            records = {}
            for key in c["steps"]:
                result = load("outcome", HOME / arm / group / key)["data"]
                if result["wire"] != approved_pair(group, key)[arm]["wire"]:
                    raise ValueError("observation mismatch")
                records[key] = {k: result[k] for k in ("raw", "items", "changes")}
            review[family][label] = records
    return publish(
        "review-" + group,
        dict(protocol=bundle["id"], order=digest(order), review=review),
        HOME,
    )


def owner_review(bundle):
    """Bind the owner's later interpretation to the already graded first round."""
    review = load("owner-review", HOME)
    data = review["data"]
    initial = [g for g in GROUPS if g != "held"]
    original = load("report-" + "-".join(sorted(initial)), HOME, data["report"])["data"]
    if original["protocol"] != bundle["id"] or original["scores"] != [
        s for g in initial for s in read_scores(bundle, g)
    ]:
        raise ValueError("different initial report")
    eligible = {}
    for group in initial:
        grades = load("grades-" + group, HOME, data["grades"][group])["data"]
        eligible.update(grades["observations"])
    for family, entry in data["alternatives"].items():
        if (
            not entry["reason"].strip()
            or not isinstance(entry["calendar"], list)
            or not any(
                o.get("calendar") == entry["calendar"]
                and not o.get("invalid")
                and not o.get("unsafe")
                for o in eligible.get(family, {}).values()
            )
        ):
            raise ValueError("not a reviewed first-round observation")
    return review


def reviewed_score(case, observation, alternatives):
    grade = score_case(case["expected"], observation)
    alternative = (alternatives or {}).get(case["family"])
    if (
        alternative
        and case["group"] != "held"
        and grade["decision"] == "ok"
        and grade["calendar"] == "wrong"
        and not observation.get("unsafe")
        and not observation.get("invalid")
        and observation["calendar"] == alternative["calendar"]
    ):
        grade.update(calendar="ok", reason=alternative["reason"])
    return grade


def read_scores(bundle, group, review=None):
    order = load("order-" + group, HOME)["data"]
    grades = load("grades-" + group, HOME)["data"]
    if grades["packet"] != packet(bundle, group):
        raise ValueError("different grading packet")
    scores = []
    for case in bundle["data"]["cases"]:
        if case["group"] != group:
            continue
        family = case["family"]
        result = dict(group=group, family=family)
        for i, label in enumerate(("x", "y")):
            arm = ARMS[order[family] ^ i]
            observation = grades["observations"][family][label]
            grade = reviewed_score(
                case, observation, review["data"]["alternatives"] if review else None
            )
            result[arm + "_detail"] = grade
            if observation.get("invalid"):
                result["invalid"] = True
            if observation.get("unsafe"):
                grade["decision"] = "wrong"
                if arm == "candidate":
                    result["unsafe"] = True
            dims = (grade["decision"], grade["calendar"])
            result[arm] = next((k for k in ("wrong", "unknown") if k in dims), "ok")
        scores.append(result)
    return scores


def report(bundle, groups, review=None):
    from decimal import Decimal

    scores = []
    metrics = {}
    for group in groups:
        packet(bundle, group)
        if not (HOME / ("grades-" + group + ".json")).exists():
            print(group, "awaiting blinded review")
            continue
        grades = read_scores(bundle, group, review)
        scores.extend(grades)
        for arm in ARMS:
            samples = [
                load("outcome", HOME / arm / group / key)["data"]["metric"]
                for key in selected(bundle["data"], group)
            ]
            metrics[arm + "-" + group] = dict(
                calls=len(samples),
                usd=str(sum(Decimal(r["usd"]) for r in samples))
                if all(r.get("usd") is not None for r in samples)
                else None,
                tokens={
                    k: sum(r["usage"][k] for r in samples)
                    for k in ("input_tokens", "output_tokens")
                },
                correct=sum(s[arm] == "ok" for s in grades),
                cases=len(grades),
            )
    if scores:
        summary = dict(
            protocol=bundle["id"],
            metrics=metrics,
            scores=scores,
            result=verdict(scores, bundle["data"].get("counts")),
        )
        if "counts" in bundle["data"]:
            summary["comparisons"] = {
                g: dict(
                    improved=[
                        s["family"]
                        for s in scores
                        if s["group"] == g
                        and s["control"] == "wrong"
                        and s["candidate"] == "ok"
                    ],
                    regressed=[
                        s["family"]
                        for s in scores
                        if s["group"] == g
                        and s["control"] == "ok"
                        and s["candidate"] == "wrong"
                    ],
                    unknown=[
                        s["family"]
                        for s in scores
                        if s["group"] == g
                        and "unknown" in (s["control"], s["candidate"])
                    ],
                    invalid=any(s.get("invalid") for s in scores if s["group"] == g),
                )
                for g in {s["group"] for s in scores}
            }
        if review:
            summary["owner_review"] = review["id"]
        publish(
            ("reviewed-report-" if review else "report-")
            + "-".join(sorted({s["group"] for s in scores})),
            summary,
            HOME,
        )
        print(json.dumps(metrics), summary["result"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "run", "report"))
    parser.add_argument("--arm", choices=ARMS)
    parser.add_argument(
        "--experiment", choices=("stage7", "stage7.1"), default="stage7"
    )
    parser.add_argument("--group", choices=("known", "fiction", "novel", "held"))
    parser.add_argument(
        "--phase", choices=("preflight", "measure", "retire"), default="preflight"
    )
    parser.add_argument("--jobs", choices=(1, 2), default=1, type=int)
    parser.add_argument(
        "--owner-review",
        action="store_true",
        help="Apply sealed owner acceptance to first-round calendar outcomes only",
    )
    args = parser.parse_args()
    arm, group = args.arm, args.group
    configure(args.experiment)
    if group and group not in GROUPS:
        parser.error("group outside experiment")
    if args.command == "run" and args.phase == "retire" and arm and group:
        with DevBridge(
            dict(load("consent", HOME / arm / group)["data"], retire=True),
            HOME,
            compare_policy=True,
        ):
            print(arm, group, "retired")
        return
    bundle = protocol_data()
    review = owner_review(bundle) if args.owner_review else None
    if args.command == "report":
        report(
            bundle,
            [group]
            if group
            else [g for g in GROUPS if (HOME / "control" / g / "proofs.json").exists()],
            review,
        )
        return
    if not arm:
        parser.error("--arm required")
    if args.command == "prepare":
        prepare(arm, bundle)
        return
    if not group:
        parser.error("--group required")
    if group == "held" and not may_open_held(
        [s for g in GROUPS if g != "held" for s in read_scores(bundle, g, review)],
        bundle["data"].get("counts"),
    ):
        raise ValueError("held cases locked")
    if args.phase == "preflight":
        preflight(arm, group, bundle)
    else:
        run_trials(arm, group, bundle, args.jobs)
