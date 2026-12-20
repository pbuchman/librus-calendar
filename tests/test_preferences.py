"""Existing preference history survives retirement without granting write authority."""
import json
from pathlib import Path
import tempfile
import unittest

from app.core import AppStore
from test_core import NOW, message, proposal
from test_support import TEST_CONFIG


class RetiredPreferencesTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / 'private' / 'state.sqlite3'
        self.store = AppStore(self.path, config=TEST_CONFIG)
        self.addCleanup(lambda: self.store.close())
        self.store.set_writes_paused(False)
        self.store.save_message(message())

    def seed_proof(self, item, kind):
        evidence = {'case_id': 'historical-case'} if kind == 'participation_proof' else {'outcome': 'accept'}
        with self.store.db:
            self.store.db.execute('UPDATE proposals SET payload=? WHERE id=?',
                                  (json.dumps(dict(item, **{kind: evidence})), item['id']))

    def test_existing_rows_and_exact_human_edits_survive_without_learning(self):
        self.store.set_setting('preference_learning', '{"enabled":true}')
        old_example = ('historical', '{"outcome":"accept"}', NOW.isoformat())
        with self.store.db:
            self.store.db.execute('INSERT INTO preference_examples VALUES (?,?,?)', old_example)
        self.store.close()
        self.store = AppStore(self.path, config=TEST_CONFIG)

        item = self.store.save_proposals('1', [proposal(needs_review=True)], NOW)[0]
        self.seed_proof(item, 'preference_decision')
        approved = self.store.resolve_proposal(item['id'], 'approve', {'title': 'Mój tytuł'}, current=NOW)
        operation = self.store.queue_operations(NOW)[0]

        self.assertTrue(approved['user_approved'])
        self.assertEqual(operation['event']['summary'], '[Librus] Mój tytuł')
        self.assertTrue(self.store.claim_operation(operation['operation_id'], operation))
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM decision_intents').fetchone()[0], 1)
        self.assertEqual([tuple(row) for row in self.store.db.execute('SELECT * FROM preference_examples')],
                         [old_example])
        self.assertNotIn('preferences', self.store.status())

    def test_never_attempted_legacy_automatic_evidence_cannot_queue_or_dispatch(self):
        first, second = self.store.save_proposals('1', [
            proposal(), proposal(start='2030-11-11T09:00:00+01:00')
        ], NOW)
        operations = {op['proposal_id']: op for op in self.store.queue_operations(NOW)}
        self.seed_proof(first, 'preference_decision')
        self.seed_proof(second, 'participation_proof')

        op = operations[first['id']]
        self.assertFalse(self.store.claim_operation(op['operation_id'], op))
        self.assertEqual(self.store.queue_operations(NOW), [])
        self.assertEqual(self.store.pending_operations(), [])
        for item in (first, second):
            result = self.store.get_proposal(item['id'])
            self.assertEqual(result['status'], 'review')
            self.assertIn('Legacy automatic participation', result['review_reason'])

    def test_unknown_legacy_write_stays_available_for_read_only_reconciliation(self):
        item = self.store.save_proposals('1', [proposal()], NOW)[0]
        operation = self.store.queue_operations(NOW, direct_calendar=True)[0]
        self.assertTrue(self.store.claim_operation(operation['operation_id'], operation))
        self.assertEqual(self.store.recover_interrupted(), 1)
        self.seed_proof(item, 'preference_decision')

        self.assertEqual(self.store.queue_operations(NOW, direct_calendar=True), [])
        self.assertEqual(self.store.reconcile_operations(), [dict(operation, reconcile_only=True)])
        self.assertEqual(self.store.get_proposal(item['id'])['status'], 'pending')
        self.assertFalse(self.store.claim_operation(operation['operation_id'], operation))
