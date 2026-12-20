"""One persistent run per immutable cohort. No live imports or Calendar client."""

import json
from collections import Counter
from functools import partial

from app.config import AppConfig
from app.core import digest
from app.evaluation_profiles import EVIDENCE, estimate, resolve_profile
from app.evaluation_replay import replay
from app.evaluation_state import (
    Workspace,
    create_run,
    owner_lock,
    private_directory,
    resume_run,
)

from .bridge import DevBridge
from .frozen import load, publish
from .storage import ROOT
from .timeline import comparison_inputs, inspect_steps, schedule_for, verify


def calendar_inputs(manifest):
    return dict(manifest, choices=[])


def replay_events(manifest, *, replay_choices=True):
    if not replay_choices:
        manifest = calendar_inputs(manifest)
    left, right, seq = schedule_for(manifest, {})
    inspect_steps(manifest, left, seq)
    counts = Counter(s["stamp"] for s in seq)
    for step in seq:
        if step["kind"] == "stop":
            continue
        fact = step["choice"]
        if fact:
            fact = dict(fact, replayable=step["status"] == "zgodne źródła")
        yield step["stamp"], step["time"], fact, counts[step["stamp"]] > 1, step["new"]


def manifest_for(root, expected):
    data = comparison_inputs(root, expected)
    result = dict(data, end=data["cutoff"])
    return dict(result, dataset_id=digest(result))


def workspace(root):
    return Workspace(private_directory(root / "sol"), AppConfig.state_path)


def run_baseline(expected, *, root=ROOT, preflight=False, candidate=False, trial=None):
    summary = verify(root, expected)
    if summary["pending"]:
        raise ValueError("pending inputs at cutoff")
    if trial and not candidate:
        raise ValueError("candidate required")
    bindings = {}
    choices = True
    if candidate:
        from app.runtime_contract import SCHEMAS

        experiment = load("experiment", root)
        pin = experiment["data"]
        if (
            pin["cohort"] != expected
            or pin["instructions"] != digest(trial.trial_policy if trial else (SCHEMAS / "agenda_plan.md").read_text())
            or pin["schema"]
            != digest(trial.trial_schema if trial else json.loads((SCHEMAS / "agenda_plan.json").read_text()))
        ):
            raise ValueError("wrong stage8 policy")
        bindings["experiment"] = experiment["id"]
        choices = pin.get("replay_choices", True)
        if type(choices) is not bool:
            raise ValueError("invalid replay mode")
        if not choices:
            bindings["replay_choices"] = False
    work = workspace(root)
    manifest = manifest_for(root, expected)
    inputs = manifest if choices else calendar_inputs(manifest)
    events = partial(replay_events, replay_choices=choices)
    with owner_lock(work.root):
        index = work.root / "session.json"
        run = None
        if not index.exists() and (
            (work.root / "result.json").exists()
            or ((work.root / "runs").exists() and any((work.root / "runs").iterdir()))
        ):
            raise ValueError("missing session index")
        if index.exists():
            pin = load("session", work.root)["data"]
            if (
                pin["cohort"] != expected
                or pin["dataset"] != manifest["dataset_id"]
                or pin.get("experiment") != bindings.get("experiment")
                or pin.get("replay_choices", True) is not choices
            ):
                raise ValueError("cohort mismatch")
            run = resume_run(work, pin["id"])
            state = run.read()
            if state["dataset"] != manifest["dataset_id"] or state["profile"] != "A":
                raise ValueError("different run")
            if state["status"] == "complete":
                if (work.root / "result.json").exists() and load("result", work.root)[
                    "data"
                ]["session"] != pin:
                    raise ValueError("different result")
                return state
            if state["status"] == "uncertain":
                raise ValueError("unresolved dispatch")
        info = load("consent", work.root)["data"]
        quote = json.loads(
            json.dumps(estimate(inputs, [resolve_profile("A")]), default=str)
        )
        if candidate and "arm" in experiment["data"]:
            from .stage9 import validate_scope

            validate_scope(info, experiment)
            quote["scope"] = info["scope"]
        elif "scope" in info:
            raise ValueError("unexpected context trial")
        if info["dataset"] != manifest["dataset_id"] or quote != info["estimate"]:
            raise ValueError("approval mismatch")
        if run and pin["series"] != info["receipt"]["series_id"]:
            raise ValueError("series mismatch")
        for key in EVIDENCE:
            load(key, work.root, info["receipt"]["evidence"][key])
        options = dict(compare_policy=True) if candidate else {}
        if candidate and info.get("experiment") != bindings["experiment"]:
            raise ValueError("approval for another experiment")
        with (trial or DevBridge)(
            dict(info, provision=preflight and run is None), root, **options
        ) as client:
            if "scope" in info:
                from .stage9 import check_identity
                from dataclasses import asdict

                protocol = load(
                    "protocol", root.parent, experiment["data"]["protocol"]
                )["data"]
                check_identity(
                    protocol["identity"],
                    dict(
                        asdict(client.identity),
                        projection_digest=client.policy_fingerprint,
                        schema_digest=experiment["data"]["schema"],
                    ),
                )
            if preflight:
                return dict(status="ready", calls=quote["profiles"]["A"]["calls"])
            if run is None:
                run = create_run(work, manifest, "A")
                publish(
                    "session",
                    dict(
                        id=run.run_id,
                        cohort=expected,
                        dataset=manifest["dataset_id"],
                        series=client.series_id,
                        **bindings,
                    ),
                    work.root,
                )
            if "scope" in info:
                with client.codec(run):
                    return replay(run, manifest, client, events=events)
            return replay(run, manifest, client, events=events)
