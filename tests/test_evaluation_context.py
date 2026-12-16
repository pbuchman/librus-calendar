"""Lossless compact views, with generated aliases scoped to one request."""
from copy import deepcopy
from dataclasses import replace
import json
import unittest

from app.agenda import agenda_prompt, AgendaContextOverflow
from app.core import digest
from app.evaluation_context import encode, restore, expand
from app.evaluation_profiles import resolve_profile
from app.planner_projection import PlannerProjection
from app.runtime_contract import RuntimeFailure
from test_agenda import item, plan


def fixture(n=86, count=46):
    catalog = [dict(id='message:'+str(i), kind='message', content_hash=digest(i), deleted=False,
                    retained=False, body_available=True) for i in range(n)]
    text = 'Zapis ~1 i ~2 to część materiału. Przynieś niebieską kartkę.' * 3
    entries, examples = [], []
    for i, src in enumerate(catalog[:count]):
        action = dict(kind='create', title='Wystawa ' + str(i), all_day=False,
                      start='2030-03-08T17:30:00+01:00', end='2030-03-08T18:30:00+01:00',
                      user_approved=True, user_edited=True, activity_scope='school')
        decision = dict(action, start='2030-03-08T16:30:00+01:00')
        entries.append(dict(id='task-'+str(i), proposal_id='proposal-'+str(i), status='applied', action=action,
                            current_decision={'user_approved':True,'user_edited':True},
                            links=[dict(source_id=src['id'], source_hash=src['content_hash'], source_quote='',
                                        relation='supports')], decisions=[dict(proposal=decision, event_ids=['private-event-'+str(i)])],
                            calendar=[dict(id='private-event-'+str(i),state='active',externally_changed=False)],
                            origin=dict(message_id=src['id'], source_hash=src['content_hash'])))
        examples.append(dict(id='example-'+str(i), kind='proposal', source_ids=[src['id']],
                             action=decision, outcome='accept'))
    sources = [dict(src, text=text+str(i),source_role='changed', metadata={}) for i,src in enumerate(catalog[-2:])]
    return dict(learner={'id':'child','class_id':'class'},source_catalog=catalog,sources=sources,agenda=entries,
                preferences=dict(enabled=True,examples=examples),snapshot_hash=digest(['fictional', n, count]),
                offer_groups=[dict(id='group-x',status='rejected',member_ids=['proposal-1','proposal-2'])],
                calendar_binding='private@example.test')


class ContextTests(unittest.TestCase):
    def setUp(self):
        self.raw = fixture()
        self.snapshot, self.private_restore = PlannerProjection(bytes(32)).for_evaluation()(self.raw)

    def test_e09_preserve_exact_a_and_reconstruct_b_and_c_without_losing_facts(self):
        before = deepcopy(self.snapshot)
        a, plain = encode(self.snapshot, resolve_profile('A'))
        self.assertEqual(a, agenda_prompt(self.snapshot))
        b, refs = encode(self.snapshot, resolve_profile('B'))
        c, _ = encode(self.snapshot, resolve_profile('C', approved_model='gpt-6-luna'))
        self.assertEqual(b,c)
        self.assertEqual(before, self.snapshot)
        self.assertEqual(expand(b, refs), before)
        self.assertEqual(b, encode(self.snapshot, resolve_profile('B'))[0])
        self.assertLess(len(b.encode()),len(a.encode()) * 0.4)
        for src in self.raw['sources']:
            self.assertIn(src['text'], b)
        for prompt in (a,b):
            for blocked in ('message:0', 'private-event-', 'proposal-1', 'private@example.test'):
                self.assertNotIn(blocked, prompt)
        self.assertIn('~1 i ~2',b)
        self.assertIn('16:30',b)
        self.assertIn('17:30',b)
        self.assertIn('rejected',b)
        self.assertFalse(plain.aliases)

    def test_e09_restore_all_references_and_reject_unknown_alias_wrong_type_and_prose(self):
        _, refs = encode(self.snapshot, resolve_profile('B'))
        short = refs.aliases
        snap = self.snapshot
        expected = plan(snap,[item(snap, action_id=snap['agenda'][0]['id'],
                candidate_action_ids=[snap['agenda'][1]['id']], offer_group_id=snap['offer_groups'][0]['id'],
                preference_basis={'example_ids':[snap['preferences']['examples'][0]['id']],'outcome':'accept'},
                day_evidence=dict(source_id=snap['sources'][0]['id'],quote='Zapis ~1 i ~2'))])
        def shorten(value):
            if isinstance(value, dict): return {k:shorten(v) for k,v in value.items()}
            if isinstance(value, list): return [shorten(v) for v in value]
            return short.get(value,value)
        answer = shorten(expected)
        self.assertEqual(restore(answer,refs), expected)
        self.assertEqual(self.private_restore(restore(answer, refs))['items'][0]['action_id'],'task-0')
        for wrong in ('unknown', short[snap['agenda'][0]['id']], None):
            bad = deepcopy(answer)
            bad['items'][0]['sources'][0]['source_id']=wrong
            with self.assertRaises(RuntimeFailure):
                restore(bad,refs)
        bad = deepcopy(answer)
        bad['items'][0]['action']['title'] += ' ' + short[snap['agenda'][0]['id']]
        with self.assertRaises(RuntimeFailure):
            restore(bad,refs)

    def test_e09_deduplicate_only_exact_calendar_copies_without_changing_protected_edits(self):
        raw = fixture(42, 30)
        for i, entry in enumerate(raw['agenda']):
            action = entry['action']
            if i % 2:
                action.update(all_day=True, start='2030-03-08', end='2030-03-09')
            def boundary(k):
                return ({'date': action[k]} if action['all_day'] else
                        {'dateTime': action[k], 'timeZone': 'Europe/Warsaw'})
            desc = (f'Zachowaj tekst {i}. Źródło: Librus, ogłoszenie https://example.invalid/{i} '
                    f'Karty {i} Nadawca: Szkoła Wysłano: 2030-03-01T10:00:00+01:00 '
                    f'Synchronizacja rozpoczęta: 01.03.2030 11:00:00 (Europe/Warsaw) https://example.invalid/t/{i}')
            entry['calendar'][0]['current'] = dict(summary=action['title'], start=boundary('start'),
                                                    end=boundary('end'), description=desc)
        edited = raw['agenda'][-1]['calendar'][0]
        edited.update(externally_changed=True)
        edited['current'].update(summary='Poprawione ręcznie', start={'date':'2030-03-07'},
                                 description='Ręczna notatka z kontaktem https://example.invalid/manual')
        projected, _ = PlannerProjection(bytes(32)).for_evaluation()(raw)
        before = deepcopy(projected)
        a, _ = encode(projected, resolve_profile('A'))
        b, refs = encode(projected, resolve_profile('B'))
        c, _ = encode(projected, resolve_profile('C', approved_model='gpt-6-luna'))
        self.assertEqual(a, agenda_prompt(projected))
        self.assertEqual(b, c)
        self.assertEqual(expand(b, refs), before)
        self.assertEqual(projected, before)
        self.assertEqual(b.count('Synchronizacja rozpoczęta:'), 0)
        self.assertNotIn('[librus-private:', b)
        self.assertIn('calendar[0].current', b)
        self.assertIn('Poprawione ręcznie', b)
        self.assertIn('2030-03-07', b)
        self.assertIn('Zachowaj tekst 15.', b)
        self.assertNotEqual(resolve_profile('B').wire, 'agenda-compact-v2')

    def test_e09_dotted_keys_marker_boundaries_and_original_source_text_cannot_confuse_layout(self):
        data = deepcopy(self.snapshot)
        token = '[librus-private:' + 'e'*24 + ']'
        data['sources'][0]['text'] += token
        for i, entry in enumerate(data['agenda']):
            entry['calendar'][0]['current'] = {
                'description':token+'123 '+token+' '+str(i), 'a.b':'literal', 'a':{'b':'nested'}}
            entry['links'].append(dict(entry['links'][0], relation='context'))
        wire, refs = encode(data, resolve_profile('B'))
        self.assertEqual(expand(wire, refs), data)
        self.assertIn(data['sources'][0]['text'], wire)
        self.assertIn('literal', wire)

    def test_e09_user_notes_that_resemble_generated_metadata_stay_as_notes(self):
        projected = deepcopy(self.snapshot)
        text = ('Ręczna notatka. Źródło: Librus, ogłoszenie Nadawca: Szkoła '
                'Wysłano: 2030-03-01T10:00:00+01:00 Synchronizacja rozpoczęta: '
                '01.03.2030 11:00:00 (Europe/Warsaw) ')
        for i, entry in enumerate(projected['agenda']):
            event = entry['calendar'][0]
            event['externally_changed'] = bool(i%2)
            tag = '[librus-private:'+'a'*24+']' if i%2 else 'prywatny dopisek'
            event['current'] = {'description':text+tag}
        wire, refs = encode(projected, resolve_profile('B'))
        self.assertIn(text, wire)
        self.assertNotIn('syncWarsaw', wire.rsplit('\n', 1)[1])
        self.assertEqual(expand(wire, refs), projected)

    def test_e09_overflow_and_unknown_contract_rejected_before_provider(self):
        self.snapshot['sources'][0]['text']='a' * 340000
        for name in ('A','B'):
            with self.assertRaises(AgendaContextOverflow):
                encode(self.snapshot,resolve_profile(name))
        with self.assertRaises(ValueError):
            encode(self.snapshot,replace(resolve_profile('B'),wire='unknown'))

    def test_e09_complete_compact_wire_goes_through_original_validation_and_no_alias_is_saved(self):
        from datetime import timedelta
        from pathlib import Path
        import tempfile
        from app.evaluation_state import Workspace, create_run
        from app.evaluation_history import Archive
        from app.evaluation_replay import replay
        from app.planner import PlannerOutput
        from test_evaluation_history import LEARNER, source
        from test_evaluation_replay import START, END, Fiction
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            ws = Workspace(home/'history', home/'live'/'state')
            archive = Archive(ws, learner=LEARNER)
            archive.capture_version(source(original_proven=False), START+timedelta(minutes=30))
            manifest = archive.freeze(START,END)
            for letter in ('A','B','C'):
                run = create_run(ws,manifest,letter)
                profile = resolve_profile(letter, approved_model='gpt-6-luna' if letter == 'C' else None)
                model = Fiction(model=profile.model)
                model.profile = profile
                model.projection = PlannerProjection(bytes(32)).for_evaluation()
                calls = []
                def answer(request):
                    calls.append(request)
                    projected = json.loads(request.prompt.rsplit('\n',1)[1])
                    if letter != 'A':
                        projected = projected['data']
                    src = projected['sources'][0]
                    self.assertNotEqual(src['id'],manifest['versions'][0]['source']['id'])
                    return PlannerOutput(plan(projected, [item(projected)]),
                                         model.wire_hash(request),len(request.prompt),1,100,10,0.1)
                model.plan=answer
                replay(run,manifest,model)
                self.assertEqual(len(calls),1)
                self.assertEqual('Compact v2:' in calls[0].prompt, letter != 'A')
                with run.owner(),run.store() as store:
                    saved, = store.list_proposals()
                    self.assertEqual(saved['source_id'],manifest['versions'][0]['source']['id'])
                    self.assertEqual(saved['status'],'applied')
