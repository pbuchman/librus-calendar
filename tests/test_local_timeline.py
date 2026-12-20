import unittest
from datetime import datetime

from app.core import WARSAW
from local_eval.timeline import decision_state, steps


class Timeline(unittest.TestCase):
    def test_control_hours_and_ties(self):
        left = datetime(2026, 10, 17, tzinfo=WARSAW)
        right = datetime(2026, 12, 16, tzinfo=WARSAW)
        stamp = "2026-12-15T10:00:00.000000+00:00"
        ticks = steps(
            left, right, [{"visible_at": stamp}], [dict(stamp=stamp, key="c")]
        )
        self.assertEqual(len(ticks), 1442)
        self.assertEqual(
            len([s for s in ticks if s["time"].day == 25 and s["time"].month == 10]), 25
        )
        before, after = [r for r in ticks if r["stamp"] == stamp]
        self.assertTrue(before["choice"])
        self.assertFalse(before["new"])
        self.assertEqual(len(after["new"]), 1)
        self.assertEqual(sum(len(s["new"]) for s in ticks), 1)

    def test_only_exact_visible_version(self):
        fact = dict(verified=True, sources=[["a", "hash"]])
        self.assertEqual(decision_state(fact, {}), "brak źródła")
        self.assertEqual(decision_state(fact, {"a": "changed"}), "inna wersja")
        self.assertEqual(decision_state(fact, {"a": "hash"}), "zgodne źródła")
        self.assertEqual(
            decision_state(dict(fact, verified=False), {"a": "hash"}), "brak rewizji"
        )

    def test_isolated_rehearsal_repeat_and_missing_data(self):
        import json
        import tempfile
        from contextlib import closing
        from pathlib import Path

        from local_eval.frozen import freeze_sources
        from local_eval.reference import freeze_reference
        from local_eval.storage import connect
        from local_eval.timeline import comparison_inputs, freeze, rehearse, verify

        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()

            def write(name, *rows):
                file = root / (name + ".jsonl")
                file.write_text("".join(json.dumps(r) + "\n" for r in rows))
                file.chmod(0o600)

            cutoff = "2026-12-16T17:15:00Z"
            learner = dict(id="example-student", class_id="example-class")
            header = dict(record="header", learner=learner, observed=cutoff)
            msg = dict(
                kind="message",
                upstream_id="1",
                learner_id=learner["id"],
                title="Example",
                text="Fictional",
                sender="Example",
                published_at="2026-12-15T10:00:01Z",
            )
            write(
                "full",
                header,
                dict(record="source", source=msg, observed=cutoff),
                dict(record="inbox", fetched=1, reused=0),
                dict(record="end", finished=cutoff, school_year="2026-09-01"),
            )
            with closing(connect(root)) as db:
                freeze_sources(db, root)
            write(
                "prod",
                dict(ids=[], google=[], operations=[], reference=dict(events=[])),
            )
            freeze_reference(root)
            write("choices", header, dict(record="end"))
            key = freeze(root)
            self.assertEqual(freeze(root), key)
            self.assertNotIn("reference", comparison_inputs(root))
            a = rehearse(root, key)
            self.assertEqual(a["ingested"], 1)
            for path in root.glob("*.jsonl"):
                path.unlink()
            self.assertEqual(rehearse(root, key), a)
            with self.assertRaises(ValueError):
                verify(root, "0" * 64)
            (root / "sources.json").unlink()
            with self.assertRaises(FileNotFoundError):
                verify(root, key)
