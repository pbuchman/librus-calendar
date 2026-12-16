"""Human choice stream is not the active application's learning ledger."""
from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.core import AppStore, WARSAW
from app.evaluation_choices import (ChoiceStream, choice_candidate, match_choice, examples_until,
                                    migration_report, row_candidate, CUTOFF)
from app.evaluation_state import simulated_time
from app.preferences import basis_outcome, preference_status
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
        self.assertFalse(preference_status(self.store.db)['enabled'])
        self.assertEqual(preference_status(self.store.db)['examples'], 0)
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
        from app.agenda import materialize_plan, assemble_agenda_snapshot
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
            with simulated_time(stamp + timedelta(minutes=5)):
                self.store.resolve_proposal(pid, 'ignore', current=stamp)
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

    def test_e07_decision_survives_activity_cleanup_and_does_not_train_active_planner(self):
        with simulated_time(NOW):
            self.store.resolve_proposal(self.proposal('prior'), 'ignore', current=NOW)
        from app.activity import start
        with self.store.db:
            start(self.store.db, 'test', 'timer', False, (NOW + timedelta(days=91)).isoformat())
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM activity_facts").fetchone()[0], 0)
        self.assertEqual(len(self.stream.choices_until(NOW + timedelta(days=100))), 1)
        self.assertFalse(preference_status(self.store.db)['enabled'])

    def test_e08_last_fifty_distinct_choices_keep_first_binding_and_respect_conflict(self):
        for i in range(51):
            with simulated_time(NOW + timedelta(seconds=i)):
                self.store.resolve_proposal(self.proposal(str(i)), 'approve' if i == 50 else 'ignore', current=NOW)
        facts = self.stream.choices_until(NOW + timedelta(minutes=5))
        self.assertEqual(len(facts), 51)
        self.assertIsNone(facts[0]['reason'])
        context = examples_until(facts, NOW + timedelta(minutes=5))
        self.assertEqual(len(context['examples']), 50)
        self.assertEqual(len(examples_until(facts, NOW)['examples']), 1)
        self.assertEqual(facts[0]['decision'], 'ignore')
        ids = [e['id'] for e in context['examples']]
        self.assertEqual(basis_outcome(context, {'outcome': 'reject', 'example_ids': ids[:2]}), 'uncertain')
        self.assertEqual(basis_outcome(context, {'outcome': 'reject', 'example_ids': ids[1:3]}), 'reject')
        context['examples'][2]['source_ids'] = context['examples'][1]['source_ids']
        self.assertEqual(basis_outcome(context, {'outcome': 'reject', 'example_ids': ids[1:3]}), 'uncertain')

    def test_e08_group_of_three_is_one_choice_and_exceptions_are_not_preferences(self):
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
        example, = examples_until(facts, NOW)['examples']
        self.assertEqual((example['outcome'], example['alternative_count']), ('accept', 3))
        self.assertEqual(example['action']['start'][:10], '2030-03-10')
        self.assertEqual(examples_until([dict(facts[0], actor='admin')], NOW)['examples'], [])
