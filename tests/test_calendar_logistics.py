from datetime import datetime, timedelta, timezone
import unittest

from app.calendar_logistics import project, render
from app.core import WARSAW, event_body, normalize_proposal


NOW = datetime(2032, 1, 1, tzinfo=WARSAW)
DAY = '2032-02-20'


def at(clock, day=DAY):
    return f'{day}T{clock}:00+01:00'


def proposal(**patch):
    return normalize_proposal(dict({
        'kind': 'create',
        'activity_scope': 'school',
        'confidence': 'high',
        'title': 'Zajęcia w pracowni',
        'description': 'Przynieś zeszyt.',
        'start': at('09:00'),
    }, **patch), NOW)


def body(item):
    return event_body(item, {'id': 'example'}, 'librus-calendar:example', NOW.isoformat())


class CalendarLogisticsTests(unittest.TestCase):
    def test_01_exact_times(self):
        source = proposal()
        item = project(source, dict(meeting_at=at('08:15'), departure_at=at('08:30'),
                                    event_start_at=at('09:00'), end_at=at('12:45'),
                                    end_precision='exact', participation='confirmed'))
        event = body(item)
        self.assertEqual(event['start'], {'dateTime': at('08:15'), 'timeZone': 'Europe/Warsaw'})
        self.assertEqual(event['end'], {'dateTime': at('12:45'), 'timeZone': 'Europe/Warsaw'})
        self.assertFalse(item['default_duration'])
        self.assertEqual(source['start'], at('09:00'))
        self.assertNotIn('calendar_facts', source)
        for line in ('Przybycie o 08:15', 'Wyjazd o 08:30', 'Początek wydarzenia o 09:00',
                     'Koniec o 12:45', 'Udział potwierdzony.', 'Przynieś zeszyt.'):
            self.assertIn(line, event['description'])

    def test_02_unknown_end_is_visible_before_opening_event(self):
        item = project(proposal(title='Z' * 310, description='Notatka o 16:00.'),
                       dict(return_precision='unknown', participation='unconfirmed',
                            return_at=at('15:00')))
        event = body(item)
        self.assertEqual(event['end']['dateTime'], at('10:00'))
        self.assertEqual(len(event['summary'].removeprefix('[Librus] ')), 241)
        self.assertTrue(event['summary'].endswith('koniec nieznany'))
        self.assertIn('Czas trwania 60 minut przyjęty automatycznie', event['description'])
        self.assertIn('koniec nieznany', event['description'])
        self.assertIn('Udział niepotwierdzony.', event['description'])
        self.assertNotIn('15:00', event['description'])
        self.assertIn('Notatka o 16:00.', event['description'])
        exact = project(proposal(end=at('13:00')), {'return_precision': 'unknown'})
        self.assertEqual(body(exact)['end']['dateTime'], at('13:00'))

    def test_03_approximate_return_is_labelled(self):
        item = project(proposal(), dict(return_at=at('15:40'), return_precision='approximate'))
        event = body(item)
        self.assertEqual(event['end']['dateTime'], at('15:40'))
        self.assertIn('Powrót około 15:40', event['description'])
        self.assertNotIn('koniec nieznany', event['summary'])
        self.assertNotIn('60 minut', event['description'])

    def test_04_end_and_later_return_are_both_visible(self):
        item = project(proposal(), dict(end_at=at('12:45'), end_precision='exact',
                                        return_at=at('13:20'), return_precision='exact'))
        event = body(item)
        self.assertEqual(event['end']['dateTime'], at('13:20'))
        self.assertIn('Koniec o 12:45', event['description'])
        self.assertIn('Powrót o 13:20', event['description'])

        estimate = project(proposal(), dict(end_at=at('12:45'), return_at=at('13:20'),
                                             return_precision='approximate'))
        self.assertEqual(body(estimate)['end']['dateTime'], at('13:20'))
        self.assertIn('Powrót około 13:20', body(estimate)['description'])

    def test_05_distinct_meeting_departure_and_destination(self):
        facts = dict(meeting_at=at('08:20'), meeting_place='Główne wejście',
                     departure_at=at('08:30'), departure_place='Zatoka przy parku',
                     destination='Centrum nauki', internal_note='prywatny kontekst')
        item = project(proposal(), facts)
        details = body(item)['description']
        self.assertIn('Zbiórka o 08:20 · Główne wejście', details)
        self.assertIn('Wyjazd o 08:30 · Zatoka przy parku', details)
        self.assertIn('Miejsce docelowe · Centrum nauki', details)
        self.assertNotIn('prywatny kontekst', details)
        self.assertNotIn('internal_note', item['calendar_facts'])

    def test_06_earliest_milestone_is_start_unless_human_controlled(self):
        original = proposal(start=at('10:00'), end=at('14:00'))
        facts = dict(meeting_at=at('07:30'), departure_at=at('08:00'), event_start_at=at('10:00'))
        for supplied, expected in ((facts, '07:30'),
                                   ({key: value for key, value in facts.items() if key != 'meeting_at'}, '08:00'),
                                   ({'event_start_at': facts['event_start_at']}, '10:00'),
                                   ({}, '10:00')):
            with self.subTest(facts=supplied):
                event = body(project(original, supplied))
                self.assertEqual(event['start']['dateTime'], at(expected))
                self.assertEqual(event['end']['dateTime'], at('14:00'))
        for flag in ('user_approved', 'user_edited'):
            with self.subTest(flag=flag):
                approved = proposal(title='Mój wpis', start=at('09:30'), end=at('12:00'), **{flag: True})
                event = body(project(approved, {**facts, 'return_at': at('14:00')}))
                self.assertEqual(event['summary'], '[Librus] Mój wpis')
                self.assertEqual(event['start']['dateTime'], at('09:30'))
                self.assertEqual(event['end']['dateTime'], at('12:00'))
        edited_default = project(proposal(title='Mój wpis', user_edited=True), facts)
        self.assertEqual(render(edited_default)[0], 'Mój wpis')

    def test_07_all_day_events_and_deadlines_stay_date_only(self):
        for kind in ('event', 'deadline'):
            with self.subTest(kind=kind):
                due = at('18:30') if kind == 'deadline' else None
                original = proposal(temporal_kind=kind, start=DAY, all_day=True, due_at=due)
                item = project(original, dict(meeting_at=at('08:00'), lesson='4'))
                event = body(item)
                self.assertEqual(event['start'], {'date': DAY})
                self.assertEqual(event['end'], {'date': '2032-02-21'})
                self.assertNotIn('60 minut', event['description'])
                self.assertIn('4. lekcja', event['description'])
                self.assertEqual(item['due_at'], due)
                if due:
                    self.assertIn('do 18:30', event['summary'])

    def test_08_numeric_lesson_once(self):
        for text in ('Przynieś zeszyt.', '3. lekcja\nPrzynieś zeszyt.'):
            with self.subTest(text=text):
                item = project(proposal(description=text), {'lesson': '3'})
                event = body(item)
                self.assertEqual(event['description'].count('3. lekcja'), 1)
                self.assertIn(text, event['description'])
        event = body(project(proposal(description='Numer lekcji: 3\nPrzynieś zeszyt.'), {'lesson': '3'}))
        self.assertIn('3. lekcja\nPrzynieś zeszyt.', event['description'])
        self.assertNotIn('Numer lekcji', event['description'])
        for lesson in ('trzecia', '0', '-1', '3. lekcja'):
            with self.subTest(lesson=lesson), self.assertRaises(ValueError):
                project(proposal(), {'lesson': lesson})

    def test_09_later_confirmation_replaces_technical_block(self):
        original = dict(proposal(), canonical_action_id='same-action')
        first = project(original, dict(meeting_at=at('08:40'), return_precision='unknown'))
        revised = project(first, dict(meeting_at=at('08:40'), return_at=at('14:10'),
                                      return_precision='exact'))
        self.assertEqual(first['canonical_action_id'], revised['canonical_action_id'])
        self.assertEqual(first['start'], revised['start'])
        self.assertEqual(first['end'], at('09:40'))
        self.assertTrue(first['default_duration'])
        self.assertEqual(body(revised)['end']['dateTime'], at('14:10'))
        self.assertNotIn('koniec nieznany', body(revised)['summary'])
        self.assertNotIn('60 minut', body(revised)['description'])
        self.assertEqual(project(revised), revised)

    def test_10_invalid_chronology_requires_review(self):
        for facts in (
            dict(end_at=at('12:00'), return_at=at('11:00')),
            dict(meeting_at=at('09:30'), departure_at=at('08:30')),
            dict(departure_at=at('08:30'), event_start_at=at('09:00'), return_at=at('08:55')),
            dict(meeting_at=at('08:30'), event_start_at=at('10:00')),
            dict(meeting_at=at('09:00'), end_at=at('09:00')),
        ):
            with self.subTest(facts=facts), self.assertRaises(ValueError):
                project(proposal(), facts)

    def test_11_return_after_midnight_carries_date(self):
        next_day = '2032-02-21'
        item = project(proposal(start=at('23:30')), dict(return_at=at('00:45', next_day)))
        event = body(item)
        self.assertEqual(event['end']['dateTime'], at('00:45', next_day))
        self.assertIn('Powrót o 21.02.2032 00:45', event['description'])

    def test_12_technical_duration_is_elapsed_time_across_both_dst_changes(self):
        for start, end in (
            ('2032-03-28T01:30:00+01:00', '2032-03-28T03:30:00+02:00'),
            ('2032-10-31T02:30:00+02:00', '2032-10-31T02:30:00+01:00'),
        ):
            with self.subTest(start=start):
                item = project(proposal(start=start), dict(meeting_at=start))
                event = body(item)
                self.assertEqual(event['start']['dateTime'], start)
                self.assertEqual(event['end']['dateTime'], end)
                elapsed = (datetime.fromisoformat(end).astimezone(timezone.utc)
                           - datetime.fromisoformat(start).astimezone(timezone.utc))
                self.assertEqual(elapsed, timedelta(hours=1))
        for invalid in ('2032-03-28T02:30:00', '2032-10-31T02:30:00'):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                project(proposal(), {'meeting_at': invalid})
