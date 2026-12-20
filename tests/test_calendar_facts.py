"""Fictional exact-version evidence for shared Calendar logistics."""

from contextlib import closing
import json
import sqlite3
from threading import RLock
from types import SimpleNamespace
import unittest

from app.agenda_incremental import source_version
from app.calendar_facts import facts_for, store_facts


DAY = '2030-03-18'


def school_source(key='class', *, lesson='4', day=DAY):
    return dict(id=f'school_event:{key}', content_hash=f'hash-{key}', status='analyzed',
                learner_id='fictional-pupil', kind='school_event', deleted=False, text='Fikcyjne ćwiczenia',
                metadata={'fields': {'nr lekcji': lesson, 'opis': 'Prywatny opis'}, 'event_start': day})


def proposal_for(*sources, temporal_kind='event', start=DAY):
    return dict(agenda_source_versions=[source_version(row) for row in sources],
                agenda_sources=[dict(source_id=row['id'], source_hash=row['content_hash']) for row in sources],
                agenda_learner={'id': 'fictional-pupil'}, canonical_action_id='fictional-event',
                kind='create', temporal_kind=temporal_kind, start=start, all_day=len(start) == 10)


class CalendarFactsTests(unittest.TestCase):
    def test_exact_lesson_on_calendar_day_and_deadline(self):
        source = school_source(day='2030-03-17T23:30:00Z')
        for temporal_kind in ('event', 'deadline'):
            with self.subTest(temporal_kind=temporal_kind):
                proposal = proposal_for(source, temporal_kind=temporal_kind)
                self.assertEqual({'lesson': '4'}, facts_for(proposal, [source]))
        self.assertEqual({}, facts_for(proposal_for(source, start='2030-03-17'), [source]))

    def test_lesson_is_positive_structured_value_only(self):
        for value in ('0', '4–5', '4. lekcja', ' 4 ', 4, '٤', None):
            with self.subTest(value=value):
                source = dict(school_source(lesson=value), text='Zadanie na 4. lekcji o 09:00')
                self.assertEqual({}, facts_for(proposal_for(source), [source]))

    def test_conflicting_exact_lessons_require_review(self):
        source = school_source()
        equivalent = school_source('another', lesson='04')
        conflict = school_source('conflict', lesson='5')
        proposal = proposal_for(source, equivalent, conflict)
        self.assertEqual({'lesson': '4'}, facts_for(proposal, [source, equivalent]))
        with self.assertRaisesRegex(ValueError, 'Conflicting lesson numbers'):
            facts_for(proposal, [source, conflict])

    def test_stale_partial_unavailable_and_unbound_sources_cannot_authorize_facts(self):
        source = school_source()
        partial = dict(source, metadata=dict(source['metadata'], partial_fields=['lesson']))
        proposal = proposal_for(source)
        for current in (dict(source, content_hash='different'), dict(source, deleted=True),
                        dict(source, status='retained'), dict(source, status='failed'),
                        dict(source, observation_unavailable=True), dict(source, text=''),
                        dict(source, learner_id='another-pupil'), partial, school_source('unbound')):
            with self.subTest(source=current):
                self.assertEqual({}, facts_for(proposal, [current]))
        self.assertEqual({}, facts_for(proposal_for(partial), [partial]))
        self.assertEqual({}, facts_for(dict(proposal, agenda_source_versions=[]), [source]))

    def test_store_uses_bound_school_source_even_with_historical_sidecar(self):
        source = school_source()
        proposal = proposal_for(source)
        with closing(sqlite3.connect(':memory:')) as db:
            store = SimpleNamespace(db=db, lock=RLock(), get_source={source['id']: source}.get)
            self.assertEqual({'lesson': '4'}, store_facts(store, proposal))
            db.execute('CREATE TABLE parent_calendar(action_id TEXT, case_id TEXT, kind TEXT, sources TEXT)')
            db.execute('CREATE TABLE parent_cases(id TEXT, learner TEXT, schedule TEXT)')
            refs = proposal['agenda_source_versions']
            schedule = dict(status='confirmed', participation='confirmed', sources=refs,
                            meeting='2030-03-18T07:25:00Z')
            db.execute('INSERT INTO parent_cases VALUES (?,?,?)',
                       ('case', 'fictional-pupil', json.dumps(schedule)))
            db.execute('INSERT INTO parent_calendar VALUES (?,?,?,?)',
                       ('fictional-event', 'case', 'event', json.dumps(refs)))
            self.assertEqual({'lesson': '4'}, store_facts(store, proposal))
