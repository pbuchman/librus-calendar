"""Command boundary tests with no real school, Google, API, or subprocess."""
from contextlib import redirect_stdout, redirect_stderr
from datetime import datetime
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app import cli
from app.core import WARSAW
from app.evaluation_cli import parse_request, launch, status, run_series
from app.evaluation_history import Archive
from app.evaluation_state import Workspace
from scripts.run_tests import isolated_test_environment
from test_evaluation_history import LEARNER, source, START, END
from test_evaluation_replay import Fiction
from test_agenda import item


class CommandTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home=Path(tmp.name).resolve()
        self.workspace=Workspace(home/'history',home/'live'/'state')
        self.home=home

    def call(self, words):
        stream=io.StringIO()
        with redirect_stdout(stream),redirect_stderr(stream):
            try:return cli.main(['evaluation',*words]), stream.getvalue()
            except SystemExit as exc:return exc.code,stream.getvalue()

    def test_e14_skill_phrases_and_invalid_requests_before_effects(self):
        skill=Path('.agents/skills/librus-evaluation/SKILL.md').read_text()
        for phrase in ('Postaw DEV od nowa z ostatnich 60 dni','Odtwórz historię od 1 grudnia 2026'):
            self.assertIn(phrase,skill)
        days=parse_request(['preflight','--last-days','60','--profiles','A,B,C'], END)
        calendar=parse_request(['preflight','--from','2026-10-17','--until','2026-12-16',
                                '--profiles','A,B,C'], END)
        self.assertEqual(days.period,calendar.period)
        self.assertEqual(days.period.start,START)
        self.assertEqual(days.period.end,END)
        for args in (['preflight','--last-days','60','--from','2026-12-01','--profiles','A'],
                     ['preflight','--last-days','60','--profiles','ALL'],
                     ['preflight','--from','2026-12-01','--profile','intruder,high,original,v1'],
                     ['preflight','--last-days','2','--profiles','A','--profile','gpt-6.1-sol,high,original,v1'],
                     ['import','--from','2000-01-01','--until','2000-01-02'],
                     ['status','--run','../other'],['resume','--run','bad']):
            with self.assertRaises((SystemExit,ValueError)),redirect_stderr(io.StringIO()):
                parse_request(args,END)
        with (isolated_test_environment(),
              patch('app.cli.AppStore', side_effect=AssertionError('live store')),
              patch('pathlib.Path.home', return_value=self.home),
              patch('app.librus_client.read_private_json', side_effect=AssertionError('private configuration')) as read_config):
            code, _ = self.call(['preflight', '--last-days', '60', '--profiles', 'A,B,C'])
        self.assertNotEqual(code, 0)
        read_config.assert_not_called()
        self.assertFalse(self.workspace.root.exists())

    def test_e14_sequential_launch_status_read_only_resume_exact_id_and_no_double_execution(self):
        archive=Archive(self.workspace, learner=LEARNER)
        archive.capture_version(source(),END)
        manifest=archive.freeze(START,END)
        engines={letter:Fiction(lambda s:[item(s,'ignore',action=None)],model=letter) for letter in 'ABC'}
        started=[]
        sid='f'*32
        def spawn(*args):
            started.append(args[0])
        job=launch(self.workspace,manifest,['A','B','C'],sid,spawn=spawn)
        self.assertEqual(len(started),1)
        self.assertIn('/evaluation/'+sid,job['panel'])
        self.assertNotIn('Fikcyjna wskazówka',json.dumps(status(self.workspace,sid),ensure_ascii=False))
        self.assertEqual(len(started),1)
        with self.assertRaises(ValueError):
            launch(self.workspace,manifest,['A','B','C'],sid,spawn=spawn)
        started_order=[]
        def engine(letter):
            started_order.append(letter)
            if letter=='B' and len(started_order)==2:
                raise KeyboardInterrupt
            return engines[letter]
        with self.assertRaises(KeyboardInterrupt):
            run_series(self.workspace,sid,engine)
        self.assertEqual(status(self.workspace,sid)['status'],'interrupted')
        launch(self.workspace,manifest,['A','B','C'],sid,spawn=spawn,resume=True)
        run_series(self.workspace,sid,engine)
        final=status(self.workspace,sid)
        self.assertEqual(final['status'],'complete')
        self.assertEqual(started_order,['A','B','B','C'])
        self.assertEqual([len(x.calls) for x in engines.values()],[1,1,1])
        self.assertEqual([v['ticks'] for v in final['profiles'].values()],[1441,1441,1441])
        with self.assertRaises(ValueError):
            launch(self.workspace,manifest,['A','B','C'],sid,spawn=spawn,resume=True)

    def test_e14_full_preflight_import_estimate_and_read_only_report(self):
        from app.instance import load_instance
        from app.evaluation_cli import dispatch, _workspace
        from app.evaluation_report import private_report
        from app.google_oauth import GoogleBinding
        from app.google_binding import SETTING
        from app.core import AppStore
        from test_instance import approved_profile, private_json
        from test_evaluation_history import Reader
        from dataclasses import asdict
        with patch('pathlib.Path.home', return_value=self.home):
            directory=self.home/'.config/librus-calendar-dev'
            directory.mkdir(mode=0o700,parents=True)
            binding=GoogleBinding('demo','local@example.invalid','test@example.invalid','a'*32,'owner','local@example.invalid')
            private_json(directory/'google-account.json',dict(expected_account_email=binding.owner_email,
                                                                allowed_calendar_id=binding.calendar_id))
            private_json(directory/'config.json',dict(state_path=str(self.home/'live/state.sqlite3'),
                       allowed_hosts=['fixture.invalid:8446'],tailscale_owner='fiction@example.invalid'))
            private_json(directory/'responses.json',approved_profile(binding))
            instance=load_instance(directory/'config.json',environ={'LIBRUS_REQUIRE_CALENDAR_PIN':'1'})
            live=AppStore(config=instance.config)
            self.addCleanup(live.close)
            live.set_setting(SETTING,json.dumps(asdict(binding)))
            live.set_setting('calendar_binding',binding.calendar_id)
            live.set_setting('calendar_owner_binding',binding.owner_email)
            live.set_setting('librus_account_hash','synthetic')
            live.ingest_sources(dict(learner=LEARNER,sources=[],complete_kinds=[]),START)
            before=live.db.total_changes
            reader=Reader()
            reader.failure=False
            def command(*words):
                return dispatch(instance,parse_request(list(words),END),END)
            with patch('app.evaluation_cli._reader',return_value=reader),patch('app.responses_planner.ResponsesPlanner.plan',
                    side_effect=AssertionError('no provider during preflight')):
                pre=command('preflight','--last-days','1','--profiles','A,B,C')
                self.assertEqual(pre['ticks'],24)
                receipt=command('import','--last-days','1')
                dataset=receipt['dataset_id']
                self.assertEqual(dataset,command('import','--last-days','1')['dataset_id'])
                cost=command('estimate','--dataset',dataset,'--profiles','A,B,C')
                self.assertGreater(cost['estimate']['high'],0)
                with self.assertRaises((ValueError,RuntimeError)):
                    command('run','--dataset',dataset,'--profiles','A,B,C')
                from app.evaluation_profiles import EVIDENCE
                from app.core import digest
                from datetime import timedelta, timezone
                self.assertEqual(len(cost['estimate_id']),64)
                self.assertEqual(cost['estimate_id'],
                    command('estimate','--dataset',dataset,'--profiles','A,B,C')['estimate_id'])
                different = command('estimate','--dataset',dataset,'--profile','gpt-6.1-sol,high,original,v1',
                                    '--profile','gpt-6.1-sol,high,compact,v2',
                                    '--profile','gpt-6.1-terra,high,compact,v2')
                self.assertNotEqual(different['estimate_id'],cost['estimate_id'])
                self.assertGreater(different['estimate']['high'],cost['estimate']['high'])
                approval=directory/'evaluation-approval.json'
                doc=dict(series_id='b'*32,dataset=dataset,binding=cost['binding'],
                         profiles={k:p['fingerprint'] for k,p in cost['profiles'].items()},
                         evidence={k:digest(['fictional',k]) for k in EVIDENCE},
                         valid_until=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat(),
                         estimate_id=different['estimate_id'])
                private_json(approval,doc)
                with patch('app.evaluation_cli.launch', return_value={'status':'fixture'}) as begin:
                    with self.assertRaisesRegex(ValueError,'evaluation_estimate_changed'):
                        command('run','--dataset',dataset,'--profiles','A,B,C')
                    begin.assert_not_called()
                    private_json(approval,doc | {'estimate_id':cost['estimate_id']})
                    self.assertEqual(command('run','--dataset',dataset,'--profiles','A,B,C')['status'],'fixture')
                    begin.assert_called_once()
            ws=_workspace(instance)
            data=Archive(ws,learner=LEARNER).load(dataset)
            sid='a'*32
            launch(ws,data,['A'],sid,spawn=lambda *_:None)
            run_series(ws,sid,lambda _:Fiction())
            states=command('status','--run',sid)
            report=command('report','--run',sid)
            self.assertEqual(states['status'],'complete')
            self.assertNotIn('Treść',json.dumps(report,ensure_ascii=False,default=str))
            self.assertFalse(report['target']['passed'])
            private=private_report(ws,sid)
            self.assertEqual(private['progress']['profiles']['A']['ticks'],24)
            self.assertGreater(len(private['cases']),0)
            self.assertGreater(len(private['cases'][0]['sources']),0)
            self.assertEqual(live.db.total_changes,before)

    def test_e14_no_eligible_tick_is_not_a_runnable_series(self):
        from datetime import timedelta
        from app.evaluation_cli import dispatch
        archive = Archive(self.workspace, learner=LEARNER)
        observed = END - timedelta(seconds=1)
        archive.capture_version(source(original_proven=False, published_at=observed.isoformat()), observed)
        m = archive.freeze(START, END)
        job = parse_request(['run', '--dataset', m['dataset_id'], '--profiles', 'A,B,C'], END)
        with patch('app.evaluation_cli.live_binding'), patch('app.evaluation_cli._workspace', return_value=self.workspace), \
                patch('app.evaluation_cli._approved', side_effect=AssertionError('no provider access')), \
                patch('app.evaluation_cli.launch', side_effect=AssertionError('no worker')):
            with self.assertRaisesRegex(ValueError, 'evaluation_no_comparable_source'):
                dispatch(object(), job, END)

    def test_e14_worker_uses_the_canonical_dev_profile_even_if_the_parent_selected_it_by_cli(self):
        from app.evaluation_series import _spawn
        from app.instance import DEV_DIRECTORY
        from types import SimpleNamespace
        with patch('app.evaluation_series.subprocess.Popen') as popen, patch('app.evaluation_series._head',return_value='a'*40), \
             patch('app.evaluation_series.sys.flags',SimpleNamespace(isolated=1)), patch('pathlib.Path.home',return_value=self.home), \
             patch.dict('os.environ',{'LIBRUS_CONFIG_FILE':str(self.home/'unrelated.json')},clear=True):
            _spawn('a'*32,48)
            settings = popen.call_args.kwargs
            self.assertEqual(settings['env']['LIBRUS_CONFIG_FILE'],str(self.home/DEV_DIRECTORY/'config.json'))
            self.assertEqual(settings['env']['LIBRUS_REQUIRE_CALENDAR_PIN'],'1')
            self.assertEqual(settings['pass_fds'],(48,))
            self.assertNotIn('PYTHONPATH',settings['env'])

    def test_e14_sensitive_librus_exceptions_are_never_rendered_by_cli(self):
        from app.librus_client import PocError
        from types import SimpleNamespace
        with patch('app.instance.load_instance',return_value=SimpleNamespace(is_dev=True)), \
             patch('app.evaluation_cli.dispatch',side_effect=PocError('Fikcyjna nazwa wiadomości')):
            code, output = self.call(['import','--last-days','3'])
            self.assertEqual(code,2)
            self.assertNotIn('Fikcyjna',output)
            self.assertEqual(json.loads(output)['error'],'evaluation_librus_unavailable')

    def test_e04_year_rollover_erases_series_bodies_keeps_usage_and_disables_resume(self):
        from datetime import date, timedelta
        from app.evaluation_series import list_series
        from app.evaluation_report import private_report,summary
        archive = Archive(self.workspace, learner=LEARNER)
        archive.capture_version(source(text='NEVER_RETAIN_BODY',published_at=(END-timedelta(hours=10)).isoformat()),END)
        manifest = archive.freeze(END-timedelta(days=1),END)
        sid='b'*32
        launch(self.workspace,manifest,['A'],sid,spawn=lambda *_:None)
        run_series(self.workspace,sid,lambda _:Fiction(lambda s:[item(s,'ignore',action=None)]))
        before=status(self.workspace,sid)['profiles']['A']
        self.assertGreater(before['input_tokens'],0)
        for _ in range(2):
            archive.expire_before(date(2027,9,1))
            report=summary(private_report(self.workspace,sid))
            self.assertEqual(list_series(self.workspace)[0]['status'],'expired')
            self.assertEqual(report['status'],'expired')
            self.assertEqual(report['profiles']['A']['input_tokens'],before['input_tokens'])
            self.assertEqual(report['profiles']['A']['calls'],before['calls'])
            self.assertFalse(report['target']['passed'])
            self.assertIn('dataset_expired',report['target']['reasons'])
            self.assertEqual(report['cases'],0)
            for db in self.workspace.root.rglob('*.sqlite3'):
                self.assertNotIn(b'NEVER_RETAIN_BODY',db.read_bytes())
        with self.assertRaises(ValueError):
            launch(self.workspace,manifest,['A'],sid,resume=True,spawn=lambda *_:None)

    def test_e14_interruption_before_publication_does_not_consume_run_id(self):
        from app.evaluation_series import list_series
        archive=Archive(self.workspace,learner=LEARNER)
        manifest=archive.freeze(START,END)
        sid='b'*32
        with patch('app.evaluation_series.create_run',side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                launch(self.workspace,manifest,['A'],sid,spawn=lambda *_:None)
        self.assertEqual(list_series(self.workspace),[])
        calls=[]
        launch(self.workspace,manifest,['A'],sid,spawn=lambda *args:calls.append(args[0]))
        self.assertEqual(calls,[sid])
