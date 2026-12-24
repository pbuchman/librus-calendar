"""One-way planner projection, using fictional decisions and school text."""
from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256
import inspect
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app import agenda, agenda_compact, evaluation_context
from app.core import digest
from app.planner import PlannerInput
from app.planner_projection import PlannerProjection
from local_eval import stage9_context
from local_eval.calendar_trial import CalendarBridge
from test_agenda_wire import fictional_snapshot, wire_data
from test_calendar_first_replay import CalendarTrial


def snapshot_fixture():
    snapshot = fictional_snapshot()
    snapshot['snapshot_hash'] = 'f' * 64
    snapshot['sources'][0]['content_hash'] = 'fictional-version'
    snapshot['observation'] = {'assembled_at': '2030-04-03T08:00:00+02:00'}
    snapshot['agenda'][0]['action'].update(user_edited=True, description='PRIVATE-EDIT')
    snapshot['agenda'][0]['calendar'][0]['current'] = {'description': 'PRIVATE-CALENDAR'}
    snapshot['agenda'][0]['decisions'][0]['reason'] = 'PRIVATE-REVISION'
    snapshot['agenda'][1]['status'] = 'decision_only'
    snapshot['unsettled_operations'] = [{'proposal_id': 'old-proposal', 'status': 'unknown',
                                         'payload': 'PRIVATE-PAYLOAD', 'result': 'PRIVATE-RESULT'}]
    snapshot['offer_groups'][0].update(id='closed', reason='PRIVATE-OFFER')
    snapshot['agenda'].append(dict(id='finished', status='applied', proposal_id='finished-proposal',
        action=dict(title='Fictional finished work', start='2030-03-01', end='2030-03-02', all_day=True),
        links=deepcopy(snapshot['agenda'][2]['links']),
        calendar=[dict(state='active', marker='fixture-marker', externally_changed=False,
                       current=dict(description='Fictional finished note'))]))
    return snapshot


class ParentHistoryTests(unittest.TestCase):
    def test_no_parent_history_on_either_wire(self):
        snapshot = snapshot_fixture()
        original = deepcopy(snapshot)
        view = agenda.model_snapshot(snapshot)
        self.assertEqual(snapshot, original)
        self.assertEqual(len(view['agenda']), len(snapshot['agenda']) - 1)
        projection = PlannerProjection(b'a' * 32).for_evaluation()
        projected, _ = projection(view)
        fixture = CalendarTrial()
        bridge = CalendarBridge.__new__(CalendarBridge)
        bridge.info = {'scope': {'arm': 'B'}}
        bridge.run = SimpleNamespace(state_path='fictional.db', run_id='fictional-run')
        bridge.identity, bridge._approved = fixture.identity, fixture._approved
        bridge._context, bridge._output = fixture._context, fixture._output
        requests = []
        remote = {}

        def call(msg):
            if msg['op'] == 'restore':
                return {'plan': remote['restore'](msg['plan'])}
            requests.append(deepcopy(msg))
            remote_view, remote['restore'] = projection(msg['snapshot'])
            prompt, _ = stage9_context.pack_projected(msg['snapshot'], remote_view, 'B', msg['positions'])
            req = PlannerInput(prompt, bridge.trial_policy, bridge.trial_schema)
            return {'view': remote_view, 'wire': fixture.wire_hash(req),
                    'input_id': digest(asdict(req))}

        bridge.call = call
        with patch('local_eval.calendar_trial.database'), patch.object(agenda_compact, 'protection', return_value=[2]):
            trial_view, restore = bridge.project_trial(snapshot, view)
        self.assertEqual(projected, trial_view)
        self.assertIn(1, requests[0]['positions'])  # Original position 2 follows an excluded record.
        tagged = requests[0]['snapshot']
        returned, _ = projection(tagged)
        returned['agenda'][0], returned['agenda'][1] = returned['agenda'][1], returned['agenda'][0]
        with self.assertRaisesRegex(ValueError, 'projection order'):
            stage9_context.pack_projected(tagged, returned, 'B', requests[0]['positions'])
        prompt, refs = bridge.packed
        body = bridge.request_body(PlannerInput(prompt, bridge.trial_policy, bridge.trial_schema))
        responses_body = fixture.request_body(PlannerInput(agenda.agenda_prompt(projected),
                                                           bridge.trial_policy, bridge.trial_schema))
        self.assertLess(len(prompt.encode()), agenda.MAX_INPUT_BYTES)
        self.assertGreater(len(body), len(prompt.encode()))
        forbidden = {'decisions', 'current_decision', 'selected_proposal_id', 'user_edited',
                     'user_rejected', 'user_approved', 'proposalDelta', 'unsettled_operations'}
        expanded = stage9_context.unpack(prompt, refs)
        self.assertEqual([row['title'] for row in expanded['past_index']], ['Fictional finished work'])
        for value in (requests[0], wire_data(agenda.agenda_prompt(projected)), json.loads(responses_body),
                      json.loads(prompt.rsplit('\n', 1)[1]), expanded):
            data = json.dumps(value)
            self.assertEqual([key for key in forbidden if f'"{key}"' in data], [])
            self.assertNotIn('PRIVATE-', data)
        self.assertEqual(projected['sources'][0]['text'], snapshot['sources'][0]['text'])
        self.assertEqual(restore({
            'snapshot_hash': projected['snapshot_hash'], 'items': [{
                'action_id': refs.aliases[projected['agenda'][0]['id']], 'sources': [],
                'candidate_action_ids': [], 'operation': 'link'
            }]
        })['items'][0]['action_id'], snapshot['agenda'][0]['id'])

    def test_old_dev_codec_parity(self):
        snapshot = snapshot_fixture()
        view = agenda.model_snapshot(snapshot)
        local, _ = stage9_context.pack_projected(view, view, 'B', [])
        with patch.object(evaluation_context, 'LEGEND', 'Old proposalDelta instructions. Short references'):
            dev = {'__package__': 'local_eval'}
            exec(inspect.getsource(agenda_compact), dev)
            remote, _ = dev['pack_projected'](view, view, 'B', [])
        fixture = CalendarTrial()
        local_body, remote_body = (
            fixture.request_body(PlannerInput(text, fixture.policy, CalendarBridge.trial_schema))
            for text in (local, remote))
        self.assertEqual(local_body, remote_body)
        self.assertNotIn(b'proposalDelta', local_body)

    def test_direct_body_matches_compact_b_with_trip_confirmation(self):
        view = agenda.model_snapshot(snapshot_fixture())
        projected, _, prompt, references = agenda_compact.project_calendar(
            view, PlannerProjection(b'a' * 32), {row['id'] for row in view['agenda'][:2]})
        fixture = CalendarTrial()
        body = fixture.request_body(PlannerInput(prompt, CalendarBridge.trial_policy,
                                                 CalendarBridge.trial_schema))
        # Captured via stage9_context.pack_projected (B), with this fixture, key and planner contract.
        self.assertEqual(sha256(body).hexdigest(),
                         '61dde7746d9dd26507aee0eae2e6d65efa5aa121354b5e9558be972274b4532e')
        decoded = agenda_compact.unpack(prompt, references)
        history, = decoded.pop('past_index')
        self.assertEqual(history['title'], 'Fictional finished work')
        indexed_id = history['id']
        self.assertEqual(decoded, dict(projected, agenda=[row for row in projected['agenda']
                                                        if row['id'] != indexed_id]))
        self.assertNotIn(b'_projection_position', body)
