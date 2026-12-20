"""Private replay tools use only fabricated data here."""

import unittest
from local_eval.comparison import coverage, calendar_days, check_review


def event(key, start, end, sources):
    return dict(
        id=key,
        title="Dzień " + key,
        start=start,
        end=end,
        state="active",
        sources=[[s, "v"] for s in sources],
        changes=[],
    )


def row(s, dates):
    return dict(sid=s, signature="v", source={"metadata": {"event_dates": dates}})


class ComparisonTests(unittest.TestCase):
    def test_overlap_and_adjacent_periods(self):
        a, b, c = "2030-01-30", "2030-01-31", "2030-02-01"
        rows = [row("a", [a, b]), row("b", [b, c])]
        left = [event("a", a, c, ["a"]), event("b", b, "2030-02-02", ["b"])]
        right = [event("c", a, "2030-02-02", ["a", "b"])]
        proof = coverage(left, right, rows)
        self.assertEqual(proof["prod"]["repeated"], [b])
        self.assertEqual(proof["sol"]["missing"], [])
        self.assertEqual(proof["sol"]["extra"], [])
        self.assertEqual(proof["sol"]["covered"], 3)
        self.assertEqual([x["kind"] for x in proof["groups"]], ["merge"])
        self.assertEqual(coverage(right, left, rows)["groups"][0]["kind"], "split")

    def test_gaps_and_other_activities(self):
        rows = [row("a", ["2030-01-03", "2030-01-05"])]
        wrong = event("h", "2030-01-03", "2030-01-06", ["a"])
        other = event("music", "2030-01-03", "2030-01-04", ["music"])
        proof = coverage([other], [wrong, other], rows)
        self.assertEqual(proof["sol"]["extra"], ["2030-01-04"])
        self.assertEqual(proof["groups"], [])
        self.assertEqual(proof["prod"]["covered"], 0)

    def test_midnight_and_cancelled(self):
        e = event("visit", "2030-01-31T23:10:00+01:00", "2030-02-01T00:00:00+01:00", [])
        self.assertEqual(calendar_days(e), ["2030-01-31"])
        self.assertEqual(calendar_days(dict(e, state="cancelled")), [])

    def test_different_source_revision_is_not_proof(self):
        e = event("visit", "2030-01-31", "2030-02-01", ["folio"])
        self.assertEqual(
            coverage([], [e], [dict(row("folio", ["2030-01-31"]), signature="old")])[
                "sol"
            ]["covered"],
            0,
        )

    def test_review_bound_to_complete_report(self):
        pin = {"result": "fresh", "previous": "old", "reference": "prod"}
        review = dict(
            pin, assessments={"a": {"grade": "improved", "reason": "Confirmed date."}}
        )
        check_review(review, pin, ["a"])
        for bad in [
            dict(review, result="previous"),
            dict(review, assessments={}),
            dict(review, assessments={"a": {"grade": "unknown", "reason": ""}}),
        ]:
            with self.assertRaises(ValueError):
                check_review(bad, pin, ["a"])


class CumulativeTests(unittest.TestCase):
    def setUp(self):
        from test_local_baseline import OfflineBaseline
        from test_evaluation_replay import Fiction
        from unittest.mock import patch
        from local_eval.baseline import run_baseline
        from local_eval.results import seal

        OfflineBaseline.setUp(self)
        self.model = Fiction()
        self.model.series_id = "a" * 32
        bridge = patch("local_eval.baseline.DevBridge")
        self.addCleanup(bridge.stop)
        self.bridge = bridge.start()
        self.bridge.return_value.__enter__.return_value = self.model
        run_baseline(self.key, root=self.root)
        self.saved = seal(self.root)

    def prepare(self, decision="advance", changed=False):
        from local_eval.full_replay import select, candidate
        from local_eval.frozen import load, publish
        from app.core import digest

        folder = self.root / "stage7.1"
        folder.mkdir(mode=0o700)
        profile = publish(
            "rules",
            dict(candidate=digest(candidate().read_text()) if not changed else "other"),
            folder,
        )
        inputs = load("result", self.root / "sol")["data"]["session"]["dataset"]
        protocol = publish(
            "protocol", dict(rules=profile, cohort=self.key, dataset=inputs), folder
        )
        owner = publish("owner-review", {}, folder)
        publish(
            "reviewed-report-fiction-held-known-novel",
            dict(result=decision, protocol=protocol, owner_review=owner),
            folder,
        )
        return select(self.root, self.key)

    def test_decision_is_mandatory(self):
        with self.assertRaisesRegex(ValueError, "unapproved"):
            self.prepare("stop")
        self.assertFalse((self.root / "stage8").exists())

    def test_policy_is_frozen(self):
        with self.assertRaisesRegex(ValueError, "candidate"):
            self.prepare(changed=True)
        self.assertFalse((self.root / "stage8").exists())

    def test_replay_never_accepts_installed_instructions(self):
        from local_eval.baseline import run_baseline

        with self.assertRaisesRegex(ValueError, "wrong stage8 policy"):
            run_baseline(self.key, root=self.prepare(), candidate=True)
        self.bridge.assert_called_once()

    def test_separate_journal_pinned_output_and_offline_views(self):
        import shutil
        from unittest.mock import patch
        from app.runtime_contract import SCHEMAS
        from local_eval.full_replay import candidate
        from local_eval.baseline import run_baseline, EVIDENCE
        from local_eval.comparison import stage8_view, seal_comparison
        from local_eval.frozen import load, publish
        from local_eval.web import env, PAGES
        from local_eval.results import seal

        target = self.prepare()
        self.assertFalse((target / "sol").exists())
        (target / "sol").mkdir(mode=0o700)
        policy = target / "schemas"
        policy.mkdir()
        shutil.copy(candidate(), policy / "agenda_plan.md")
        shutil.copy(SCHEMAS / "agenda_plan.json", policy)
        for key in EVIDENCE:
            publish(key, load(key, self.root / "sol")["data"], target / "sol")
        approval = load("consent", self.root / "sol")["data"]
        publish(
            "consent",
            dict(approval, experiment=load("experiment", target)["id"]),
            target / "sol",
        )
        with patch("app.runtime_contract.SCHEMAS", policy):
            for _ in range(2):
                run_baseline(self.key, root=target, candidate=True)
                seal(target)
        self.assertEqual(self.bridge.call_count, 2)
        self.assertTrue(self.bridge.call_args.kwargs["compare_policy"])
        self.assertEqual(len(self.model.calls), 2)
        self.assertEqual(seal(self.root), self.saved)
        self.assertEqual(seal_comparison(self.root), seal_comparison(self.root))
        pin = load("sources", self.root)
        listing = stage8_view({}, self.root)
        key = listing["cases"][0]["key"]
        with self.assertRaisesRegex(ValueError, "unknown case"):
            stage8_view(dict(case="another"), self.root)
        for query, required in [
            (dict(tab="calendar"), "Razem"),
            (dict(tab="history"), "Otwarte propozycje"),
            (dict(base="old"), "Pierwszy SOL"),
            (dict(case=key), "zgodna wersja"),
            (dict(q="<script>"), "Brak wyników"),
        ]:
            html = env.get_template("stage8.html").render(
                page="stage8",
                pages=PAGES,
                pin=pin,
                q=query,
                **stage8_view(query, self.root),
            )
            self.assertIn(required, html)
            self.assertNotIn("<script>", html)
        self.guard.assert_not_called()


class SchoolYearTests(unittest.TestCase):
    def test_calendar_boundary_uses_local_day_and_exclusive_end(self):
        from local_eval.comparison import school_start, school_reference
        from datetime import date

        start = school_start("2030-08-31T22:00:00+00:00")
        self.assertEqual(start, date(2030, 9, 1))
        self.assertEqual(school_start("2031-02-01T10:00:00Z"), start)
        a = event("a", "2030-08-31", "2030-09-01", ["a"])
        b = event("b", "2030-08-30", "2030-09-02", ["b"])
        c = event("c", "2030-08-31T21:59:00Z", "2030-08-31T22:00:00Z", ["c"])
        d = event("d", "2030-08-31T22:00:00Z", "2030-08-31T22:10:00Z", ["d"])
        events = [a, b, c, d]
        ref = dict(
            google=events,
            ids=list("abcd"),
            reference=dict(events=events),
            operations=[
                dict(id="b", at="2030-08-15T00:00:00Z"),
                dict(id="d", at=d["start"]),
            ],
        )
        scoped = school_reference(ref, start)
        self.assertEqual(scoped["google"], [b, d])
        self.assertEqual(scoped["ids"], ["b", "d"])
        self.assertEqual(scoped["reference"]["events"], [b, d])
        self.assertEqual([x["id"] for x in scoped["operations"]], ["d"])
        self.assertEqual(calendar_days(b, start), ["2030-09-01"])
        self.assertEqual(calendar_days(d, start), ["2030-09-01"])
        self.assertEqual(len(ref["google"]), 4)
        self.assertEqual(
            coverage([], [b], [row("b", ["2030-08-31", "2030-09-01"])], start)[
                "expected"
            ],
            1,
        )

    def test_august_context_preserves_later_events_and_dst(self):
        from local_eval.comparison import school_start, school_period

        end = "2030-10-28T00:05:00+01:00"
        period = school_period(
            dict(
                stats=dict(start="2030-08-15", end=end),
                observations=[
                    {"stamp": "2030-08-15T08:00:00Z"},
                    {"stamp": "2030-08-31T22:00:00Z"},
                ],
                history=[dict(stamp="2030-08-15T08:00:00Z", calls=1)],
                events=[
                    event("a", "2030-08-15", "2030-08-16", ["a"]),
                    event("b", "2031-01-01", "2031-01-02", ["b"]),
                ],
            ),
            school_start(end),
        )
        self.assertEqual(period, dict(active=1, versions=1, calls=0, hours=57 * 24 + 2))
