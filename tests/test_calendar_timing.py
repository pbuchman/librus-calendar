import unittest

from app.calendar_plan import expand
from app.core import normalize_proposal
from test_agenda import NOW


class CalendarTiming(unittest.TestCase):
    def project(self, kind, day, **changes):
        a = dict(title='Oddaj klucz do 13:20', temporal_kind=kind, start=day,
                 all_day=True, end=None, due_at=None, school_cancelled=False)
        a.update(changes)
        item = dict(operation='create', action_id=None, action=a, sources=[])
        view = dict(snapshot_hash='hash', as_of_date='2031-02-14')
        plan = expand(dict(items=[item], decision_reason='ok'), view)
        return plan['items'][0]['action']

    def test_timed_deadline_projection(self):
        due = '2031-02-14T13:20:00+01:00'
        raw = self.project('deadline', due, all_day=False, due_at=due)
        saved = normalize_proposal(raw, NOW)
        self.assertEqual((saved['start'], saved['end']), ('2031-02-14','2031-02-15'))
        self.assertEqual(saved['due_at'], due)
        self.assertEqual(saved['title'].count('13:20'), 1)
        for t in ('2031-02-14T00:00:00+01:00', '2031-02-14T13:20:00+02:00',
                  '2031-03-30T02:10:00+01:00'):
            self.assertFalse(self.project('deadline', t, all_day=False, due_at=t)['all_day'])
        self.assertFalse(self.project('deadline', due, all_day=False, due_at=due.replace('13:', '14:'))['all_day'])

    def test_request_after_midnight(self):
        for published in ('2031-02-13', '2031-02-11'):
            timed = self.project('request', published)
            self.assertEqual((timed['temporal_kind'], timed['start'], timed['due_at']),
                             ('reminder', '2031-02-14', None))
            self.assertEqual(self.project('deadline', published)['start'], published)

    def test_early_action_and_due_day(self):
        for day, expected in [('2031-02-16',2), ('2031-02-14',1)]:
            items = [self.project('deadline', day)]
            if day != '2031-02-14':
                items.append(self.project('reminder', '2031-02-14'))
            self.assertEqual(len({normalize_proposal(i, NOW)['start'] for i in items}), expected)

    def test_sequence_estimate_and_unknown_end(self):
        from app.core import event_body
        start = '2031-02-14T11:05:00+01:00'
        for end, expected in [('2031-02-14T12:17:00+01:00','12:17'), (None, '12:05')]:
            raw = self.project('event', start, all_day=False, end=end, title='Pokaz',
                                description='Start o 11:30, 35 i 12 minut, szacowany koniec.' if end else '')
            normalized = normalize_proposal(raw, NOW)
            body = event_body(normalized, {'text': ''}, 'librus-calendar:test', NOW.isoformat())
            self.assertEqual(body['end']['dateTime'][11:16], expected)
            self.assertEqual(normalized['default_duration'], end is None)
            if end:
                self.assertEqual(body['description'].count('szacowany'), 1)

    def test_request_update_preserves_day_in_compact_agenda(self):
        from app.evaluation_context import _reference_map
        view = dict(snapshot_hash='hash', as_of_date='2031-02-14', agenda=[
            dict(id='original', action=dict(start='2031-02-11', temporal_kind='reminder'))])
        short, refs = _reference_map(view)
        item = dict(operation='update', action_id=short['agenda'][0]['id'], sources=[],
                    action=dict(temporal_kind='request', all_day=True, school_cancelled=False))
        plan = expand(dict(items=[item], decision_reason='ok'), view, refs)
        self.assertEqual(plan['items'][0]['action']['start'], '2031-02-11')
