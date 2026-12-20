"""One private stdio session on DEV. Only app-generated profile A requests can leave."""

import json
import os
import sys
from base64 import b64decode, b64encode
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from tempfile import NamedTemporaryFile

from app import responses_planner
from app.core import digest
from app.evaluation_cli import _base
from app.evaluation_context import encode

if __package__ != "app":
    from .stage9_context import pack_projected
from app.evaluation_state import identifier, private_directory
from app.instance import _private_doc, calendar_binding_digest, load_instance
from app.planner import PlannerInput
from app.runtime_contract import SCHEMAS, RuntimeFailure


def reply(**data):
    print(json.dumps(data, ensure_ascii=False), flush=True)


def receive():
    line = sys.stdin.buffer.readline(8_000_001)
    if not line:
        raise EOFError
    if len(line) > 8_000_000 or not line.endswith(b"\n"):
        raise ValueError("frame")
    return json.loads(line)


def provide(instance, binding, info, pin_factory=None, policy=None):
    # The receipt is scoped independently of the ordinary DEV evaluation.
    from app.evaluation_profiles import resolve_profile

    if pin_factory is None:
        from app.evaluation_profiles import experiment_pin as pin_factory
    receipt = info["receipt"]
    series = identifier(receipt["series_id"])
    profile = resolve_profile("A")
    base = _base(instance, binding)
    base.check_admission()
    pins = {"A": pin_factory(base, profile, local_policy=policy)[1]}
    quote = dict(
        dataset=info["dataset"],
        profiles=pins,
        binding=calendar_binding_digest(binding),
        estimate=info["estimate"],
    )
    if "scope" in info:
        if (
            info["scope"] != info["estimate"].get("scope")
            or info["experiment"] != info["scope"]["experiment"]
        ):
            raise ValueError("wrong trial scope")
    elif "scope" in info["estimate"]:
        raise ValueError("missing trial scope")
    expiry = datetime.fromisoformat(receipt["valid_until"])
    now = datetime.now(timezone.utc)
    if (
        receipt["estimate_id"] != digest(quote)
        or receipt["dataset"] != info["dataset"]
        or receipt["profiles"] != pins
        or receipt["binding"] != quote["binding"]
        or not info.get("retire")
        and not now < expiry <= now + timedelta(hours=6)
    ):
        raise ValueError("scope")
    parent = private_directory(instance.directory / "evaluation")
    provision = info.get("provision") is True and not info.get("retire")
    root = private_directory(parent / ("local-" + series), create=provision)
    file = root / "evaluation-approval.json"
    if provision and not file.exists():
        with NamedTemporaryFile("w", dir=root) as tmp:
            json.dump(receipt, tmp)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.link(tmp.name, file)
    if _private_doc(file) != receipt:
        raise ValueError("other approval")
    return file


def serve(factory, pin_factory, policy):
    from app.evaluation_profiles import live_binding, resolve_profile

    os.umask(0o077)
    instance = load_instance()
    binding = live_binding(instance)
    reply(ready=True)
    info = receive()
    path = provide(instance, binding, info, pin_factory, policy)
    series = info["receipt"]["series_id"]
    if info.get("retire"):
        path.unlink()
        path.parent.rmdir()
        reply(retired=True)
        return
    planner = factory(
        instance,
        binding,
        resolve_profile("A"),
        info["dataset"],
        local_series=series,
        local_policy=policy,
    )
    reply(
        identity=asdict(planner.identity),
        activation=planner.activation_key,
        policy=planner.projection.policy_fingerprint,
        context_limit=planner._context, output_limit=planner._output,
    )
    instructions = (
        policy if policy is not None else (SCHEMAS / "agenda_plan.md").read_text()
    )
    schema = globals().get("CALENDAR_SCHEMA") or json.loads((SCHEMAS / "agenda_plan.json").read_text())
    request = restore = None
    sent = False

    def capture(status, raw, elapsed):
        if status != 200:
            reply(
                error=responses_planner.provider_error_code(status, raw), rejected=status, seconds=elapsed
            )
        else:
            reply(raw=b64encode(raw).decode(), seconds=elapsed)

    while True:
        msg = receive()
        op = msg["op"]
        if op == "project":
            planner.check_admission()
            view, restore = planner.projection(msg["snapshot"])
            request = PlannerInput(
                (
                    pack_projected(
                        msg["snapshot"], view, info["scope"]["arm"], msg["positions"]
                    )[0]
                    if "scope" in info
                    else encode(view, planner.profile)[0]
                ),
                instructions,
                schema,
            )
            sent = False
            reply(
                view=view,
                wire=planner.wire_hash(request),
                input_id=digest(asdict(request)),
            )
        elif op == "restore" and restore:
            try:
                reply(plan=restore(msg["plan"]))
            except RuntimeFailure as error:
                if not globals().get("CALENDAR_SCHEMA") or error.code not in (
                    "planner_projection_prose_invalid", "planner_projection_reference_invalid"
                ):
                    raise
                # A known failure after receipt cannot be dispatched again.
                reply(error=error.code)
        elif (
            op in ("dispatch", "recover")
            and request
            and not sent
            and msg["wire"] == planner.wire_hash(request)
        ):
            sent = True
            if op == "dispatch":
                answer = planner.plan_recorded(request, capture)
            else:
                answer = planner.recover_response(
                    request, b64decode(msg["raw"], validate=True), msg["seconds"]
                )
            reply(answer=asdict(answer), usage=planner.last_usage)
        else:
            raise ValueError("unexpected command")


def main(factory, pin_factory, policy):
    try:
        serve(factory, pin_factory, policy)
    except EOFError:
        pass
    except Exception as exc:
        error = exc.code if isinstance(exc, RuntimeFailure) else type(exc).__name__
        # This client can be streamed to an older installed application.
        classify = getattr(responses_planner, 'response_limit_code', None)
        limit = classify(exc) if classify is not None else None
        if limit is None:
            reply(error=error)
        else:
            reply(error=error, response_limit=limit)
