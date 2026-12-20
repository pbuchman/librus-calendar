"""Private, read-only expectations never replace observed planner outcomes."""

import tempfile
import unittest
from pathlib import Path

from app.core import digest
from local_eval.assessment import assessment_view, record
from local_eval.frozen import load, publish
from local_eval.web import env


class AssessmentTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        (self.root / "sol").mkdir(mode=0o700)
        key = publish(
            "sources",
            {
                "rows": [
                    dict(
                        key="school",
                        sid="s",
                        signature="sha",
                        source=dict(title="Fiction", text="<i>School</i>"),
                        visible="2030-03-05T05:10:00+00:00",
                        precision="observed",
                    )
                ]
            },
            self.root,
        )
        event = dict(
            id="p",
            title="Trip",
            start="2030-03-07",
            end="2030-03-08",
            state="active",
            sources=[["s", "sha"]],
        )
        ref = publish(
            "reference",
            dict(
                source_id=key,
                reference=dict(events=[event]),
                google=[event],
                ids=["p"],
                operations=[],
            ),
            self.root,
        )
        self.cohort = publish("baseline", {"sources": key, "reference": ref}, self.root)
        self.result = publish(
            "result",
            {
                "session": {"cohort": self.cohort},
                "stats": {"status": "complete"},
                "observations": [
                    dict(id="s", content_hash="sha", stamp="2030-03-05T05:10:00+00:00")
                ],
                "events": [],
            },
            self.root / "sol",
        )
        self.grade = dict(
            event="ok", behavior="unknown", reason="No historical decision"
        )
        self.case = dict(
            key=digest(["p", None]),
            title="Example",
            sources=[["school", "sha"]],
            related=[],
            evidence="Available day",
            rule="No invented hour",
            history=["Step"],
            recommendation="Ask",
            expected=dict(
                behavior="review", calendar="none", detail="Owner asked for review"
            ),
            prod=self.grade,
            sol=self.grade,
            regression="Test it",
        )
        self.data = dict(
            cohort=self.cohort,
            result=self.result,
            cases=[self.case],
            next_steps=["Check"],
            reviewed_at="2030-03-06T09:00:00+00:00",
        )

    def test_round_trip_revision_and_safe_html(self):
        ref = record(self.data, previous=None, root=self.root)
        self.assertEqual(ref, load("assessment-1", self.root)["id"])
        with self.assertRaises(ValueError):
            record(self.data, previous=None, root=self.root)
        record(dict(self.data, next_steps=["Other"]), previous=ref, root=self.root)
        old = assessment_view({"rev": "1"}, self.root)
        self.assertEqual(old["report"]["next_steps"], ["Check"])
        self.assertEqual(assessment_view({}, self.root)["report"]["previous"], ref)
        html = env.get_template("assessment.html").render(
            **old,
            pin={"data": {"cutoff": None}, "id": "id"},
            pages={"assessment": "Ocena"},
            page="assessment",
        )
        self.assertIn("&lt;i&gt;School&lt;/i&gt;", html)
        self.assertIn("item=school", html)
        self.assertEqual(old["scores"]["sol"]["behavior"]["unknown"], 1)
        self.assertEqual(load("result", self.root / "sol")["id"], self.result)

    def test_invalid_or_unapproved_expectation_cannot_pass_as_verified(self):
        for changed in [
            dict(result="wrong"),
            dict(cohort="wrong"),
            dict(cases=[self.case, self.case]),
            dict(cases=[dict(self.case, key="a" * 64)]),
            dict(cases=[dict(self.case, related=[dict(key="b" * 64)])]),
            dict(cases=[dict(self.case, sources=[["school", "other"]])]),
            dict(cases=[dict(self.case, expected=None)]),
        ]:
            with self.assertRaises(ValueError):
                record(dict(self.data, **changed), previous=None, root=self.root)
        self.assertFalse((self.root / "assessment-1.json").exists())

    def test_unresolved_is_excluded_and_revision_change_is_detected(self):
        grade = dict(behavior="unknown", event="unknown", reason="No decision")
        data = dict(
            self.data, cases=[dict(self.case, expected=None, prod=grade, sol=grade)]
        )
        ref = record(data, previous=None, root=self.root)
        self.assertEqual(
            assessment_view({}, self.root)["scores"]["prod"]["event"]["ok"], 0
        )
        record(self.data, previous=ref, root=self.root)
        first = self.root / "assessment-1.json"
        first.unlink()
        publish(
            "assessment-1",
            dict(data, revision=1, previous=None, format=1, next_steps=[]),
            self.root,
        )
        with self.assertRaisesRegex(ValueError, "broken"):
            assessment_view({}, self.root)
