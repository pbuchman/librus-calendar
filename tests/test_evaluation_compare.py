"""Independent event alignment, adjudication and outcome / path accounting."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from app.core import digest
from app.evaluation_compare import compare, Labels, LabelConflict
from app.evaluation_state import Workspace


def event(name, *, source=None, day='2026-12-19', hour='09', revision='v1', **extra):
    sid = 'message:' + (source or name)
    start = f'{day}T{hour}:00:00+01:00'
    e = dict(dict(id=name, title=name, sources=[[sid, digest([sid, revision])]],
                  start=start, end=f'{day}T{int(hour)+1:02}:00:00+01:00',
                  state='active', changed_at='2026-12-14T09:00:00+01:00'), **extra)
    if 'changes' not in e:
        e['changes'] = [dict(e, action='create', at=e['changed_at'])]
    return e


def result(events, tokens=100000):
    return dict(events=events, dataset=digest('dataset'), ticks=1441, hours=1441, status='complete',
                input_tokens=tokens, output_tokens=100, unknown_calls=0, calls=1, decisions=[], interventions=0)


class CompareTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        self.ws = Workspace(home/'history', home/'live'/'state')
        self.labels = Labels(self.ws)

    def test_e12_end_state_path_ambiguity_and_bad_source_do_not_split_cases(self):
        expected = [event(name) for name in ['late','missing','duplicate','hour','day','source','cancelled']]
        expected[-1]['state']='cancelled'
        expected.append(event('outside', unavailable='outside_window'))
        produced = [event('late'),event('duplicate'),event('duplicate',id='dup2'),
                    event('hour',hour='11'),event('day',day='2026-12-20'),
                    event('source',source='different'),event('cancelled'),event('extra')]
        produced[0]['changes'][0]['at']='2026-12-14T11:00:00+01:00'
        report=compare({'A':result(produced)},dict(events=expected),{})
        stats=report['profiles']['A']
        for field in ('missing','extra','duplicate','wrong_time','wrong_date','wrong_source','cancellation','late'):
            self.assertEqual(stats['reference'][field]['count'],1,field)
        self.assertEqual(stats['reference']['missing']['denominator'],7)
        self.assertEqual(stats['reference']['missing']['excluded']['outside_window'],1)
        self.assertEqual(stats['reference']['late']['denominator'],2)
        self.assertIsNone(stats['verified']['correct']['rate'])
        self.assertIsNone(stats['preferences']['accuracy']['rate'])
        self.assertEqual(len([c for c in report['cases'] if c['anchor']['title']=='source']),1)
        self.assertFalse(report['target']['passed'])

    def test_e12_correct_start_alone_never_confirms_first_correct_change(self):
        target = event('one')
        actual = deepcopy(target)
        invalid = dict(actual['changes'][0], title='Wrong name')
        actual['changes'] = [invalid, dict(actual['changes'][0], action='update',
                                            at='2026-12-14T10:00:00+01:00')]
        report = compare({'A':result([actual])},dict(events=[target]),{})
        self.assertEqual(report['profiles']['A']['reference']['delays_seconds'], [3600])
        del actual['changes'][1]['end']
        report = compare({'A':result([actual])},dict(events=[target]),{})
        self.assertEqual(report['profiles']['A']['reference']['late']['denominator'], 0)

    def test_e12_equal_update_counts_do_not_prove_equal_paths(self):
        target = event('one')
        target['changes'].append(dict(target['changes'][0],action='update'))
        actual = deepcopy(target)
        actual['changes'][1]['end']='2026-12-19T13:00:00+01:00'
        report = compare({'A':result([actual])},dict(events=[target]),{})
        self.assertEqual(report['profiles']['A']['reference']['wrong_updates']['count'],1)
        self.assertEqual(report['profiles']['A']['verified']['wrong_updates']['denominator'],0)

    def test_e23_losing_an_individual_prediction_is_not_masked_by_same_totals(self):
        e=event('one')
        ref=dict(events=[e])
        a,b = result([e]),result([e],40000)
        key=compare({'A':a,'B':b},ref,{})['cases'][0]['id']
        self.labels.save_label(key,0,dict(kind='event',event=e))
        good=dict(key='one',verified=True,decision='approve',recommendation='applied',status='matched')
        other=dict(good,key='two',recommendation='ignored')
        a['decisions']=[good,other]
        b['decisions']=[dict(good,recommendation='ignored'),dict(other,recommendation='applied')]
        report=compare({'A':a,'B':b},ref,self.labels.latest())
        self.assertFalse(report['target']['passed'])
        self.assertIn('regression',report['target']['reasons'])
        b['decisions']=[good]
        self.assertIn('lost_coverage',compare({'A':a,'B':b},ref,self.labels.latest())['target']['reasons'])
        b['decisions']=[good,other]
        b['input_tokens']=0
        self.assertFalse(compare({'A':a,'B':b},ref,self.labels.latest())['target']['passed'])

    def test_e23_missing_an_hour_or_revision_is_not_a_compaction_saving(self):
        e=event('one')
        ref=dict(events=[e])
        a,b = result([e]),result([e],40000)
        key=compare({'A':a,'B':b},ref,{})['cases'][0]['id']
        self.labels.save_label(key,0,dict(kind='event',event=e))
        a['history']=[dict(instant='one',observations=[dict(id='x',version='a')])]
        b['history']=[dict(instant='one',observations=[])]
        self.assertFalse(compare({'A':a,'B':b},ref,self.labels.latest())['target']['passed'])

    def test_e12_offer_is_one_request_but_same_key_in_later_plans_is_not_silently_removed(self):
        from app.evaluation_report import interventions
        def ask(i, rev='v1'):
            return dict(operation='review',new_offer_key='local-key',action_id=str(i),
                        sources=[dict(source_id='s',source_hash=rev)],action=dict(title='One',start=str(i)))
        plans = [[ask(i) for i in range(3)], [ask(i) for i in range(3)], [ask(i,'v2') for i in range(3)]]
        measurements=interventions(plans)
        self.assertEqual(measurements,dict(interventions=3, offers=3, repeated_interventions=1))
        self.assertEqual(interventions([[dict(ask(i),new_offer_key=None) for i in range(3)]])['interventions'],3)

    def test_e12_unresolved_same_title_and_origin_never_force_a_pair(self):
        report=compare({'A':result([event('One',hour='10'), event('One',hour='11')])},
                       dict(events=[event('One',hour='09')]),{})
        self.assertEqual(report['profiles']['A']['reference']['missing']['count'],0)
        self.assertGreater(report['profiles']['A']['reference']['missing']['excluded']['ambiguous'],0)
        self.assertEqual(report['profiles']['A']['reference']['missing']['denominator'],0)

    def test_e13_rating_versions_refresh_every_profile_and_do_not_leak_to_changed_sources(self):
        expected=event('choose')
        reference=dict(events=[expected])
        profiles={'A':result([expected]),'B':result([event('choose',hour='10')],40000),'C':result([],20000)}
        key=compare(profiles,reference,{})['cases'][0]['id']
        self.assertEqual(self.labels.save_label(key,0,dict(kind='event',event=expected)),1)
        current=compare(profiles,reference,self.labels.latest())
        self.assertEqual(current['profiles']['A']['verified']['correct']['rate'],1)
        self.assertEqual(current['profiles']['B']['verified']['correct']['rate'],0)
        self.assertEqual(current['target']['reduction'],60)
        self.assertFalse(current['target']['passed'])
        with self.assertRaises(LabelConflict):
            self.labels.save_label(key,0,dict(kind='none'))
        self.assertEqual(self.labels.save_label(key,1,dict(kind='none')),2)
        changed=compare(profiles,reference,self.labels.latest())
        self.assertEqual(changed['profiles']['C']['verified']['correct']['rate'],1)
        self.assertEqual(changed['profiles']['A']['verified']['correct']['rate'],0)
        self.assertEqual(len(self.labels.history(key)),2)
        newer=event('choose',revision='v2')
        refreshed=compare({'A':result([newer])},dict(events=[newer]),self.labels.latest())
        self.assertNotEqual(refreshed['cases'][0]['id'],key)
        self.assertIsNone(refreshed['profiles']['A']['verified']['correct']['rate'])

    def test_e23_measured_reduction_is_not_quality_without_coverage_or_with_regressions(self):
        e=event('one')
        reference=dict(events=[e])
        variants={'A':result([e]),'B':result([e],40000),'C':result([],20000)}
        key=compare(variants,reference,{})['cases'][0]['id']
        self.assertFalse(compare(variants,reference,{})['target']['passed'])
        self.labels.save_label(key,0,dict(kind='event',event=e))
        labels=self.labels.latest()
        self.assertTrue(compare(variants,reference,labels)['target']['passed'])
        for bad in (dict(ticks=1440),dict(dataset='other'),dict(unknown_calls=1),dict(status='failed'),
                    dict(events=[]),dict(input_tokens=40001),dict(calls=0),dict(interventions=1)):
            changed=deepcopy(variants)
            changed['B'].update(bad)
            self.assertFalse(compare(changed,reference,labels)['target']['passed'],bad)
        variants['A']['input_tokens']=0
        self.assertIsNone(compare(variants,reference,labels)['target']['reduction'])

    def test_e12_reference_normalizes_legacy_dates_and_does_not_invent_unseen_updates(self):
        import json
        import sqlite3
        from app.evaluation_reference import managed_reference
        db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.row_factory=sqlite3.Row
        db.executescript('''CREATE TABLE events(id,calendar_id,proposal_id,snapshot,updated_at,state);
            CREATE TABLE proposals(id,payload,message_id,source_hash);
            CREATE TABLE operations(id,proposal_id,payload,result,updated_at,status);''')
        doc=dict(summary='Legacy',start='2026-12-19',end='2026-12-20',status='confirmed')
        typed=dict(summary='Timed',start='2026-12-19T13:00:00+01:00',
                   end={'dateTime':'2026-12-19T13:30:00+01:00'},status='confirmed')
        bad=dict(typed,start='not-an-iso-date')
        before='2026-12-13T09:00:00+01:00'
        middle='2026-12-15T10:00:00+01:00'
        after='2026-12-17T11:00:00+01:00'
        for key,data,stamp in [('L',doc,before),('T',typed,middle),('U',doc,after),('X',bad,before)]:
            p=dict(agenda_sources=[dict(source_id='message:'+key,source_hash='v')])
            db.execute("INSERT INTO proposals VALUES(?,?,?,?)",(key,json.dumps(p),key,'v'))
            db.execute("INSERT INTO events VALUES(?,?,?,?,?,'active')",(key,'cal',key,json.dumps(data),stamp))
        for key,prior,stamp in [('L',doc,before),('T',None,before),('U',doc,before),('U',None,middle),('U',typed,after)]:
            raw=dict(event_id=key,description='NEVER-EXPOSE')
            if prior is not None:
                raw['snapshot']=prior
            db.execute("INSERT INTO operations VALUES(?,?,?,?,?,'applied')",
                       (key+stamp,key,json.dumps(dict(action='update')),json.dumps(raw),stamp))
        db.commit()
        db.execute('PRAGMA query_only=ON')
        saved=db.total_changes
        view=managed_reference(db,'cal','2026-12-16T00:00:00+01:00')
        self.assertEqual(db.total_changes,saved)
        events={e['id']:e for e in view['events']}
        self.assertEqual(set(events),{'L','T'})
        self.assertEqual(events['L']['start'],'2026-12-19')
        self.assertEqual(events['L']['changes'][0]['end'],'2026-12-20')
        self.assertEqual(events['T']['start'],'2026-12-19T13:00:00+01:00')
        self.assertEqual(events['T']['changes'],[])
        self.assertIn(dict(id='T',reason='missing_change_snapshot',count=1),view['gaps'])
        self.assertIn(dict(id='U',reason='missing_snapshot'),view['gaps'])
        self.assertIn(dict(id='X',reason='missing_snapshot'),view['gaps'])
        self.assertNotIn('NEVER-EXPOSE',str(view))

    def test_e12_reference_is_read_only_scoped_and_excludes_later_updates_and_private_notes(self):
        import sqlite3
        from app.evaluation_reference import managed_reference
        db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.row_factory=sqlite3.Row
        db.executescript('''CREATE TABLE events(id,calendar_id,proposal_id,snapshot,updated_at,state);
            CREATE TABLE proposals(id,payload,message_id,source_hash);
            CREATE TABLE operations(id,proposal_id,payload,result,updated_at,status);''')
        import json
        for n in range(2):
            p=dict(agenda_sources=[dict(source_id='message:m',source_hash='v')],user_approved=True,
                   description='NEVER-EXPOSE')
            db.execute("INSERT INTO proposals VALUES(?,?,?,?)",(n,json.dumps(p),'m','v'))
            body=dict(id='x',summary='Old' if n==0 else 'Late',start={'date':'2026-12-19'},
                      end={'date':'2026-12-20'},description='NEVER-EXPOSE')
            stamp='2026-12-14T11:00:00+00:00' if n==0 else '2026-12-17T11:00:00+00:00'
            db.execute("INSERT INTO operations VALUES(?,?,?,?,?,'applied')",(n,n,json.dumps(dict(action='update')),
                       json.dumps(dict(event_id='x',snapshot=body)),stamp))
        db.execute("INSERT INTO events VALUES(?,?,?,?,?,'active')",('x','owned',1,json.dumps(body),stamp))
        db.commit()
        db.execute('PRAGMA query_only=ON')
        data=managed_reference(db,'owned','2026-12-16T00:00:00+01:00')
        self.assertEqual(len(data['events']),1)
        self.assertEqual(data['events'][0]['title'],'Old')
        self.assertEqual(data['events'][0]['later_changes'],1)
        self.assertNotIn('NEVER-EXPOSE',str(data))
        self.assertNotIn('user_approved',str(data))
        self.assertFalse(managed_reference(db,'other','2026-12-16T00:00:00+01:00')['events'])

    def test_e12_missing_reference_revision_is_not_a_planner_failure(self):
        from app.evaluation_report import attach_sources
        entry = event('one')
        key, value = entry['sources'][0]
        manifest = {'versions':[dict(source=dict(id=key), version=1, fingerprint=digest(1),
                                visible_at=entry['changed_at'])]}
        for witnessed, count, excluded in ((value, 1, {}), ('b'*64, 0, {'missing_revision':1})):
            data = result([]) | {'history':[dict(instant=entry['changed_at'],
                         observations=[dict(id=key,version=1,content_hash=witnessed)])]}
            report = compare({'A':data}, dict(events=[entry]), {},
                             owner_facts=lambda c,r:attach_sources(c,r,manifest))
            measured = report['profiles']['A']['reference']['missing']
            self.assertEqual(measured['count'], count)
            self.assertEqual(measured['denominator'], count)
            self.assertEqual(measured['excluded'], excluded)

    def test_e17_source_at_each_change_never_uses_a_later_reappearance(self):
        from app.evaluation_report import attach_sources
        entry = event('one')
        key, value = entry['sources'][0]
        def moment(h):
            return f'2026-12-14T{h:02d}:00:00+01:00'
        manifest = {'versions':[dict(source=dict(id=key),version=i,fingerprint=digest(i),
                                      visible_at=moment(8+i)) for i in [1,2,3]]}
        observations = [dict(instant=moment(8+i), observations=[dict(id=key,version=i,
                            content_hash=value if i!=2 else 'b'*64)]) for i in [1,2,3]]
        def review():
            return compare({'A':result([entry]) | {'history':observations}},dict(events=[entry]),{},
                           owner_facts=lambda c,r:attach_sources(c,r,manifest))['cases'][0]
        old = review()
        self.assertEqual([v['version'] for v in old['sources']],[1])
        entry['changed_at']=moment(11)
        entry['changes'].append(dict(entry['changes'][0],at=moment(11),action='update'))
        restored = review()
        self.assertEqual([v['version'] for v in restored['sources']],[1,3])
        self.assertNotEqual(old['id'],restored['id'])
        self.assertEqual(restored['unresolved_sources'],0)

    def test_e13_new_variant_revision_never_inherits_label_via_unchanged_reference(self):
        ref=dict(events=[event('one')])
        old=compare({'A':result([event('one')])},ref,{})['cases'][0]
        self.labels.save_label(old['id'],0,{'kind':'none'})
        changed=compare({'A':result([event('one',revision='new')])},ref,self.labels.latest())
        self.assertNotEqual(changed['cases'][0]['id'],old['id'])
        self.assertIsNone(changed['profiles']['A']['verified']['correct']['rate'])
