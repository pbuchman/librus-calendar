"""Rebuild accepted states in a temporary simulation without provider access."""

from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
import json, tempfile, copy
from app import agenda
from app.evaluation_state import simulated_time, create_run, database
from app.evaluation_calendar import VirtualCalendar
from app.agenda_incremental import assemble_incremental_snapshot
from app.planner_projection import PlannerProjection
from app.evaluation_replay import _simulate
from .baseline import replay_events, manifest_for
from .policy_run import trial_workspace
from .storage import local
from .results import current
from .stage9_context import pack_projected, protection, split
from .stage9 import receipts, prepare, publish
from .full_replay import candidate


def full_size(wire):
    from app.planner import PlannerInput, PlannerIdentity
    from app.responses_planner import ResponsesPlanner, approved_fingerprint

    policy = candidate().read_text()
    schema = json.loads((agenda.SCHEMAS / "agenda_plan.json").read_text())
    identity = PlannerIdentity(
        "openai-responses", "offline", "gpt-6.1-sol", "high", "v1", "v1", "v1"
    )
    meter = SimpleNamespace(
        identity=identity,
        _approved=approved_fingerprint(identity, policy, schema),
        _context=400_000,
        _output=32768,
    )
    return len(ResponsesPlanner.request_body(meter, PlannerInput(wire, policy, schema)))


def key_time(instant):
    from datetime import UTC

    return instant.astimezone(UTC)


def compare_wire(b, c):
    left, body = b.rsplit("\n", 1)
    right, other = c.rsplit("\n", 1)
    record = json.loads(body)
    record["data"].pop("past_index", None)
    if left != right or record != json.loads(other):
        raise ValueError("core mismatch")


def probe(root: Path, expected: str, *, save=True) -> dict:
    import tiktoken

    enc = tiktoken.get_encoding("o200k_base")
    protocol = prepare(root, expected)
    d = root / "stage8"
    _, src = current(d)
    calls = {key_time(t): r for t, r in receipts(d)}
    with database(src.state_path, "simulation:" + src.run_id, readonly=True) as db:
        plans = {
            key_time(local(r[0])): (r[1], json.loads(r[2]), json.loads(r[3]))
            for r in db.execute(
                "select created_at,id,payload,metadata from agenda_plans where status='applied' order by created_at"
            )
        }
    manifest = manifest_for(d, expected)
    project = PlannerProjection(bytes(32)).for_evaluation()
    records = []

    def inspect_state(self, instant):
        self.calendar = agenda.read_calendar(self.store, self.runtime)
        if key_time(instant) not in plans:
            return {"status": "unchanged"}
        pid, plan, meta = plans[key_time(instant)]
        snap, checkpoint = assemble_incremental_snapshot(
            self.store,
            self.calendar,
            current=instant,
            owner_email=self.store.config.calendar_owner,
            enforce_budget=False,
        )
        if snap["snapshot_hash"] != plan["snapshot_hash"]:
            raise ValueError("state mismatch")
        original = copy.deepcopy(plan)
        if key_time(instant) in calls:
            r = calls[key_time(instant)]
            view, _ = project(snap)
            positions = protection(snap, self.store.db)
            wires = {a: pack_projected(snap, view, a, positions)[0] for a in "BC"}
            compare_wire(wires["B"], wires["C"])
            core, idx = split(
                snap, instant, {snap["agenda"][i]["id"] for i in positions}
            )
            hidden = {row["id"] for row in idx}
            refs = [
                item["operation"]
                for item in plan["items"]
                if hidden.intersection(
                    [item["action_id"]] + item.get("candidate_action_ids", [])
                )
            ]
            original_tokens = len(enc.encode_ordinary(agenda.agenda_prompt(view)))
            actual = r["usage"]["input_tokens"]
            records.append(
                dict(
                    stamp=instant.isoformat(),
                    actual=actual,
                    index=len(idx),
                    retained=len(core["agenda"]),
                    refs=refs,
                    sizes={a: full_size(w) for a, w in wires.items()},
                    **{
                        a: actual - original_tokens + len(enc.encode_ordinary(w))
                        for a, w in wires.items()
                    },
                )
            )
            for a, b in zip(
                original["items"], r["answer"]["plan"]["items"], strict=True
            ):
                for k in set(a) - set(b):
                    del a[k]
                if b["action_id"] is None:
                    a["action_id"] = None
                if a["reason"].endswith(b["reason"]):
                    a["reason"] = b["reason"]
        checkpoint.update(
            request_hash=meta["request_hash"], input_bytes=meta["input_bytes"]
        )
        output = agenda.materialize_plan(
            self.store,
            snap,
            original,
            self.calendar,
            current=instant,
            checkpoint=checkpoint,
            planner_key=meta["planner_key"],
            metadata=meta,
        )
        if output["plan_id"] != pid or output["items"] != plan["items"]:
            raise ValueError("materialization mismatch")
        return output

    def schedule(m):
        for e in replay_events(m):
            if key_time(e[1]) in plans or e[2] or e[-1]:
                yield e

    with (
        tempfile.TemporaryDirectory(dir=root / "stage9") as tmp,
        patch.object(agenda.AgendaPlanner, "run", inspect_state),
        patch("socket.socket.connect", side_effect=AssertionError("offline")),
    ):
        schemas = Path(tmp) / "schemas"
        schemas.mkdir()
        (schemas / "agenda_plan.md").write_bytes(candidate().read_bytes())
        (schemas / "agenda_plan.json").write_bytes(
            (agenda.SCHEMAS / "agenda_plan.json").read_bytes()
        )
        run = create_run(trial_workspace(Path(tmp)), manifest, "A")
        with (
            patch.object(agenda, "SCHEMAS", schemas),
            run.owner(),
            run.store() as store,
        ):
            _simulate(
                run,
                manifest,
                SimpleNamespace(engine=SimpleNamespace(projection=None)),
                VirtualCalendar(store),
                simulated_time,
                store,
                schedule,
            )
    if len(records) != len(calls):
        raise ValueError("incomplete offline replay")
    period = [r for r in records if r["stamp"][:10] >= protocol["since"]]
    if save:
        publish("probe", records, root / "stage9")
    return dict(
        calls=len(records),
        school=len(period),
        links=sum(len(r["refs"]) for r in period),
        counts={k: sum(r[k] for r in period) for k in ("actual", "B", "C", "index")},
        full={k: sum(r[k] for r in records) for k in ("actual", "B", "C")},
    )
