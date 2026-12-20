import unittest

from local_eval.baseline import replay_events


class BaselineTests(unittest.TestCase):
    def test_exact_cutoff_no_roundup(self):
        data = dict(
            start="2026-10-25",
            cutoff="2026-10-25T02:25:00.000000+00:00",
            versions=[
                dict(
                    source={"id": "a", "deleted": False},
                    fingerprint="x",
                    visible_at="2026-10-25T02:18:00.000000+00:00",
                )
            ],
            choices=[],
        )
        seq = list(replay_events(data))
        self.assertEqual(len(seq), 5)
        self.assertEqual(sum(len(s[-1]) for s in seq), 0)
        self.assertEqual(seq[-1][1].hour, 3)


class MatchTests(unittest.TestCase):
    def setUp(self):
        self.a = dict(
            id="a",
            state="active",
            title="School visit",
            start="2026-10-10",
            end="2026-10-11",
            sources=[["s", "h"]],
            changes=[],
        )

    def test_title_change_is_not_missing(self):
        from local_eval.results import pair_events

        pairs = pair_events([self.a], [dict(self.a, id="b", title="Visit")])
        self.assertEqual(len(pairs), 1)
        self.assertEqual(pairs[0]["diff"], ["wrong_title"])

    def test_shared_source_does_not_merge_two_actions(self):
        from local_eval.results import pair_events

        pairs = pair_events(
            [self.a],
            [
                dict(self.a, id="b", title="Visit"),
                dict(self.a, id="c", title="Prepare"),
            ],
        )
        self.assertEqual(len(pairs), 3)
        self.assertTrue(all(p["ambiguous"] for p in pairs))

    def test_time_exclusion_is_distinct_from_final_state(self):
        from local_eval.results import evidence

        seen = {("s", "h"): "2026-10-01T10:00:00.000000+00:00"}
        self.assertEqual(evidence(self.a, seen), "available")
        self.assertEqual(evidence(self.a, seen, "2026-10-01T09:00:00Z"), "late")
        self.assertEqual(evidence(self.a, {}), "missing_version")


class OfflineBaseline(unittest.TestCase):
    def setUp(self):
        import json
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        from test_evaluation_history import LEARNER, source
        from test_evaluation_replay import START

        from app.core import digest
        from app.evaluation_history import _payload
        from local_eval.baseline import (
            EVIDENCE,
            estimate,
            manifest_for,
            resolve_profile,
        )
        from local_eval.frozen import publish
        from local_eval.storage import signature
        from local_eval.timeline import freeze

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = self.root = Path(tmp.name).resolve()
        (root / "sol").mkdir(mode=0o700)
        block = patch("socket.socket.connect", side_effect=AssertionError("network"))
        self.guard = block.start()
        self.addCleanup(block.stop)
        src = _payload(source(published_at=START.isoformat()))
        stamp = "2030-03-06T00:10:00.000000+00:00"
        end = "2030-03-06T04:30:01.000000+00:00"
        row = dict(
            sid=src["id"],
            key=digest(src["id"]),
            source=src,
            observed=stamp,
            visible=stamp,
            version=1,
            signature=signature(src),
            kind=src["kind"],
            precision="observed",
        )
        sid = publish(
            "sources",
            dict(learner=LEARNER, cutoff=end, rows=[row], stats=dict(gaps=[])),
            root,
        )
        publish(
            "reference",
            dict(
                source_id=sid,
                ids=[],
                google=[],
                reference=dict(events=[]),
                operations=[],
                observed=end,
            ),
            root,
        )
        (root / "choices.jsonl").write_text(
            json.dumps(dict(record="header", learner=LEARNER, observed=end))
            + '\n{"record":"end"}\n'
        )
        self.key = freeze(root)
        data = manifest_for(root, self.key)
        quote = json.loads(
            json.dumps(estimate(data, [resolve_profile("A")]), default=str)
        )
        publish(
            "consent",
            dict(
                dataset=data["dataset_id"],
                estimate=quote,
                receipt=dict(
                    series_id="a" * 32,
                    evidence={
                        name: publish(name, {"fiction": True}, root / "sol")
                        for name in EVIDENCE
                    },
                ),
            ),
            root / "sol",
        )

    def test_invalid_time_does_not_hold_other_items_or_next_hour_after_resume(self):
        from test_agenda import action, item
        from test_evaluation_history import source
        from test_evaluation_replay import Fiction

        from app.core import digest
        from app.evaluation_history import _payload
        from app.evaluation_replay import replay
        from app.evaluation_state import create_run
        from local_eval.baseline import manifest_for, replay_events, workspace
        from local_eval.results import collect, progress
        from local_eval.storage import signature

        data = manifest_for(self.root, self.key)
        first = data["versions"][0]
        second = _payload(
            source(upstream_id="second", published_at=first["visible_at"])
        )
        stamp = "2030-03-06T02:05:00.000000+00:00"
        data["versions"].append(
            dict(
                first,
                source=second,
                visible_at=stamp,
                observed_at=stamp,
                fingerprint=signature(second),
            )
        )
        data.pop("dataset_id")
        data["dataset_id"] = digest(data)
        run = create_run(workspace(self.root), data, "A")
        bad = dict(action(), start="2030-03-11", due_at="2030-03-12T00:00:00+01:00")
        model = Fiction(
            lambda s: [item(s, action=dict(bad, due_at="2030-03-12T00:01:00+01:00")),
                       item(s, action=bad)] if len(model.calls) == 1 else [item(s)]
        )

        # Interrupt after partial review was recorded, before the next hour.
        def schedule(m):
            for entry in replay_events(m):
                if entry[0].startswith("2030-03-06T02:00"):
                    raise InterruptedError()
                yield entry

        with self.assertRaises(InterruptedError):
            replay(run, data, model, events=schedule)
        self.assertEqual(len(model.calls), 1)
        self.assertEqual(progress(run, 5)["events"], 1)
        state = replay(run, data, model, events=replay_events)
        self.assertEqual(len(model.calls), 2)
        self.assertEqual(len(model.calls[-1][0]["sources"]), 1)
        result = collect(run, data, progress(run, state["ticks"]))
        self.assertEqual(result["stats"]["validation_errors"], 0)
        self.assertEqual(result["stats"]["deferred_hours"], 0)
        self.assertEqual(result["stats"]["unhandled"], 0)
        self.assertEqual(len(result["events"]), 2)

    def test_resume_restores_received_answer_before_hour_was_saved(self):
        from unittest.mock import patch

        from test_agenda import action, item
        from test_evaluation_replay import Fiction

        from app.evaluation_replay import replay
        from app.evaluation_state import create_run
        from app.runtime_contract import RuntimeFailure
        from app.agenda import validate_agenda_plan
        from local_eval.baseline import manifest_for, replay_events, workspace
        from local_eval.results import collect, progress

        data = manifest_for(self.root, self.key)
        run = create_run(workspace(self.root), data, "A")
        midnight = dict(action(), start="2030-03-11", due_at="2030-03-12T00:00:00+01:00")
        model = Fiction(lambda s: [item(s, action=midnight)])

        def legacy(plan, snapshot, **kwargs):
            if plan["items"]:
                raise RuntimeFailure("invalid_analysis_temporal_fields")
            return validate_agenda_plan(plan, snapshot, **kwargs)

        with (
            # A pre-fix failure after journaling the response, before persistence.
            patch("app.agenda.validate_agenda_plan", side_effect=legacy),
            self.assertRaisesRegex(RuntimeFailure, "invalid_analysis_temporal_fields"),
        ):
            replay(run, data, model, events=replay_events)
        self.assertEqual(len(model.calls), 1)
        state = replay(run, data, model, events=replay_events)
        self.assertEqual(len(model.calls), 1)
        result = collect(run, data, progress(run, state["ticks"]))
        self.assertEqual(result["stats"]["unhandled"], 0)
        self.assertEqual(result["stats"]["validation_errors"], 0)
        self.assertEqual(result["stats"]["deferred_hours"], 0)
        self.assertEqual(len(result["events"]), 1)

    def test_one_run_complete_reuse_and_all_views(self):
        from unittest.mock import patch

        from test_evaluation_replay import Fiction

        from local_eval.baseline import run_baseline
        from local_eval.frozen import load
        from local_eval.results import baseline_view, seal
        from local_eval.web import env

        model = Fiction()
        model.series_id = "a" * 32
        with patch("local_eval.baseline.DevBridge") as start:
            start.return_value.__enter__.return_value = model
            result = run_baseline(self.key, root=self.root)
            self.assertEqual(result["status"], "complete")
            self.assertEqual(len(model.calls), 1)
            key = seal(self.root)
            self.assertEqual(seal(self.root), key)
            self.assertEqual(run_baseline(self.key, root=self.root), result)
            start.assert_called_once()
        pin = load("sources", self.root)
        for tab in ("calendar", "diff", "history", "choices"):
            q = dict(tab=tab)
            view = baseline_view(pin, q, self.root)
            self.assertEqual(len(view["pairs"]), 1)
            self.assertTrue(view["ready"])
            self.assertIn(
                "Baseline",
                env.get_template("baseline.html").render(
                    pages={"baseline": "Baseline"},
                    page="baseline",
                    pin=pin,
                    q=q,
                    **view,
                ),
            )
        q = dict(case=view["pairs"][0]["key"])
        html = env.get_template("baseline.html").render(
            pages={"baseline": "Baseline"},
            page="baseline",
            pin=pin,
            q=q,
            **baseline_view(pin, q, self.root),
        )
        self.assertIn("Produkcja", html)
        self.assertIn("zgodna wersja", html)
        self.guard.assert_not_called()

    def test_changed_cohort_blocks_start(self):
        from unittest.mock import patch

        from local_eval.baseline import run_baseline

        with patch("local_eval.baseline.DevBridge") as start:
            with self.assertRaises(ValueError):
                run_baseline("f" * 64, root=self.root)
            start.assert_not_called()

    def test_missing_evidence_and_orphan_run_never_contact_dev(self):
        from unittest.mock import patch

        from local_eval.baseline import run_baseline

        with patch("local_eval.baseline.DevBridge") as start:
            (self.root / "sol" / "funding.json").unlink()
            with self.assertRaises(FileNotFoundError):
                run_baseline(self.key, root=self.root)
            (self.root / "sol" / "runs" / "test").mkdir(parents=True)
            with self.assertRaisesRegex(ValueError, "session index"):
                run_baseline(self.key, root=self.root)
            start.assert_not_called()

    def test_decision_isolated_at_click(self):
        data = dict(
            start="2026-12-15",
            cutoff="2026-12-15T13:00:00.000000+00:00",
            versions=[
                dict(
                    source={"id": "a", "deleted": False},
                    fingerprint="x",
                    visible_at="2026-12-15T10:01:00.000000+00:00",
                )
            ],
            choices=[
                dict(key=str(i), verified=True, sources=[["a", "x"]], stamp=stamp)
                for i, stamp in enumerate(
                    ["2026-12-15T10:05:00Z", "2026-12-15T11:01:00Z"]
                )
            ],
        )
        self.assertEqual(
            [f["replayable"] for _, _, f, _, _ in replay_events(data) if f],
            [False, True],
        )


class ComparisonCoverage(unittest.TestCase):
    def test_exact_and_late_operations_and_identical_titles(self):
        from local_eval.results import evaluate

        def event(identity):
            return dict(
                id=identity,
                state="active",
                title="Trip",
                start="2030-10-10",
                end="2030-10-11",
                sources=[["s", "h"]],
                changes=[],
            )

        a, b = event("a"), event("b")

        def change(e, at):
            return dict(e, changes=[], at=at, action="create")

        a["changes"] = [change(a, "2030-10-02T10:00:00Z")]
        b["changes"] = [change(b, "2030-10-03T10:00:00Z")]
        google = [event("a"), event("b")]
        ref = dict(
            reference=dict(events=[a, b]),
            google=google,
            ids=["a", "b"],
            operations=[
                dict(id=e["id"], at=e["changes"][0]["at"], action="create")
                for e in (a, b)
            ],
        )
        result = dict(
            events=[event("c")],
            observations=[
                dict(id="s", content_hash="h", stamp="2030-10-03T09:00:00.000000+00:00")
            ],
        )
        pairs = evaluate(result, ref)
        self.assertEqual(len(pairs), 3)
        self.assertEqual(sum(bool(p["prod"]) for p in pairs), 2)
        self.assertEqual(sum(bool(p["sol"]) for p in pairs), 1)
        self.assertEqual(
            {op["evidence"] for p in pairs for op in p["history"]},
            {"late", "available"},
        )
        self.assertTrue(all(p["ambiguous"] for p in pairs))


class ForwardReplayTests(unittest.TestCase):
    def setUp(self):
        stamp = '2026-10-25T01:00:00.000000+00:00'
        self.data = dict(start='2026-10-25', cutoff='2026-10-25T02:25:00.000000+00:00',
                         choices=[dict(key='d', stamp=stamp)],
                         versions=[dict(source=dict(id='a', deleted=False), version='v',
                                        visible_at=stamp, fingerprint='x')])

    def test_forward_replay_equal_clock(self):
        from copy import deepcopy
        before = deepcopy(self.data)
        events = list(replay_events(self.data, replay_choices=False))
        self.assertEqual(len(events), 5)
        self.assertEqual([x[1].hour for x in events], [0,1,2,2,3])
        self.assertEqual(events[3][-1], self.data['versions'])
        self.assertFalse(any(c or tie for _, _, c, tie, _ in events))
        self.assertEqual(self.data, before)

    def test_seal_rejects_mixed_history(self):
        from local_eval.results import validate_forward
        events = list(replay_events(self.data, replay_choices=False))
        hours = [row[0] for row in events]
        seen = [dict(id='a', version='v', content_hash='x', stamp=hours[3])]
        validate_forward(self.data, hours, seen)
        for stamps, obs in [(hours[::-1], seen), (hours[:-1], seen), (hours, []),
                            (hours, [dict(seen[0], stamp=hours[2])]),
                            (hours, [dict(seen[0], version='other')])]:
            with self.assertRaises(ValueError):
                validate_forward(self.data, stamps, obs)
