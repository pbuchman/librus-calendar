import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from local_eval.stage9 import select_arm, validate_owner
from local_eval.frozen import publish, load


class Protocol(unittest.TestCase):
    def test_owner_bound_to_original(self):
        pin = {"result": "old"}
        owner = dict(
            status="accepted",
            pin=pin,
            case="x",
            original="regression",
            accepted="equivalent",
        )
        review = dict(
            result="old",
            checks=[dict(grade="same", reason="ok", name=str(i)) for i in range(11)],
            assessments={"x": dict(grade="regression", reason="old")},
        )
        self.assertEqual(validate_owner(owner, review, pin, ["x"])["x"], "equivalent")
        self.assertEqual(review["assessments"]["x"]["grade"], "regression")
        for change in [dict(status="other"), dict(pin={}), dict(original="same")]:
            with self.assertRaises(ValueError):
                validate_owner(owner | change, review, pin, ["x"])
        with self.assertRaises(ValueError):
            validate_owner(owner, review | dict(checks=[]), pin, ["x"])

    def test_separate_arms(self):
        with (
            TemporaryDirectory() as t,
            patch("local_eval.stage9.verify"),
            patch("local_eval.stage9.prepare") as prepare,
        ):
            root = Path(t)
            ids = {n: publish(n, {}, root) for n in ("sources", "inputs", "reference")}
            cohort = publish("baseline", ids, root)
            (root / "stage9").mkdir(mode=0o700)
            prepare.return_value = dict(
                cohort=cohort, instructions="v", schema="s", code="x"
            )
            a, b = [select_arm(root, n, cohort) for n in "BC"]
            self.assertNotEqual(
                load("experiment", a)["id"], load("experiment", b)["id"]
            )
            self.assertEqual(select_arm(root, "B", cohort), a)
            with self.assertRaises(ValueError):
                select_arm(root, "A", cohort)
            with self.assertRaises(ValueError):
                select_arm(root, "B", "other")
