import unittest
from local_eval.stage9_review import (
    savings_pass,
    recommend,
    grade_rows,
    validate_grades,
    usage,
    trace,
)


class Review(unittest.TestCase):
    def test_quality_first(self):
        self.assertTrue(savings_pass(10000, 3000))
        self.assertFalse(savings_pass(10000, 3001))
        self.assertIsNone(savings_pass(1000, None))
        ok = dict(quality="pass", efficient=True, improvements=[])
        bad = dict(quality="fail", efficient=True, improvements=[])
        self.assertEqual(recommend(dict(B=ok, C=ok)), "B")
        self.assertEqual(recommend(dict(B=bad, C=ok)), "C")
        self.assertEqual(recommend(dict(B=bad, C=bad)), "A")

    def test_missed_and_transient(self):
        rows = [
            dict(
                case="1",
                variant=v,
                grade="equivalent",
                effect="ok",
                reason="reason",
                evidence="1",
            )
            for v in "XYZ"
        ]
        cases = {
            "1": dict(
                outputs=dict(X=[], Y=["question"], Z=[]), checks=[], included=True
            )
        }
        mapping = {"1": dict(X="A", Y="B", Z="C")}
        rows[1]["grade"] = "regression"
        self.assertEqual(grade_rows(cases, rows, mapping, "B")["regressions"], ["1"])
        rows[1]["grade"] = "unknown"
        self.assertEqual(grade_rows(cases, rows, mapping, "B")["unknown"], ["1"])
        rows[1]["grade"] = "technical"
        self.assertEqual(grade_rows(cases, rows, mapping, "B")["technical"], ["1"])
        for bad in [rows[:-1], rows + rows, [dict(r, reason="") for r in rows]]:
            with self.assertRaises(ValueError):
                validate_grades(cases, bad, ["technical", "equivalent"])

    def test_usage_once(self):
        from datetime import date, datetime

        r = dict(
            reused=True,
            usage=dict(
                input_tokens=42,
                input_tokens_details=dict(cached_tokens=22),
                output_tokens=4,
            ),
            usd="0.5",
            answer=dict(seconds=1),
        )
        x = usage([(datetime(2026, 9, 1), r)], date(2026, 9, 1))
        self.assertEqual(x["input"], 42)
        self.assertEqual(x["cached"], 22)

    def test_omissions(self):
        self.assertEqual(
            trace(dict(history=[], events=[], pending=[]), {("one", "hash")}, {}), []
        )

    def test_transient_writes_and_closed_questions(self):
        previous = dict(
            at="2030-01-02", kind="write", title="Moved", sources=[["s", "h"]]
        )
        r = dict(history=[], pending=[], events=[], execution=[previous])
        self.assertEqual(
            trace(r, {("s", "h")}, {("s", "h"): "011"}),
            [dict(previous, sources=["011"])],
        )

    def test_shared_unknown_is_not_success(self):
        rows = [dict(case="x", variant=v, grade="unknown") for v in "XYZ"]
        item = dict(outputs=dict(X=[], Y=[], Z=[]), checks=[], included=True)
        self.assertEqual(
            grade_rows({"x": item}, rows, {"x": dict(X="A", Y="B", Z="C")}, "B")[
                "unknown"
            ],
            ["x"],
        )
