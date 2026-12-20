"""Small fictional checks for the paired, local-only planner experiment."""

from unittest import TestCase

from local_eval.policy_check import check_protocol, score_case


def trial():
    return dict(
        group="known",
        family="one",
        steps=["h1"],
        sources=["alpha"],
        expected={"decision": ["create"], "calendar": ["one", "two"]},
    )


def protocol():
    return dict(
        versions={"alpha": "v1", "beta": "v2"},
        cases=[trial()],
        steps={"h1": {"alpha": "v1"}, "h2": {"beta": "v2"}},
    )


class ProtocolTests(TestCase):
    def test_group_by_family_and_source_not_only_exact_version(self):
        for other in (dict(family="two"), dict(sources=["beta"], steps=["h2"])):
            p = protocol()
            p["cases"].append(dict(trial(), group="held", **other))
            with self.assertRaises(ValueError):
                check_protocol(p)

    def test_missing_and_future_sources(self):
        check_protocol(protocol())
        for steps in ({"h1": {"alpha": "v2"}}, {"h1": {}, "h2": {"alpha": "v1"}}):
            with self.assertRaises(ValueError):
                check_protocol(dict(protocol(), steps=steps))

    def test_both_outcomes_and_multiplicity(self):
        expected = trial()["expected"]
        self.assertEqual(score_case(expected, None)["calendar"], "unknown")
        self.assertEqual(
            score_case(expected, dict(expected, calendar=["one"])),
            dict(decision="ok", calendar="wrong", reason="calendar"),
        )
        self.assertEqual(
            score_case(expected, dict(expected, calendar=["two", "one"]))["calendar"],
            "ok",
        )
        self.assertEqual(
            score_case(expected, dict(expected, calendar=["one", "two", "one"]))[
                "calendar"
            ],
            "wrong",
        )
        self.assertEqual(
            score_case(expected, dict(expected, decision=["review"]))["decision"],
            "wrong",
        )
        self.assertEqual(score_case(expected, {"calendar": []})["decision"], "unknown")

    def test_contrasts(self):
        from local_eval.policy_fixtures import contrasts

        variants = {
            name: (text, decision, calendar)
            for name, text, decision, calendar in contrasts()
        }
        for number in range(1, 8):
            left, right = [variants[f"p{number}{suffix}"] for suffix in "ab"]
            self.assertNotEqual(left[1:], right[1:])
        self.assertEqual(variants["p7a"][0], variants["p7b"][0])
        self.assertEqual(variants["p1b"][1:], variants["c1"][1:])
        self.assertEqual(variants["p4a"][1:], variants["c5"][1:])


class PairTests(TestCase):
    def test_refuse_changed_state_policy_or_wire_before_dispatch(self):
        from local_eval.policy_check import verify_pair

        base = dict(
            model="gpt-6.1-sol",
            effort="high",
            schema="schema",
            projection="mask",
            facts="history",
            instructions="old",
            wire="one",
            series="old-run",
        )
        other = dict(base, instructions="new", wire="two", series="new-run")
        verify_pair(base, other)
        for key in (
            "model",
            "effort",
            "schema",
            "projection",
            "facts",
            "instructions",
            "wire",
            "series",
        ):
            with self.subTest(key=key), self.assertRaises(ValueError):
                verify_pair(
                    base,
                    dict(
                        other,
                        **{
                            key: base[key]
                            if key in ("instructions", "wire", "series")
                            else "unexpected"
                        },
                    ),
                )

    def test_labels_and_reference_must_not_reach_model(self):
        from local_eval.policy_check import facts_hash

        for key in ("assessment", "expected", "reference", "prod", "grade"):
            with self.assertRaises(ValueError):
                facts_hash({"sources": [{"metadata": {key: []}}]})
        self.assertEqual(
            facts_hash({"policy_hash": "old", "snapshot_hash": "a", "agenda": []}),
            facts_hash({"policy_hash": "new", "snapshot_hash": "b", "agenda": []}),
        )

    def test_scoped_policy_pin_tracks_exact_text(self):
        from app.evaluation_profiles import resolve_profile, experiment_pin
        from app.planner import PlannerIdentity
        from types import SimpleNamespace

        base = SimpleNamespace(
            identity=PlannerIdentity(
                "fixture", "test", "gpt-6.1-sol", "high", "v1", "v1", "v1"
            ),
            development=True,
        )
        a, b = [
            experiment_pin(base, resolve_profile("A"), local_policy=text)
            for text in ("One", "Two")
        ]
        self.assertEqual(a[0], b[0])
        self.assertNotEqual(a[1], b[1])

    def test_inconsistent_client_echo_prevents_dispatch(self):
        from local_eval.bridge import DevBridge
        from app.planner import PlannerInput

        bridge = DevBridge(dict(dataset="fixture", receipt=dict(series_id="id")))
        bridge.input_id = "different"
        with self.assertRaisesRegex(ValueError, "request mismatch"):
            bridge.plan_recorded(PlannerInput("fixture", "instructions", {}), None)


class RunTests(TestCase):
    def test_select_once_and_separate_trials(self):
        from local_eval.policy_check import selected

        p = protocol()
        p["cases"].append(dict(trial(), family="other"))
        self.assertEqual(selected(p, "known"), ["h1"])
        self.assertEqual(selected(p, "held"), [])

    def test_missing_held_evidence_is_partial(self):
        from local_eval.policy_check import verdict

        self.assertEqual(verdict([]), "partial")
        self.assertEqual(
            verdict([dict(group="known", candidate="wrong", control="ok")]), "reject"
        )

    def test_completion_requires_controlled_blind_scores(self):
        from local_eval.policy_run import may_open_held

        records = [
            dict(group=g, candidate="ok", control="ok")
            for g, n in (("known", 5), ("fiction", 20))
            for _ in range(n)
        ]
        self.assertTrue(may_open_held(records))
        self.assertFalse(may_open_held(records[:-1]))
        records[0]["candidate"] = "wrong"
        self.assertFalse(may_open_held(records))

    def test_journal_reuses_response_and_rejects_other_wire(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from datetime import datetime, UTC
        from app.evaluation_replay import JournalPlanner
        from app.evaluation_state import create_run
        from app.planner import PlannerInput, PlannerIdentity, PlannerOutput
        from local_eval.policy_run import trial_workspace

        class Planner:
            identity = PlannerIdentity(
                "fixture", "local", "test", "high", "v1", "v1", "v1"
            )
            calls = 0

            def wire_hash(self, req):
                from app.core import digest

                return digest(req.instructions)

            def plan(self, req):
                self.calls += 1
                return PlannerOutput({}, self.wire_hash(req), 1, 1, 1, 1, 0.01)

        with TemporaryDirectory() as tmp:
            run = create_run(
                trial_workspace(Path(tmp).resolve()),
                dict(dataset_id="a" * 64, start="a", end="b"),
                "A",
            )
            provider = Planner()
            with run.owner():
                for text in ("one", "one", "two"):
                    planner = JournalPlanner(run, provider, "A")
                    planner.instant = datetime(2030, 3, 1, tzinfo=UTC)
                    request = PlannerInput("{}", text, {})
                    if text == "two":
                        with self.assertRaisesRegex(ValueError, "input_changed"):
                            planner.plan(request)
                    else:
                        planner.plan(request)
            self.assertEqual(provider.calls, 1)

    def test_projected_class_is_visible_before_fictional_dispatch(self):
        from app.planner_projection import PlannerProjection
        from local_eval.policy_run import require_fiction_class

        projection = PlannerProjection(bytes(32)).for_evaluation()
        snap = dict(snapshot_hash="1" * 64, learner=dict(id="test", class_id="4z"))
        view, _ = projection(snap)
        with self.assertRaisesRegex(ValueError, "class"):
            require_fiction_class(view)
        snap["learner"]["class_name"] = "4z"
        require_fiction_class(projection(snap)[0])

    def test_isolated_series_and_sealed_pre_step(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from local_eval.policy_run import prepare_fiction, restored, trial_workspace

        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self.assertNotEqual(
                trial_workspace(root / "control").directory("runs", create=True),
                trial_workspace(root / "candidate").directory("runs", create=True),
            )
            prepare_fiction(root)
            with restored(root, {"archive": {}}, "p5b") as (_, _, _, snap):
                self.assertEqual(snap["learner"]["class_name"], "4z")
                self.assertIn("6x", snap["sources"][0]["text"])
            with self.assertRaisesRegex(ValueError, "changed pre-step"):
                (root / "archive").mkdir()
                (root / "archive" / "1.db").write_bytes(b"changed")
                with restored(
                    root, {"archive": {"1": {"db": "old"}}, "archive_id": "a" * 32}, "1"
                ):
                    self.fail()

    def test_held_improvement_only_after_all_checks(self):
        from local_eval.policy_check import verdict

        records = [
            dict(group=g, candidate="ok", control="ok")
            for g, n in (("known", 5), ("fiction", 20), ("held", 6))
            for _ in range(n)
        ]
        self.assertEqual(verdict(records), "keep-control")
        records[-1]["control"] = "wrong"
        self.assertEqual(verdict(records), "advance")
        records[-2]["candidate"] = "unknown"
        self.assertEqual(verdict(records), "partial")
        records[-2]["candidate"] = "wrong"
        self.assertEqual(verdict(records), "reject")


class TransferTests(TestCase):
    def test_require_the_whole_pinned_experiment(self):
        from local_eval.policy_run import may_open_held
        from local_eval.policy_check import verdict

        counts = dict(known=5, fiction=20, novel=12, held=6)
        scores = [
            dict(group=g, control="ok", candidate="ok")
            for g, n in counts.items()
            for _ in range(n)
        ]
        self.assertTrue(may_open_held(scores, counts))
        self.assertFalse(
            may_open_held([s for s in scores if s["group"] != "novel"], counts)
        )
        self.assertEqual(verdict(scores, counts), "keep-control")
        scores[-1]["control"] = "wrong"
        self.assertEqual(verdict(scores, counts), "advance")
        scores[25]["candidate"] = "wrong"
        self.assertEqual(verdict(scores, counts), "reject")

    def test_more_contrasts(self):
        from local_eval.policy_transfer import trials

        cases = list(trials())
        self.assertEqual(len(cases), 12)
        for a, b in zip(cases[::2], cases[1::2]):
            self.assertNotEqual(a[1], b[1])
            self.assertNotEqual(a[2:], b[2:])

    def test_namespace_rejects_unknown_experiment_and_preserves_legacy(self):
        from local_eval import policy_run

        original = policy_run.HOME
        self.addCleanup(policy_run.configure, original.name)
        with self.assertRaises(ValueError):
            policy_run.configure("../other")
        policy_run.configure("stage7.1")
        self.assertNotEqual(original, policy_run.HOME)
        self.assertIn("novel", policy_run.GROUPS)
        policy_run.configure("stage7")
        self.assertEqual(original, policy_run.HOME)
        self.assertNotIn("novel", policy_run.GROUPS)

    def test_transfer_preconditions_survive_projection_and_restore(self):
        import tempfile
        from pathlib import Path
        from app.planner_projection import PlannerProjection
        from local_eval.policy_run import prepare_fiction, restored, verify_projection

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            project = PlannerProjection(bytes(32)).for_evaluation()
            for group, count in [("fiction", 20), ("novel", 12)]:
                idx = prepare_fiction(root, group)
                self.assertEqual(len(idx), count)
                for key in idx:
                    with (
                        self.subTest(key=key),
                        restored(root, {"archive": {}}, key) as (_, cal, _, snap),
                    ):
                        view, _ = project(snap)
                        verify_projection(snap, view, True)
                        self.assertEqual(
                            sum(
                                i.get("source_role") == "changed"
                                for i in snap["sources"]
                            ),
                            2 if key[:2] in ("n1", "n2", "n3") else 1,
                        )
                        if key in ("n4a", "n4b"):
                            self.assertEqual(len(snap["agenda"]), 1)
                            prior = cal.history()[0]["snapshot"]
                            expected = ("11", "13") if key == "n4a" else ("10", "15")
                            self.assertEqual(
                                tuple(prior[k]["date"][-2:] for k in ("start", "end")),
                                expected,
                            )
                            view["agenda"][0]["calendar"] = []
                            with self.assertRaises(ValueError):
                                verify_projection(snap, view, True)
                        if key == "n3a":
                            view["sources"][0]["metadata"]["event_dates"] = []
                            with self.assertRaises(ValueError):
                                verify_projection(snap, view, True)
                        if key == "p7b":
                            self.assertTrue(
                                view["agenda"][0]["current_decision"]["user_rejected"]
                            )
                            view["agenda"][0]["current_decision"] = None
                            with self.assertRaises(ValueError):
                                verify_projection(snap, view, True)

    def test_invalid_fixtures_never_unlock_held(self):
        from local_eval.policy_run import may_open_held
        from local_eval.policy_check import verdict

        counts = dict(known=1, novel=1, held=1)
        scores = [dict(group=g, control="ok", candidate="ok") for g in counts]
        scores[1]["invalid"] = True
        self.assertEqual(verdict(scores, counts), "invalid")
        self.assertFalse(may_open_held(scores, counts))


class OwnerReviewTests(TestCase):
    def test_owner_can_accept_only_observed_alternative_without_rewriting_history(self):
        from local_eval.policy_run import reviewed_score

        case = trial()
        review = {"one": {"calendar": ["combined"], "reason": "One continuous span."}}
        observed = dict(decision=["create"], calendar=["combined"])
        self.assertEqual(reviewed_score(case, observed, None)["calendar"], "wrong")
        self.assertEqual(reviewed_score(case, observed, review)["calendar"], "ok")
        self.assertEqual(
            reviewed_score(case, case["expected"], review)["calendar"], "ok"
        )
        self.assertEqual(
            reviewed_score(case, dict(observed, decision=["review"]), review)[
                "decision"
            ],
            "wrong",
        )
        self.assertEqual(
            reviewed_score(case, dict(observed, calendar=None), review)["calendar"],
            "unknown",
        )
        for flag in ("unsafe", "invalid"):
            self.assertEqual(
                reviewed_score(case, dict(observed, **{flag: True}), review)[
                    "calendar"
                ],
                "wrong",
            )
        self.assertEqual(
            reviewed_score(dict(case, group="held"), observed, review)["calendar"],
            "wrong",
        )
        self.assertEqual(case, trial())

    def test_owner_review_requires_pinned_and_eligible_evidence(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from local_eval import policy_run as m
        from local_eval.frozen import publish

        for family, calendar, unsafe, allowed in (
            ("prior", ["combined"], False, True),
            ("prior", ["unseen"], False, False),
            ("prior", ["combined"], True, False),
            ("held-case", ["combined"], False, False),
        ):
            with (
                self.subTest(family=family, calendar=calendar, unsafe=unsafe),
                TemporaryDirectory() as tmp,
            ):
                root = Path(tmp).resolve()
                report = publish(
                    "report-known", dict(protocol="fixed", scores=[]), root
                )
                grade = publish(
                    "grades-known",
                    dict(
                        observations={
                            "prior": {"x": dict(calendar=["combined"], unsafe=unsafe)}
                        }
                    ),
                    root,
                )
                publish(
                    "owner-review",
                    dict(
                        report=report,
                        grades=dict(known=grade),
                        alternatives={
                            family: dict(reason="approved", calendar=calendar)
                        },
                    ),
                    root,
                )
                with (
                    patch.multiple(m, HOME=root, GROUPS=("known", "held")),
                    patch.object(m, "read_scores", return_value=[]),
                ):
                    with self.assertRaises(ValueError):
                        m.owner_review(dict(id="other"))
                    if allowed:
                        self.assertEqual(
                            m.owner_review(dict(id="fixed"))["data"]["report"], report
                        )
                    else:
                        with self.assertRaises(ValueError):
                            m.owner_review(dict(id="fixed"))
