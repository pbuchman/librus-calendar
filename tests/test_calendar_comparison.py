"""Exercise Calendar comparisons from the rendered form to the queued operation."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.core import AppStore
from app.web import create_app
from test_core import NOW, message, proposal
from test_review_forms import ProposalInputs
from test_support import TEST_CONFIG, event_fingerprint


class CalendarComparisonTests(unittest.TestCase):
    def prepare(self, kind='update', **changes):
        directory = self.enterContext(TemporaryDirectory())
        self.store = self.enterContext(closing(AppStore(Path(directory) / 'state.db', config=TEST_CONFIG)))
        self.store.save_message(message())
        self.store.save_proposals('1', [proposal()], NOW)
        create, = self.store.queue_operations(NOW)
        self.store.set_writes_paused(False)
        self.assertTrue(self.store.claim_operation(create['operation_id']))
        self.snapshot = dict(create['event'], id='school-trip')
        self.store.record_result(create['operation_id'], dict(status='applied', event_id='school-trip',
                                 snapshot=self.snapshot, fingerprint=event_fingerprint(self.snapshot)))
        self.store.save_message(message('2'))
        item, = self.store.save_proposals('2', [proposal(kind=kind, event_id='school-trip', **changes)], NOW)
        self.pid = item['id']
        self.action = 'confirm_cancel' if kind == 'cancel' else 'approve'
        self.client = self.enterContext(TestClient(
            create_app(self.store, lambda: None, allow_local=True, config=TEST_CONFIG, now=lambda: NOW),
            base_url='http://testserver', client=('127.0.0.1', 1234)))
        self.endpoint = '/proposals/' + self.pid

    def pages(self):
        for url in ('/actions/' + self.pid, '/review'):
            page = self.client.get(url)
            self.assertEqual(page.status_code, 200)
            yield page.text

    def submit(self, fields):
        return self.client.post(self.endpoint, data={**fields, 'action': self.action},
                                headers={'origin': 'http://testserver'}, follow_redirects=False).status_code

    def test_manual_change_is_visible_and_bound_to_update_and_cancel(self):
        for kind in ('update', 'cancel'):
            with self.subTest(kind=kind):
                self.prepare(kind)
                if kind == 'cancel':
                    self.store.resolve_proposal(self.pid, self.action, current=NOW)
                operation, = self.store.queue_operations(NOW)
                self.assertTrue(self.store.claim_operation(operation['operation_id']))
                previous = None
                # A second observation may share a clock tick with the first.
                with patch('app.core.utcnow', return_value=NOW.isoformat()):
                    for hour in (15, 17):
                        title = f'Nowy termin zbiórki o {hour}'
                        edited = dict(self.snapshot, summary=title,
                                      start={'dateTime': f'2030-11-10T{hour}:00:00+01:00'},
                                      end={'dateTime': f'2030-11-10T{hour + 1}:00:00+01:00'})
                        fingerprint = event_fingerprint(edited)
                        self.store.record_result(operation['operation_id'], dict(
                            status='review', error='manual_edit_conflict', event_id='school-trip',
                            snapshot=edited, fingerprint=fingerprint))
                        for page in self.pages():
                            self.assertIn(title, page)
                            self.assertIn(f'{hour}:00', page)
                        if previous:
                            self.assertEqual(self.submit(previous), 409)
                            self.assertFalse(self.store.pending_operations())
                        previous = ProposalInputs(self.endpoint, page).fields
                        self.assertIn('expected_revision', previous)
                        self.assertEqual(self.store.list_events()[0]['snapshot'], self.snapshot)
                self.assertEqual(self.submit(previous), 303)
                queued, = self.store.queue_operations(NOW)
                self.assertEqual(queued['action'], kind)
                self.assertEqual(queued['expected_fingerprint'], fingerprint)
