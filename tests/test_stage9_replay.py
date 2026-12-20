from unittest import TestCase
from unittest.mock import patch
from types import SimpleNamespace
from local_eval.stage9 import validate_scope
from local_eval.stage9_probe import compare_wire
from local_eval.bridge import DevBridge
from app.core import digest
from app.planner import PlannerInput


class Replay(TestCase):
    def test_dispatch_is_bound(self):
        exp = dict(id="one", data=dict(arm="B", code="hash"))
        info = dict(
            experiment="one",
            dataset="data",
            receipt=dict(series_id="series"),
            scope=dict(arm="B", code="hash", experiment="one"),
        )
        validate_scope(info, exp)
        with self.assertRaises(ValueError):
            validate_scope(info, dict(exp, data=dict(arm="C", code="hash")))
        client = DevBridge(info)
        req = PlannerInput("compact", "same", {})
        client.input_id = digest(dict(prompt="different"))
        with self.assertRaises(ValueError):
            client.wire_hash(req)

    def test_legend_and_core(self):
        compare_wire('a\n{"data":{"past_index":[1]}}', 'a\n{"data":{}}')
        for bad in ['b\n{"data":{}}', 'a\n{"data":{"unexpected":1}}']:
            with self.assertRaises(ValueError):
                compare_wire('a\n{"data":{}}', bad)

    def test_adapter_restored(self):
        from app import evaluation_context as ec

        orig = ec.encode
        client = DevBridge(
            dict(dataset="x", receipt=dict(series_id="r"), scope=dict(arm="B"))
        )
        with client.codec(None):
            self.assertNotEqual(ec.encode, orig)
        self.assertIs(ec.encode, orig)

    def test_fold_keys_are_unique(self):
        from local_eval.stage9_probe import key_time
        from local_eval.storage import local

        self.assertNotEqual(
            *[key_time(local("2026-10-25T02:00:00+" + x)) for x in ("02:00", "01:00")]
        )

    def test_identity_change(self):
        from local_eval.stage9 import check_identity

        with self.assertRaises(ValueError):
            check_identity(
                dict(projection_digest="trusted"), dict(projection_digest="other")
            )

    def test_two_snapshots_resume(self):
        import test_evaluation_replay as fixture
        from app.evaluation_replay import replay
        from app.evaluation_state import create_run
        from app.planner import PlannerOutput, PlannerIdentity
        from app.evaluation_context import _substitute
        from test_agenda import item, plan
        from dataclasses import asdict

        f = fixture.ReplayTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.put(0.5)
        f.put(2.5, upstream_id="another")
        manifest = f.archive.freeze(fixture.START, fixture.END)

        class Stub(DevBridge):
            policy_fingerprint = "test"
            identity = PlannerIdentity(
                "fixture", "local", "gpt-6.1-sol", "high", "v1", "v1", "v1"
            )

            def check_admission(self):
                pass

            def call(self, msg, receive=None):
                if msg["op"] == "restore":
                    return dict(plan=msg["plan"])
                self.snap = msg["snapshot"]
                return dict(view=self.snap, wire="fake", input_id="fake")

            def wire_hash(self, req):
                return digest(asdict(req))

            def plan_recorded(self, req, receive):
                self.seen.append(len(self.snap["agenda"]))
                refs = self.packed[1]
                raw = plan(self.snap, [item(self.snap)])
                short = _substitute(raw, refs.aliases.__getitem__)
                self.last_usage = None
                return PlannerOutput(
                    fixture.wire_plan(self.snap, short["items"]), self.wire_hash(req), len(req.prompt), 1, 23, 12, 0.1
                )

        for arm in "BC":
            model = Stub(
                dict(
                    dataset=manifest["dataset_id"],
                    receipt=dict(series_id="series"),
                    scope=dict(arm=arm),
                )
            )
            model.projection = model
            model.seen = []
            run = create_run(f.ws, manifest, "A")
            with model.codec(run):
                from app.agenda import materialize_plan

                def interrupt(*args, **kw):
                    if model.seen:
                        raise KeyboardInterrupt
                    return materialize_plan(*args, **kw)

                with patch("app.agenda.materialize_plan", side_effect=interrupt):
                    with self.assertRaises(KeyboardInterrupt):
                        replay(run, manifest, model)
                self.assertEqual(replay(run, manifest, model)["status"], "complete")
            self.assertEqual(model.seen, [0, 1])
            self.assertTrue(f.rows(run, "model")[0]["reused"])

    def test_partial_run_not_sealed(self):
        from pathlib import Path
        from local_eval.stage9 import run_arm

        with (
            patch(
                "local_eval.results.snapshot",
                return_value=dict(
                    status="uncertain",
                    known_usd="0.42",
                    unknown_calls=1,
                    unresolved_dispatch=True,
                ),
            ),
            patch(
                "local_eval.results.seal",
                side_effect=AssertionError("partial run must not seal"),
            ),
        ):
            report = run_arm(Path("/unused"), "C", None, "report")
            self.assertTrue(report["unresolved_dispatch"])
            self.assertEqual(report["known_usd"], "0.42")
