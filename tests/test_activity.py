"""Metadata is committed with its observed change, never inferred from fetch time."""
from datetime import timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app import activity
from app.agenda_incremental import source_version
from app.cli import sync_trigger
from app.core import AppStore, digest
from app.sync import SyncController
from test_agenda import LEARNER, NOW
from test_support import TEST_CONFIG


class ActivityTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'demo.sqlite3'
        self.stamp = NOW.astimezone(timezone.utc).isoformat()
        clock = patch('app.core.utcnow', return_value=self.stamp)
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.store = AppStore(self.path, config=TEST_CONFIG)
        self.addCleanup(lambda: self.store.close())

    def facts(self, *kinds):
        return [dict(r) for r in self.store.db.execute('SELECT * FROM activity_facts ORDER BY rowid')
                if not kinds or r['kind'] in kinds]

    def announcement(self, text, deleted=False):
        self.store.ingest_sources({'learner': LEARNER, 'sources': [
            dict(kind='announcement', upstream_id='notes', learner_id=LEARNER['id'],
                 title='Materiały', text=text, metadata={}, deleted=deleted)]}, NOW)

    def test_install_twice_preserves_legacy(self):
        self.store.save_message({'id': 'older', 'text': 'Arkusz'})
        with self.store.db:
            for table in ('activity_facts', 'activity_runs', 'activity_coverage'):
                self.store.db.execute('DROP TABLE ' + table)
        self.store.close()
        self.store = AppStore(self.path, config=TEST_CONFIG)
        self.store.save_message({'id': 'older', 'text': 'Arkusz'})
        self.assertEqual(self.facts(), [])
        self.announcement('Konkurs')
        before = self.facts()
        self.clock.return_value = (NOW + timedelta(days=1)).isoformat()
        self.store.close()
        self.store = AppStore(self.path, config=TEST_CONFIG)
        self.assertEqual(self.facts(), before)
        self.assertEqual({r[0] for r in self.store.db.execute('SELECT since FROM activity_coverage')},
                         {self.stamp})

    def test_message_and_announcement_versions(self):
        self.store.note_discovered({'messageId': 'news'})
        run_id = self.store.start_sync_run(trigger='timer')
        with activity.run_context(run_id, preview=False):
            for body in ('Atrament', 'Atrament', 'Papier', 'Atrament'):
                self.store.save_message({'id': 'news', 'text': body})
                self.announcement(body)
            self.announcement('', deleted=True)
        self.assertEqual(len(self.facts()), 6)
        for kind in ('message', 'announcement'):
            rows = [r for r in self.facts() if r['source_kind'] == kind]
            self.assertEqual([r['kind'] for r in rows], ['new', 'changed', 'changed'])
            self.assertEqual({r['run_id'] for r in rows}, {run_id})
            self.assertEqual(rows[0]['version'], rows[-1]['version'])
            self.assertNotEqual(rows[0]['version'], rows[1]['version'])
            self.assertNotIn('Atrament', str(rows))
        self.assertEqual(self.facts()[0]['version'],
                         digest(source_version(self.store.get_source('message:news'))))

    def test_preview_rollback_and_expiry(self):
        preview = self.store.start_sync_run(preview=True)
        with self.assertRaises(InterruptedError), activity.run_context(preview, preview=True):
            self.store.save_message({'id': 'preview', 'text': 'Papier'})
            raise InterruptedError()
        with self.assertRaises(ValueError), self.store.db:
            activity.record(self.store.db, kind='new', subject='fictional', key='transaction', stamp=self.stamp)
            raise ValueError()
        self.assertEqual(self.facts(), [])
        self.store.save_message({'id': 'actual', 'text': 'Papier'})
        self.assertIsNone(self.facts()[0]['run_id'])
        with self.store.db:
            self.store.db.execute("INSERT INTO canonical_decisions VALUES ('decision','{}',?)", (self.stamp,))
            self.store.db.execute("INSERT INTO operations VALUES ('uncertain','proposal','{}','unknown',1,NULL,NULL,?,?)",
                                  (self.stamp, self.stamp))
        self.clock.return_value = (NOW.astimezone(timezone.utc) + timedelta(days=90)).isoformat()
        self.store.start_sync_run()
        self.assertEqual(len(self.facts()), 1)
        self.clock.return_value = (NOW.astimezone(timezone.utc) + timedelta(days=90, seconds=1)).isoformat()
        self.store.start_sync_run()
        self.assertEqual(self.facts(), [])
        self.assertFalse(self.store.db.execute('SELECT 1 FROM activity_runs WHERE run_id=?', (preview,)).fetchone())
        self.assertEqual(self.store.status()['operations_unknown'], 1)
        self.assertTrue(self.store.db.execute('SELECT 1 FROM canonical_decisions').fetchone())

    def test_trigger_requires_positive_proof_and_context_is_reset(self):
        self.assertEqual(sync_trigger(True, 'librus-sync.timer'), 'timer')
        self.assertEqual(sync_trigger(True, 'librus-calendar-dev-sync.timer'), 'timer')
        self.assertEqual(sync_trigger(True, 'librus-calendar-dev-sync.path'), 'manual')
        self.assertEqual(sync_trigger(True, ''), 'unknown')
        self.assertEqual(sync_trigger(False, 'librus-sync.timer'), 'unknown')
        controller = SyncController(self.store)
        def collect(*_):
            self.store.save_message({'id': 'observed', 'text': 'Arkusz'})
            raise InterruptedError()
        with patch.object(controller, '_run_locked', side_effect=collect), self.assertRaises(InterruptedError):
            controller.run(trigger='manual')
        self.store.save_message({'id': 'independent', 'text': 'Papier'})
        self.assertEqual([r['run_id'] for r in self.facts()], [controller.run_id, None])
        origin = self.store.db.execute('SELECT trigger,preview FROM activity_runs WHERE run_id=?',
                                       (controller.run_id,)).fetchone()
        self.assertEqual(tuple(origin), ('manual', 0))
