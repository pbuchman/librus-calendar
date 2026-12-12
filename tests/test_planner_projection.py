import json
import unittest

from app.planner_projection import PlannerProjection
from app.runtime_contract import RuntimeFailure


class ProjectionTests(unittest.TestCase):
    def setUp(self):
        self.snap = {'snapshot_hash': 'a' * 64, 'calendar_binding': 'private-calendar@example.test',
            'learner': {'id': 'opaque-learner-id', 'pinned_id': 'opaque-learner-id', 'class_id': 'class-1A', 'name': 'Fictional Pupil'},
            'sources': [{'id': 'message:identifiable-record', 'content_hash': 'b' * 64,
                         'text': 'For Fictional Pupil: see https://school.example.test/file or pupil@example.test'}],
            'source_catalog': [{'id': 'message:identifiable-record', 'content_hash': 'b' * 64}],
            'agenda': [{'id': 'local-action', 'event_id': 'upstream-event',
                        'links': [{'source_id': 'message:identifiable-record', 'source_hash': 'b' * 64}]}],
            'offer_groups': [], 'observation': {'capture_id': 'local-capture-secret'},
            'unavailable_source_ids': ['message:identifiable-record']}
        self.project = PlannerProjection(b'a' * 32)

    def test_wire_uses_consistent_aliases_and_never_technical_ids_or_known_contacts(self):
        projected, _ = self.project(self.snap)
        wire = json.dumps(projected)
        for value in ('private-calendar', 'opaque-learner', 'identifiable-record', 'upstream-event',
                      'https://school', 'pupil@example', 'Fictional Pupil', 'local-capture-secret', 'a' * 64, 'b' * 64):
            self.assertNotIn(value, wire)
        source = projected['sources'][0]
        self.assertEqual(source['id'], projected['source_catalog'][0]['id'])
        self.assertEqual(source['id'], projected['agenda'][0]['links'][0]['source_id'])
        self.assertEqual(source['id'], projected['unavailable_source_ids'][0])
        self.assertEqual(source['content_hash'], projected['agenda'][0]['links'][0]['source_hash'])
        self.assertEqual(projected, self.project(self.snap)[0])

    def test_only_exact_aliases_restore_references_and_evidence_never_rendered_action(self):
        outgoing, restore = self.project(self.snap)
        args = {'snapshot_hash': outgoing['snapshot_hash'], 'items': [{
            'action_id': outgoing['agenda'][0]['id'],
            'sources': [{'source_id': outgoing['sources'][0]['id'], 'source_hash': outgoing['sources'][0]['content_hash']}],
            'day_evidence': {'source_id': outgoing['sources'][0]['id'], 'quote': outgoing['sources'][0]['text']},
            'action': {'description': 'Meet after class'},
        }]}
        result = restore(args)
        self.assertEqual(result['snapshot_hash'], self.snap['snapshot_hash'])
        item = result['items'][0]
        self.assertEqual(item['action_id'], 'local-action')
        self.assertEqual(item['sources'][0]['source_id'], 'message:identifiable-record')
        self.assertEqual(item['day_evidence']['quote'], self.snap['sources'][0]['text'])
        self.assertEqual(item['action']['description'], 'Meet after class')
        args['items'][0]['action']['description'] = outgoing['sources'][0]['text']
        with self.assertRaisesRegex(RuntimeFailure, '^planner_projection_prose_invalid$'):
            restore(args)
        args['items'][0]['action']['description'] = 'Meet after class'
        args['items'][0]['sources'][0]['source_id'] = 'unrecognized'
        with self.assertRaisesRegex(RuntimeFailure, '^planner_projection_reference_invalid$'):
            restore(args)

    def test_local_unsettled_journal_never_exports_raw_serialized_payload_or_result(self):
        self.snap['unsettled_operations'] = [{
            'id': 'operation-id', 'proposal_id': 'proposal-fixture', 'status': 'unknown', 'attempts': 1,
            'payload': '{"calendar_id":"raw-journal-target","event_id":"ev1"}',
            'result': '{"snapshot":{"creator":"private-fixture","location":"private-place"}}',
        }]
        projected, _ = self.project(self.snap)
        wire = json.dumps(projected)
        for value in ('raw-journal-target', 'private-fixture', 'private-place', '"payload"', '"result"'):
            self.assertNotIn(value, wire)
        row = projected['unsettled_operations'][0]
        self.assertEqual(set(row), {'id', 'proposal_id', 'status', 'attempts'})
        self.assertNotEqual(row['id'], 'operation-id')
