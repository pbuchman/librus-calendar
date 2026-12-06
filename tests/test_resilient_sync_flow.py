"""One real controller and collector pipeline fed fictional Librus and Calendar data."""
from datetime import timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.core import AppStore
from app.incidents import read_incident
from app.source_collectors import collect_sources
from app.sync import SyncController
from test_agenda import action, item
from test_agenda_integration import Calendar
from test_source_collectors import CURRENT, FakeClient, calendar_cell, detail, detail_with_time_range
from test_support import TEST_CONFIG


class School(FakeClient):
    def collect_sources(self, **options):
        return collect_sources(self, **options)

    def messages(self, *, limit, page):
        return [{'messageId': 'exam', 'topic': 'Exam', 'readDate': 'seen',
                 'senderName': 'Example Teacher', 'sendDate': CURRENT.isoformat()}], 1

    def message(self, mid):
        return {'message_id': mid, 'subject': 'Exam', 'sender': 'Example Teacher',
                'sent_at': CURRENT.isoformat(), 'text': 'Class 5b has a test on 16 May.',
                'read_date_returned': 'seen'}


def school_plan(snapshot):
    items = []
    for source in snapshot['sources']:
        ref = [{'source_id': source['id'], 'source_hash': source['content_hash']}]
        if source['kind'] == 'message' or source['title'] == 'School fair':
            items.append(item(snapshot, sources=ref, action=dict(action(),
                title=source['title'], start='2028-05-16')))
        elif source['title'] == 'Trip' and not any(
                ref['source_id'] == source['id'] for entry in snapshot['agenda'] for ref in entry['links']):
            items.append(item(snapshot, 'review', sources=ref, review_change='create',
                              action=dict(action(), title='Trip', start='2028-05-16',
                                          temporal_kind='event', activity_scope='unknown')))
        else:
            items.append(item(snapshot, 'ignore', sources=ref, action=None))
    return items


class ResilientSyncFlowTests(unittest.TestCase):
    def test_isolated_trip_gap_does_not_delay_other_writes_or_reopen_them_on_recovery(self):
        school = School()
        trip = '/terminarz/szczegoly/87001'
        school.events[(2028, 5)] = {16: calendar_cell('Trip', trip) +
                                   calendar_cell('School fair', '/terminarz/szczegoly/87002')}
        school.details[trip] = detail_with_time_range('08:00 - 15:99')
        school.details['/terminarz/szczegoly/87002'] = detail()
        calendar = Calendar(school_plan)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'state.sqlite3'
            store = AppStore(path, config=TEST_CONFIG)
            self.addCleanup(store.close)
            store.set_writes_paused(False)
            for hour in range(6):
                now = CURRENT + timedelta(hours=hour)
                if hour == 5:
                    school.details[trip] = detail_with_time_range('08:00 - 15:30')
                with patch('app.core.utcnow', return_value=now.isoformat()), \
                     patch('app.sync.utcnow', return_value=now.isoformat()):
                    result = SyncController(store, school, calendar).run(current=now, scheduled=True)
                diagnostics = read_incident(path, run=result['run_id'])['collection']
                self.assertEqual(diagnostics['coverage']['school_event']['partial'], int(hour < 5))
                self.assertEqual(diagnostics['alerting'], int(2 <= hour < 5), (hour, diagnostics['gaps']))
                self.assertEqual(len(calendar.writes), 2)
                if hour == 0:
                    self.assertTrue(any(row['status'] == 'review' and 'Trip' in row['title']
                                        for row in store.list_proposals()))
                if hour == 4:
                    self.assertEqual(diagnostics['gaps'][0]['attempts'], 5)
            self.assertEqual(diagnostics['open'], 0)
            self.assertEqual(diagnostics['gaps'][0]['recovered_run'], result['run_id'])
