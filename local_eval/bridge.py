"""Local end of an authenticated private stream to the approved DEV client."""

from contextlib import contextmanager
import inspect
import json
import subprocess
from base64 import b64decode, b64encode
from dataclasses import asdict
from pathlib import Path

from app import evaluation_profiles
from app.core import digest
from app.evaluation_profiles import resolve_profile
from app.planner import PlannerIdentity, PlannerOutput
from app.responses_planner import response_limit_failure
from app.runtime_contract import RuntimeFailure

from .storage import ROOT


class DevBridge:
    development = True
    profile = resolve_profile("A")

    def __init__(self, info, root=ROOT, *, compare_policy=False):
        self.compare_policy = compare_policy
        self.dataset = info["dataset"]
        self.series_id = info["receipt"]["series_id"]
        self.info = info
        self.root = root
        self.process = None

    def __enter__(self):
        # Run the checkout's receipt reader in-memory against the installed DEV app.
        from app.runtime_contract import SCHEMAS

        # The two isolated checkout packages contain different reviewed policies.
        # The normal DEV planner must still satisfy its own installed fingerprint.
        policy = (
            (SCHEMAS / "agenda_plan.md").read_text() if self.compare_policy else None
        )
        if getattr(self, "calendar_trial", False):
            if not self.compare_policy or self.info.get("scope", {}).get("arm") != "B":
                raise ValueError("wrong calendar trial")
            policy = self.trial_policy
        extra = ""
        if "scope" in self.info:
            from app import agenda_compact

            extra = inspect.getsource(agenda_compact) + "\n"
            if getattr(self, "calendar_trial", False):
                from app.agenda import agenda_policy
                # Both serializers must use the same policy header as this checkout.
                extra += inspect.getsource(agenda_policy) + "\nagenda.agenda_policy = agenda_policy\n"
        code = (
            extra
            + "__package__='app'\n"
            + "from app.evaluation_profiles import EVIDENCE, live_binding, resolve_profile\nfrom datetime import datetime, timezone\n"
            + f"LOCAL_POLICY={policy!r}\n"
            + inspect.getsource(evaluation_profiles.experiment_pin)
            + (self.schema_code() if getattr(self, "calendar_trial", False) else "")
            + inspect.getsource(evaluation_profiles.experiment_planner)
            + "\n"
            + Path(__file__).with_name("dev_client.py").read_text()
            + "\nmain(experiment_planner, experiment_pin, LOCAL_POLICY)\n"
        )
        self.process = subprocess.Popen(
            [self.root / "sol" / "transport"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )
        try:
            self.process.stdin.write(b64encode(code.encode()) + b"\n")
            self.process.stdin.flush()
            if not self.read()["ready"]:
                raise ValueError("bridge")
            init = self.call(self.info)
            if self.info.get("retire"):
                if not init["retired"]:
                    raise ValueError("retirement")
                return self
            self.identity = PlannerIdentity(**init["identity"])
            self.activation_key = init["activation"]
            self.policy_fingerprint = init["policy"]
            if getattr(self, "calendar_trial", False):
                self._context, self._output = init["context_limit"], init["output_limit"]
                if not 0 < self._output < self._context:
                    raise ValueError("invalid DEV input limits")
                self._approved = self.info["receipt"]["profiles"]["A"]
            self.projection = self
            if (
                self.identity.model != self.profile.model
                or self.identity.effort != self.profile.effort
            ):
                raise ValueError("profile")
            return self
        except BaseException:
            self.close()
            raise

    def close(self):
        self.process.stdin.close()
        self.process.stdout.close()
        try:
            self.process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()

    def __exit__(self, *args):
        self.close()

    def read(self, receive=None):
        line = self.process.stdout.readline(8_000_001)
        if not line or len(line) > 8_000_000:
            raise RuntimeFailure("evaluation_stream_lost")
        result = json.loads(line)
        if "error" in result:
            if receive and "rejected" in result:
                # Only propagate the application-classified denial, never a provider message.
                reason = result["error"].removeprefix("planner_")
                receive(
                    result["rejected"],
                    json.dumps({"error": {"code": reason}}).encode(),
                    result["seconds"],
                )
            if set(result) == {"error", "response_limit"}:
                failure = response_limit_failure(result["error"], result["response_limit"],
                                                 before_receipt=receive is not None)
                if failure is not None:
                    raise failure
            raise RuntimeFailure(result["error"])
        return result

    def call(self, data, receive=None):
        self.process.stdin.write(json.dumps(data, ensure_ascii=False).encode() + b"\n")
        self.process.stdin.flush()
        return self.read(receive)

    def check_admission(self):
        if self.process.poll() is not None:
            raise RuntimeFailure("evaluation_stream_lost")

    @contextmanager
    def codec(self, run):
        from app import evaluation_context
        from .stage9_context import restore_plan

        original = evaluation_context.encode, evaluation_context.restore
        self.run = run
        try:
            evaluation_context.encode = self.encode_trial
            evaluation_context.restore = restore_plan
            yield
        finally:
            evaluation_context.encode, evaluation_context.restore = original
            self.run = None

    def encode_trial(self, view, profile):
        if profile != self.profile or view is not self.projected:
            raise ValueError("unexpected projection")
        return self.packed

    def __call__(self, view, *, positions=None):
        msg = dict(op="project", snapshot=view)
        if "scope" in self.info:
            from .stage9_context import protection, pack_projected
            from app.evaluation_state import database

            if positions is None:
                with database(
                    self.run.state_path, "simulation:" + self.run.run_id, readonly=True
                ) as db:
                    positions = protection(view, db)
            msg["positions"] = positions
        res = self.call(msg)
        if "scope" in self.info:
            self.positions = msg["positions"]
            self.projected = res["view"]
            self.packed = pack_projected(
                view, self.projected, self.info["scope"]["arm"], msg["positions"]
            )
        self.wire, self.input_id = res["wire"], res["input_id"]
        return res["view"], lambda plan: self.call(dict(op="restore", plan=plan))[
            "plan"
        ]

    def wire_hash(self, request):
        if digest(asdict(request)) != self.input_id:
            raise ValueError("request mismatch")
        return self.wire

    def output(self, res):
        self.last_usage = res["usage"]
        return PlannerOutput(**res["answer"])

    def plan_recorded(self, request, receive):
        res = self.call(dict(op="dispatch", wire=self.wire_hash(request)), receive)
        receive(200, b64decode(res["raw"], validate=True), res["seconds"])
        return self.output(self.read())

    def recover_response(self, request, raw, elapsed):
        return self.output(
            self.call(
                dict(
                    op="recover",
                    wire=self.wire_hash(request),
                    raw=b64encode(raw).decode(),
                    seconds=elapsed,
                )
            )
        )
