from datetime import datetime
import json, unittest
from copy import deepcopy
from unittest.mock import patch
from app.runtime_contract import RuntimeFailure
from local_eval.stage9_context import pack, unpack, eligible, restore_plan
from app import agenda


class Context(unittest.TestCase):
    def setUp(self):
        self.now = datetime.fromisoformat("2026-10-25T02:30:00+02:00")
        self.action = dict(
            title="Old", start="2026-09-29", end="2026-09-30", all_day=True
        )
        self.old = dict(
            id="old",
            status="applied",
            action=self.action,
            decisions=[],
            links=[
                dict(
                    source_id="s", source_hash="h", relation="supports", source_quote=""
                )
            ],
            calendar=[
                dict(
                    state="active",
                    marker="owned",
                    current={"summary": "Old"},
                    externally_changed=False,
                )
            ],
        )
        self.view = dict(
            agenda=[self.old, dict(self.old, id="ask", status="review")],
            snapshot_hash="hash",
            source_catalog=[
                dict(dict.fromkeys(agenda.CATALOG_COLUMNS), id="s", content_hash="h")
            ],
            sources=[dict(id="new", content_hash="v", text="Keep exact")],
        )

    def test_only_index_differs(self):
        initial = deepcopy(self.view)
        b, rb = pack(self.view, "B", self.now, set())
        c, rc = pack(self.view, "C", self.now, set())
        self.assertEqual(self.view, initial)
        self.assertEqual(b.rsplit("\n", 1)[0], c.rsplit("\n", 1)[0])
        record = json.loads(b.rsplit("\n", 1)[1])
        record["data"].pop("past_index")
        self.assertEqual(record, json.loads(c.rsplit("\n", 1)[1]))
        body = unpack(b, rb)
        self.assertEqual(
            body.pop("past_index"),
            [
                dict(
                    id="old",
                    title="Old",
                    start="2026-09-29",
                    end="2026-09-30",
                    source_ids=["s"],
                )
            ],
        )
        self.assertEqual(body, unpack(c, rc))
        self.assertEqual(body, dict(self.view, agenda=self.view["agenda"][1:]))
        self.assertEqual(*[pack(self.view, a, self.now, {"old"})[0] for a in "BC"])
        alias = rb.aliases
        item = dict(
            operation="link",
            action_id=alias["old"],
            sources=[dict(source_id=alias["new"], source_hash=alias["v"])],
            candidate_action_ids=[],
        )
        plan = dict(snapshot_hash="hash", items=[item])
        self.assertEqual(restore_plan(plan, rb)["items"][0]["action_id"], "old")
        with self.assertRaises(RuntimeFailure):
            restore_plan(plan, rc)
        for change in [
            dict(operation="update"),
            dict(candidate_action_ids=[alias["old"]]),
            dict(action_id=alias["new"]),
            dict(reason=alias["old"]),
            dict(sources=[dict(source_id=alias["new"], source_hash=alias["h"])]),
        ]:
            with self.assertRaises(RuntimeFailure):
                restore_plan(dict(plan, items=[item | change]), rb)
        with self.assertRaises(RuntimeFailure):
            restore_plan(dict(plan, snapshot_hash="stale"), rb)
        with (
            patch.object(agenda, "MAX_INPUT_BYTES", 1),
            self.assertRaises(RuntimeFailure),
        ):
            pack(self.view, "B", self.now, set())

    def test_protect(self):
        for change in [
            dict(decisions=[{}]),
            dict(status="review"),
            dict(calendar=[]),
            dict(action=self.action | dict(user_rejected=True)),
            dict(action=self.action | dict(blocked_by_offer_group="group")),
            dict(action={}),
            *[
                dict(calendar=[self.old["calendar"][0] | x])
                for x in [dict(externally_changed=True), dict(marker=None)]
            ],
        ]:
            self.assertFalse(eligible(self.old | change, self.now, set()))
        self.view["sources"] = self.view["source_catalog"]
        self.assertEqual(*[pack(self.view, a, self.now, set())[0] for a in "BC"])

    def test_clock(self):
        self.action.update(end="2026-10-25")
        self.assertTrue(eligible(self.old, self.now, set()))
        self.action.update(end="2026-10-26", due_at="2026-10-24T11:00:00+02:00")
        self.assertFalse(eligible(self.old, self.now, set()))
        self.action.update(all_day=False, end="2026-10-25T02:30:00+01:00")
        self.assertFalse(eligible(self.old, self.now, set()))
        self.assertTrue(
            eligible(self.old, datetime.fromisoformat(self.action["end"]), set())
        )

    def test_title_not_an_alias(self):
        self.action["title"] = "~1 real text"
        self.view["agenda"][1]["action"] = dict(self.action, title="other")
        for arm in "BC":
            _, refs = pack(self.view, arm, self.now, set())
            self.assertNotEqual(refs.prefix, "~")

    def test_index_link_cannot_become_review(self):
        _, refs = pack(self.view, "B", self.now, set())
        item = dict(
            operation="link",
            action_id=refs.aliases["old"],
            sources=[
                dict(source_id=refs.aliases["new"], source_hash=refs.aliases["v"])
            ],
            candidate_action_ids=[],
            preference_basis={"example_ids": []},
        )
        with self.assertRaises(RuntimeFailure):
            restore_plan(dict(snapshot_hash="hash", items=[item]), refs)

    def test_calendar_boundaries_protected_before_masking(self):
        import sqlite3
        from local_eval.stage9_context import protection

        event = self.old["calendar"][0]
        event["current"] = dict(
            summary="Old",
            description="owned",
            start={"date": self.action["start"]},
            end={"date": self.action["end"]},
        )
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("create table operations(proposal_id,payload,status)")
        db.execute("create table proposals(id,payload,status)")
        db.execute("create table agenda_plans(id,payload)")
        self.assertNotIn(0, protection(self.view, db))
        event["current"]["end"]["date"] = "2026-11-20"
        self.assertIn(0, protection(self.view, db))
        event["current"]["end"]["date"] = self.action["end"]
        event["current"]["description"] = "unrelated"
        self.assertIn(0, protection(self.view, db))
