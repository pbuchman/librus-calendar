"""One isolated calendar replay with the approved DEV client and compact B input."""

from contextlib import contextmanager
import hashlib
import inspect
from app.agenda_compact import local_protected_ids, restore_plan, with_position_tags, without_position_tags
from app.evaluation_state import database
from app.responses_planner import ResponsesPlanner
from app.calendar_plan import SCHEMA
from app.runtime_contract import SCHEMAS
from .bridge import DevBridge


def calendar_pin(original_pin, schema, base, profile, *, local_policy=None):
    # Runs in the temporary client. The installed planner still checks its own pin.
    from .responses_planner import approved_fingerprint

    if not local_policy or profile.name != "A":
        raise ValueError("missing trial policy")
    identity, _ = original_pin(base, profile, local_policy=local_policy)
    return identity, approved_fingerprint(identity, local_policy, schema)


class CalendarBridge(DevBridge):
    calendar_trial = True
    trial_schema = SCHEMA
    trial_policy = (SCHEMAS / "agenda_plan.md").read_text()

    def request_body(self, request):
        body = ResponsesPlanner.request_body(self, request)
        if hashlib.sha256(body).hexdigest() != self.wire_hash(request):
            raise ValueError("local and DEV request bodies differ")
        return body

    def schema_code(self):
        return (
            f"\nCALENDAR_SCHEMA={self.trial_schema!r}\nfrom functools import partial\n"
            + inspect.getsource(calendar_pin)
            + "\nexperiment_pin=partial(calendar_pin, experiment_pin, CALENDAR_SCHEMA)\n"
        )

    @contextmanager
    def codec(self, run):
        self.run = run
        try:
            yield
        finally:
            self.run = None

    def project_trial(self, snapshot, view):
        with database(self.run.state_path, "simulation:" + self.run.run_id, readonly=True) as db:
            locked = local_protected_ids(snapshot, db)
        positions = [i for i, row in enumerate(view["agenda"]) if row["id"] in locked]
        return self(view, positions=positions)

    def __call__(self, view, *, positions=None):
        projected, restore = super().__call__(with_position_tags(view), positions=positions)
        _, refs = self.packed
        return without_position_tags(projected), lambda plan: restore(restore_plan(plan, refs))
