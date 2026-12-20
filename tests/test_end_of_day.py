"""One local deadline must never stall unrelated, valid agenda operations."""

import unittest
from datetime import datetime, timedelta

import test_agenda
from test_agenda import NOW, action, item, plan
from test_agenda_integration import Calendar
from app.agenda import AgendaPlanner, agenda_summary, validate_agenda_plan
from app.agenda_view import _timing
from app.core import normalize_proposal
from app.panel import when_label
from app.runtime_contract import RuntimeFailure


def midnight():
    return dict(action(), due_at="2030-03-13T00:00:00+01:00")


def bad():
    return dict(action(), due_at="2030-03-13T00:01:00+01:00")


class EndOfDay(unittest.TestCase):
    setUp = test_agenda.AgendaTests.setUp
    tearDown = test_agenda.AgendaTests.tearDown
    snapshot = test_agenda.AgendaTests.snapshot

    def test_midnight_is_still_on_the_earlier_day(self):
        cal = Calendar(lambda s: [item(s, action=midnight())])
        AgendaPlanner(self.store, cal).run(NOW)
        (p,) = self.store.list_proposals()
        self.assertEqual(p["due_at"], midnight()["due_at"])
        self.assertEqual(_timing(p, NOW)["day"], "2030-03-12")
        self.assertEqual(when_label(p), "12.03.2030, do końca dnia")
        body = self.store.queue_operations(NOW)[0]["event"]
        self.assertEqual(body["start"]["date"], "2030-03-12")
        self.assertEqual(body["end"]["date"], "2030-03-13")
        self.assertIn("do końca dnia", body["summary"])
        self.assertIn("2030-03-13 00:00", body["description"])

    def test_bad_time_only_blocks_its_own_action(self):
        cal = Calendar(
            lambda s: [
                item(s, action=bad()),
                item(s, action=dict(action(), title="Kupić farby")),
            ]
        )
        planner = AgendaPlanner(self.store, cal)
        result = planner.run(NOW)
        self.assertEqual(
            [i["operation"] for i in result["items"]], ["review", "create"]
        )
        (check,) = [p for p in self.store.list_proposals() if p["status"] == "review"]
        self.assertFalse(check["start"])
        self.assertFalse(check["due_at"])
        self.assertTrue(check["agenda_sources"])
        self.assertIn("termin", check["review_reason"].lower())
        planner.run(NOW + timedelta(hours=1))
        self.assertEqual(cal.calls, 1)
        self.assertEqual(len(self.store.list_proposals()), 2)
        (op,) = self.store.queue_operations(NOW)
        self.assertIn("Kupić farby", op["event"]["summary"])

    def test_exact_boundaries_and_warsaw_offsets(self):
        snap = self.snapshot()
        for day, timestamp in [
            ("2030-03-31", "2030-04-01T00:00:00+02:00"),
            ("2030-10-27", "2030-10-28T00:00:00+01:00"),
            ("2030-12-31", "2031-01-01T00:00:00+01:00"),
            ("2032-02-29", "2032-03-01T00:00:00+01:00"),
            ("2030-03-12", "2030-03-12T00:00:00+01:00"),
        ]:
            with self.subTest(timestamp=timestamp):
                data = dict(action(), start=day, due_at=timestamp)
                validate_agenda_plan(plan(snap, [item(snap, action=data)]), snap)
                p = normalize_proposal(data, NOW)
                self.assertEqual(p["due_at"], timestamp)
                label = "do 00:00" if timestamp.startswith(day) else "do końca dnia"
                self.assertTrue(when_label(p).endswith(label))
                due = datetime.fromisoformat(timestamp)
                self.assertFalse(_timing(p, due - timedelta(seconds=1))["past"])
                self.assertEqual(_timing(p, due)["past"], not timestamp.startswith(day))
                self.assertEqual(_timing(p, due)["day"], day)

    def test_no_rounding_or_implicit_timezone(self):
        snap = self.snapshot()
        for stamp in (
            "2030-03-13T00:00:00.000001+01:00",
            "2030-03-13T00:01:00+01:00",
            "2030-03-14T00:00:00+01:00",
            "2030-03-13T00:00:00+02:00",
            "2030-03-13T00:00:00",
            "2030-03-12T23:00:00Z",
            "2030-03-12T24:00:00+01:00",
        ):
            with self.subTest(stamp=stamp):
                data = dict(action(), due_at=stamp)
                with self.assertRaises(RuntimeFailure):
                    validate_agenda_plan(plan(snap, [item(snap, action=data)]), snap)
                with self.assertRaises(ValueError):
                    normalize_proposal(data, NOW)

    def test_preview_is_safe_and_reused_with_review_context(self):
        cal = Calendar(lambda s: [item(s, action=bad()), item(s, action=midnight())])
        planner = AgendaPlanner(self.store, cal)
        preview = planner.run(NOW, preview=True)
        self.assertEqual(preview["items"][0]["operation"], "review")
        self.assertIsNone(preview["items"][0]["action"])
        self.assertFalse(self.store.list_proposals())
        self.assertFalse(self.store.queue_operations(NOW))
        result = planner.run(NOW)
        self.assertTrue(result["reused"])
        self.assertEqual(
            agenda_summary(result)["timing"],
            dict(invalid_times=1, time_reviews=1, pending_actions=1),
        )
        self.assertEqual(cal.calls, 1)
        (p,) = [p for p in self.store.list_proposals() if p["status"] == "review"]
        self.assertEqual(p["temporal_kind"], "deadline")
        self.assertIn(action()["title"], p["title"])
        self.assertIsNone(p["start"])
        stats = self.store.latest_agenda_plan()["metadata"]
        self.assertEqual(
            [stats[k] for k in ("invalid_times", "time_reviews", "pending_actions")],
            [1, 1, 1],
        )
        self.assertNotIn(action()["title"], str(stats))

    def test_invalid_time_does_not_hide_plan_errors(self):
        for code, second in (
            (
                "agenda_plan_invalid",
                lambda s: item(s, action=dict(action(), extra=True)),
            ),
            (
                "agenda_source_reference_invalid",
                lambda s: item(
                    s, sources=[dict(item(s)["sources"][0], source_hash="0" * 64)]
                ),
            ),
            ("agenda_conflicting_operations", lambda s: item(s, action=bad())),
            (
                "agenda_action_reference_invalid",
                lambda s: item(s, "update", action_id="unknown"),
            ),
            (
                "agenda_review_required",
                lambda s: item(s, action=dict(bad(), activity_scope="unknown")),
            ),
        ):
            with self.subTest(code=code):
                cal = Calendar(lambda s: [item(s, action=bad()), second(s)])
                with self.assertRaisesRegex(RuntimeFailure, code):
                    AgendaPlanner(self.store, cal).run(NOW)
                self.assertFalse(self.store.list_proposals())
                self.assertFalse(self.store.queue_operations(NOW))
        cal = Calendar(lambda s: [item(s)])
        self.assertEqual(AgendaPlanner(self.store, cal).run(NOW)["status"], "applied")

    def test_group_stays_together_and_independent_duty_passes(self):
        cal = Calendar(
            lambda s: [
                item(s, action=bad(), new_offer_key="trip"),
                item(s, action=action(), new_offer_key="trip"),
                item(s, action=dict(action(), title="Kupić farby")),
            ]
        )
        result = AgendaPlanner(self.store, cal).run(NOW)
        self.assertEqual(
            [i["operation"] for i in result["items"]], ["review", "review", "create"]
        )
        members = [p for p in self.store.list_proposals() if p["status"] == "review"]
        self.assertEqual(len(members), 2)
        (group,) = self.store.list_proposal_groups()
        self.assertEqual(group["status"], "open")
        self.assertEqual(
            {p["id"] for p in members}, {p["id"] for p in group["members"]}
        )
        (op,) = self.store.queue_operations(NOW)
        self.assertIn("Kupić farby", op["event"]["summary"])

    def test_bad_update_preserves_owned_event_and_allows_new_duty(self):
        cal = Calendar(lambda s: [item(s, action=midnight())])
        planner = AgendaPlanner(self.store, cal)
        initial = planner.run(NOW)["items"][0]
        self.store.set_writes_paused(False)
        self.store.queue_operations(NOW)
        (op,) = self.store.pending_operations()
        self.assertTrue(
            self.store.claim_operation(op["operation_id"], expected_operation=op)
        )
        self.store.record_result(
            op["operation_id"],
            cal.execute(op),
            agenda_calendar=planner.calendar,
            current=NOW,
        )
        (eid,) = cal.events
        with self.store.db:
            self.store.db.execute(
                "UPDATE sources SET content_hash='fictional-change' WHERE kind='announcement'"
            )
        cal.select = lambda s: [
            item(s, "update", action_id=initial["action_id"], action=bad()),
            item(s, action=dict(action(), title="Kupić farby")),
        ]
        result = planner.run(NOW)
        review, create = result["items"]
        self.assertEqual(
            (review["operation"], review["review_change"]), ("review", "update")
        )
        self.assertEqual(review["action_id"], initial["action_id"])
        self.assertEqual(create["operation"], "create")
        (held,) = [
            p for p in self.store.list_proposals() if p["id"] == review["proposal_id"]
        ]
        self.assertEqual(held["event_id"], eid)
        self.assertIsNone(held["start"])
        self.assertIsNone(held["due_at"])
        (write,) = self.store.queue_operations(NOW)
        self.assertEqual(write["action"], "create")
        self.assertEqual(cal.events[eid]["start"], {"date": "2030-03-12"})
