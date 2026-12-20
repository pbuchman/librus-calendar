"""One isolated cumulative replay of the previously accepted policy."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from app.core import digest
from app.runtime_contract import SCHEMAS

from .frozen import load, publish
from .timeline import verify


def select(root, expected):
    """Pin copies of inputs only. Never copy a previous simulation or journal."""
    cohort = verify(root, expected)["baseline"]
    parent = root / "stage7.1"
    decision = load("reviewed-report-fiction-held-known-novel", parent)
    record = decision["data"]
    if record["result"] != "advance":
        raise ValueError("unapproved policy")
    protocol = load("protocol", parent, record["protocol"])["data"]
    load("owner-review", parent, record["owner_review"])
    policy = load("rules", parent, protocol["rules"])["data"]["candidate"]
    if protocol["cohort"] != cohort or digest(candidate().read_text()) != policy:
        raise ValueError("candidate or cohort changed")
    previous = load("result", root / "sol")
    first = previous["data"]
    if (
        first["session"]["cohort"] != cohort
        or first["stats"]["status"] != "complete"
        or first["session"]["dataset"] != protocol["dataset"]
    ):
        raise ValueError("unrelated previous replay")
    target = root / "stage8"
    target.mkdir(mode=0o700, exist_ok=True)
    index = load("baseline", root, cohort)
    for name in ("sources", "inputs", "reference", "baseline"):
        src = load(name, root, cohort if name == "baseline" else index["data"][name])
        publish(name, src["data"], target)
    verify(target, cohort)
    publish(
        "experiment",
        dict(
            cohort=cohort,
            decision=decision["id"],
            instructions=policy,
            schema=digest(json.loads((SCHEMAS / "agenda_plan.json").read_text())),
            previous=previous["id"],
        ),
        target,
    )
    return target


def candidate():
    return Path(__file__).with_name("agenda_plan_stage71.md")


def isolated(root):
    """Use a separate process so ordinary imports and the active planner stay unchanged."""
    if (
        SCHEMAS.parent.resolve()
        != (Path(__file__).resolve().parents[1] / "app").resolve()
    ):
        pin = load("experiment", root)["data"]
        if digest((SCHEMAS / "agenda_plan.md").read_text()) != pin["instructions"]:
            raise ValueError("wrong replay package")
        return
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        app = Path(tmp) / "app"
        shutil.copytree(
            SCHEMAS.parent, app, ignore=shutil.ignore_patterns("__pycache__", "*.pyc")
        )
        shutil.copyfile(candidate(), app / "schemas/agenda_plan.md")
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]))
        result = subprocess.run(
            [sys.executable, "-B", "-m", "local_eval", *sys.argv[1:]], cwd=tmp, env=env
        )
        raise SystemExit(result.returncode)
