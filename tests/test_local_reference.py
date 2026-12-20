import unittest

from local_eval.production import projection
from local_eval.reference import compare, resolve


class LocalReference(unittest.TestCase):
    def test_links_need_identity_and_hash(self):
        rows = [dict(sid="a", signature="one"), dict(sid="b", signature="two")]
        self.assertEqual(
            [
                x["status"]
                for x in resolve(rows, [["a", "one"], ["b", "other"], ["c", "two"]])
            ],
            ["zgodna wersja", "inna wersja", "poza zbiorem"],
        )
        self.assertEqual(
            resolve(rows + rows, [["a", "one"]])[0]["status"], "niejednoznaczne"
        )

    def test_cancelled_and_missing_preserved(self):
        event = projection(
            dict(
                id="1",
                summary="A",
                description="private",
                status="cancelled",
                start={"date": "2026-10-10"},
                end={"date": "2026-10-11"},
            )
        )
        self.assertNotIn("description", event)
        data = dict(
            ids=["1", "2"],
            google=[event],
            reference=dict(events=[dict(event, state="active"), dict(event, id="2")]),
            operations=[],
        )
        a, b = sorted(compare(data, []), key=lambda e: e["db"]["id"])
        self.assertEqual(a["diff"], ["state"])
        self.assertEqual(a["state"], "cancelled")
        self.assertEqual(b["diff"], ["brak Google"])
        self.assertFalse(b["complete"])
