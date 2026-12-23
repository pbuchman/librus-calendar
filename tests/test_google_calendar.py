import copy
import json
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from app.google_calendar import GoogleCalendarReader, GoogleCalendarWriter, HttpResponse, deterministic_event_id
from app.runtime_contract import RuntimeFailure, event_fingerprint


CALENDAR = "test+school@example.invalid"
OWNER = "test-owner@example.invalid"
TOKEN = "fixture-only-token"
OP = "fixture-operation-01"
OLD = "fixture-operation-00"
TARGET = "fixture_existing"
BODY = {
    "summary": "[Librus] Synthetic obligation",
    "description": "Fixture only\nlibrus-calendar:" + OP,
    "start": {"date": "2027-01-08"},
    "end": {"date": "2027-01-09"},
    "reminders": {"useDefault": False, "overrides": [{"method": "popup", "minutes": 360}]},
}


def resource(eid, projection=BODY, **overrides):
    return {**copy.deepcopy(projection), "id": eid, "status": "confirmed", "visibility": "private",
            "etag": '"fixture-v1"', "organizer": {"email": CALENDAR, "self": True},
            "creator": {"email": OWNER}, **overrides}


def missing(status=404, reason="notFound"):
    return status, {"error": {"code": status, "errors": [{"reason": reason, "message": "fixture raw private"}]}}


class Wire:
    def __init__(self):
        self.events = {}
        self.calls = []
        self.probe = (200, {"id": CALENDAR, "accessRole": "writer"})
        self.list_pages = {}
        self.on_write = None

    def send(self, method, url, headers, body, timeout):
        parts = urlsplit(url)
        assert (parts.scheme, parts.netloc) == ("https", "www.googleapis.com")
        assert headers.get("Authorization") == "Bearer " + TOKEN
        assert timeout == 15
        query = parse_qs(parts.query)
        data = json.loads(body) if body else None
        self.calls.append((method, parts.path, query, dict(headers), data))
        prefix = "/calendar/v3/calendars/test%2Bschool%40example.invalid/events"
        if parts.path == "/calendar/v3/users/" "me/calendarList/test%2Bschool%40example.invalid":
            assert method == "GET"
            code, response = self.probe
        elif parts.path == prefix and method == "GET":
            code, response = self.list_pages.get((query.get("q", [""])[0], query.get("pageToken", [""])[0]),
                (200, {"items": list(self.events.values())}))
        elif parts.path.startswith(prefix + "/") and method == "GET":
            eid = parts.path.rsplit("/", 1)[1]
            if self.events.get(eid) == "timeout":
                raise TimeoutError("fixture private")
            code, response = (200, self.events[eid]) if eid in self.events else missing()
        else:
            assert parts.path == prefix or parts.path.startswith(prefix + "/")
            assert self.on_write is not None, "unexpected Calendar mutation"
            code, response = self.on_write(method, parts.path, query, data)
        return HttpResponse(code, {}, json.dumps(response).encode() if response is not None else b"")

    @property
    def writes(self):
        return [call for call in self.calls if call[0] != "GET"]


def operation(action="create", **overrides):
    return {"calendar_id": CALENDAR, "operation_id": OP, "marker": "librus-calendar:" + OP,
            "event": copy.deepcopy(BODY), "action": action,
            "planned_event_id": deterministic_event_id(OP) if action == "create" else None, **overrides}


def change(wire, **kwargs):
    old = resource(TARGET, {**BODY, "description": "Old fixture\nlibrus-calendar:" + OLD}, **kwargs)
    wire.events[TARGET] = old
    marker = "librus-calendar:" + OLD
    return operation("update", event_id=TARGET, prior_marker=marker, marker=marker,
                     event={**BODY, "description": "Replacement fixture\n" + marker},
                     expected_fingerprint=event_fingerprint(old, owner_email=OWNER), prior_fingerprint=event_fingerprint(old, owner_email=OWNER), prior_snapshot=old)


class GoogleCalendarAdapterTests(unittest.TestCase):
    def setUp(self):
        self.wire = Wire()
        self.reader = GoogleCalendarReader(CALENDAR, OWNER, lambda: TOKEN, transport=self.wire.send)
        self.writer = GoogleCalendarWriter(CALENDAR, OWNER, lambda: TOKEN, transport=self.wire.send)

    def test_exact_target_and_principal_verified_when_claiming_absence(self):
        self.assertFalse(hasattr(self.reader, "apply"))
        self.assertEqual(self.reader.verify_target()["access_role"], "writer")
        self.assertEqual(self.reader.read_events({TARGET: BODY}), {TARGET: None})
        self.assertIn("/users/" "me/calendarList/", self.wire.calls[-1][1])
        self.wire.probe = (200, {"id": "different@example.invalid", "accessRole": "owner"})
        with self.assertRaises(RuntimeFailure):
            self.reader.read_events({TARGET: BODY})
        self.assertFalse(self.wire.writes)

    def test_snapshot_timeout_reports_transport_phase_and_retries_same_get(self):
        expected = resource(TARGET)
        for phase in ('connect', 'request', 'headers', 'body'):
            with self.subTest(phase=phase):
                response = Mock(status=200)
                response.read.return_value = json.dumps(expected).encode()
                first, second = Mock(), Mock()
                first.getresponse.return_value = Mock(status=200)
                second.getresponse.return_value = response
                step = {'connect': first.connect, 'request': first.request, 'headers': first.getresponse,
                        'body': first.getresponse.return_value.read}[phase]
                step.side_effect = TimeoutError('private fixture')
                reader = GoogleCalendarReader(CALENDAR, OWNER, lambda: TOKEN)
                reader.reset_batch_retry_budget(deadline=100)
                with (patch('app.google_calendar.HTTPSConnection', side_effect=[first, second]) as connection,
                      patch('app.google_calendar.monotonic', return_value=0),
                      patch('app.google_calendar.sleep'),
                      patch('app.google_calendar.observe_read_timeout') as observe):
                    self.assertEqual(reader.read_events({TARGET: BODY}), {TARGET: expected})
                self.assertEqual(connection.call_count, 2)
                self.assertEqual(second.request.call_args.args[0], 'GET')
                self.assertTrue(second.request.call_args.args[1].endswith('/' + TARGET))
                if phase != 'connect':
                    self.assertEqual(second.request.call_args, first.request.call_args)
                first.close.assert_called_once_with()
                second.close.assert_called_once_with()
                facts = {'provider': 'google_calendar', 'calendar_operation': 'read_event', 'calendar_cause': 'timeout',
                         'calendar_timeout_phase': phase, 'calendar_retry_outcome': 'recovered'}
                if phase == 'body':
                    facts['http_status'] = 200
                observe.assert_called_once_with(facts)

    def test_snapshot_retry_is_shared_across_reads_and_keeps_nonretryable_failures(self):
        expected = resource(TARGET)
        success = HttpResponse(200, {}, json.dumps(expected).encode())
        transport = Mock(side_effect=[OSError(), TimeoutError(), success, TimeoutError()])
        reader = GoogleCalendarReader(CALENDAR, OWNER, lambda: TOKEN, transport=transport)
        reader.reset_batch_retry_budget(deadline=100)
        with (patch('app.google_calendar.monotonic', return_value=0),
              patch('app.google_calendar.sleep') as sleep):
            with self.assertRaisesRegex(RuntimeFailure, 'calendar_transport_unavailable') as failure:
                reader.read_events({TARGET: BODY})
            self.assertEqual(failure.exception.sentry_facts['calendar_cause'], 'transport')
            self.assertEqual(transport.call_count, 1)
            self.assertEqual(reader.read_events({TARGET: BODY}), {TARGET: expected})
            with self.assertRaisesRegex(RuntimeFailure, 'calendar_transport_unavailable') as failure:
                reader.read_events({'second_event': BODY})
        self.assertEqual(failure.exception.sentry_facts['calendar_retry_outcome'], 'budget_exhausted')
        self.assertEqual(transport.call_count, 4)
        sleep.assert_called_once()

    def test_snapshot_retry_requires_full_timeout_before_and_after_backoff(self):
        for times, sleep_calls in (([5], 0), ([0, 5], 1)):
            with self.subTest(times=times):
                transport = Mock(side_effect=TimeoutError())
                reader = GoogleCalendarReader(CALENDAR, OWNER, lambda: TOKEN, transport=transport)
                reader.reset_batch_retry_budget(deadline=20)
                with (patch('app.google_calendar.monotonic', side_effect=times),
                      patch('app.google_calendar.sleep') as sleep,
                      self.assertRaisesRegex(RuntimeFailure, 'calendar_transport_unavailable') as failure):
                    reader.read_events({TARGET: BODY})
                self.assertEqual(failure.exception.sentry_facts['calendar_retry_outcome'], 'deadline_exhausted')
                self.assertEqual(sleep.call_count, sleep_calls)
                transport.assert_called_once()

    def test_snapshot_does_not_retry_timed_out_error_response_body(self):
        connection = Mock()
        connection.getresponse.return_value = Mock(status=429)
        connection.getresponse.return_value.read.side_effect = TimeoutError()
        reader = GoogleCalendarReader(CALENDAR, OWNER, lambda: TOKEN)
        reader.reset_batch_retry_budget(deadline=100)
        with (patch('app.google_calendar.HTTPSConnection', return_value=connection) as opener,
              patch('app.google_calendar.monotonic', return_value=0),
              patch('app.google_calendar.sleep') as sleep,
              self.assertRaisesRegex(RuntimeFailure, 'calendar_transport_unavailable') as failure):
            reader.read_events({TARGET: BODY})
        self.assertEqual(failure.exception.sentry_facts, {
            'provider': 'google_calendar', 'calendar_operation': 'read_event', 'calendar_cause': 'timeout',
            'http_status': 429,
            'calendar_timeout_phase': 'body', 'calendar_retry_outcome': 'not_eligible',
        })
        opener.assert_called_once()
        sleep.assert_not_called()

    def test_retry_budget_does_not_cover_single_event_or_writer_reads(self):
        for adapter, read in ((GoogleCalendarReader, lambda a: a.read_event(TARGET)),
                              (GoogleCalendarWriter, lambda a: a.read_events({TARGET: BODY}))):
            with self.subTest(adapter=adapter.__name__):
                transport = Mock(side_effect=TimeoutError())
                calendar = adapter(CALENDAR, OWNER, lambda: TOKEN, transport=transport)
                calendar.reset_batch_retry_budget(deadline=100)
                with self.assertRaisesRegex(RuntimeFailure, 'calendar_transport_unavailable') as failure:
                    read(calendar)
                self.assertNotIn('calendar_retry_outcome', failure.exception.sentry_facts)
                transport.assert_called_once()

    def test_revoked_model_admission_at_calendar_dispatch_never_writes(self):
        def revoked():
            # The final provider-side target check has completed; admission
            # changed meanwhile. No mutating transport call may follow it.
            self.assertTrue(self.wire.calls[-1][1].endswith('calendarList/test%2Bschool%40example.invalid'))
            raise RuntimeFailure('planner_egress_unapproved')
        writer = GoogleCalendarWriter(CALENDAR, OWNER, lambda: TOKEN, transport=self.wire.send,
                                      authorize_mutation=revoked)
        outcome = writer.apply(operation())
        self.assertEqual((outcome['status'], outcome['error']), ('failed', 'planner_egress_unapproved'))
        self.assertFalse(self.wire.writes)

    def test_trial_primary_calendar_is_refused_by_reader_and_writer(self):
        self.wire.probe = (200, {"id": CALENDAR, "accessRole": "owner", "primary": True})
        # Existing callers keep their configured ownership checks.
        self.assertEqual(self.reader.verify_target()["access_role"], "owner")
        for adapter in (GoogleCalendarReader, GoogleCalendarWriter):
            with (self.subTest(adapter=adapter.__name__),
                  self.assertRaisesRegex(RuntimeFailure, "calendar_binding_invalid")):
                adapter(OWNER.upper(), OWNER, lambda: TOKEN, transport=self.wire.send, require_secondary=True)
        trial_reader = GoogleCalendarReader(CALENDAR, OWNER, lambda: TOKEN, transport=self.wire.send,
                                            require_secondary=True)
        with self.assertRaisesRegex(RuntimeFailure, "calendar_binding_unverified"):
            trial_reader.verify_target()
        trial_writer = GoogleCalendarWriter(CALENDAR, OWNER, lambda: TOKEN, transport=self.wire.send,
                                            required_access_role="owner", require_secondary=True)
        result = trial_writer.apply(operation())
        self.assertEqual((result["status"], result["error"]), ("failed", "calendar_binding_unverified"))
        self.assertEqual(self.wire.writes, [])

    def test_wrong_return_id_and_untrusted_paginated_result_refused(self):
        self.wire.events[TARGET] = resource("not_target")
        with self.assertRaises(RuntimeFailure):
            self.reader.read_event(TARGET)
        self.wire.list_pages[("librus-calendar:", "")] = (200, {"items": [], "nextPageToken": "same"})
        self.wire.list_pages[("librus-calendar:", "same")] = (200, {"items": [], "nextPageToken": "same"})
        with self.assertRaises(RuntimeFailure):
            self.reader.discover_events()

    def test_create_persists_id_privacy_reminders_and_requires_readback(self):
        pending = operation()
        eid = pending["planned_event_id"]
        self.assertRegex(eid, r"^[0-9a-f]{32}$")
        def write(method, path, query, data):
            self.assertEqual((method, query), ("POST", {"sendUpdates": ["none"]}))
            self.assertEqual(data, {**BODY, "id": eid, "visibility": "private", "guestsCanModify": False})
            self.wire.events[eid] = resource(eid)
            return 200, {"id": eid}
        self.wire.on_write = write
        result = self.writer.apply(pending)
        self.assertEqual((result["status"], result["event_id"]), ("applied", eid))
        self.assertEqual(self.wire.calls[-1][0], "GET")
        self.assertEqual(self.reader.reconcile(pending)["status"], "applied")
        self.assertEqual(len(self.wire.writes), 1)

    def test_binding_and_creation_id_fail_before_any_requests(self):
        for invalid in [operation(calendar_id="other@example.invalid"), operation(planned_event_id="not_pinned"), operation(planned_event_id=None)]:
            self.assertEqual(self.writer.apply(invalid)["status"], "failed")
        self.assertEqual(self.wire.calls, [])

    def test_rollout_checks_last_read_before_mutating(self):
        intended = change(self.wire)
        def guard(op, current):
            self.assertEqual(op, intended)
            self.assertEqual(current["etag"], '"fixture-v1"')
            raise ValueError("unapproved version")
        self.writer.before_mutation = guard
        self.assertEqual(self.writer.execute(intended)["status"], "review")
        self.assertFalse(self.wire.writes)

    def test_update_uses_exact_fresh_etag_and_never_resends_on_conflict(self):
        intended = change(self.wire)
        def write(method, path, query, data):
            self.assertEqual((method, query, data), ("PATCH", {"sendUpdates": ["none"]}, intended["event"]))
            return 412, {"error": {"code": 412, "message": "raw"}}
        self.wire.on_write = write
        result = self.writer.execute(intended)
        self.assertEqual(result["status"], "review")
        self.assertEqual(len(self.wire.writes), 1)
        self.assertEqual(self.wire.writes[0][3]["If-Match"], '"fixture-v1"')

    def test_guest_recurring_and_unproven_private_events_never_overwritten(self):
        for fields in ({"attendees": [{"email": "guest@example.invalid"}]}, {"recurringEventId": "fixture_series"}, {"visibility": "default"}, {"attendeesOmitted": True}):
            self.assertEqual(self.writer.apply(change(self.wire, **fields))["status"], "review")
        self.assertFalse(self.wire.writes)

    def test_uncertain_accepted_create_is_reconciled_without_repeat_write(self):
        pending = operation()
        eid = pending["planned_event_id"]
        def write(*_args):
            self.wire.events[eid] = resource(eid)
            raise TimeoutError("never propagate raw details")
        self.wire.on_write = write
        self.writer.reset_batch_retry_budget(deadline=100)
        result = self.writer.apply(pending)
        self.assertEqual(result["status"], "unknown")
        self.assertIsNone(result["event_id"])
        self.assertNotIn("raw", str(result))
        self.assertEqual(self.writer.execute({**pending, "reconcile_only": True})["status"], "applied")
        self.assertEqual(len(self.wire.writes), 1)

    def test_legacy_or_planned_absent_unknown_never_authorizes_create(self):
        for planned_id in (None, deterministic_event_id(OP)):
            self.assertEqual(self.reader.reconcile(operation(planned_event_id=planned_id))["status"], "unknown")
        self.assertFalse(self.wire.writes)

    def test_verified_cancel_preserves_tombstone_and_cannot_replay_without_approval(self):
        intended = {**change(self.wire), "action": "cancel", "deletion_approved": True}
        intended["prior_fingerprint"] = intended["expected_fingerprint"]
        def write(method, path, query, data):
            self.assertEqual((method, query, data), ("DELETE", {"sendUpdates": ["none"]}, None))
            self.wire.events.pop(TARGET)
            return 204, None
        self.wire.on_write = write
        result = self.writer.apply(intended)
        self.assertEqual(result["status"], "applied")
        self.assertEqual(result["snapshot"]["status"], "cancelled")
        self.assertEqual(result["snapshot"]["description"], intended["prior_snapshot"]["description"])
        self.assertEqual(self.reader.reconcile(intended)["status"], "applied")
        self.assertEqual(self.reader.reconcile({**intended, "deletion_approved": False})["status"], "failed")
        self.assertEqual(len(self.wire.writes), 1)

    def test_calendar_path_rejects_dot_segments_or_provider_alias(self):
        for value in (".", "..", "pRIMARY", "ab/cd", "ab%2Fcd"):
            with self.subTest(value=value), self.assertRaises(RuntimeFailure):
                GoogleCalendarReader(value, OWNER, lambda: TOKEN, transport=self.wire.send)
        self.assertEqual(self.wire.calls, [])

    def test_cancel_does_not_delete_changed_attachment_or_conference_not_in_fingerprint(self):
        for field in ("attachments", "conferenceData"):
            intended = {**change(self.wire), "action": "cancel", "deletion_approved": True}
            intended["prior_fingerprint"] = intended["expected_fingerprint"]
            self.wire.events[TARGET] = {**self.wire.events[TARGET], field: [{"fixture": True}]}
            self.assertEqual(self.writer.apply(intended)["status"], "review")
        self.assertFalse(self.wire.writes)

    def reviewed(self, existing, **edits):
        fp = event_fingerprint(existing, owner_email=OWNER)
        return operation("update", event_id=TARGET, prior_marker="librus-calendar:" + OP,
                         prior_snapshot=copy.deepcopy(existing), prior_fingerprint=fp,
                         expected_fingerprint=fp, approved_fields=list(edits),
                         reviewed_create={"event": copy.deepcopy(BODY), "result": {
                            "status":"review", "error":"existing_event_changed", "event_id":TARGET,
                            "snapshot":copy.deepcopy(existing), "fingerprint":fp}},
                         event={**BODY, "summary":existing["summary"], **edits})

    def test_old_reviewed_create_correction_cannot_drop_the_receipt_note(self):
        from app.core import synchronization_description

        marker = 'librus-calendar:' + OP
        stamp = '2026-10-08T10:00:00+02:00'
        prepared = synchronization_description('Start\n\nŹródło: Librus, wiadomość 1', stamp, marker)
        note = 'Zabrać bidon.'
        existing = resource(TARGET, description=prepared.replace('\nSynchronizacja', '\n' + note + '\nSynchronizacja'))
        self.wire.events[TARGET] = existing
        update = self.reviewed(existing, description=prepared.replace('Start', 'Zbiórka'))
        update['reviewed_create']['event']['description'] = prepared

        def write(method, path, query, data):
            self.wire.events[TARGET].update(data)
            return 200, {'id': TARGET}

        self.wire.on_write = write
        result = self.writer.apply(update)
        self.assertEqual((result['status'], result['error']), ('review', 'manual_edit_conflict'))
        self.assertFalse(self.wire.writes)
        self.assertIn(note, self.reader.read_event(TARGET)['description'])

    def test_reviewed_create_corrects_explicit_summary_only(self):
        existing = resource(TARGET, summary="Manual original")
        self.wire.events[TARGET] = existing
        intended = self.reviewed(existing, summary="Approved correction")
        for bad in (
            {**intended, "reviewed_create": True},
            {**intended, "prior_fingerprint": "0"*64},
            {**intended, "event": {**intended["event"], "location": "Unapproved change"}},
        ):
            self.assertNotEqual(self.writer.apply(bad)["status"], "applied")
        self.assertFalse(self.wire.writes)
        def mutate(method, path, query, data):
            self.assertEqual((method, data["summary"]), ("PATCH", "Approved correction"))
            self.wire.events[TARGET] = resource(TARGET, data)
            return 200, {"id":TARGET}
        self.wire.on_write = mutate
        self.assertEqual(self.writer.apply(intended)["status"], "applied")
        self.assertEqual(len(self.wire.writes), 1)

    def test_conflict_returns_only_verified_evidence_without_retry(self):
        intended = change(self.wire)
        now = {**self.wire.events[TARGET], "summary":"New manual title"}
        self.wire.events[TARGET] = now
        result = self.writer.apply(intended)
        self.assertEqual(result["snapshot"], now)
        self.assertFalse(self.wire.writes)
        for evidence in (now, {"id": TARGET, "description": "Unowned"}, None, "timeout"):
            intended = change(self.wire)
            self.wire.calls.clear()
            def mutate(*args):
                if evidence is None:
                    self.wire.events.pop(TARGET)
                else:
                    self.wire.events[TARGET] = evidence
                return 412, {}
            self.wire.on_write = mutate
            result = self.writer.apply(intended)
            self.assertEqual((result["status"], result["error"]), ("review","manual_edit_conflict"))
            self.assertEqual(result["snapshot"], now if evidence == now else None)
            self.assertEqual(len(self.wire.writes), 1)
            self.assertEqual(self.wire.calls[-1][0], "GET")
            self.assertNotIn("fixture private", str(result))

    def test_existing_create_receipt_is_reconciled_without_write(self):
        pending = operation()
        eid = pending["planned_event_id"]
        self.wire.events[eid] = resource(eid)
        for result in (self.writer.apply(pending), self.reader.reconcile(pending)):
            self.assertTrue(result["reconciled"])
        self.assertFalse(self.wire.writes)

    def test_reviewed_create_already_matching_is_no_write(self):
        existing = resource(TARGET)
        self.wire.events[TARGET] = existing
        intended = self.reviewed(existing)
        result = self.writer.apply(intended)
        self.assertEqual(result["status"], "applied")
        self.assertTrue(result["reconciled"])
        self.assertFalse(self.wire.writes)

    def test_malformed_write_ack_and_partial_discovery_never_establish_success(self):
        self.wire.on_write = lambda *_args: (200, {"private": "do not log"})
        result = self.writer.apply(operation())
        self.assertEqual(result["status"], "unknown")
        self.assertNotIn("do not log", str(result))
        self.wire.list_pages[("librus-calendar:", "")] = (200, {"items": [], "nextPageToken": ""})
        with self.assertRaises(RuntimeFailure):
            self.reader.discover_events()

    def test_existing_precise_cancelled_tombstone_is_no_write(self):
        intended = {**change(self.wire), "action": "cancel", "deletion_approved": True}
        intended["prior_fingerprint"] = intended["expected_fingerprint"]
        self.wire.events[TARGET] = {"id": TARGET, "status": "cancelled"}
        result = self.writer.apply(intended)
        self.assertTrue(result["reconciled"])
        self.assertEqual(result["status"], "applied")
        self.assertEqual(result["snapshot"]["description"], intended["prior_snapshot"]["description"])
        self.assertFalse(self.wire.writes)

    def test_authoritative_changed_fingerprint_requires_review_not_another_write(self):
        intended = change(self.wire)
        def write(*_args):
            self.wire.events[TARGET] = resource(TARGET, {**intended["event"],"reminders":{"useDefault":False,"overrides":[]}})
            return 200, {"id": TARGET}
        self.wire.on_write = write
        result = self.writer.apply(intended)
        self.assertEqual((result["status"], result["error"]), ("review","write_verification_mismatch"))
        self.assertEqual(len(self.wire.writes),1)

    def test_older_queued_update_cannot_reset_manual_reminders(self):
        # An update prepared before reminder preservation can still have
        # the exact preimage fingerprint but a stale set of default alerts.
        manual = {"useDefault": False, "overrides": [{"method": "popup", "minutes": 15}]}
        intended = change(self.wire, reminders=manual)

        def patch_existing(method, path, query, data):
            self.wire.events[TARGET].update(data)
            return 200, {"id": TARGET}

        self.wire.on_write = patch_existing
        result = self.writer.apply(intended)
        self.assertEqual((result["status"], result["error"]), ("review", "manual_edit_conflict"))
        self.assertEqual(result["snapshot"]["reminders"], manual)
        self.assertFalse(self.wire.writes)
        self.assertEqual(self.reader.read_event(TARGET)["reminders"], manual)

    def test_active_update_preserves_owned_marker_that_differs_from_new_operation_id(self):
        intended = change(self.wire)
        def write(method, path, query, data):
            self.assertEqual(data["description"], intended["event"]["description"])
            self.wire.events[TARGET] = resource(TARGET,data)
            return 200, {"id":TARGET}
        self.wire.on_write = write
        result = self.writer.apply(intended)
        self.assertEqual(result["status"],"applied")
        self.assertNotEqual(intended["marker"], "librus-calendar:"+intended["operation_id"])
        self.assertIn(intended["prior_marker"],result["snapshot"]["description"])
        self.assertEqual(len(self.wire.writes),1)

    def test_legacy_replacing_marker_can_only_reconcile_not_dispatch(self):
        intended = {**change(self.wire), "marker":"librus-calendar:"+OP, "event":BODY}
        self.assertEqual(self.writer.apply(intended)["status"], "review")
        self.assertFalse(self.wire.writes)
        self.wire.events[TARGET] = resource(TARGET)
        self.assertEqual(self.reader.reconcile(intended)["status"],"applied")
        self.assertFalse(self.wire.writes)
