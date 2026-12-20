"""Offline smoke of the ordinary direct worker, from source to a durable Calendar effect."""
from contextlib import closing, redirect_stdout
from datetime import datetime, timedelta
from functools import partial
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from app.agenda_compact import CALENDAR_WIRE_VERSION
from app.core import AppStore, WARSAW
from app.config import AppConfig
from app.google_calendar import GoogleCalendarReader, GoogleCalendarWriter, deterministic_event_id
from app.google_oauth import GoogleBinding, GoogleOAuth, OWNED_EVENT_SCOPES, TOKEN_URL
from app.instance import BoundRuntime, load_instance
from app.planner import PlannerIdentity
from app.planner_projection import PlannerProjection
from app.responses_planner import RESPONSES_ENDPOINT, ResponsesPlanner, approved_fingerprint
from app.runtime_contract import SCHEMAS, event_fingerprint
from app.sync import SyncController
from test_google_calendar import CALENDAR, OWNER, TOKEN, Wire, resource
from test_instance import approved_profile, private_json
from test_support import secondary_triggers


class FictionalLibrus:
    def __init__(self, message):
        self.body = message
        self.collections = 0

    def collect_sources(self, *, current, past_days, future_days):
        self.collections += 1
        return {'learner': {'id': 'example-learner', 'class_id': '1x'},
                'sources': [], 'complete_kinds': ['announcement', 'school_event', 'substitution'], 'status': 'ok'}

    def messages(self, *, limit, page):
        return ([{'messageId': self.body['id'], 'sendDate': self.body['sent_at'],
                  'subject': self.body['subject'], 'readDate': self.body['sent_at']}] if page == 1 else []), 1

    def message(self, message_id):
        assert message_id == self.body['id']
        return dict(self.body)


class DirectWorkerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.db_path = Path(temporary.name) / 'state.sqlite3'
        self.config = AppConfig(calendar_id=CALENDAR, calendar_owner=OWNER)
        self.store = AppStore(self.db_path, config=self.config)
        self.addCleanup(lambda: self.store.close())
        self.assertTrue(self.store.status()["writes_paused"])
        self.store.set_writes_paused(False)
        # Do not let real-clock storage timestamps and a distant scenario clock
        # create an artificial retention transition on the unchanged rerun.
        self.now = datetime.now(WARSAW).replace(microsecond=0)
        self.due = self.now.date() + timedelta(days=11)
        self.source = FictionalLibrus({
            'id': 'example-message-1', 'subject': 'Papier na zajęcia', 'sender': 'Fikcyjna szkoła',
            'sent_at': self.now.isoformat(),
            'text': f'Klasa 1x przynosi papier do {self.due.isoformat()}.', 'attachment_count': 0,
        })
        self.calendar = Wire()
        self.calendar.on_write = self.insert
        self.timeout_after_insert = False
        self.openai = []
        self.charges = []
        self.identity = PlannerIdentity('openai-responses', 'proj_example', 'gpt-6.1-sol',
                                        'high', 'example-v1', 'example-redaction-v1', CALENDAR_WIRE_VERSION)
        self.reader = GoogleCalendarReader(CALENDAR, OWNER, lambda: TOKEN, transport=self.calendar.send)
        self.writer = GoogleCalendarWriter(CALENDAR, OWNER, lambda: TOKEN, transport=self.calendar.send)

    def fake_openai(self, url, body, headers, timeout):
        self.openai.append((url, body, headers, timeout))
        self.assertEqual(url, RESPONSES_ENDPOINT)
        request = json.loads(body)
        self.assertEqual((request['tools'], request['store']), ([], False))
        self.assertTrue(request['text']['format']['strict'])
        snapshot = json.loads(request['input'].rsplit('\n', 1)[1])['data']
        self.assertEqual(len(snapshot['sources']), 1)
        self.assertIn('przynosi papier', snapshot['sources'][0]['text'])
        self.assertRegex(snapshot['sources'][0]['id'], r'^~[0-9]+$')
        self.assertNotIn('example-message-1', request['input'])
        self.assertFalse(snapshot['agenda'])
        output = {'decision_reason': 'Szkoła potwierdziła jedno zadanie.', 'items': [{
            'operation': 'create', 'action_id': None, 'sources': [snapshot['sources'][0]['id']],
            'reason': 'Papier na zajęcia.', 'day_evidence': None,
            'action': {'title': '📝 Przynieś papier', 'description': '', 'start': self.due.isoformat(),
                       'end': None, 'all_day': True, 'temporal_kind': 'deadline', 'due_at': None,
                       'optional': False, 'school_cancelled': False}}]}
        return 200, json.dumps({
            'status': 'completed', 'model': self.identity.model, 'error': None, 'incomplete_details': None,
            'usage': {'input_tokens': 100, 'output_tokens': 25},
            'output': [{'type': 'message', 'role': 'assistant', 'status': 'completed',
                        'content': [{'type': 'output_text', 'text': json.dumps(output)}]}],
        }).encode()

    def insert(self, method, path, query, data):
        self.assertEqual((method, query, tuple(self.calendar.events)), ('POST', {'sendUpdates': ['none']}, ()))
        self.assertEqual(data['visibility'], 'private')
        eid = data['id']
        # The Calendar fake materializes only the bytes received in the actual POST.
        self.calendar.events[eid] = resource(eid, data)
        if self.timeout_after_insert:
            raise TimeoutError('synthetic ambiguous submission')
        return 200, {'id': eid}

    def stub_planner(self):
        instructions = (SCHEMAS / 'agenda_plan.md').read_text(encoding='utf-8')
        schema = json.loads((SCHEMAS / 'agenda_plan.json').read_text(encoding='utf-8'))
        adapter = ResponsesPlanner(self.identity, api_key='synthetic-key',
            approved=approved_fingerprint(self.identity, instructions, schema),
            post=self.fake_openai, reserve=self.charges.append)
        return adapter, PlannerProjection(bytes(32))

    def run_worker(self):
        adapter, projection = self.stub_planner()
        runtime = BoundRuntime(self.reader, self.writer, planner=adapter, projection=projection)
        return SyncController(self.store, self.source, runtime).run(current=self.now)

    def assert_owned_effect(self):
        self.assertEqual(len(self.calendar.events), 1)
        event, = self.store.db.execute('SELECT * FROM events').fetchall()
        op, = self.store.db.execute('SELECT * FROM operations').fetchall()
        self.assertEqual((event['calendar_id'], event['state'], op['status'], op['attempts']), (CALENDAR, 'active', 'applied', 1))
        self.assertEqual(event['id'], deterministic_event_id(op['id']))
        self.assertEqual(event['marker'], 'librus-calendar:' + op['id'])
        self.assertEqual(event['fingerprint'], event_fingerprint(self.calendar.events[event['id']], owner_email=OWNER))
        snapshot = json.loads(event['snapshot'])
        self.assertEqual(snapshot['summary'], '[Librus] 📝 Przynieś papier')
        self.assertIn(event['marker'], snapshot['description'])
        self.assertEqual((snapshot['start'], snapshot['end']),
                         ({'date': self.due.isoformat()}, {'date': (self.due + timedelta(days=1)).isoformat()}))

    def test_normal_worker_persists_effect_and_unchanged_run_does_not_repeat(self):
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM operations').fetchone()[0], 0)
        self.assertEqual(self.calendar.events, {})
        first = self.run_worker()
        self.assertEqual((first['status'], first['analyzed'], first['calendar_writes']), ('ok', 1, 1), first)
        self.assert_owned_effect()
        second = self.run_worker()
        self.assertEqual((second['status'], second['analyzed'], second['calendar_writes']), ('ok', 0, 0), second)
        self.assertEqual((len(self.openai), len(self.calendar.writes), len(self.charges)), (1, 1, 1))
        self.assert_owned_effect()

    def test_scheduled_cli_installed_profile_runs_live_collection_and_unchanged_repeat(self):
        from app.cli import main

        root = self.db_path.parent
        config_path = root / 'config.json'
        credentials_path = root / 'credentials.json'
        state_path = root / 'isolated.sqlite3'
        origin_host = 'panel.example.invalid:8446'
        private_json(config_path, {
            'state_path': str(state_path), 'credentials_path': str(credentials_path),
            'allowed_hosts': [origin_host], 'tailscale_owner': 'panel-owner@example.invalid',
        })
        private_json(credentials_path, {'login': 'example-login', 'password': 'synthetic-password'})
        self.assertEqual(stat.S_IMODE(credentials_path.stat().st_mode), 0o600)
        private_json(root / 'google-account.json', {'expected_account_email': OWNER, 'allowed_calendar_id': CALENDAR})
        client_id = 'example-client'
        private_json(root / 'google-oauth.json', {
            'client_id': client_id, 'client_secret': 'synthetic-secret',
            'redirect_uri': 'https://' + origin_host + '/integrations/google/callback',
        })
        binding = GoogleBinding('example-sub', OWNER, CALENDAR, 'a' * 32, 'owner', OWNER)
        tokens = root / 'google-tokens'
        tokens.mkdir(mode=0o700)
        private_json(tokens / (binding.generation + '.json'), {
            'generation': binding.generation, 'issuer': 'https://accounts.google.com', 'sub': binding.sub,
            'client_id_sha256': sha256(client_id.encode()).hexdigest(), 'access_role': 'owner', 'data_owner': OWNER,
            'scopes': sorted(OWNED_EVENT_SCOPES), 'refresh_token': 'example-refresh-token',
        })
        environment = {'LIBRUS_CONFIG_FILE': str(config_path), 'LIBRUS_REQUIRE_CALENDAR_PIN': '1',
                       'TRIGGER_UNIT': 'librus-calendar-dev-sync.timer'}
        instance = load_instance(environ=environment)
        state = AppStore(config=instance.config)
        try:
            self.assertTrue(state.status()['writes_paused'])
            binding_state = instance.binding_state(state)
            self.assertTrue(binding_state.commit(binding, None))
        finally:
            state.close()

        self.calendar.probe = (200, {'id': CALENDAR, 'accessRole': 'owner', 'dataOwner': OWNER, 'primary': False})

        def google_token(method, url, *, data):
            self.assertEqual((method, url), ('POST', TOKEN_URL))
            self.assertEqual(data['refresh_token'], 'example-refresh-token')
            return 200, {'access_token': TOKEN, 'token_type': 'Bearer', 'expires_in': 3600}

        def client(login, password):
            self.assertEqual((login, password), ('example-login', 'synthetic-password'))
            return self.source

        def invoke(*args):
            with redirect_stdout(io.StringIO()) as output:
                code = main(list(args))
            return code, json.loads(output.getvalue())

        with (patch.dict(os.environ, environment, clear=True),
              patch('app.librus_client.LibrusClient', side_effect=client),
              patch('app.google_oauth.GoogleOAuth', partial(GoogleOAuth, transport=google_token)),
              patch('app.google_calendar.GoogleCalendarReader', partial(GoogleCalendarReader, transport=self.calendar.send)),
              patch('app.google_calendar.GoogleCalendarWriter', partial(GoogleCalendarWriter, transport=self.calendar.send)),
              patch('app.instance.ResponsesPlanner', partial(ResponsesPlanner, post=self.fake_openai)),
              patch('socket.create_connection', side_effect=AssertionError('unexpected network call'))):
            denied_code, denied = invoke('pause-writes', '--resume')
            self.assertEqual((denied_code, denied['status']), (2, 'configuration_required'))
            self.assertEqual(self.calendar.calls, [])
            private_json(root / 'responses.json', approved_profile(binding))
            resume_code, resume = invoke('pause-writes', '--resume')
            self.assertEqual((resume_code, resume['writes_paused']), (0, False), resume)
            self.assertTrue(self.calendar.calls)
            self.assertTrue(all(call[0] == 'GET' for call in self.calendar.calls))
            with patch('subprocess.check_output', return_value=secondary_triggers('running', 'dead')):
                code, first = invoke('sync', '--scheduled')
            self.assertEqual((code, first.get('status'), first.get('analyzed'), first.get('calendar_writes')),
                             (0, 'ok', 1, 1), first)
            boundary = len(self.calendar.calls)
            # The manager retained the first timer's TRIGGER_UNIT on the path launch.
            with closing(AppStore(config=instance.config)) as panel:
                panel.request_sync()
            with patch('subprocess.check_output', return_value=secondary_triggers('waiting', 'running')):
                code, repeat = invoke('sync', '--scheduled')
            self.assertEqual((code, repeat.get('status'), repeat.get('analyzed'), repeat.get('calendar_writes')),
                             (0, 'ok', 0, 0), repeat)
            with patch('subprocess.check_output', side_effect=subprocess.TimeoutExpired('systemctl', 2)):
                code, missed = invoke('sync', '--scheduled')
            self.assertEqual((code, missed['status'], missed['calendar_writes']), (0, 'ok', 0))
            with (patch.dict(os.environ, {'TRIGGER_UNIT': 'librus-sync.timer'}),
                  patch('subprocess.check_output', side_effect=AssertionError('unexpected system manager read'))):
                code, primary = invoke('sync', '--scheduled')
            self.assertEqual((code, primary['status'], primary['calendar_writes']), (0, 'ok', 0))
            pause_code, paused = invoke('pause-writes')
            self.assertEqual((pause_code, paused['writes_paused']), (0, True), paused)
            with patch('subprocess.check_output', return_value=secondary_triggers('running', 'running')):
                code, paused_run = invoke('sync', '--scheduled')
            self.assertEqual((code, paused_run.get('status'), paused_run.get('calendar_writes')), (0, 'paused', 0), paused_run)
        self.assertEqual(self.source.collections, 5)
        self.assertEqual((len(self.openai), len(self.calendar.writes)), (1, 1))
        self.assertTrue(self.calendar.calls[boundary:])
        self.assertTrue(all(call[0] == 'GET' for call in self.calendar.calls[boundary:]))
        self.store.close()
        self.store = AppStore(config=instance.config)
        self.assert_owned_effect()
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM agenda_processed_sources').fetchone()[0], 1)
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM collection_gap_runs WHERE finished = 1').fetchone()[0], 5)
        self.assertFalse(self.store.status()['sync_requested_at'])
        self.assertEqual(dict(self.store.db.execute('SELECT run_id,trigger FROM activity_runs')),
                         {first['run_id']: 'timer', repeat['run_id']: 'manual',
                          missed['run_id']: 'unknown', primary['run_id']: 'timer', paused_run['run_id']: 'unknown'})
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM settings WHERE key LIKE 'responses_budget_total_v1:%'").fetchone()[0], 1)

    def test_accepted_timeout_reconciles_using_get_after_restart(self):
        self.timeout_after_insert = True
        first = self.run_worker()
        self.assertEqual((first['analyzed'], first['operations_unknown'], first['calendar_writes']), (1, 1, 0), first)
        self.assertEqual(self.store.db.execute('SELECT status FROM operations').fetchone()[0], 'unknown')
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM events').fetchone()[0], 0)
        self.store.close()
        self.store = AppStore(self.db_path, config=self.config)
        boundary = len(self.calendar.calls)
        second = self.run_worker()
        self.assertEqual((second['status'], second['analyzed'], second['calendar_writes']), ('ok', 0, 0), second)
        self.assertTrue(self.calendar.calls[boundary:])
        self.assertTrue(all(call[0] == 'GET' for call in self.calendar.calls[boundary:]))
        self.assertEqual((len(self.openai), len(self.calendar.writes), len(self.charges)), (1, 1, 1))
        self.assert_owned_effect()

    def test_reviewed_create_correction_keeps_exact_owner_and_no_second_create(self):
        from app.agenda_view import read_agenda

        note = 'Wejście od strony parku.'

        def insert_with_owner_edit(method, _path, _query, data):
            self.assertEqual(method, 'POST')
            eid = data['id']
            description = data['description'].replace('\nSynchronizacja rozpoczęta:', '\n' + note + '\nSynchronizacja rozpoczęta:')
            self.calendar.events[eid] = resource(eid, data, summary='Manual title', location='Room 12',
                                                  description=description)
            return 200, {'id': eid}
        self.calendar.on_write = insert_with_owner_edit
        first = self.run_worker()
        self.assertEqual((first['operations_review'], first['calendar_writes']), (1, 0), first)
        item, = self.store.list_proposals()
        eid, = self.calendar.events
        moved = self.due + timedelta(days=1)
        self.store.resolve_proposal(item['id'], 'approve', {'start': moved.isoformat(),
            'end': (moved + timedelta(days=1)).isoformat()}, current=self.now)
        op, = self.store.pending_operations()
        self.assertEqual(op['event_id'], eid)
        self.assertEqual(op['prior_marker'], op['marker'])
        self.assertEqual(op['prior_snapshot']['summary'], 'Manual title')
        self.assertIsInstance(op['reviewed_create'], dict)

        def patch_existing(method, _path, _query, data):
            self.assertEqual(method, 'PATCH')
            self.calendar.events[eid] = resource(eid, data)
            return 200, {'id': eid}

        self.calendar.on_write = patch_existing
        self.assertTrue(self.store.claim_operation(op['operation_id'], op))
        result = self.writer.execute(op)
        self.assertEqual((result['status'], result['event_id']), ('applied', eid), result)
        self.store.record_result(op['operation_id'], result, current=self.now)
        event, = self.store.list_events()
        self.assertEqual((event['snapshot']['summary'], event['snapshot']['location']), ('Manual title', 'Room 12'))
        self.assertEqual(event['snapshot']['start'], {'date': moved.isoformat()})
        self.assertEqual(event['snapshot']['description'].count(note), 1)
        view = read_agenda(self.store, at=self.now)
        case = view['by_action'][view['by_event'][eid]]
        self.assertIn(note, case['current']['description'])
        self.assertEqual([call[0] for call in self.calendar.writes], ['POST', 'PATCH'])

    def test_metadata_refresh_freezes_owned_preimage_and_edits_exact_target(self):
        from app.metadata_refresh import MetadataRefreshController
        self.assertEqual(self.run_worker()['calendar_writes'], 1)
        event, = self.store.list_events()
        eid = event['id']
        old = resource(eid, self.calendar.events[eid], summary='[Szkoła] Legacy example')
        self.calendar.events[eid] = old
        with self.store.db:
            self.store.db.execute('UPDATE events SET snapshot=?,fingerprint=? WHERE id=?',
                                  (json.dumps(old), event_fingerprint(old, owner_email=OWNER), eid))
        runtime = BoundRuntime(self.reader, self.writer)

        def patch_existing(method, _path, _query, data):
            self.assertEqual(method, 'PATCH')
            self.calendar.events[eid] = resource(eid, data)
            return 200, {'id': eid}

        self.calendar.on_write = patch_existing
        result = MetadataRefreshController(self.store, runtime).run([eid], apply=True, current=self.now)
        self.assertEqual((result['status'], result['calendar_writes']), ('applied', 1), result)
        journal, = self.store.db.execute('SELECT status,attempts,payload FROM metadata_refresh').fetchall()
        op = json.loads(journal['payload'])
        self.assertEqual((journal['status'], journal['attempts']), ('applied', 1))
        self.assertEqual(op['prior_fingerprint'], op['expected_fingerprint'])
        self.assertEqual(op['prior_snapshot']['id'], eid)
        self.assertEqual(self.calendar.events[eid]['summary'], '[Librus] Legacy example')
        self.assertEqual(MetadataRefreshController(self.store, runtime).run([eid], apply=True)['calendar_writes'], 0)

    def test_attempted_legacy_metadata_intent_reconciles_without_resending(self):
        from app.metadata_refresh import MetadataRefreshController
        self.assertEqual(self.run_worker()['calendar_writes'], 1)
        event, = self.store.list_events()
        eid = event['id']
        direct = MetadataRefreshController(self.store, BoundRuntime(self.reader, self.writer))
        old = direct._prepare(direct._event(eid), (self.now + timedelta(hours=1)).isoformat())
        staged = direct._persist_intent(eid, old)
        with self.store.db:
            self.store.db.execute("UPDATE metadata_refresh SET attempts=1,result='{}' WHERE id=?", (staged['id'],))
        result = direct.run([eid], apply=True, current=self.now)
        self.assertEqual((result['status'], result['calendar_writes'], result['events'][0]['status']), ('partial', 0, 'unknown'))
        self.assertEqual(len(self.calendar.writes), 1)
        self.calendar.events[eid] = resource(eid, old['event'])
        result = direct.run([eid], apply=True, current=self.now)
        self.assertEqual((result['status'], result['calendar_writes']), ('applied', 0))
        self.assertEqual(len(self.calendar.writes), 1)

    def test_compacted_owned_regular_update_hydrates_exact_preimage_then_conditional_patch(self):
        from unittest.mock import patch
        from app.data_admin import minimal_snapshot
        from test_core import proposal
        self.assertEqual(self.run_worker()['calendar_writes'], 1)
        event, = self.store.list_events()
        eid, marker = event['id'], event['marker']
        remote = resource(eid, self.calendar.events[eid], location='Keep room')
        remote['description'] = remote['description'].replace(
            '\nSynchronizacja rozpoczęta:', '\nZachowaj ten dopisek.\nSynchronizacja rozpoczęta:')
        self.assertIn('Zachowaj ten dopisek.', remote['description'])
        remote['reminders'] = {'useDefault': False, 'overrides': [{'method': 'popup', 'minutes': 15}]}
        compact = minimal_snapshot(remote, marker)
        compact.pop('reminders')  # An older projection can lack reminder settings.
        self.calendar.events[eid] = remote
        with self.store.db:
            self.store.db.execute('UPDATE events SET snapshot=?,fingerprint=? WHERE id=?',
                                  (json.dumps(compact), event_fingerprint(remote, owner_email=OWNER), eid))
        today = self.due + timedelta(days=1)
        item, = self.store.save_proposals('example-message-1', [proposal(kind='update', event_id=eid,
            start=today.isoformat(), title='Skorygowany termin', all_day=True, needs_review=True,
            source_quote=f'Klasa 1x przynosi papier do {self.due.isoformat()}.')], self.now)
        self.assertEqual(item['status'], 'review')
        self.store.resolve_proposal(item['id'], 'approve', current=self.now)
        self.assertEqual(self.store.get_proposal(item['id'])['status'], 'pending')

        def patch_existing(method, _path, _query, data):
            self.assertEqual(method, 'PATCH')
            self.calendar.events[eid] = resource(eid, data)
            return 200, {'id': eid}
        self.calendar.on_write = patch_existing
        # Independently validated local update above; no new model decision is needed
        # to exercise the ordinary worker queue, hydration, claim and direct wire.
        def unchanged(planner, *_args, **_kwargs):
            planner.calendar = planner.runtime.read_events({eid: remote})
            return {'status': 'unchanged', 'items': [], 'model_calls': 0}
        with patch('app.agenda.AgendaPlanner.run', autospec=True, side_effect=unchanged):
            run = SyncController(self.store, self.source, BoundRuntime(self.reader, self.writer)).run(current=self.now)
        self.assertEqual((run['status'], run['calendar_writes']), ('ok', 1), run)
        self.assertEqual(self.calendar.events[eid]['location'], 'Keep room')
        self.assertEqual(self.calendar.events[eid]['description'], remote['description'])
        self.assertEqual(self.calendar.events[eid]['reminders'], remote['reminders'])
        self.assertIn(marker, self.calendar.events[eid]['description'])
        self.assertEqual(self.calendar.events[eid]['start'], {'date': today.isoformat()})
        op, = self.store.db.execute("SELECT payload FROM operations WHERE json_extract(payload,'$.action')='update'").fetchall()
        self.assertEqual(json.loads(op['payload'])['prior_snapshot']['organizer']['self'], True)
        self.assertEqual([entry[0] for entry in self.calendar.writes], ['POST', 'PATCH'])
