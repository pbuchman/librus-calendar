"""Private archive tested only with a paginated, fictional school."""
from datetime import datetime, date, timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.core import WARSAW, AppStore
from app.evaluation_state import Workspace, create_run, simulated_time
from app.evaluation_history import Archive, backfill, attach_capture, capture_before_retention
from app.sync import SyncController
from test_support import TEST_CONFIG

END = datetime(2026, 12, 16, tzinfo=WARSAW)
START = END - timedelta(days=60)
LEARNER = {'id': 'example-student', 'class_id': 'example-class'}


def source(kind='announcement', **kw):
    return dict(dict(kind=kind, learner_id=LEARNER['id'], upstream_id='fixture-' + kind,
                     published_at='2026-11-02T09:00:00+01:00', title='Próba',
                     text='Fikcyjna wskazówka', metadata={}, original_proven=True), **kw)


class Reader:
    def __init__(self):
        self.items = [{'messageId': str(i), 'readDate': '2026-12-15T10:00:00+01:00',
                       'sendDate': (END - timedelta(days=1 + i % 59)).isoformat()} for i in range(101)]
        self.items.append(dict(self.items[0], messageId='unread', readDate=None))
        self.pages, self.read = [], []
        self.failure = True
        self.discovery_page = 18

    def messages(self, limit, page):
        self.pages.append(page)
        if page == 2 and self.failure:
            self.failure = False
            raise OSError('synthetic interruption')
        return self.items[(page - 1) * limit:page * limit], len(self.items)

    def message(self, mid):
        assert mid != 'unread'
        self.read.append(mid)
        return dict(message_id=mid, subject='Informacja', sender='Ktoś', text='Treść ' + mid,
                    sent_at=self.items[int(mid)]['sendDate'], original_proven=True,
                    attachments=['must_not_persist'], html='<b>must_not_persist</b>')

    def history_learner(self):
        return LEARNER

    def history_sources(self, start, end):
        return {'learner': LEARNER, 'sources': [source(k) for k in ('school_event', 'substitution', 'announcement')],
                'gaps': []}


class HistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        self.active = home / 'live' / 'state.sqlite3'
        self.workspace = Workspace(home / 'history', self.active)
        self.archive = Archive(self.workspace, learner=LEARNER)

    def test_e03_all_pages_interruption_recovery_unread_and_complete_range(self):
        reader = Reader()
        with simulated_time(END):
            with self.assertRaises(OSError):
                backfill(reader, START, END, self.archive)
            self.assertEqual(self.archive.checkpoint()['page'], 2)
            backfill(reader, START, END, self.archive)
            backfill(reader, START, END, self.archive)
        data = self.archive.freeze(START, END)
        self.assertEqual(len(data['versions']), 104)
        self.assertEqual(len(reader.read), 101)
        self.assertEqual(reader.discovery_page, 18)
        self.assertEqual(len(data['coverage']), 60)
        self.assertIn('unread_risk', {gap['reason'] for gap in data['gaps']})
        self.assertNotIn('must_not_persist', str(data))
        self.assertEqual(data, self.archive.load(data['dataset_id']))
        self.assertEqual(data['dataset_id'], self.archive.freeze(START, END)['dataset_id'])
        self.assertTrue(all(any(v['source']['published_at'] == (END - timedelta(days=d)).isoformat()
                                for v in data['versions']) for d in (31, 59)))

    def test_e03_first_capture_precedes_retention_and_active_cursor_is_untouched(self):
        store = AppStore(self.active, config=TEST_CONFIG)
        self.addCleanup(store.close)
        store.ingest_sources(dict(learner=LEARNER, sources=[], complete_kinds=[]), START)
        store.set_setting('discovery_page', '17')
        attach_capture(store, self.workspace)
        with simulated_time(START + timedelta(days=1)):
            store.save_message(dict(id='old', subject='Stara', sender='N', text='Dawna treść',
                                    sent_at='2026-10-17T13:00:00+02:00'))
            capture_before_retention(store, START + timedelta(days=1))
        self.assertEqual(len(self.archive.freeze(START, END)['versions']), 1)
        self.assertEqual(SyncController(store, history_days=150).history_days, 30)
        with patch.object(Archive, 'capture_store', side_effect=OSError('fictional')):
            self.assertEqual(capture_before_retention(store, END), 'archive_gap')
        self.assertEqual(store._setting('discovery_page'), '17')
        self.assertEqual(store._setting('evaluation_archive_error'), 'archive_gap')

    def test_e04_version_order_no_time_travel_and_year_expiry(self):
        a = self.archive
        day = END - timedelta(days=5)
        for i, row in enumerate([source(), source(text='Korekta'), source(text='Korekta', deleted=True),
                                  source(text='Korekta'), source(text='Korekta')]):
            a.capture_version(row, day + timedelta(hours=i))
        a.capture_version(source('school_event', published_at=None, metadata={'event_start': '2026-10-20'}), day)
        a.capture_version(source('substitution', published_at='2026-11-06'), day)
        m = a.freeze(START, END)
        rows = [v for v in m['versions'] if v['source']['kind'] == 'announcement']
        self.assertEqual([v['version'] for v in rows], [1, 2, 3, 4])
        self.assertEqual([v['source']['deleted'] for v in rows], [False, False, True, False])
        self.assertEqual(datetime.fromisoformat(rows[1]['visible_at']), day + timedelta(hours=1))
        event = next(v for v in m['versions'] if v['source']['kind'] == 'school_event')
        self.assertEqual(datetime.fromisoformat(event['visible_at']), day)
        approx = next(v for v in m['versions'] if v['source']['kind'] == 'substitution')
        self.assertEqual(approx['precision'], 'end_of_day')
        self.assertEqual(datetime.fromisoformat(approx['visible_at']).astimezone(WARSAW).hour, 23)
        run = create_run(self.workspace, m, 'A')
        with run.owner(), run.store() as store, run.transaction() as db:
            store.save_message(dict(id='m', text='TEXT_EXPIRED_1'))
            db.execute("INSERT INTO steps VALUES('x','t','cache','saved','h','TEXT_EXPIRED_2')")
        self.assertEqual(a.expire_before(date(2027, 9, 1))['expired'], 1)
        with self.assertRaisesRegex(ValueError, 'expired'):
            a.load(m['dataset_id'])
        for path in self.workspace.root.rglob('*.sqlite3'):
            self.assertNotIn(b'TEXT_EXPIRED_', path.read_bytes())
            self.assertNotIn('Korekta'.encode(), path.read_bytes())

    def test_e04_current_installation_content_is_not_backdated_without_proof(self):
        self.archive.capture_version(source(original_proven=False), END + timedelta(hours=1))
        data = self.archive.freeze(START, END)
        self.assertEqual(data['versions'], [])
        self.assertIn('first_observed_later', {g['reason'] for g in data['gaps']})

    def test_e03_twelve_month_import_does_not_change_live_safety_window(self):
        from app.source_collectors import _months, SourceCollectionError
        first, last = date(2026, 9, 1), date(2027, 8, 31)
        with self.assertRaises(SourceCollectionError):
            _months(first, last)
        self.assertEqual(len(_months(first, last, history=True)), 12)

    def test_e04_list_query_start_is_not_proof_of_content_availability(self):
        store = AppStore(self.active, config=TEST_CONFIG)
        self.addCleanup(store.close)
        seen = START + timedelta(hours=1, seconds=3)
        with simulated_time(seen):
            store.ingest_sources(dict(learner=LEARNER, sources=[source(original_proven=False,
                published_at=START.isoformat())], complete_kinds=[]), START)
            self.archive.capture_store(store.db, seen + timedelta(minutes=5))
        version, = self.archive.freeze(START, END)['versions']
        self.assertEqual(datetime.fromisoformat(version['visible_at']), seen)

    def test_e04_expiry_also_erases_private_rating_and_frozen_reference(self):
        from app.evaluation_compare import Labels
        from app.evaluation_reference import freeze_reference
        from app.core import digest
        from test_evaluation_compare import event
        expected=event('NEVER_KEEP_AFTER_YEAR')
        with simulated_time(END):
            key=digest('fiction')
            labels=Labels(self.workspace)
            labels.save_label(key,0,dict(kind='event',event=expected))
            rid=freeze_reference(self.workspace,dict(events=[expected],end_at=END.isoformat()))
            self.archive.freeze(START,END,reference_id=rid)
        self.archive.expire_before(date(2027,9,1))
        self.assertEqual(labels.history(key),[])
        for path in self.workspace.root.rglob('*.sqlite3'):
            self.assertNotIn(b'NEVER_KEEP_AFTER_YEAR',path.read_bytes())

    def test_e03_day_end_gap_is_explicit_only_after_last_eligible_hour(self):
        for minutes in (60, 59):
            observed = END - timedelta(minutes=minutes)
            self.archive.capture_version(source(upstream_id=str(minutes), original_proven=False,
                                                published_at=observed.isoformat()), observed)
        frozen = self.archive.freeze(START, END)
        self.assertEqual(len(frozen['versions']), 2)  # retain both observations, not two due tasks
        gap, = frozen['gaps']
        self.assertEqual(gap['reason'], 'next_tick_outside_window')
        self.assertEqual(gap['source_id'], frozen['versions'][1]['source']['id'])
        self.assertEqual(gap['start'], frozen['versions'][1]['visible_at'])
        self.assertEqual(datetime.fromisoformat(gap['end']), END)

    def test_e03_old_context_is_named_but_never_inserted_into_replay(self):
        self.archive.capture_version(source(published_at='2026-09-11',original_proven=True),END)
        m=self.archive.freeze(START,END)
        self.assertFalse(m['versions'])
        self.assertEqual(len(m['prior_sources']),1)
        self.assertNotIn('wskazówka',str(m))

    def test_e03_verify_learner_before_bodies_and_do_not_fetch_uncertain_read_dates(self):
        reader = Reader()
        reader.failure = False
        reader.history_learner=lambda: dict(LEARNER, id='other')
        with self.assertRaisesRegex(ValueError,'learner_mismatch'):
            backfill(reader, START, END, self.archive)
        self.assertEqual(reader.read,[])
        reader.history_learner=lambda: LEARNER
        reader.items=[dict(reader.items[0],messageId=str(n),**changes) for n,changes in enumerate((
            {'readDate':None}, {'readDate':'2020-01-01'}, {'readDate':'2099-01-01'}, {'sendDate':None},
            {'readDate':'2026-12-15T10:00:00+01:00'}))]
        with simulated_time(END):
            backfill(reader, START, END, self.archive)
        self.assertEqual(reader.read,['4'])
        reasons={gap['reason'] for gap in self.archive.freeze(START,END)['gaps']}
        self.assertTrue({'unread_risk','unknown_message_date'} <= reasons)

    def test_e03_moving_page_head_is_not_a_completed_scan(self):
        reader = Reader()
        reader.failure = False
        pages = reader.messages
        def messages(limit,page):
            rows,total = pages(limit,page)
            if page==1 and len(reader.pages)>1:
                rows[0] = dict(rows[0],messageId='changed')
            return rows,total
        reader.messages=messages
        with simulated_time(END), self.assertRaisesRegex(ValueError,'page_changed'):
            backfill(reader,START,END,self.archive)
        self.assertFalse(self.archive.checkpoint().get('done'))
        reader.messages=pages
        with simulated_time(END):
            backfill(reader,START,END,self.archive)
        self.assertEqual(len(reader.read),101)

    def test_e03_archive_error_evidence_is_timed_and_recovered_without_losing_the_gap(self):
        store=AppStore(self.active,config=TEST_CONFIG)
        self.addCleanup(store.close)
        store.ingest_sources(dict(learner=LEARNER,sources=[],complete_kinds=[]),START)
        attach_capture(store,self.workspace)
        instant=START+timedelta(days=4,hours=9)
        with patch.object(Archive,'capture_store',side_effect=OSError('private details')):
            self.assertEqual(capture_before_retention(store,instant),'archive_gap')
        self.assertEqual(capture_before_retention(store,instant+timedelta(hours=1)),'ok')
        gaps=self.archive.freeze(START,END)['gaps']
        gap, = [g for g in gaps if g['reason']=='archive_gap']
        self.assertEqual(datetime.fromisoformat(gap['start']),instant)
        self.assertEqual(datetime.fromisoformat(gap['end']),instant+timedelta(hours=1))
        self.assertNotIn('private details',str(gap))

    def test_e03_report_only_the_intersection_of_archived_gaps_and_requested_dates(self):
        a = self.archive
        start = END - timedelta(days=15)
        a.gap('announcement', 'list_gap', start='2026-09-01', end='2026-12-17')
        a.gap('message', 'archive_gap', start='2026-11-30', end='2026-12-02T10:27:04+01:00')
        a.gap('message', 'before', start='2026-11-30', end='2026-12-01')
        a.gap('message', 'after', start='2026-12-16', end='2026-12-17')
        gaps = {g['reason']:g for g in a.freeze(start,END)['gaps']}
        self.assertEqual({'archive_gap','list_gap'}, set(gaps))
        for gap in gaps.values():
            self.assertEqual(datetime.fromisoformat(gap['start']), start)
        self.assertEqual(datetime.fromisoformat(gaps['list_gap']['end']), END)
        self.assertEqual(gaps['archive_gap']['end'], '2026-12-02T10:27:04+01:00')
        # A partial report must not shorten the permanent evidence.
        full = next(g for g in a.freeze(START,END)['gaps'] if g['reason']=='list_gap')
        self.assertEqual(datetime.fromisoformat(full['start']), START)

    def test_e04_missing_publication_never_uses_the_event_as_evidence_of_availability(self):
        a = self.archive
        start = END - timedelta(days=15)
        for i, event, seen in [(1,'2026-12-05',END + timedelta(days=1)),
                               (2,'2026-12-07',start + timedelta(days=1)),
                               (3,'2026-12-22',END + timedelta(days=3))]:
            a.capture_version(source('school_event', upstream_id='late-'+str(i), published_at=None,
                                     metadata={'event_start':event}), seen)
        data = a.freeze(start,END)
        version, = data['versions']
        self.assertEqual(version['source']['upstream_id'], 'late-2')
        self.assertEqual(datetime.fromisoformat(version['visible_at']), start + timedelta(days=1))
        gaps = data['gaps']
        self.assertEqual(2,len(gaps))
        self.assertTrue(all(g['kind']=='school_event' and g['reason']=='unknown_publication'
                            and datetime.fromisoformat(g['start'])==start for g in gaps))
        self.assertEqual({END,start+timedelta(days=1)}, {datetime.fromisoformat(g['end']) for g in gaps})
        self.assertNotIn('late-1',str(data))
