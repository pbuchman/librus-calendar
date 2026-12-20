"""Private instance composition against fictional settings and ports."""
from pathlib import Path
import json
import os
import stat
import tempfile
import unittest
from unittest.mock import patch

from app.agenda_compact import CALENDAR_WIRE_VERSION
from app.config import AppConfig, ConfigurationError
from app.core import AppStore
from app.google_oauth import GoogleBinding
from app.instance import BoundRuntime, _planner, _sync_request, calendar_binding_digest, load_instance
from app.planner import PlannerIdentity, PlannerInput
from app.planner_projection import PlannerProjection, REDACTION_VERSION
from app.responses_planner import approved_fingerprint
from app.runtime_contract import RuntimeFailure, SCHEMAS
from test_responses_planner import valid_reply


def private_json(path, value):
    path.write_text(json.dumps(value))
    path.chmod(0o600)


def approved_profile(binding, *, wire_version=CALENDAR_WIRE_VERSION):
    key = bytes(32)
    projection = PlannerProjection(key)
    identity = PlannerIdentity('openai-responses', 'proj_example', 'gpt-6.1-sol', 'high', 'example-v1',
                               REDACTION_VERSION + '.' + projection.policy_fingerprint, wire_version)
    instructions = (SCHEMAS / 'agenda_plan.md').read_text(encoding='utf-8')
    schema = json.loads((SCHEMAS / 'agenda_plan.json').read_text(encoding='utf-8'))
    return {
        'provider': identity.provider, 'model': identity.model, 'project': identity.project, 'effort': identity.effort,
        'prompt_version': identity.prompt_version, 'api_key': 'synthetic-only', 'additional_redaction_terms': [],
        'projection_key': key.hex(), 'approved_fingerprint': approved_fingerprint(identity, instructions, schema),
        'calendar_binding_sha256': calendar_binding_digest(binding),
        'context_tokens': 400_000, 'max_output_tokens': 4096,
        'egress_class': 'approved-private-projection-v1', 'input_microusd_per_million': 1_000_000,
        'output_microusd_per_million': 1_000_000, 'day_limit_microusd': 1_000_000, 'month_limit_microusd': 2_000_000,
        'credit_ceiling_microusd': 3_000_000, 'credits_only': True, 'owner_data_and_retention_approved': True,
    }


def provider_financial_profile(binding):
    profile = approved_profile(binding)
    for key in ('input_microusd_per_million', 'output_microusd_per_million', 'day_limit_microusd',
                'month_limit_microusd', 'credit_ceiling_microusd', 'credits_only'):
        del profile[key]
    return profile | {'financial_policy': {'mode': 'provider-enforced-v1', 'funding_verified': True,
                                           'hard_limit_verified': True, 'credits_only': True}}


class InstanceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.config_path = self.root / 'config.json'
        self.env = {'LIBRUS_CONFIG_FILE': str(self.config_path)}
        self.owner = 'school-owner@example.invalid'
        self.calendar = 'secondary@example.invalid'
        self.host = 'panel.example.invalid:8446'
        self.doc = {'state_path': str(self.root / 'state.sqlite3'), 'allowed_hosts': [self.host],
                    'tailscale_owner': 'panel-owner@example.invalid'}
        private_json(self.config_path, self.doc)
        self.binding = GoogleBinding('example-sub', self.owner, self.calendar, 'a' * 32, 'owner', self.owner)

    def instance(self, **env):
        return load_instance(environ=self.env | env)

    def test_selects_private_directory_and_optionally_pins_owned_secondary_calendar(self):
        account = self.root / 'google-account.json'
        private_json(self.root / 'google-oauth.json', {
            'client_id': 'example-client', 'client_secret': 'synthetic-secret',
            'redirect_uri': 'https://' + self.host + '/integrations/google/callback',
        })
        with self.assertRaisesRegex(ConfigurationError, 'google_calendar_pin_required'):
            self.instance(LIBRUS_REQUIRE_CALENDAR_PIN='1')
        instance = self.instance()
        self.assertEqual((instance.mode, instance.directory, instance.allowed_calendar_id), ('production', self.root, None))
        store = AppStore(config=instance.config)
        self.addCleanup(store.close)
        with self.assertRaisesRegex(ConfigurationError, 'google_account_required'):
            instance.google(store)
        private_json(account, {'expected_account_email': self.owner})
        self.assertIsNone(self.instance().google(store).settings.allowed_calendar_id)
        private_json(account, {'expected_account_email': self.owner, 'allowed_calendar_id': self.calendar})
        pinned = self.instance(LIBRUS_REQUIRE_CALENDAR_PIN='1')
        oauth = pinned.google(store)
        self.assertEqual((oauth.settings.expected_account_email, oauth.settings.allowed_calendar_id),
                         (self.owner, self.calendar))
        private_json(account, {'expected_account_email': self.owner, 'allowed_calendar_id': 'other-calendar'})
        with self.assertRaisesRegex(RuntimeError, 'google_account_profile_changed'):
            oauth.read_binding()
        for value in ('primary', self.owner.upper(), '', None):
            with self.subTest(value=value), self.assertRaisesRegex(ConfigurationError, 'google_calendar_pin_invalid'):
                private_json(account, {'expected_account_email': self.owner, 'allowed_calendar_id': value})
                self.instance()
        with self.assertRaisesRegex(ConfigurationError, 'invalid_instance_mode'):
            self.instance(LIBRUS_INSTANCE='legacy-other-mode')

    def test_legacy_config_validates_predecessor_and_keeps_unpinned_calendar(self):
        private_json(self.config_path, self.doc | {'calendar_id': self.calendar, 'calendar_owner': self.owner})
        pointer = self.root / 'google-predecessor.json'
        private_json(pointer, {'calendar_id': self.calendar, 'calendar_owner': self.owner, 'verified_sub': self.binding.sub})
        instance = self.instance()
        self.assertIsNone(instance.allowed_calendar_id)
        self.assertEqual(instance.predecessor_sub, self.binding.sub)
        with self.assertRaisesRegex(ConfigurationError, 'google_predecessor_unverified'):
            private_json(pointer, {'calendar_id': 'unrelated', 'calendar_owner': self.owner, 'verified_sub': self.binding.sub})
            self.instance()

    def test_approval_profile_denies_unpinned_terms_binding_model_and_budget(self):
        instance = self.instance()
        store = AppStore(config=instance.config)
        self.addCleanup(store.close)
        profile = approved_profile(self.binding)
        path = self.root / 'responses.json'
        projection = PlannerProjection(bytes(32))
        identity = PlannerIdentity(profile['provider'], profile['project'], profile['model'], profile['effort'],
                                   profile['prompt_version'], REDACTION_VERSION + '.' + projection.policy_fingerprint,
                                   CALENDAR_WIRE_VERSION)
        policy = (SCHEMAS / 'agenda_plan.md').read_text(encoding='utf-8')
        previous_shape = json.loads((SCHEMAS / 'agenda_plan.json').read_text(encoding='utf-8'))
        previous_shape['properties']['snapshot_hash'] = {'type': 'string', 'minLength': 64, 'maxLength': 64}
        previous_shape['required'].append('snapshot_hash')
        wrong_schema_pin = approved_fingerprint(identity, policy, previous_shape)
        for change, code in (
                ({'approved_fingerprint': wrong_schema_pin}, 'planner_egress_unapproved'),
                ({'additional_redaction_terms': ['new term']}, 'planner_egress_unapproved'),
                ({'calendar_binding_sha256': 'c' * 64}, 'planner_egress_unapproved'),
                ({'project': 'proj_other'}, 'planner_egress_unapproved'),
                ({'credits_only': False}, 'planner_egress_unapproved'),
                ({'owner_data_and_retention_approved': False}, 'planner_egress_unapproved'),
                ({'model': 'different-model'}, 'planner_configuration_required'),
                ({'effort': 'low'}, 'planner_configuration_required'),
                ({'credit_ceiling_microusd': 1}, 'planner_budget_configuration_required')):
            with self.subTest(code=code, fields=tuple(change)), self.assertRaisesRegex(ConfigurationError, code):
                private_json(path, profile | change)
                _planner(instance, store, self.binding)

    def test_planner_requires_fresh_approval_for_compact_wire(self):
        instance = self.instance()
        store = AppStore(config=instance.config)
        self.addCleanup(store.close)
        path = self.root / 'responses.json'
        private_json(path, approved_profile(self.binding, wire_version='agenda-wire-v1'))
        with self.assertRaisesRegex(ConfigurationError, '^planner_egress_unapproved$'):
            _planner(instance, store, self.binding)
        private_json(path, approved_profile(self.binding))
        planner, _ = _planner(instance, store, self.binding)
        planner.check_admission()

    def test_increased_credits_only_profile_preserves_budget_guards(self):
        instance = self.instance()
        store = AppStore(config=instance.config)
        self.addCleanup(store.close)
        path = self.root / 'responses.json'
        profile = approved_profile(self.binding) | {
            'day_limit_microusd': 20_000_000, 'month_limit_microusd': 40_000_000,
            'credit_ceiling_microusd': 40_000_000,
        }
        private_json(path, profile)
        planner, _ = _planner(instance, store, self.binding)
        planner.check_admission()
        planner._reserve(20_000_000)
        with self.assertRaisesRegex(RuntimeFailure, '^planner_budget_exhausted$'):
            planner._reserve(1)
        for change in (
                {'day_limit_microusd': 20_000_001},
                {'month_limit_microusd': 40_000_001},
                {'credit_ceiling_microusd': 40_000_001},
                {'month_limit_microusd': 19_999_999}):
            with self.subTest(change=change):
                private_json(path, profile | change)
                with self.assertRaisesRegex(ConfigurationError, '^planner_budget_configuration_required$'):
                    _planner(instance, store, self.binding)
        private_json(path, profile | {'credits_only': False})
        with self.assertRaisesRegex(ConfigurationError, '^planner_egress_unapproved$'):
            _planner(instance, store, self.binding)

    def test_profile_changes_invalidate_live_authorization_and_keep_project_budget(self):
        instance = self.instance()
        store = AppStore(config=instance.config)
        self.addCleanup(store.close)
        path = self.root / 'responses.json'
        profile = approved_profile(self.binding) | {'day_limit_microusd': 100, 'month_limit_microusd': 100,
                                                    'credit_ceiling_microusd': 100}
        private_json(path, profile)
        planner, _ = _planner(instance, store, self.binding)
        planner.check_admission()
        planner._reserve(60)
        private_json(path, profile | {'api_key': 'fixture-rotated-key'})
        with self.assertRaisesRegex(RuntimeFailure, 'planner_egress_unapproved'):
            planner.check_admission()
        rotated, _ = _planner(instance, store, self.binding)
        self.assertEqual(rotated.activation_key, planner.activation_key)
        with self.assertRaisesRegex(RuntimeFailure, 'planner_budget_exhausted'):
            rotated._reserve(41)
        rotated._reserve(40)

    def test_provider_financial_policy_preserves_ledger_and_production_boundaries(self):
        instance = self.instance()
        store = AppStore(config=instance.config)
        self.addCleanup(store.close)
        path = self.root / 'responses.json'
        legacy = approved_profile(self.binding) | {'day_limit_microusd': 100, 'month_limit_microusd': 100,
                                                   'credit_ceiling_microusd': 100}
        private_json(path, legacy)
        original, _ = _planner(instance, store, self.binding)
        original._reserve(100)
        ledger_sql = "SELECT key,value FROM settings WHERE key LIKE 'responses_budget_%' ORDER BY key"
        ledger = [tuple(row) for row in store.db.execute(ledger_sql)]
        self.assertEqual(len(ledger), 2)

        profile = provider_financial_profile(self.binding)
        private_json(path, profile)
        planner, _ = _planner(instance, store, self.binding)
        self.assertNotEqual(planner.activation_key, original.activation_key)
        with self.assertRaisesRegex(RuntimeFailure, '^planner_egress_unapproved$'):
            original.check_admission()
        request = PlannerInput('Fictional school snapshot.',
                               (SCHEMAS / 'agenda_plan.md').read_text(encoding='utf-8'),
                               json.loads((SCHEMAS / 'agenda_plan.json').read_text(encoding='utf-8')))
        reply = valid_reply(profile['model'])
        planner._post = lambda *_: (200, json.dumps(reply).encode())
        result = planner.plan(request)
        self.assertEqual((result.plan['items'], result.input_tokens, result.output_tokens), ([], 100, 25))
        with self.assertRaisesRegex(RuntimeFailure, '^planner_egress_unapproved$'):
            planner.plan_recorded(request, lambda *_: None)
        with self.assertRaisesRegex(RuntimeFailure, '^planner_egress_unapproved$'):
            planner.recover_response(request, json.dumps(reply).encode(), 0)
        reply['usage']['input_tokens'] = 300_000
        with self.assertRaisesRegex(RuntimeFailure, '^planner_usage_outside_reservation$'):
            planner.plan(request)
        planner._post = lambda *_: (429, b'{"error":{"code":"billing_hard_limit_reached","message":"private"}}')
        with self.assertRaisesRegex(RuntimeFailure, '^planner_billing_hard_limit_reached$'):
            planner.plan(request)
        self.assertEqual([tuple(row) for row in store.db.execute(ledger_sql)], ledger)
        private_json(path, legacy)
        with self.assertRaisesRegex(RuntimeFailure, '^planner_egress_unapproved$'):
            planner.check_admission()
        restored, _ = _planner(instance, store, self.binding)
        self.assertEqual(restored.activation_key, original.activation_key)
        with self.assertRaisesRegex(RuntimeFailure, '^planner_budget_exhausted$'):
            restored.plan(request)

    def test_provider_financial_policy_requires_explicit_verified_funding_and_hard_limit(self):
        instance = self.instance()
        store = AppStore(config=instance.config)
        self.addCleanup(store.close)
        profile = provider_financial_profile(self.binding)
        policy = profile['financial_policy']
        path = self.root / 'responses.json'
        for invalid in (None, {}, policy | {'mode': 'automatic'}, policy | {'funding_verified': 1},
                        policy | {'hard_limit_verified': False}, policy | {'credits_only': False},
                        {k: v for k, v in policy.items() if k != 'funding_verified'}):
            with self.subTest(policy=invalid):
                private_json(path, profile | {'financial_policy': invalid})
                with self.assertRaisesRegex(ConfigurationError, '^planner_budget_configuration_required$'):
                    _planner(instance, store, self.binding)
        private_json(path, profile | {'day_limit_microusd': 1_000_000})
        with self.assertRaisesRegex(ConfigurationError, '^planner_configuration_required$'):
            _planner(instance, store, self.binding)

    def test_manual_sync_request_triggers_local_service_or_touches_private_request(self):
        sock = self.root / 'web.sock'
        marker = self.root / 'sync.request'
        with patch('subprocess.run') as unit:
            _sync_request(None, None)()
            self.assertEqual(unit.call_args.args[0], ['systemctl', '--user', 'start', '--no-block', 'librus-sync.service'])
            callback = _sync_request(str(sock), str(marker))
            callback()
            self.assertEqual(stat.S_IMODE(marker.stat().st_mode), 0o600)
            os.utime(marker, (1, 1))
            callback()
            self.assertGreater(marker.stat().st_mtime, 1)
            unit.assert_called_once()
        victim = self.root / 'untouched.json'
        private_json(victim, {})
        marker.unlink()
        marker.symlink_to(victim)
        with self.assertRaises(OSError):
            callback()
        self.assertEqual(json.loads(victim.read_text()), {})
        with self.assertRaisesRegex(ConfigurationError, 'sync_request_path_invalid'):
            _sync_request(str(sock), str(self.root.parent / 'sync.request'))

    def test_direct_calendar_probe_uses_technical_history_without_cli_or_tool_metadata(self):
        class Probe:
            failure = False

            def probe(self):
                if self.failure:
                    raise RuntimeFailure('calendar_permission_denied')
                return {'calendar_id': 'example-calendar', 'access_role': 'owner'}

        store = AppStore(self.root / 'probe.sqlite3', config=AppConfig())
        self.addCleanup(store.close)
        reader = Probe()
        bound = BoundRuntime(reader)
        run_id = store.start_sync_run()
        bound.probe_attempt_sink = lambda item: store.record_probe_attempt(run_id, item)
        self.assertEqual(bound.probe()['access_role'], 'owner')
        row = store.db.execute('SELECT model,result,cli_version,completed_count FROM calendar_probe_attempts').fetchone()
        self.assertEqual(tuple(row), ('google-calendar-rest', 'ok', None, None))
        run_id = store.start_sync_run()
        reader.failure = True
        with self.assertRaisesRegex(RuntimeFailure, 'calendar_permission_denied'):
            bound.probe()
        row = store.db.execute('SELECT result,safe_code FROM calendar_probe_attempts WHERE sync_run_id=?', (run_id,)).fetchone()
        self.assertEqual(tuple(row), ('failed', 'calendar_permission_denied'))
