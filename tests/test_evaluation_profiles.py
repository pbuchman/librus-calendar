"""Financial accounting, admission and exact requests without network access."""
from dataclasses import replace
from decimal import Decimal
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.config import ConfigurationError
from app.core import AppStore
from app.google_oauth import GoogleBinding
from app.instance import load_instance, _planner, FINANCIAL, build_runtime
from app.evaluation_profiles import resolve_profile, estimate, usage_cost, Rates, choose_candidate
from app.planner import PlannerInput
from app.runtime_contract import RuntimeFailure, SCHEMAS
from test_instance import approved_profile, private_json
from test_responses_planner import valid_reply


class ProfileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        at_home = patch('pathlib.Path.home', return_value=home)
        at_home.start()
        self.addCleanup(at_home.stop)
        self.directory = home / '.config/librus-calendar-dev'
        self.directory.mkdir(mode=0o700, parents=True)
        self.binding = GoogleBinding('synthetic', 'local@example.invalid', 'test@example.invalid',
                                     'b'*32, 'owner', 'local@example.invalid')
        self.path = self.directory / 'responses.json'
        self.profile = approved_profile(self.binding)
        private_json(self.path, self.profile)
        private_json(self.directory / 'google-account.json',
                     dict(expected_account_email=self.binding.owner_email, allowed_calendar_id=self.binding.calendar_id))
        private_json(self.directory / 'config.json',
                     dict(state_path=str(home / 'live/state.sqlite3'), allowed_hosts=['demo.invalid:8446'],
                          tailscale_owner='test@example.invalid'))
        self.instance = load_instance(self.directory / 'config.json', environ={'LIBRUS_REQUIRE_CALENDAR_PIN':'1'})
        self.store = AppStore(config=self.instance.config)
        self.addCleanup(self.store.close)
        self.req = PlannerInput('Fikcyjne wejście', (SCHEMAS / 'agenda_plan.md').read_text(),
                                json.loads((SCHEMAS / 'agenda_plan.json').read_text()))

    def test_e10_dev_no_reservations_empty_old_or_missing_fields_but_prod_denies(self):
        self.assertTrue(self.instance.is_dev)
        actual = []
        def post(_url, body, _headers, _timeout):
            actual.append(body)
            return 200, json.dumps(valid_reply('gpt-6.1-sol')).encode()
        with patch('app.instance.SQLiteBudget', side_effect=AssertionError('no DEV reservations')):
            for profile in (self.profile, {**self.profile, 'day_limit_microusd': None,
                                          'credit_ceiling_microusd': 0, 'credits_only': False},
                            {k: v for k,v in self.profile.items() if k not in FINANCIAL}):
                private_json(self.path, profile)
                planner, _ = _planner(self.instance, self.store, self.binding)
                planner._post = post
                self.assertIsNone(planner._reserve)
                answer = planner.plan(self.req)
                self.assertEqual(answer.request_hash, planner.wire_hash(self.req))
                self.assertEqual(planner.last_usage['output_tokens'], 25)
        self.assertEqual(len(set(actual)), 1)
        self.assertEqual(len(actual), 3)
        ordinary = replace(self.instance, require_calendar_pin=False)
        self.assertFalse(ordinary.is_dev)
        with self.assertRaises(ConfigurationError):
            _planner(ordinary, self.store, self.binding)

    def test_e10_real_exhausted_ledger_is_ignored_on_dev_and_retained_unmodified(self):
        from app.core import digest
        from app.responses_planner import SQLiteBudget
        budget = SQLiteBudget(self.store.db, day_limit=1000000, month_limit=2000000,
                              total_limit=3000000,budget_scope=digest(['openai-project',self.profile['project']]))
        budget.reserve(1000000)
        def rows():
            return [tuple(x) for x in self.store.db.execute(
                "SELECT key,value FROM settings WHERE key LIKE 'responses_budget%' ORDER BY key")]
        old=rows()
        self.assertEqual(len(old),2)
        with self.assertRaisesRegex(RuntimeFailure,'budget_exhausted'):
            budget.reserve(1)
        dev, _ = _planner(self.instance, self.store, self.binding)
        with patch.object(dev,'_post',return_value=(200,json.dumps(valid_reply(dev.identity.model)).encode())) as post:
            self.assertEqual(dev.plan(self.req).input_tokens,100)
            post.assert_called_once()
        self.assertEqual(old,rows())
        ordinary, _ = _planner(replace(self.instance,require_calendar_pin=False), self.store, self.binding)
        with patch.object(ordinary,'_post',side_effect=AssertionError('PROD remains guarded')):
            with self.assertRaisesRegex(RuntimeFailure,'budget_exhausted'):
                ordinary.plan(self.req)
        self.assertEqual(old,rows())

    def test_e10_deployment_alone_does_not_invalidate_ordinary_dev_baseline(self):
        from app.instance import _planner_activation_key
        planner, _ = _planner(self.instance, self.store, self.binding)
        self.assertEqual(planner.activation_key, _planner_activation_key(self.profile, planner._approved))
        self.assertIsNone(planner._rates)
        self.assertIsNone(planner._reserve)

    def test_e11_paid_incomplete_answer_still_counts_once_without_replaying(self):
        from datetime import datetime, timezone
        from app.evaluation_replay import JournalPlanner
        from app.evaluation_series import _variant
        from app.evaluation_state import Workspace, create_run
        adapter, _ = _planner(self.instance, self.store, self.binding)
        adapter.profile = resolve_profile('A')
        workspace = Workspace(self.directory.parent.parent / 'evaluation', self.store.path)
        run = create_run(workspace, dict(dataset_id='b'*64,start='2030-01-01',end='2030-02-01'), 'A')
        guarded = JournalPlanner(run, adapter, 'A')
        guarded.instant = datetime(2030, 1, 1, tzinfo=timezone.utc)
        reply = valid_reply('gpt-6.1-sol')
        reply['usage']['input_tokens_details'] = {'cached_tokens': 10, 'cache_write_tokens': 0}
        reply['status'] = 'incomplete'
        with run.owner(), patch.object(adapter, '_post', return_value=(200,json.dumps(reply).encode())) as post:
            for _ in range(2):
                with self.assertRaisesRegex(RuntimeFailure,'incomplete'):
                    guarded.plan(self.req)
            self.assertEqual(post.call_count,1)
            totals = _variant(run,24)
            self.assertEqual((totals['calls'],totals['unknown_calls'],totals['input_tokens'],
                              totals['cached_tokens'],totals['output_tokens']), (1,0,100,10,25))
            self.assertEqual(Decimal(totals['usd']),Decimal('0.000431'))
            self.assertIsNone(totals['confirmed_charge'])
            self.assertEqual(totals['returned_models'],[adapter.identity.model])
            with run.transaction(readonly=True) as db:
                r = db.execute("SELECT state,result FROM steps WHERE kind='model'").fetchone()
                self.assertEqual(r['state'],'rejected')
                self.assertNotIn('raw',json.loads(r['result']))

    def test_e10_dev_consent_and_project_stay_pinned_before_and_after_post(self):
        for changed in ({'model': 'gpt-6-luna'}, {'effort': 'low'}, {'project': 'proj_other'},
                        {'egress_class': ''}, {'owner_data_and_retention_approved': False},
                        {'approved_fingerprint': 'd' * 64}, {'calendar_binding_sha256': 'c' * 64}):
            private_json(self.path, self.profile | changed)
            with self.assertRaises(ConfigurationError):
                _planner(self.instance, self.store, self.binding)
        private_json(self.path, self.profile)
        adapter, _ = _planner(self.instance, self.store, self.binding)
        def revoke(*args):
            private_json(self.path, self.profile | {'owner_data_and_retention_approved': False})
            return 200, json.dumps(valid_reply('gpt-6.1-sol')).encode()
        adapter._post = revoke
        with self.assertRaisesRegex(RuntimeFailure, 'egress_unapproved'):
            adapter.plan(self.req)
        with patch.object(adapter, '_post', side_effect=AssertionError('revoked')):
            with self.assertRaisesRegex(RuntimeFailure, 'egress_unapproved'):
                adapter.plan(self.req)
        with self.assertRaisesRegex(ConfigurationError, 'simulation'):
            build_runtime(self.instance, type('Simulation', (), {'simulation': 'fixture'})())

    def test_e10_candidates_are_explicit_and_cheapest_supported_approved_wins(self):
        a,b = resolve_profile('A'), resolve_profile('B')
        self.assertEqual((a.model,b.model,a.effort,b.effort), ('gpt-6.1-sol','gpt-6.1-sol','high','high'))
        self.assertNotEqual(a.wire, b.wire)
        with self.assertRaises(ValueError):
            resolve_profile('C')
        for bad in ('A1','openrouter','gpt-5-nano'):
            with self.assertRaises(ValueError):
                resolve_profile(bad)
        c = choose_candidate(['gpt-6.1-terra', 'gpt-6-luna'], [(1600, 100), (1300, 200)])
        self.assertEqual((c.model, c.effort), ('gpt-6-luna','high'))
        with self.assertRaises(ValueError):
            choose_candidate([], [(1, 1)])
        with self.assertRaises(ValueError):
            choose_candidate(['unsupported'], [(1, 1)])
        trial = estimate(dict(versions=[dict(visible_at='2030-01-01T10:00:00+00:00',
                                            source={'text': 'próba'})]), [a,b,c])
        self.assertGreater(trial['high'],trial['low'])
        self.assertEqual(set(trial['profiles']), {'A','B','C'})
        self.assertIsNone(trial['covered_by_credits'])

    def test_e11_cache_is_included_reasoning_not_added_and_unknown_not_zero(self):
        rates = Rates('2', '1', '10')
        usage = dict(input_tokens=1000, output_tokens=100, input_tokens_details=dict(cached_tokens=200),
                     output_tokens_details=dict(reasoning_tokens=30))
        self.assertEqual(usage_cost(usage,rates),Decimal('0.0028'))
        self.assertIsNone(usage_cost(None, rates))
        self.assertIsNone(usage_cost({'input_tokens':100}, rates))
        with self.assertRaises(ValueError):
            usage_cost(dict(usage,input_tokens=100), rates)
        with self.assertRaises(ValueError):
            usage_cost(dict(usage,output_tokens=29), rates)
        rates = resolve_profile('A').rates
        self.assertIsNone(usage_cost(usage, rates))
        usage['input_tokens_details']['cache_write_tokens'] = 300
        self.assertEqual(usage_cost(usage, rates), Decimal('0.00277'))
        usage['input_tokens'] = 300000
        self.assertEqual(usage_cost(usage, rates), Decimal('1.20104'))

    def test_e11_experiment_does_not_retry_and_classifies_provider_denials(self):
        adapter, _ = _planner(self.instance, self.store, self.binding)
        for response, code in ((TimeoutError(), 'timeout'), ((429, b''), 'http_429'),
                               ((429,b'{"error":{"code":"insufficient_quota"}}'), 'insufficient_quota'),
                               ((429,b'{"error":{"code":"rate_limit_exceeded"}}'), 'rate_limit_exceeded')):
            with patch.object(adapter, '_post') as mock:
                if isinstance(response, Exception):
                    mock.side_effect=response
                else:
                    mock.return_value=response
                with self.assertRaisesRegex(RuntimeFailure, code):
                    adapter.plan_recorded(self.req, lambda *_:None)
                self.assertEqual(mock.call_count, 1)

    def test_e11_interruption_after_http_before_decode_reuses_the_saved_response(self):
        from datetime import datetime, timezone
        from app.evaluation_replay import JournalPlanner
        from app.evaluation_state import Workspace, create_run
        adapter, projection = _planner(self.instance, self.store, self.binding)
        adapter.projection = projection
        workspace = Workspace(self.directory.parent.parent / 'evaluation', self.store.path)
        run = create_run(workspace, dict(dataset_id='b'*64,start='2030-01-01',end='2030-02-01'), 'A')
        guarded = JournalPlanner(run, adapter, 'A')
        guarded.instant = datetime(2030, 1, 1, tzinfo=timezone.utc)
        reply = valid_reply('gpt-6.1-sol')
        reply['usage']['input_tokens_details'] = {'cached_tokens': 10, 'cache_write_tokens': 0}
        with run.owner(), patch.object(adapter, '_post', return_value=(200,json.dumps(reply).encode())) as post:
            with patch.object(adapter, '_decode', side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    guarded.plan(self.req)
            self.assertEqual(guarded.plan(self.req).input_tokens,100)
            self.assertEqual(post.call_count,1)
            with run.transaction(readonly=True) as db:
                row = db.execute("SELECT * FROM steps WHERE kind='model'").fetchone()
                self.assertEqual(row['state'], 'received')
                receipt = json.loads(row['result'])
                self.assertEqual(receipt['usage']['input_tokens_details']['cached_tokens'], 10)
                self.assertTrue(receipt['reused'])
                self.assertNotIn('synthetic-only', row['result'])

    def test_e09_all_profiles_rehearsed_through_exact_adapter_without_transport(self):
        from datetime import datetime, timedelta, timezone
        from dataclasses import asdict
        from app.core import digest
        from app.evaluation_profiles import EVIDENCE, experiment_pin, experiment_planner, estimate_identity
        from app.evaluation_history import Archive
        from app.evaluation_series import launch, run_series
        from app.evaluation_report import private_report
        from app.evaluation_state import Workspace
        from app.google_binding import SETTING
        from app.instance import calendar_binding_digest
        from test_evaluation_history import source, LEARNER
        from test_evaluation_replay import START, wire_plan
        from test_agenda import item
        self.store.set_setting(SETTING, json.dumps(asdict(self.binding)))
        self.store.set_setting('calendar_binding', self.binding.calendar_id)
        self.store.set_setting('calendar_owner_binding', self.binding.owner_email)
        workspace = Workspace(self.directory.parent.parent / 'evaluation', self.store.path)
        archive = Archive(workspace, learner=LEARNER)
        school = source(original_proven=False, published_at=START.isoformat(),
                        text='Zadanie terminowe. Dowód: person@example.invalid')
        archive.capture_version(school, START + timedelta(minutes=5))
        manifest = archive.freeze(START, START + timedelta(days=1))
        base, _ = _planner(self.instance, self.store, self.binding)
        profiles = [resolve_profile('A'),resolve_profile('B'),resolve_profile('C',approved_model='gpt-6-luna')]
        proof = dict(series_id='c'*32,dataset=manifest['dataset_id'],binding=calendar_binding_digest(self.binding),
                     profiles={p.name:experiment_pin(base,p)[1] for p in profiles},
                     evidence={k:digest(['fictional',k]) for k in EVIDENCE},
                     valid_until=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat(),
                     estimate_id=estimate_identity(manifest,profiles,base,self.binding))
        private_json(self.directory/'evaluation-approval.json',proof)
        from app.evaluation_cli import _approved
        sid, pinned = _approved(self.instance,self.binding,manifest,['A','B','C'])
        self.assertEqual(sid, proof['series_id'])
        private_json(self.directory/'evaluation-approval.json', proof | {'estimate_id':digest('unreviewed')})
        with self.assertRaisesRegex(RuntimeFailure,'unapproved'):
            pinned['B'].check_admission()
        private_json(self.directory/'evaluation-approval.json',proof)
        calls=[]
        def engine(name):
            adapter = pinned[name]
            def post(url,body,headers,timeout):
                envelope=json.loads(body)
                self.assertEqual(envelope['tools'],[])
                self.assertFalse(envelope['store'])
                self.assertNotIn('person@example.invalid',envelope['input'])
                self.assertNotIn('fixture-announcement',envelope['input'])
                wire=json.loads(envelope['input'].rsplit('\n',1)[1])
                view = wire if name=='A' else wire['data']
                self.assertEqual(len(view['sources']),1)
                self.assertEqual(len(view['sources'][0]['id'])==64,name=='A')
                output=valid_reply(envelope['model'])
                output['usage']['input_tokens_details']={'cached_tokens':0,'cache_write_tokens':0}
                output['output'][1]['content'][0]['text']=json.dumps(wire_plan(view,[item(view)]))
                calls.append(name)
                return 200,json.dumps(output).encode()
            adapter._post=post
            return adapter
        with patch('socket.socket.connect',side_effect=AssertionError('no external calls')):
            launch(workspace,manifest,['A','B','C'],proof['series_id'],spawn=lambda *_:None)
            run_series(workspace,proof['series_id'],engine)
            report=private_report(workspace,proof['series_id'])
        self.assertEqual(calls,['A','B','C'])
        self.assertEqual(len(report['cases']),1)
        self.assertEqual(set(report['cases'][0]['profiles']),set(calls))
        self.assertEqual(len(report['cases'][0]['sources']),1)
        for variant in report['results'].values():
            self.assertEqual((variant['ticks'],variant['calls'],variant['same_state_count']),(24,1,1))
            self.assertEqual(variant['events'][0]['changes'][0]['action'],'create')
            self.assertNotIn('~',str(variant['events']))

    def test_e10_bound_experiment_rechecks_dataset_profile_and_delivery_evidence(self):
        from app.evaluation_profiles import experiment_pin, experiment_planner
        from app.core import digest
        from datetime import datetime, timedelta, timezone
        from app.instance import calendar_binding_digest
        base, _ = _planner(self.instance, self.store, self.binding)
        from dataclasses import asdict
        from app.google_binding import SETTING
        self.store.set_setting(SETTING, json.dumps(asdict(self.binding)))
        self.store.set_setting('calendar_binding', self.binding.calendar_id)
        self.store.set_setting('calendar_owner_binding', self.binding.owner_email)
        d = digest('fixture')
        proof = self.directory / 'evaluation-approval.json'
        profile = resolve_profile('B')
        identity, pin = experiment_pin(base, profile)
        self.assertNotEqual(base.identity.input_version, identity.input_version)
        def planner():
            return experiment_planner(self.instance, self.binding, profile, d)
        with self.assertRaises((ConfigurationError, RuntimeFailure)):
            planner()
        checks = ('project_access', 'provider_enforcement', 'funding', 'estimate_delivery', 'owner_approval')
        record = dict(dataset=d, binding=calendar_binding_digest(self.binding),
                      profiles={'B': pin}, estimate_id=digest('fictional-estimate'),
                      valid_until=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat(),
                      evidence={code:digest(['fictional',code]) for code in checks}, series_id='a'*32)
        private_json(proof, record)
        adapter = planner()
        adapter.check_admission()
        for change in ({'estimate_id':None}, {'dataset': digest('other')},{'profiles': {'A':pin}}, {'evidence':{}},
                       {'binding':digest('wrong-calendar')}, {'valid_until':'2020-03-01T00:00:00+00:00'}):
            private_json(proof, record | change)
            with self.assertRaises((RuntimeFailure, ConfigurationError)):
                planner()
            with self.assertRaisesRegex(RuntimeFailure,'unapproved'):
                adapter.check_admission()
        with self.assertRaises(ValueError):
            experiment_pin(base, replace(profile, model='unknown'))

    def test_e10_known_denials_are_distinct_safe_and_never_resent(self):
        from datetime import datetime, timedelta, timezone
        from app.evaluation_replay import JournalPlanner
        from app.evaluation_state import Workspace, create_run
        from app.panel import EVAL_WORDS
        from app.responses_planner import provider_error_code
        adapter, _ = _planner(self.instance, self.store, self.binding)
        workspace = Workspace(self.directory.parent.parent / 'evaluation', self.store.path)
        run = create_run(workspace, dict(dataset_id='a'*64, start='2030-01-01', end='2030-01-02'), 'A')
        guarded = JournalPlanner(run, adapter, 'A')
        cases = ('credit_balance_exhausted', 'organization_usage_limit_exceeded',
                 'organization_spend_limit_exceeded', 'project_spend_limit_exceeded',
                 'api_key_spend_limit_exceeded')
        labels = set()
        with run.owner():
            for i, code in enumerate(cases):
                guarded.instant = datetime(2030, 1, 1, tzinfo=timezone.utc) + timedelta(hours=i)
                raw = json.dumps(dict(error=dict(type='insufficient_quota', code=code,
                                                 message='MUST_NOT_COPY'))).encode()
                with self.subTest(code=code), patch.object(adapter, '_post', return_value=(429, raw)) as post:
                    for _ in range(2):
                        with self.assertRaises(RuntimeFailure) as failure:
                            guarded.plan(self.req)
                        self.assertEqual(failure.exception.code, 'planner_' + code)
                    self.assertEqual(post.call_count, 1)
                    labels.add(EVAL_WORDS[failure.exception.code])
            with run.transaction(readonly=True) as db:
                rows = db.execute("SELECT state,result FROM steps WHERE kind='model'").fetchall()
                self.assertEqual(len(rows), len(cases))
                for row in rows:
                    self.assertEqual(row['state'], 'rejected')
                    self.assertIsNone(json.loads(row['result'])['usage'])
                    self.assertNotIn('MUST_NOT_COPY', row['result'])
        self.assertEqual(len(labels), len(cases))
        for raw in (b'{"error":{"code":"unknown_sensitive"}}',
                    b'{"error":{"code":"credit_balance_exhausted","code":"credit_balance_exhausted"}}',
                    b'{"error":{"code":"credit_balance_exhausted"}}' + b' '*8192,
                    b'{"error":{"code":["credit_balance_exhausted"]}}'):
            self.assertEqual(provider_error_code(429, raw), 'planner_http_429')

    def test_e10_ordinary_dev_keeps_only_the_closed_denial_code_in_failure_metadata(self):
        from app.agenda import AgendaPlanner
        from test_evaluation_history import LEARNER, source, END
        adapter, projection = _planner(self.instance, self.store, self.binding)
        self.store.ingest_sources(dict(learner=LEARNER, sources=[source()], complete_kinds=[]), END)
        engine = AgendaPlanner(self.store, object(), provider=adapter, projection=projection)
        raw = b'{"error":{"code":"project_spend_limit_exceeded","message":"MUST_NOT_COPY"}}'
        with patch('app.agenda.read_calendar', return_value={}), patch.object(adapter, '_post',
                   return_value=(429,raw)) as post, self.assertRaises(RuntimeFailure) as failure:
            engine.run(END)
        self.assertEqual(post.call_count, 1)
        self.assertEqual(failure.exception.code, 'planner_project_spend_limit_exceeded')
        row = self.store.latest_agenda_plan()
        self.assertEqual(row['metadata'], {'provider_denial':failure.exception.code})
        self.assertNotIn('MUST_NOT_COPY',str(row))

    def test_e10_do_not_classify_truncated_body_or_read_denial_content_on_production(self):
        from app.responses_planner import post_responses, RESPONSES_ENDPOINT
        code = b'{"error":{"code":"credit_balance_exhausted"}}'
        details = b'{"error":{"code":"credit_balance_exhausted","message":"MUST_NOT_COPY"}}'
        prefix = code.ljust(4096, b' ')
        for dev, blocks, expected in ((True, [details], code),
                                      (True, [prefix, b' '*4096, b'junk'], b''),
                                      (False, [details], b'')):
            with self.subTest(dev=dev, blocks=len(blocks)), patch('app.responses_planner.requests.Session') as factory:
                session = factory.return_value.__enter__.return_value
                response = session.post.return_value.__enter__.return_value
                response.status_code = 429
                response.iter_content.return_value = iter(blocks)
                self.assertEqual(post_responses(RESPONSES_ENDPOINT, b'{}', {}, 10, classify=dev), (429, expected))
                self.assertEqual(session.post.call_count, 1)
                self.assertEqual(response.iter_content.call_count, int(dev))

    def test_scoped_local_receipt_is_not_an_ordinary_series_or_renewed_on_resume(self):
        from datetime import datetime, timedelta, timezone
        from dataclasses import asdict
        from app.google_binding import SETTING
        from app.core import digest
        from app.instance import calendar_binding_digest
        from app.evaluation_profiles import EVIDENCE, experiment_pin, experiment_planner
        from local_eval.dev_client import provide
        self.store.set_setting(SETTING, json.dumps(asdict(self.binding)))
        self.store.set_setting('calendar_binding', self.binding.calendar_id)
        self.store.set_setting('calendar_owner_binding', self.binding.owner_email)
        (self.directory/'evaluation').mkdir(mode=0o700)
        profile = resolve_profile('A')
        base, _ = _planner(self.instance, self.store, self.binding)
        scope=dict(dataset=digest('fiction'),binding=calendar_binding_digest(self.binding),
                   profiles={'A': experiment_pin(base, profile)[1]})
        series='a'*32
        quote={'fixture':True}
        receipt=dict(scope,series_id=series,estimate_id=digest(dict(scope,estimate=quote)),
                     valid_until=(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat(),
                     evidence={k:digest(k) for k in EVIDENCE})
        info=dict(estimate=quote,receipt=receipt,dataset=scope['dataset'])
        with self.assertRaises(FileNotFoundError):
            provide(self.instance,self.binding,info)
        path=provide(self.instance,self.binding,dict(info,provision=True))
        args=(self.instance,self.binding,profile,scope['dataset'])
        adapter=experiment_planner(*args,local_series=series)
        adapter.check_admission()
        with self.assertRaises(ConfigurationError):
            experiment_planner(*args)
        with self.assertRaises(RuntimeFailure):
            experiment_planner(self.instance,self.binding,resolve_profile('B'),scope['dataset'],local_series=series)
        path.unlink()
        with self.assertRaises(ConfigurationError):
            provide(self.instance,self.binding,info)
        with self.assertRaises(RuntimeFailure):
            adapter.check_admission()
