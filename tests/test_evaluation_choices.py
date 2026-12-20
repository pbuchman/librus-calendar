"""The human choice stream records exact historical decisions for replay."""
from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.core import AppStore, WARSAW
from app.evaluation_choices import (ChoiceStream, match_choice,
                                    migration_report, row_candidate, CUTOFF)
from app.evaluation_state import simulated_time
from test_offer_groups import MESSAGE, option, NOW
from test_support import TEST_CONFIG


class ChoiceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = AppStore(Path(tmp.name) / 'fictional.sqlite3', config=TEST_CONFIG)
        self.addCleanup(self.store.close)
        self.stream = ChoiceStream.enable(self.store)

    def proposal(self, mid):
        self.store.save_message(dict(MESSAGE, id=mid))
        proposed = option()
        proposed.pop('alternative_group')
        proposed.pop('alternative_group_evidence')
        self.store.save_proposals(mid, [proposed], NOW)
        return self.store.db.execute('SELECT id FROM proposals WHERE message_id=?', (mid,)).fetchone()[0]

    def test_e07_boundary_same_transaction_manual_edit_and_changed_proposal(self):
        early, late = self.proposal('a'), self.proposal('b')
        with simulated_time(CUTOFF - timedelta(microseconds=1)):
            self.store.resolve_proposal(early, 'ignore', current=NOW)
        original = row_candidate(self.store.db.execute('SELECT * FROM proposals WHERE id=?', (late,)).fetchone())
        with simulated_time(CUTOFF):
            self.store.resolve_proposal(late, 'approve', {'start': '2030-03-08T17:00:00+01:00'}, current=NOW)
        fact, = self.stream.choices_until(CUTOFF)
        self.assertIn('17:00', fact['edits']['start'])
        self.assertEqual(match_choice(fact, [dict(original, id='other')])['status'], 'matched')
        other = row_candidate(self.store.db.execute('SELECT * FROM proposals WHERE id=?', (late,)).fetchone())
        self.assertEqual(match_choice(fact, [other])['status'], 'missing')
        self.assertEqual(match_choice(fact, [original, original])['status'], 'ambiguous')
        self.assertEqual(match_choice(dict(fact, verified=False), [original])['status'], 'missing_revision')
        with self.store.db:
            self.store.db.execute('DELETE FROM activity_facts')
        self.assertEqual(self.stream.choices_until(CUTOFF + timedelta(days=100)), [fact])
        self.assertNotIn(MESSAGE['text'], json.dumps(fact, ensure_ascii=False))
        pid = self.proposal('c')
        before = self.store.get_proposal(pid)
        with simulated_time(NOW), patch.object(ChoiceStream, 'record', side_effect=OSError('fixture')):
            with self.assertRaises(OSError):
                self.store.resolve_proposal(pid, 'ignore', current=NOW)
        self.assertEqual(before, self.store.get_proposal(pid))

    def test_e07_uncorroborated_legacy_fact_report_is_read_only(self):
        pid = self.proposal('old')
        self.store.evaluation_choices = None
        with simulated_time(NOW):
            self.store.resolve_proposal(pid, 'ignore', current=NOW)
        before = self.store.db.total_changes
        report = migration_report(self.store.db)
        self.assertEqual(len(report), 1)
        self.assertEqual(report[0]['reason'], 'missing_revision')
        self.assertEqual(self.store.db.total_changes, before)

    def test_e07_match_exact_historical_preimage_not_changed_current_payload(self):
        from app.agenda import materialize_plan, assemble_agenda_snapshot
        from test_agenda import item, plan, action
        self.store.evaluation_choices = None
        self.store.ingest_sources(dict(learner={'id': 'example', 'class_id': 'example'},
                                       sources=[], complete_kinds=[]), NOW)
        for i, decision in enumerate(('approve', 'ignore')):
            with simulated_time(NOW + timedelta(minutes=i)):
                self.store.save_message(dict(MESSAGE, id=f'old-{i}'))
                snapshot = assemble_agenda_snapshot(self.store, {}, current=NOW)
                ref = next(x for x in snapshot['sources'] if x['id'] == f'message:old-{i}')
                task = item(snapshot, operation='review', review_change='create',
                            action={**action(), 'title': 'Fikcyjne ćwiczenie'},
                            sources=[{'source_id': ref['id'], 'source_hash': ref['content_hash']}])
                result = materialize_plan(self.store, snapshot, plan(snapshot, [task]), {}, current=NOW)
                pid = result['items'][0]['proposal_id']
            with simulated_time(NOW + timedelta(minutes=i, seconds=17)):
                self.store.resolve_proposal(pid, decision, current=NOW)
        before = self.store.db.total_changes
        records = migration_report(self.store.db)
        self.assertEqual([x['verified'] for x in records], [True, True])
        self.assertEqual(self.store.db.total_changes, before)
        with self.store.db:
            self.store.db.execute("UPDATE activity_facts SET version='altered' WHERE kind='human_decision'")
        self.assertFalse(any(f['verified'] for f in migration_report(self.store.db)))

    def test_e07_undated_legacy_refusal_is_verified_only_with_the_exact_preimage(self):
        from app import activity
        from app.agenda import materialize_plan, assemble_agenda_snapshot
        from app.core import utcnow
        from app.data_admin import remember_decision
        from test_agenda import item, plan
        self.store.evaluation_choices = None
        self.store.ingest_sources(dict(learner={'id':'example','class_id':'example'},
                                       sources=[], complete_kinds=[]), NOW)
        for i in range(2):
            stamp = NOW + timedelta(hours=i)
            with simulated_time(stamp):
                self.store.save_message(dict(MESSAGE, id=f'old-undated-{i}'))
                snapshot = assemble_agenda_snapshot(self.store, {}, current=stamp)
                ref = next(x for x in snapshot['sources'] if x['id'] == f'message:old-undated-{i}')
                task = item(snapshot, operation='review', review_change='create', action=None,
                            sources=[{'source_id':ref['id'],'source_hash':ref['content_hash']}])
                result = materialize_plan(self.store, snapshot, plan(snapshot,[task]), {}, current=stamp)
                pid = result['items'][0]['proposal_id']
            original = self.store.get_proposal(pid)
            self.assertEqual(original['title'],'Termin lub zastosowanie do potwierdzenia')
            self.assertIsNone(original['start'])
            # Seed the revision and effects recorded by the old undated card.
            with simulated_time(stamp + timedelta(minutes=5)), self.store.db:
                row = self.store.db.execute('SELECT * FROM proposals WHERE id=?', (pid,)).fetchone()
                rejected = dict(original, status='ignored', user_rejected=True)
                self.store.db.execute("UPDATE proposals SET payload=?,status='ignored',updated_at=? WHERE id=?",
                                      (json.dumps(rejected, ensure_ascii=False), utcnow(), pid))
                remember_decision(self.store, row, rejected, original=original)
                activity.decision(self.store.db, row, 'ignore', utcnow())
            if i:
                with self.store.db:
                    self.store.db.execute("UPDATE proposals SET payload=json_remove(payload,'$.agenda_source_versions') WHERE id=?",(pid,))
        before = self.store.db.total_changes
        good,bad = migration_report(self.store.db)
        self.assertTrue(good['verified'])
        self.assertEqual(good['decision'],'ignore')
        self.assertIsNone(good['proposed']['start'])
        self.assertFalse(bad['verified'])
        self.assertEqual(bad['reason'],'missing_revision')
        self.assertEqual(self.store.db.total_changes,before)

    def test_e07_decision_survives_activity_cleanup(self):
        with simulated_time(NOW):
            self.store.resolve_proposal(self.proposal('prior'), 'ignore', current=NOW)
        from app.activity import start
        with self.store.db:
            start(self.store.db, 'test', 'timer', False, (NOW + timedelta(days=91)).isoformat())
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM activity_facts").fetchone()[0], 0)
        self.assertEqual(len(self.stream.choices_until(NOW + timedelta(days=100))), 1)

    def test_e08_group_of_three_records_one_decision_with_the_exact_members(self):
        self.store.save_message(MESSAGE)
        self.store.save_proposals(MESSAGE['id'], [option(f'2030-03-{n:02}T16:00:00+01:00') for n in (8, 10, 12)], NOW)
        group, = self.store.list_proposal_groups(current=NOW)
        selected = group['members'][1]['id']
        with simulated_time(NOW):
            self.store.resolve_proposal_group(group['id'], 'select', selected, group['revision'], current=NOW)
            for reason in ('exception', 'duplicate'):
                self.store.resolve_proposal(self.proposal(reason), 'ignore', current=NOW, reason=reason)
        facts = self.stream.choices_until(NOW)
        self.assertEqual(len(facts), 3)
        selection, = [fact for fact in facts if fact['kind'] == 'offer']
        self.assertEqual(selection['decision'], 'select')
        self.assertEqual(len(selection['alternatives']), 3)
        self.assertEqual(selection['action']['start'][:10], '2030-03-10')
        self.assertEqual({fact['reason'] for fact in facts if fact['kind'] == 'proposal'},
                         {'exception', 'duplicate'})
