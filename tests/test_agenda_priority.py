"""Priority shortcuts on a fictional, read-only agenda and its review pages."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from app.agenda_view import read_agenda
from app.core import AppStore, WARSAW
from app.web import create_app
from scripts.agenda_fixture import fixed_time
from scripts.ui_fixture import DEMO_CONFIG
from test_agenda_web import Markup


NOW = datetime(2032, 3, 8, 10, tzinfo=WARSAW)
SOURCE = 'Wybierz jeden z dwóch terminów próby chóru.'


class AgendaPriorityTests(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.store = self.enterContext(closing(AppStore(Path(directory) / 'fiction.sqlite', config=DEMO_CONFIG)))
        self.now = NOW
        sync = Mock(side_effect=AssertionError('Reading the agenda cannot trigger synchronization.'))
        app = create_app(self.store, sync, config=DEMO_CONFIG, demo_mode=True, now=lambda: self.now)
        self.client = self.enterContext(TestClient(app, client=('127.0.0.1', 1234)))
        self.enterContext(patch('requests.sessions.Session.request', side_effect=AssertionError('Offline only.')))

    def proposals(self, mid, *items, created=NOW):
        with fixed_time(created):
            self.store.save_message(dict(id=mid, subject='Plan próby', text=SOURCE))
            return self.store.save_proposals(mid, [dict(source_quote=SOURCE, **item) for item in items], self.now)

    def proposal(self, mid, title, start, *, created=NOW, **fields):
        start = start.isoformat() if isinstance(start, datetime) else start
        item, = self.proposals(mid, dict(title=title, start=start, **fields), created=created)
        return item

    def event(self, eid, title, start):
        snapshot = dict(summary=title, start={'dateTime': start.isoformat()},
                        end={'dateTime': (start + timedelta(hours=1)).isoformat()})
        with self.store.db:
            self.store.db.execute('INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?)',
                                  (eid, self.store.calendar_id, 'fiction', 'calendar-owner', json.dumps(snapshot),
                                   'test-fingerprint', 'test-marker', NOW.isoformat(), 'active'))

    def page(self, url='/'):
        changes = self.store.db.total_changes
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.store.db.total_changes, changes)
        return response.text

    def priority(self, page):
        self.assertEqual(page.count('id="priority"'), 1)
        self.assertLess(page.index('id="priority"'), page.index('class="planner"'))
        return page.split('id="priority"', 1)[1].split('</section>', 1)[0]

    def card_target(self, page, identity, *, group=False):
        url = Markup(page).href('id', 'priority-open')
        location = urlsplit(url)
        self.assertEqual(location.path, '/review')
        reviewed = Markup(self.page(url))
        found = [attrs for attrs in reviewed.attrs('id') if attrs['id'] == location.fragment]
        key = 'data-offer-id' if group else 'data-proposal-id'
        self.assertEqual([attrs.get(key) for attrs in found], [identity])
        return location

    def test_zero_one_and_three_maintain_the_count_and_the_history(self):
        empty = self.page()
        self.assertNotIn('id="priority"', empty)
        self.assertIn('id="agenda-title">Agenda</h1>', empty)
        self.assertIn('<time datetime="2032-03-08">Poniedziałek, 8 marca</time>', empty)
        self.assertEqual(Markup(empty).href('id', 'agenda-switch'), '/?history=1')
        self.assertIn('id="digest-decisions"', empty)

        first = self.proposal('first', 'Pierwsza próba', NOW.replace(hour=12))
        single = self.page()
        self.assertIn('Pierwsza próba</h2>', self.priority(single))
        self.assertNotIn('id="priority-more"', single)
        self.card_target(single, first['id'])

        self.proposal('second', 'Druga próba', NOW.replace(hour=13))
        self.proposal('third', 'Trzecia próba', NOW.replace(hour=14))
        multiple = self.page()
        self.assertIn('>Jeszcze 2</a>', self.priority(multiple))
        self.assertEqual(Markup(multiple).href('id', 'priority-more'), '/review')
        self.assertIn('<span class="app-nav-count" aria-hidden="true">3</span>', multiple)
        self.assertIn('Ostatnie 24 godziny', multiple)
        self.card_target(multiple, first['id'])
        history = self.page('/?history=1')
        self.assertIn('id="agenda-title">Historia terminów</h1>', history)
        self.assertNotIn('id="priority"', history)
        self.assertEqual(Markup(history).href('id', 'agenda-switch'), '/')

    def test_equal_cutoffs_follow_the_existing_order_with_creation_and_id_ties(self):
        older = self.proposal('older', 'Starsza propozycja', NOW.replace(hour=11), created=NOW - timedelta(days=1))
        newer = [self.proposal(name, name, NOW.replace(hour=11)) for name in ('Nowsza B', 'Nowsza A')]
        expected = sorted(item['id'] for item in newer) + [older['id']]
        view = read_agenda(self.store, at=self.now)
        self.assertEqual([card['id'] for card in view['decisions']], expected)
        self.card_target(self.page(), expected[0])

    def test_the_first_cutoff_can_be_on_the_second_page(self):
        oldest = self.proposal('older', 'Pilna sprawa', NOW.replace(hour=12), created=NOW - timedelta(days=1))
        for batch in range(4):
            items = [dict(title=f'Późniejszy termin {minute}',
                          start=(NOW + timedelta(days=1, minutes=minute)).isoformat())
                     for minute in range(batch * 25, (batch + 1) * 25)]
            self.proposals(f'later-{batch}', *items)
        page = self.page()
        self.assertIn('Pilna sprawa</h2>', self.priority(page))
        target = self.card_target(page, oldest['id'])
        self.assertEqual(parse_qs(target.query), {'offset': ['100']})

    def test_the_first_group_option_expires_at_its_cutoff_but_the_offer_remains(self):
        first = NOW.replace(hour=12)
        last = first + timedelta(days=1)
        deadline = NOW.replace(hour=13, minute=20)
        offer = dict(title='Próba chóru', activity_scope='extracurricular', alternative_group='choir',
                     alternative_group_evidence=SOURCE)
        first_option, last_option = self.proposals(
            'choir', dict(offer, start=first.isoformat(), end=(first + timedelta(hours=2)).isoformat()),
            dict(offer, start=last.isoformat()))
        consent = self.proposal('consent', 'Oddać zgodę', NOW.date().isoformat(),
                                due_at=deadline.isoformat(), all_day=True, temporal_kind='deadline')
        original_group, = self.store.list_proposal_groups(current=self.now)

        self.now = first - timedelta(microseconds=1)
        page = self.page()
        card = self.priority(page)
        self.assertIn('Próba chóru</h2>', card)
        self.assertIn('Najbliższa opcja', card)
        self.assertIn('Późniejsza opcja pozostanie dostępna', card)
        self.assertIn(f'datetime="{first.isoformat()}"', card)
        target = self.card_target(page, original_group['id'], group=True)
        radios = [attrs for tag, attrs in Markup(self.page(target.geturl())).nodes if attrs.get('type') == 'radio']
        self.assertEqual({attrs['value'] for attrs in radios}, {first_option['id'], last_option['id']})
        self.assertTrue(all('checked' not in attrs for attrs in radios))

        for at in (first, first + timedelta(microseconds=1), deadline - timedelta(microseconds=1)):
            self.now = at
            with self.subTest(at=at):
                page = self.page()
                card = self.priority(page)
                self.assertIn('Oddać zgodę</h2>', card)
                self.assertIn(f'datetime="{deadline.isoformat()}"', card)
                self.assertIn('>Jeszcze 1</a>', card)
                self.assertIn('Ten termin minął. Oferta wciąż jest dostępna.', page)
                self.card_target(page, consent['id'])

        for at in (deadline, deadline + timedelta(microseconds=1)):
            self.now = at
            with self.subTest(at=at):
                page = self.page()
                card = self.priority(page)
                self.assertIn('Ostatnia dostępna opcja', card)
                self.assertIn('Wcześniejszy termin już minął. Oferta wciąż jest dostępna.', card)
                self.assertIn(f'datetime="{last.isoformat()}"', card)
                self.assertNotIn('id="priority-more"', card)
                self.assertEqual(self.card_target(page, original_group['id'], group=True).fragment, target.fragment)

        self.now = last
        self.assertNotIn('id="priority"', self.page())
        self.assertIn('Oferta nie ma już dostępnych terminów.', self.page())
        self.assertEqual(self.store.get_proposal_group(original_group['id'])['status'], 'open')
        self.assertFalse(self.store.pending_operations())

    def test_date_only_cutoff_uses_warsaw_midnight_after_the_spring_clock_change(self):
        self.now = datetime(2032, 3, 28, 21, 59, tzinfo=timezone.utc)
        all_day = self.proposal('all-day', 'Przygotować teczkę', '2032-03-28', all_day=True)
        page = self.page()
        self.assertIn('datetime="2032-03-29T00:00:00+02:00">Dziś do <strong>końca dnia</strong>', self.priority(page))
        self.card_target(page, all_day['id'])
        self.now += timedelta(minutes=1)
        self.assertNotIn('id="priority"', self.page())

    def test_a_time_change_ignores_the_calendar_icon_when_comparing_titles(self):
        start = NOW.replace(hour=16)
        title = '[Librus] 📅 Turniej'
        self.event('tournament', title, start)
        change = self.proposal('correction', 'Turniej', start.replace(hour=17), kind='update', event_id='tournament')
        page = self.page()
        card = self.priority(page)
        self.assertIn('Zmiana do sprawdzenia', card)
        self.assertIn('Dziś do <strong>17:00</strong>', card)
        self.assertIn('<span>W kalendarzu</span> <strong>16:00</strong>', card)
        self.assertIn('<span>Propozycja</span> <strong>17:00</strong>', card)
        self.assertIn('Propozycja zmiany <strong>16:00 → 17:00</strong>', page)
        self.assertIn('>📅 Turniej</a>', page)
        self.card_target(page, change['id'])
        self.assertEqual(self.store.list_events()[0]['snapshot']['summary'], title)

    def test_title_and_time_changes_remain_visible_when_another_decision_has_priority(self):
        start = NOW.replace(hour=16)
        self.event('tournament', '[Librus] 📅 Turniej szkolny', start)
        self.proposal('correction', 'Turniej międzyszkolny', start.replace(hour=17), kind='update', event_id='tournament')
        page = self.page()
        card = self.priority(page)
        self.assertIn('<span>W kalendarzu</span> <strong>📅 Turniej szkolny · 16:00</strong>', card)
        self.assertIn('<span>Propozycja</span> <strong>Turniej międzyszkolny · 17:00</strong>', card)
        self.assertIn('Propozycja zmiany <strong>📅 Turniej szkolny · 16:00 → Turniej międzyszkolny · 17:00</strong>', page)

        self.proposal('first', 'Pilne spotkanie', NOW.replace(hour=12))
        page = self.page()
        self.assertIn('Pilne spotkanie</h2>', self.priority(page))
        self.assertIn('Propozycja zmiany <strong>📅 Turniej szkolny · 16:00 → Turniej międzyszkolny · 17:00</strong>', page)

    def test_an_update_without_current_calendar_data_is_still_a_change(self):
        change = self.proposal('correction', 'Turniej szkolny', NOW.replace(hour=17), kind='update', event_id='missing')
        page = self.page()
        card = self.priority(page)
        self.assertIn('Zmiana do sprawdzenia', card)
        self.assertIn('<span>W kalendarzu</span> <strong>Brak danych</strong>', card)
        self.assertIn('<span>Propozycja</span> <strong>08.03.2032, 17:00', card)
        self.assertIn('Propozycja zmiany <strong>Brak danych → 08.03.2032, 17:00', page)
        self.card_target(page, change['id'])

    def test_cancellation_priority_follows_the_active_event_and_keeps_link_issues(self):
        start = NOW.replace(hour=12)
        self.event('tournament', 'Turniej', start)
        cancel = self.proposal('cancel', 'Odwołać turniej', start + timedelta(days=1),
                               kind='cancel', event_id='tournament')
        other = self.proposal('other', 'Trening', NOW.replace(hour=13))
        with self.store.db:
            bad = self.proposal('bad', 'Niedostępna próba', NOW.replace(hour=15))
            self.store.db.execute('DELETE FROM proposals WHERE id=?', (bad['id'],))
        page = self.page()
        card = self.priority(page)
        self.assertIn('Odwołanie do potwierdzenia', card)
        self.assertIn(f'datetime="{start.isoformat()}"', card)
        self.assertIn('Wpis nadal istnieje w kalendarzu.', card)
        self.assertEqual(Markup(page).href('id', 'digest-issues'), '/review#issues')
        self.card_target(page, cancel['id'])
        self.now = start
        self.card_target(self.page(), other['id'])
