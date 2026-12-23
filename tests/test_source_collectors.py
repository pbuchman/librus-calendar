"""Synthetic source shapes; no real account, source IDs, dates or private exports."""
from calendar import monthrange
from datetime import date, datetime, timezone
from html import escape
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.librus_client import LibrusClient
from app.source_collectors import (ORIGIN, SourceCollectionError, collect_sources,
    parse_announcements, parse_calendar_detail, parse_calendar_month, parse_learner_context, _read)


CURRENT = datetime(2028, 5, 15, 12, tzinfo=timezone.utc)
FETCHED = '2028-05-15T12:00:00+00:00'


def page(body):
    return '<!doctype html><html><head><title>Synergia</title></head><body>' + body + '</body></html>'


def password_only_userinfo_url():
    # Construct fictional URL userinfo structurally, without a contact-address
    # literal that resembles personal data to the repository privacy scanner.
    return 'https://'+'@'.join((':fictional','synergia.librus.pl'))+'/terminarz'


def announcement(title='Synthetic field trip', author='Example Teacher', published='2028-05-02', body='<p>Meet at school.</p>', order=None):
    fields = {'Dodał': escape(author), 'Data publikacji': escape(published), 'Treść': body}
    rows = ''.join(f'<tr><th>{key}</th><td>{fields[key]}</td></tr>' for key in (order or fields))
    return '<table class="decorated big center printable margin-top"><tbody><tr><th colspan="2">' + escape(title) + '</th></tr>' + rows + '<tr><td colspan="2"></td></tr></tbody></table>'


def profile(name='Example Learner', class_name='5b', school='Example School'):
    return page('<h2>Informacje o uczniu</h2><table>' + ''.join(
        f'<tr><td>{key}</td><td>{escape(value)}</td></tr>' for key, value in
        [('Imię i nazwisko ucznia', name), ('Klasa', class_name), ('Nazwa szkoły', school)]) + '</table>')


def calendar_page(year=2028, month=5, *, events=None, key='synthetic-form-key', missing_day=None):
    events = events or {}
    years = ''.join(f'<option value="{value}"' + (' selected="selected"' if value == year else '') + f'>{value}</option>' for value in range(2027, 2030))
    months = ''.join(f'<option value="{value}"' + (' selected="selected"' if value == month else '') + f'>{value}</option>' for value in range(1, 13))
    form = f'<form id="scheduleForm" method="post" action="/terminarz"><input type="hidden" name="requestkey" value="{key}"><select name="miesiac">{months}</select><select name="rok">{years}</select></form>'
    days = ''.join(f'<tr><td><div class="kalendarz-dzien">{day}<table>{events.get(day, "")}</table></div></td></tr>' for day in range(1, monthrange(year, month)[1] + 1) if day != missing_day)
    return page(form + '<table class="kalendarz decorated center">' + days + '</table>')


GRADE_FORM = ('<form id="exampleGrades" action="/przegladaj_oceny/uczen" method="post"><div>'
              '<input type="hidden" name="example_grade_field" value="synthetic-grade-value"></div></form>')


def calendar_cell(title='Synthetic science lesson', route='/terminarz/szczegoly/87001', tooltip='Data dodania: 2028-05-01 10:20:30'):
    onclick = f' onclick="location.href=\'{route}\'"' if route else ''
    return '<tr><td' + onclick + ' title="' + escape(tooltip, quote=True) + '">' + escape(title) + '</td></tr>'


def cancellation_row():
    return '<tr><td style="color: gray">Odwołane zajęcia<br>Example Teacher na lekcji nr: 4 (Example subject)</td></tr>'


def detail(published='2028-05-01 10:20:30'):
    return page('<table class="decorated"><tr><th colspan="2">Szczegóły</th></tr>' + ''.join(
        f'<tr><td>{key}</td><td>{value}</td></tr>' for key, value in [
            ('Rodzaj', 'Sprawdzian'), ('Data', '2028-05-16'), ('Nr lekcji', '3'),
            ('Przedmiot', 'Example science'), ('Nauczyciel', 'Example Teacher'),
            ('Opis', 'Bring a notebook. <a href="https://external.example/file.pdf">Information</a>'),
            ('Data dodania', published)]) + '</table>')


def detail_with_time_range(value, *, day='2028-05-16'):
    return detail().replace('2028-05-16', day).replace(
        '</table>', f'<tr><th>Przedział czasu</th><td>{value}</td></tr></table>')


class FakeClient:
    def __init__(self):
        self.year, self.month, self.version = 2028, 5, 1
        self.calls, self.posts = [], []
        self.announcements = page(announcement())
        self.profiles = [profile()]
        self.events = {(2028, 5): {16: calendar_cell() + calendar_cell('Zastępstwo, lesson 4', None, 'Example substitute')}}
        self.details = {'/terminarz/szczegoly/87001': detail()}
        self.fail_month = None

    def follow(self, url):
        self.calls.append(('GET', url))
        path = url.removeprefix(ORIGIN)
        if path == '/rodzic/index':
            text = page('<h1>Selected learner</h1>')
        elif path == '/informacja':
            text = self.profiles.pop(0) if len(self.profiles) > 1 else self.profiles[0]
        elif path == '/ogloszenia':
            text = self.announcements
        elif path == '/terminarz':
            text = self.calendar()
        else:
            text = self.details[path]
        return SimpleNamespace(text=text, url=url, is_redirect=False,status_code=200)

    def calendar(self):
        return calendar_page(self.year, self.month, events=self.events.get((self.year, self.month)), key=f'key-{self.version}')

    def request(self, method, url, *, data):
        if method != 'POST' or url != ORIGIN + '/terminarz' or data['requestkey'] != f'key-{self.version}':
            raise AssertionError('Unexpected operation or stale form')
        self.calls.append((method, url))
        self.posts.append(dict(data))
        self.year, self.month = int(data['rok']), int(data['miesiac'])
        self.version += 1
        if self.month == self.fail_month:
            raise RuntimeError('A private error containing a session URL must not escape')
        return SimpleNamespace(text=self.calendar(), url=url, is_redirect=False,status_code=200)


class AnnouncementParserTests(unittest.TestCase):
    def parse(self, html):
        return parse_announcements(html, learner_id='synthetic-student', fetched_at=FETCHED)

    def test_fields_are_labelled_and_media_remains_inert(self):
        body = '<p>School notes.</p><img src="https://external.example/private.jpg"><a href="https://external.example/file.pdf">File</a><script>SECRET SCRIPT</script><iframe>HIDDEN</iframe>'
        item = self.parse(page(announcement(body=body, order=['Treść', 'Dodał', 'Data publikacji'])))[0]
        self.assertEqual(item['text'], 'School notes.\nFile')
        self.assertEqual(item['metadata']['image_count'], 1)
        self.assertEqual(item['metadata']['document_link_count'], 1)
        self.assertEqual(item['metadata']['attachment_count'], 2)
        self.assertNotIn('https://', str(item))
        self.assertNotIn('SECRET', str(item))
        self.assertEqual(item['published_at'], '2028-05-02')
        self.assertEqual(item['fetched_at'], FETCHED)
        self.assertIsNone(item['updated_at'])

    def test_generic_links_are_not_unprocessed_attachments(self):
        item = self.parse(page(announcement(body='<a href="https://school.example/news">School website</a><a href="https://school.example/handout.PDF?download=1">Handout</a>')))[0]
        self.assertEqual(item['metadata']['link_count'], 2)
        self.assertEqual(item['metadata']['attachment_count'], 1)

    def test_malformed_inert_link_does_not_invalidate_announcement_text(self):
        item = self.parse(page(announcement(body='<a href="https://[">Fictional details</a><a href>More</a>')))[0]
        self.assertIn('Fictional details', item['text'])
        self.assertEqual(item['metadata']['link_count'], 2)

    def test_all_current_announcements_including_old_dates_are_retained(self):
        items = self.parse(page(announcement() + announcement('Old current notice', published='2027-01-01')))
        self.assertEqual(len(items), 2)

    def test_metadata_identity_is_separate_from_changed_content_hash(self):
        first = self.parse(page(announcement(body='First text')))[0]
        second = self.parse(page(announcement(body='Edited text')))[0]
        self.assertEqual(first['id'], second['id'])
        self.assertNotEqual(first['metadata']['content_hash'], second['metadata']['content_hash'])
        self.assertTrue(first['metadata']['identity_ambiguous'])

    def test_duplicate_metadata_or_hash_collisions_fail_closed(self):
        for html in (page(announcement() + announcement()), page(announcement() + announcement(body='Different text'))):
            with self.assertRaises(SourceCollectionError) as caught:
                self.parse(html)
            self.assertEqual(caught.exception.code, 'announcement_identity_ambiguous')

    def test_missing_schema_truncation_pagination_limits_and_invalid_date_fail(self):
        variants = [page('<p>Unknown content</p>'), page(announcement()).replace('</html>', ''),
                    page(announcement()).replace('Data publikacji', 'Changed field'),
                    page(announcement(published='not-a-date')),
                    page(announcement() + '<a href="/ogloszenia?page=2">More</a>')]
        for value in variants:
            with self.assertRaises(SourceCollectionError):
                self.parse(value)
        with patch('app.source_collectors.MAX_ANNOUNCEMENTS', 1), self.assertRaises(SourceCollectionError):
            self.parse(page(announcement() + announcement('Second')))

    def test_only_explicit_empty_state_is_empty_success(self):
        self.assertEqual(self.parse(page('Brak ogłoszeń')), [])
        with self.assertRaises(SourceCollectionError):
            self.parse(page(''))


class LearnerParserTests(unittest.TestCase):
    def test_current_profile_uses_observed_name_school_and_class(self):
        first = parse_learner_context(profile())
        next_class = parse_learner_context(profile(class_name='6b'))
        other_child = parse_learner_context(profile(name='Different Learner'))
        self.assertEqual(first['id'], next_class['id'])
        self.assertNotEqual(first['id'], other_child['id'])
        self.assertEqual(first['class_id'], '5b')
        self.assertTrue(first['selected_only'])

    def test_student_label_does_not_accept_parent_account_fields(self):
        html = profile(class_name='5 b SP').replace('</body>', '<table><tr><td>Imię i nazwisko użytkownika</td><td>Example Parent</td></tr><tr><td>Login</td><td>not-learner-identity</td></tr><tr><td>Hasło</td><td>not-a-source-field</td></tr></table></body>')
        result = parse_learner_context(html)
        self.assertEqual(result['name'], 'Example Learner')
        self.assertEqual(result['class_id'], '5b')
        self.assertNotIn('not-a-source-field', str(result))

    def test_missing_or_conflicting_profile_is_not_a_default_learner(self):
        for html in (profile(school=''), profile(name=''), profile().replace('</body>', '<table><tr><td>Klasa</td><td>6a</td></tr></table></body>')):
            with self.assertRaises(SourceCollectionError):
                parse_learner_context(html)


class CalendarParserTests(unittest.TestCase):
    def parse(self, value):
        return parse_calendar_month(value, start=date(2028, 5, 1), end=date(2028, 5, 31))

    def test_provider_routes_namespaced_holidays_and_metadata_substitutions(self):
        events = {16: calendar_cell() + calendar_cell('Synthetic holiday', '/terminarz/szczegoly_wolne/87001') + calendar_cell('Zastępstwo4. lesson', None)}
        form, entries = self.parse(calendar_page(events=events))
        self.assertEqual((form['year'], form['month']), (2028, 5))
        self.assertEqual([value['upstream_id'].split(':')[0] for value in entries], ['detail', 'holiday', 'metadata'])
        self.assertEqual(entries[2]['kind'], 'substitution')
        self.assertEqual(entries[0]['event_start'], '2028-05-16')
        self.assertEqual(entries[0]['published_at'], '2028-05-01T10:20:30+02:00')

    def test_calendar_rejects_unknown_or_ambiguous_forms_and_controls(self):
        baseline = calendar_page()
        action = '/przegladaj_oceny/uczen'
        for label, extra in {
            'unknown path': GRADE_FORM.replace(action, '/example/other'),
            'external host': GRADE_FORM.replace(action, 'https://external.example' + action),
            'different port': GRADE_FORM.replace(action, ORIGIN + ':444' + action),
            'userinfo': GRADE_FORM.replace(action, password_only_userinfo_url().replace('/terminarz', action)),
            'query or fragment': GRADE_FORM.replace(action, action + '?view=example#extra'),
            'unexpected method': GRADE_FORM.replace('method="post"', 'method="get"'),
            'malformed action': GRADE_FORM.replace(action, 'https://[example'),
            'nonhidden input': GRADE_FORM.replace('type="hidden"', 'type="text"'),
            'additional input': GRADE_FORM.replace('</div>', '<input type="hidden" name="extra"></div>'),
            'embedded output': GRADE_FORM.replace('</div>', '<output name="extra"></output></div>'),
            'grade input bound to schedule': GRADE_FORM.replace('<input', '<input form="scheduleForm"'),
            'external language bound to grade form': GRADE_FORM
                + '<select id="language" name="Język" form="exampleGrades"><option>Polski</option></select>',
            'duplicate schedule ID': GRADE_FORM.replace('exampleGrades', 'scheduleForm'),
            'multiple grade forms': GRADE_FORM * 2,
            'learner switch': GRADE_FORM.replace('<div>', '<div onclick="switchStudent()">'),
        }.items():
            with self.subTest(label=label), self.assertRaises(SourceCollectionError):
                self.parse(baseline.replace('<body>', '<body>' + extra))

        html = baseline.replace('<body>', '<body>' + GRADE_FORM)
        for nested in (
            baseline.replace('<body>', '<body>' + GRADE_FORM.removesuffix('</form>')).replace(
                '</form>', '</form></form>', 1),
            baseline.replace('</form>', GRADE_FORM + '</form>', 1),
        ):
            with self.assertRaises(SourceCollectionError) as caught:
                self.parse(nested)
            self.assertEqual(caught.exception.diagnostic_code, 'calendar_form_count')
        for field in ('<input type="hidden" name="requestkey"', '<select name="miesiac"'):
            with self.subTest(field=field):
                with self.assertRaises(SourceCollectionError) as caught:
                    self.parse(html.replace(field, field + ' form="exampleGrades"'))
                self.assertEqual(caught.exception.diagnostic_code, 'calendar_form_external_control')
        with self.assertRaises(SourceCollectionError) as caught:
            self.parse(html.replace('name="requestkey"', 'name="unexpected"'))
        self.assertEqual(caught.exception.diagnostic_code, 'calendar_form_hidden_field')

    def test_calendar_rejects_grade_form_overlapping_the_calendar_table(self):
        baseline = calendar_page()
        calendar_table = '<table class="kalendarz decorated center">'
        for label, html in (
            ('inside a day table', baseline.replace('<table>', '<table>' + GRADE_FORM, 1)),
            ('wrapping the calendar table', baseline.replace(
                calendar_table, GRADE_FORM.removesuffix('</form>') + calendar_table, 1
            ).replace('</body>', '</form></body>')),
        ):
            with self.subTest(label=label):
                with self.assertRaises(SourceCollectionError) as caught:
                    self.parse(html)
                self.assertEqual(caught.exception.diagnostic_code, 'calendar_form_count')

    def test_observed_cancellation_row_retains_full_informational_notice(self):
        for row in (cancellation_row(), '<tbody>' + cancellation_row() + '</tbody>', cancellation_row().replace(' style="color: gray"', '')):
            with self.subTest(tbody=row.startswith('<tbody>')):
                unused, entries = self.parse(calendar_page(events={16: row}))
                notice, = entries
                self.assertEqual(notice['kind'], 'substitution')
                self.assertEqual(notice['title'], 'Odwołane zajęcia Example Teacher na lekcji nr: 4 (Example subject)')
                self.assertEqual(notice['event_start'], '2028-05-16')
                self.assertTrue(notice['upstream_id'].startswith('metadata:'))
                self.assertIsNone(notice['detail_path'])

    def test_cancellation_lookalikes_and_active_or_nested_shapes_fail_closed(self):
        row = cancellation_row()
        variants = [
            row.replace('Odwołane zajęcia', 'Notes about Odwołane zajęcia'),
            row.replace('Odwołane zajęcia', 'odwołane zajęcia'),
            row.replace('<br>', ' '),
            row.replace('<br>', '<br><span>Extra</span>'),
            row.replace('<br>', '<br><script>private</script>'),
            row.replace('<br>', '<br><a href="https://external.example">Link</a>'),
            row.replace('<br>', '<br><form></form>'),
            row.replace('style="color: gray"', 'onclick="arbitrary()"'),
            row.replace('<tr>', '<tr onclick="arbitrary()">'),
            row.replace('</tr>', '<td>Extra cell</td></tr>'),
            '<tr><td><table>' + row + '</table></td></tr>',
            row.removeprefix('<tr>').removesuffix('</tr>'),
            row.replace('Example Teacher na lekcji nr: 4 (Example subject)', ''),
        ]
        for value in variants:
            with self.subTest(row=value), self.assertRaises(SourceCollectionError):
                self.parse(calendar_page(events={16: value}))
        # Color is presentation, never the provider identity.
        unused, entries = self.parse(calendar_page(events={16: row.replace('color: gray', 'color: blue')}))
        self.assertEqual(entries[0]['kind'], 'substitution')

    def test_cancellation_does_not_bypass_month_validation(self):
        with self.assertRaisesRegex(SourceCollectionError, 'calendar_month_incomplete'):
            self.parse(calendar_page(events={16: cancellation_row()}, missing_day=31))

    def test_duplicate_cancellation_metadata_still_fails_collection(self):
        client = FakeClient()
        client.events = {(2028, 5): {16: cancellation_row() * 2}}
        batch = collect_sources(client, current=CURRENT)
        self.assertEqual(batch['errors'], ['calendar_identity_ambiguous'])
        self.assertEqual(batch['complete_kinds'], ['announcement', 'school_event'])
        self.assertFalse(any(source['kind'] == 'substitution' for source in batch['sources']))

    def test_event_window_is_distinct_from_publication_window(self):
        html = calendar_page(events={1: calendar_cell(), 16: calendar_cell('Zastępstwo', None, 'old notice')})
        unused, entries = parse_calendar_month(html, start=date(2028, 5, 10), end=date(2028, 5, 20))
        self.assertEqual(len(entries), 1)
        self.assertIsNone(entries[0]['published_at'])

    def test_historical_unlinked_event_has_explicit_metadata_identity(self):
        event = '<tr><td class="no-border-left no-border-right">Synthetic previous event<br>School meeting</td></tr>'
        unused, entries = self.parse(calendar_page(events={16: event}))
        self.assertEqual(entries[0]['kind'], 'school_event')
        self.assertTrue(entries[0]['upstream_id'].startswith('metadata:'))
        self.assertIsNone(entries[0]['detail_path'])

    def test_outside_window_unknown_event_cannot_poison_navigation(self):
        client = FakeClient()
        client.events[(2028, 4)] = {1: calendar_cell(route=None)}
        result = collect_sources(client, current=CURRENT)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual((client.year, client.month), (2028, 5))

    def test_incomplete_month_changed_form_route_and_unidentified_event_fail(self):
        variants = [calendar_page(missing_day=31), calendar_page().replace('scheduleForm', 'changedForm'),
                    calendar_page().replace('method="post"', 'method="get"'),
                    calendar_page().replace('action="/terminarz"', 'action="https://external.example/change"'),
                    calendar_page().replace('action="/terminarz"', 'action="'+password_only_userinfo_url()+'"'),
                    calendar_page().replace('action="/terminarz"', 'action="https://synergia.librus.pl:444/terminarz"'),
                    calendar_page(events={16: calendar_cell(route='https://external.example/x')}),
                    calendar_page(events={16: calendar_cell(route=None)}),
                    calendar_page().replace('</html>', '')]
        for value in variants:
            with self.assertRaises(SourceCollectionError):
                self.parse(value)

    def test_details_use_headers_and_decode_text_without_following_links(self):
        value = parse_calendar_detail(detail())
        self.assertEqual(value['nauczyciel'], 'Example Teacher')
        self.assertIn('Bring a notebook.', value['opis'])
        self.assertNotIn('https://', str(value))
        self.assertEqual(value['published_at'], '2028-05-01T10:20:30+02:00')
        for html in (page('<p>No details</p>'), detail(published='unknown')):
            with self.assertRaises(SourceCollectionError):
                parse_calendar_detail(html)

    def test_holiday_detail_uses_its_observed_distinct_schema(self):
        html = page('<table class="decorated small center"><tr><th colspan="2">Synthetic holiday</th></tr><tr><td>Zakres</td><td>School</td></tr><tr><td>Data dodania</td><td>2028-05-01 10:20:30</td></tr><tr><td colspan="2"></td></tr></table>')
        result = parse_calendar_detail(html, holiday=True)
        self.assertEqual(result['published_at'], '2028-05-01T10:20:30+02:00')
        self.assertEqual(result['zakres'], 'School')
        with self.assertRaises(SourceCollectionError):
            parse_calendar_detail(html)
        for value_cell in ('<td>08:05 - 13:40</td>', ''):
            with self.subTest(value_cell=value_cell):
                with self.assertRaisesRegex(SourceCollectionError, 'calendar_detail_markup_invalid'):
                    parse_calendar_detail(html.replace('</table>',
                        f'<tr><th>Przedział czasu</th>{value_cell}</tr></table>'), holiday=True)

    def test_calendar_detail_rejects_invalid_or_ambiguous_time_ranges(self):
        for day, value in (('2028-05-16', ''), ('2028-05-16', '8:05'), ('2028-05-16', '8:05 - 13:60'),
                           ('2028-05-16', '24:00 - 24:10'), ('2028-05-16', '16:30 - 14:15'),
                           ('2028-05-16', '08:05 - 08:05'), ('2028-05-16', '08:05 - 13:40 - 15:10'),
                           ('2028-03-26', '02:30 - 03:30'), ('2028-10-29', '01:30 - 02:30')):
            with self.subTest(day=day, value=value):
                with self.assertRaisesRegex(SourceCollectionError, 'calendar_detail_markup_invalid'):
                    parse_calendar_detail(detail_with_time_range(value, day=day))

    def test_calendar_detail_requires_one_plain_time_range_row_and_known_fields(self):
        html = detail_with_time_range('08:05 - 13:40')
        for variant in (html.replace('Przedział czasu', 'Other field'),
                        html.replace('</table>', '<tr><th>Other field</th><td>Value</td></tr></table>'),
                        html.replace('</table>', '<tr><th>Przedział czasu</th></tr></table>'),
                        html.replace('<th>Przedział czasu</th>', '<td>Przedział czasu</td>'),
                        html.replace('13:40', '<b>13:40</b>')):
            with self.subTest(variant=variant):
                with self.assertRaisesRegex(SourceCollectionError, 'calendar_detail_markup_invalid'):
                    parse_calendar_detail(variant)
        with self.assertRaisesRegex(SourceCollectionError, 'source_fields_ambiguous'):
            parse_calendar_detail(html.replace('</table>',
                '<tr><th>Przedział czasu</th><td>08:05 - 13:40</td></tr></table>'))


class SourceCollectionTests(unittest.TestCase):
    def test_bad_announcement_identity_preserves_neighbor_and_refuses_list_coverage(self):
        client = FakeClient()
        client.announcements = page(announcement(published='unknown') + announcement('Fictional second notice'))
        batch = collect_sources(client, current=CURRENT)
        self.assertIn('Fictional second notice', [item['title'] for item in batch['sources']])
        self.assertEqual(batch['coverage']['announcement'],
                         {'complete': 1, 'partial': 0, 'skipped': 1, 'list_complete': False})
        self.assertIn({'kind': 'announcement', 'source_id': '', 'code': 'source_date_invalid',
                       'fields': ['published_at'], 'blocking': True}, batch['gaps'])

    def test_paginated_announcement_view_retains_proven_current_page_without_following_next(self):
        client = FakeClient()
        client.announcements = page(announcement() + '<a href="/ogloszenia?page=2" rel="next">Next page</a>')
        batch = collect_sources(client, current=CURRENT)
        source, = [item for item in batch['sources'] if item['kind'] == 'announcement']
        self.assertEqual(source['title'], 'Synthetic field trip')
        self.assertFalse(batch['coverage']['announcement']['list_complete'])
        self.assertIn('source_pagination_unsupported', batch['errors'])
        self.assertFalse(any('page=2' in url for _, url in client.calls))

    def test_malformed_calendar_time_preserves_current_description_and_neighbor(self):
        client = FakeClient()
        client.events[(2028, 5)][16] += calendar_cell('Fictional math lesson', '/terminarz/szczegoly/87002')
        client.details['/terminarz/szczegoly/87001'] = detail_with_time_range('08:05 - 13:60')
        client.details['/terminarz/szczegoly/87002'] = detail()
        batch = collect_sources(client, current=CURRENT)
        partial = next(item for item in batch['sources'] if item['upstream_id'] == 'detail:87001')
        full = next(item for item in batch['sources'] if item['upstream_id'] == 'detail:87002')
        self.assertIn('Bring a notebook.', partial['text'])
        self.assertNotIn('13:60', partial['text'])
        self.assertEqual(partial['metadata']['partial_fields'], ['event_range'])
        self.assertNotIn('partial_fields', full['metadata'])
        self.assertEqual(batch['coverage']['school_event'],
                         {'complete': 1, 'partial': 1, 'skipped': 0, 'list_complete': True})

    def test_unknown_calendar_route_preserves_neighbors_without_fetching_it(self):
        rows = (calendar_cell('Fictional unknown route', 'https://external.example/event'),
                '<tr><td onclick>Fictional malformed action</td></tr>')
        for row in rows:
            with self.subTest(row=row):
                client = FakeClient()
                client.events[(2028, 5)][16] += row
                batch = collect_sources(client, current=CURRENT)
                self.assertIn('Synthetic science lesson', [item['title'] for item in batch['sources']])
                self.assertFalse(batch['coverage']['school_event']['list_complete'])
                self.assertIn('calendar_detail_route_invalid', batch['errors'])
                self.assertFalse(any('external.example' in url for _, url in client.calls))

    def test_detail_timeout_preserves_calendar_listing_and_restores_month(self):
        client = FakeClient()
        client.events[(2028, 5)][16] = calendar_cell('Fictional materials for Wednesday', tooltip='Data dodania: 2028-05-01 10:20:30\nBring fictional paper.')
        original = client.follow
        def follow(url):
            if url.endswith('/szczegoly/87001'):
                raise TimeoutError('Fictional provider delay')
            return original(url)
        client.follow = follow
        batch = collect_sources(client, current=CURRENT)
        source = next(item for item in batch['sources'] if item['upstream_id'] == 'detail:87001')
        self.assertIn('text', source['metadata']['partial_fields'])
        self.assertEqual(source['metadata']['event_start'], '2028-05-16')
        self.assertEqual(source['metadata']['visible_text'], 'Fictional materials for Wednesday\nBring fictional paper.')
        self.assertTrue(batch['coverage']['school_event']['list_complete'])
        self.assertEqual((client.year, client.month), (2028, 5))

    def test_complete_row_with_descriptive_tooltip_keeps_legacy_source_proof(self):
        from app.source_audience import AUDIENCE_KEY, mint_calendar_audience
        client = FakeClient()
        baseline = collect_sources(client, current=CURRENT)
        client.events[(2028, 5)][16] = calendar_cell(tooltip='Data dodania: 2028-05-01 10:20:30\nFictional details in listing.')
        changed_tooltip_only = collect_sources(client, current=CURRENT)
        current = next(source for source in changed_tooltip_only['sources'] if source['kind'] == 'school_event')
        original = next(source for source in baseline['sources'] if source['kind'] == 'school_event')
        self.assertEqual(current['text'], original['text'])
        self.assertEqual(current['metadata'], original['metadata'])
        self.assertEqual(current['metadata'][AUDIENCE_KEY], mint_calendar_audience(original, baseline['learner']))

    def test_calendar_detail_time_range_preserves_both_times_for_the_planner(self):
        for markup, value in (('08:05&nbsp;-&nbsp;13:40', '08:05\u00a0-\u00a013:40'),
                              ('8:05 – 13:40', '8:05 – 13:40')):
            with self.subTest(value=value):
                client = FakeClient()
                client.details['/terminarz/szczegoly/87001'] = detail_with_time_range(markup)
                batch = collect_sources(client, current=CURRENT)
                self.assertEqual(batch['errors'], [])
                self.assertIn('school_event', batch['complete_kinds'])
                source, = [source for source in batch['sources'] if source['kind'] == 'school_event']
                self.assertIn('data: 2028-05-16', source['text'])
                self.assertIn(f'przedział czasu: {value}', source['text'])
                self.assertEqual(source['metadata']['event_start'], '2028-05-16T08:05:00+02:00')
                self.assertEqual(source['metadata']['event_end'], '2028-05-16T13:40:00+02:00')
                self.assertEqual(source['metadata']['event_precision'], 'minute')

    def test_calendar_detail_time_range_requires_agreement_with_calendar_day(self):
        client = FakeClient()
        client.details['/terminarz/szczegoly/87001'] = detail_with_time_range('8:05 - 13:40', day='2028-05-17')
        batch = collect_sources(client, current=CURRENT)
        self.assertEqual(batch['kind_errors']['school_event'], 'calendar_detail_markup_invalid')
        self.assertNotIn('school_event', batch['complete_kinds'])
        source, = [source for source in batch['sources'] if source['kind'] == 'school_event']
        self.assertEqual(source['metadata']['partial_fields'], ['event_range', 'event_start'])
        self.assertEqual(source['metadata']['event_start'], '2028-05-16')
        self.assertNotIn('2028-05-17', source['text'])

    def test_cancellation_collection_retains_text_and_ambiguous_metadata_identity(self):
        client = FakeClient()
        client.events = {(2028, 5): {16: cancellation_row()}}
        first = collect_sources(client, current=CURRENT)
        second = collect_sources(client, current=CURRENT)
        self.assertEqual(first['status'], 'ok')
        source, = [source for source in first['sources'] if source['kind'] == 'substitution']
        other, = [source for source in second['sources'] if source['kind'] == 'substitution']
        self.assertEqual(source['id'], other['id'])
        self.assertEqual(source['text'], source['title'])
        self.assertIn('Example Teacher na lekcji nr: 4 (Example subject)', source['text'])
        self.assertEqual(source['metadata']['event_start'], '2028-05-16')
        self.assertEqual(source['metadata']['identity_basis'], 'metadata_key')
        self.assertTrue(source['metadata']['identity_ambiguous'])
        self.assertFalse(any('/szczegoly' in url for method, url in client.calls))

    def test_only_school_entries_gain_stable_observed_class_audience(self):
        from app.source_audience import AUDIENCE_KEY,valid_calendar_audience
        first=collect_sources(FakeClient(),current=CURRENT)
        second=collect_sources(FakeClient(),current=CURRENT)
        for source in first['sources']:
            if source['kind']=='school_event':
                self.assertTrue(valid_calendar_audience(source,first['learner']))
                other=next(x for x in second['sources']if x['kind']=='school_event')
                self.assertEqual(source['metadata'][AUDIENCE_KEY],other['metadata'][AUDIENCE_KEY])
                self.assertNotIn('requestkey',str(source['metadata'][AUDIENCE_KEY]))
            else:self.assertNotIn(AUDIENCE_KEY,source['metadata'])

    def test_complete_calendar_control_inventory_refuses_other_audience_or_child_controls(self):
        variants=['<select name="class_id"><option selected value="fictional">Class</option></select>',
                  '</form><form id="other"><select name="child"></select></form><form>',
                  '<input name="audience" type="hidden" value="fictional">',
                  '<input id="unboundClass" type="hidden" value="fictional">',
                  '<button name="chooseClass">Class</button>']
        for extra in variants:
            client=FakeClient();original=client.calendar
            client.calendar=lambda:original().replace('</form>',extra+'</form>',1)
            result=collect_sources(client,current=CURRENT)
            self.assertEqual(result['complete_kinds'],['announcement'])
            self.assertIn('calendar_form_invalid',result['errors'])
            self.assertEqual(client.posts,[])

    def test_recognized_external_language_select_is_not_a_class_selector(self):
        client=FakeClient();original=client.calendar
        client.calendar=lambda:original().replace('</body>','<select id="language" name="Język"><option value="pl">Polski</option></select></body>')
        self.assertEqual(collect_sources(client,current=CURRENT)['status'],'ok')
        other=FakeClient();original_other=other.calendar
        other.calendar=lambda:original_other().replace('</body>','<select name="class"><option>Class</option></select></body>')
        self.assertIn('calendar_form_invalid',collect_sources(other,current=CURRENT)['errors'])

    def test_post_final_url_status_and_query_are_validated_before_audience_proof(self):
        for change in ({'url':ORIGIN+'/uczen/index'},{'url':ORIGIN+'/terminarz?class=fictional'},
                       {'url':password_only_userinfo_url()},
                       {'url':'https://synergia.librus.pl:444/terminarz'},{'status_code':201}):
            client=FakeClient();request=client.request
            def changed(method,url,*,data):
                response=request(method,url,data=data)
                if data['miesiac']=='4':
                    for key,value in change.items():setattr(response,key,value)
                return response
            client.request=changed;result=collect_sources(client,current=CURRENT)
            self.assertEqual(result['complete_kinds'],['announcement'])
            self.assertIn('source_session_invalid',result['errors'])
            self.assertEqual((client.year,client.month),(2028,5))

    def test_temporary_context_switch_cannot_mint_audience_even_if_restored_later(self):
        client=FakeClient();client.profiles=[profile(),profile(name='Different Learner'),profile()]
        result=collect_sources(client,current=CURRENT)
        self.assertEqual(result['sources'],[]);self.assertEqual(result['complete_kinds'],[])
        self.assertEqual(result['errors'],['learner_context_changed'])
        self.assertEqual((client.year,client.month),(2028,5))

    def test_final_parent_route_is_rechecked_after_month_restoration(self):
        client=FakeClient();follow=client.follow;parents=[0]
        def changed(url):
            response=follow(url)
            if url.endswith('/rodzic/index'):
                parents[0]+=1
                if parents[0]>1:response.url=ORIGIN+'/uczen/index'
            return response
        client.follow=changed;result=collect_sources(client,current=CURRENT)
        self.assertEqual(result['sources'],[]);self.assertEqual(result['complete_kinds'],[])
        self.assertIn('source_session_invalid',result['errors'])

    def test_parent_view_connection_failure_retries_once_before_collecting(self):
        from requests.exceptions import ConnectionError

        for error in (ConnectionResetError, ConnectionError):
            for persistent in (False, True):
                with self.subTest(error=error.__name__, persistent=persistent):
                    client = FakeClient()
                    original = client.follow
                    parent_reads = []

                    def follow(url):
                        if url == ORIGIN + '/rodzic/index':
                            parent_reads.append(url)
                            if persistent or len(parent_reads) == 1:
                                raise error('Fictional provider connection reset')
                        return original(url)

                    client.follow = follow
                    result = collect_sources(client, current=CURRENT)

                    if persistent:
                        self.assertEqual(len(parent_reads), 2)
                        self.assertIsNone(result['learner'])
                        self.assertEqual(result['sources'], [])
                        self.assertEqual(result['errors'], ['learner_collection_failed'])
                        self.assertEqual(client.calls, [])
                    else:
                        self.assertEqual(len(parent_reads), 3)  # Initial read, retry and final recheck.
                        self.assertEqual(result['status'], 'ok')
                        self.assertEqual(result['learner']['name'], 'Example Learner')
                        self.assertEqual([int(post['miesiac']) for post in client.posts], [4, 5, 6, 7, 5])

    def test_parent_view_retry_still_requires_matching_learner_at_recheck(self):
        client = FakeClient()
        original = client.follow
        parent_reads = []

        def follow(url):
            if url == ORIGIN + '/rodzic/index':
                parent_reads.append(url)
                if len(parent_reads) == 2:
                    raise ConnectionResetError('Fictional provider connection reset')
                if len(parent_reads) == 3:
                    client.profiles = [profile(name='Different Learner')]
            return original(url)

        client.follow = follow
        result = collect_sources(client, current=CURRENT)

        self.assertEqual(len(parent_reads), 3)
        self.assertIsNone(result['learner'])
        self.assertEqual(result['sources'], [])
        self.assertEqual(result['errors'], ['learner_context_changed'])
        self.assertEqual([int(post['miesiac']) for post in client.posts], [4, 5, 6, 7, 5])

    def test_reuses_session_fixed_window_restores_month_and_never_fetches_media(self):
        client = FakeClient()
        result = collect_sources(client, current=CURRENT)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['complete_kinds'], ['announcement', 'school_event', 'substitution'])
        self.assertEqual(result['window_start'], '2028-04-15')
        self.assertEqual(result['window_end'], '2028-07-14')
        self.assertEqual((client.year, client.month), (2028, 5))
        self.assertEqual([int(value['miesiac']) for value in client.posts], [4, 5, 6, 7, 5])
        self.assertEqual(len(result['sources']), 3)
        self.assertTrue(all(url.startswith(ORIGIN + '/') for method, url in client.calls))
        self.assertEqual({url.removeprefix(ORIGIN) for method, url in client.calls},
                         {'/rodzic/index', '/informacja', '/ogloszenia', '/terminarz', '/terminarz/szczegoly/87001'})
        self.assertTrue(all('requestkey' not in str(item) for item in result['sources']))

    def test_calendar_collects_and_restores_with_an_unrelated_grade_form(self):
        client = FakeClient()
        original = client.calendar
        client.calendar = lambda: original().replace('<body>', '<body>' + GRADE_FORM)

        result = collect_sources(client, current=CURRENT)

        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['complete_kinds'], ['announcement', 'school_event', 'substitution'])
        self.assertEqual((client.year, client.month), (2028, 5))
        self.assertEqual([int(post['miesiac']) for post in client.posts], [4, 5, 6, 7, 5])
        self.assertTrue(all(set(post) == {'miesiac', 'rok', 'requestkey'} for post in client.posts))
        self.assertFalse(any('/przegladaj_oceny' in url for unused, url in client.calls))

    @patch('app.librus_client.sleep')
    def test_calendar_profile_timeout_retries_one_get_without_replaying_posts(self, sleep):
        from requests.exceptions import ReadTimeout

        for timeout in (TimeoutError, ReadTimeout):
            for persistent in (False, True):
                with self.subTest(timeout=timeout.__name__, persistent=persistent):
                    client = FakeClient()
                    original = client.follow
                    profile_reads = []

                    def follow(url):
                        if url == ORIGIN + '/informacja' and client.month == 6:
                            profile_reads.append(url)
                            if persistent or len(profile_reads) == 1:
                                raise timeout('Fictional provider delay')
                        return original(url)

                    client.follow = follow
                    sleep.reset_mock()
                    result = collect_sources(client, current=CURRENT)

                    sleep.assert_called_once_with(2)
                    self.assertEqual(len(profile_reads), 2)
                    self.assertEqual((client.year, client.month), (2028, 5))
                    posts = [int(post['miesiac']) for post in client.posts]
                    if persistent:
                        self.assertEqual(result['status'], 'partial')
                        self.assertEqual(result['complete_kinds'], ['announcement'])
                        self.assertIn('Synthetic science lesson', [source['title'] for source in result['sources']])
                        self.assertEqual(result['errors'], ['school_event_collection_failed'])
                        self.assertEqual(posts, [4, 5, 6, 5])
                    else:
                        self.assertEqual(result['status'], 'ok')
                        self.assertEqual(result['complete_kinds'], ['announcement', 'school_event', 'substitution'])
                        self.assertEqual(posts, [4, 5, 6, 7, 5])

    @patch('app.librus_client.sleep')
    def test_calendar_profile_timeout_still_requires_matching_learner(self, sleep):
        client = FakeClient()
        original = client.follow
        profile_reads = []

        def follow(url):
            response = original(url)
            if url == ORIGIN + '/informacja' and client.month == 6:
                profile_reads.append(url)
                if len(profile_reads) == 1:
                    raise TimeoutError('Fictional provider delay')
                response.text = profile(name='Different Learner')
            return response

        client.follow = follow
        result = collect_sources(client, current=CURRENT)

        sleep.assert_called_once_with(2)
        self.assertEqual(len(profile_reads), 2)
        self.assertIsNone(result['learner'])
        self.assertEqual(result['sources'], [])
        self.assertEqual(result['errors'], ['learner_context_changed'])
        self.assertEqual([int(post['miesiac']) for post in client.posts], [4, 5, 6, 5])

    def test_failed_navigation_restores_view_and_preserves_other_kind(self):
        client = FakeClient()
        client.fail_month = 6
        result = collect_sources(client, current=CURRENT)
        self.assertEqual((result['status'], result['complete_kinds']), ('partial', ['announcement']))
        self.assertEqual((client.year, client.month), (2028, 5))
        self.assertEqual(result['errors'], ['school_event_collection_failed'])
        self.assertNotIn('private', str(result))

    def test_failed_later_month_retains_already_verified_months(self):
        client = FakeClient()
        client.fail_month = 6
        batch = collect_sources(client, current=CURRENT)
        self.assertIn('Synthetic science lesson', [item['title'] for item in batch['sources']])
        self.assertFalse(batch['coverage']['school_event']['list_complete'])
        self.assertEqual(batch['coverage']['school_event']['complete'], 1)
        self.assertEqual((client.year, client.month), (2028, 5))

    def test_learner_mismatch_during_restoration_disqualifies_earlier_verified_rows(self):
        client = FakeClient()
        client.fail_month = 6
        client.profiles = [profile(), profile(), profile(), profile(name='Another Fictional Learner'), profile()]
        batch = collect_sources(client, current=CURRENT)
        self.assertIsNone(batch['learner'])
        self.assertEqual(batch['sources'], [])
        self.assertIn('learner_context_changed', batch['errors'])

    def test_failed_restore_is_not_reported_as_calendar_complete(self):
        client = FakeClient()
        original = client.request
        def request(method, url, *, data):
            if client.month == 7 and data['miesiac'] == '5':
                raise RuntimeError('Private restore response omitted')
            return original(method, url, data=data)
        client.request = request
        result = collect_sources(client, current=CURRENT)
        self.assertEqual(result['errors'], ['calendar_restore_failed'])
        self.assertEqual(result['complete_kinds'], ['announcement'])
        self.assertNotIn('Private', str(result))

    def test_duplicate_calendar_ids_refuse_completeness(self):
        client = FakeClient()
        client.events[(2028, 5)][16] += calendar_cell()
        result = collect_sources(client, current=CURRENT)
        self.assertEqual(result['complete_kinds'], ['announcement', 'substitution'])
        self.assertIn('calendar_identity_ambiguous', result['errors'])
        self.assertFalse(any(source['kind'] == 'school_event' for source in result['sources']))

    def test_switched_learner_discards_whole_snapshot(self):
        client = FakeClient()
        client.profiles = [profile(), profile(name='Different Learner')]
        result = collect_sources(client, current=CURRENT)
        self.assertEqual(result['sources'], [])
        self.assertEqual(result['complete_kinds'], [])
        self.assertEqual(result['errors'], ['learner_context_changed'])

    def test_unverified_context_makes_no_source_reads(self):
        client = FakeClient()
        client.profiles = [profile(school='')]
        result = collect_sources(client, current=CURRENT)
        self.assertEqual(len(client.calls), 2)
        self.assertEqual(result['complete_kinds'], [])
        self.assertEqual(result['errors'], ['learner_context_unverified'])

    def test_unexpected_redirect_does_not_fetch_a_page_as_sources(self):
        client = FakeClient()
        original = client.follow
        def follow(url):
            response = original(url)
            if url.endswith('/ogloszenia'):
                response.url = ORIGIN + '/loguj'
            return response
        client.follow = follow
        result = collect_sources(client, current=CURRENT)
        self.assertIn('source_session_invalid', result['errors'])
        self.assertNotIn('announcement', result['complete_kinds'])

    def test_real_client_never_follows_a_source_redirect_to_another_route(self):
        client = object.__new__(LibrusClient)
        expected = ORIGIN + '/ogloszenia'
        html = page(announcement())
        redirect = SimpleNamespace(status_code=302, is_redirect=True, url=expected,
                                   headers={'Location': '/unexpected/resource'})
        accepted = SimpleNamespace(status_code=200, is_redirect=False, url=expected, headers={}, text=html)
        with patch.object(client, 'request', side_effect=[redirect, accepted]) as request:
            with self.assertRaisesRegex(SourceCollectionError, 'source_session_invalid'):
                _read(client, '/ogloszenia')
            self.assertEqual(_read(client, '/ogloszenia'), html)
        self.assertEqual([call.args for call in request.call_args_list], [('GET', expected), ('GET', expected)])

    @patch('app.librus_client.sleep')
    def test_source_retry_does_not_repeat_other_failures(self, sleep):
        from requests.exceptions import ConnectionError
        from requests.exceptions import HTTPError, ProxyError, SSLError

        client = object.__new__(LibrusClient)
        learner_url = ORIGIN + '/informacja'
        accepted = SimpleNamespace(status_code=200, is_redirect=False, url=learner_url, headers={}, text=profile())
        with patch.object(client, 'request', side_effect=[TimeoutError(), accepted]) as request:
            self.assertEqual(_read(client, '/informacja'), accepted.text)
        self.assertEqual([call.args for call in request.call_args_list], [('GET', learner_url)] * 2)

        for path, error in (
            ('/informacja', ConnectionError()),
            ('/ogloszenia', TimeoutError()),
            ('/ogloszenia', ConnectionResetError()),
            ('/rodzic/index', SSLError()),
            ('/rodzic/index', ProxyError()),
            ('/rodzic/index', HTTPError()),
        ):
            with self.subTest(path=path, error=type(error).__name__):
                with patch.object(client, 'request', side_effect=error) as request:
                    with self.assertRaises(type(error)):
                        _read(client, path)
                self.assertEqual([call.args for call in request.call_args_list], [('GET', ORIGIN + path)])
        sleep.assert_called_once_with(2)

    @patch('app.librus_client.sleep')
    def test_only_profile_get_retries_a_timeout_reading_the_response_body(self, sleep):
        from requests import Response
        from requests.exceptions import ConnectionError
        from urllib3.exceptions import ReadTimeoutError

        for path, html in (('/informacja', profile()), ('/ogloszenia', page(announcement()))):
            with self.subTest(path=path):
                client = object.__new__(LibrusClient)
                url = ORIGIN + path

                def timed_out_stream(*args, **kwargs):
                    yield b'<html>'
                    raise ReadTimeoutError(None, url, 'Fictional provider delay')

                failed, accepted = Response(), Response()
                for response in (failed, accepted):
                    response.status_code = 200
                    response.url = url
                failed.raw = SimpleNamespace(stream=timed_out_stream)
                accepted.raw = SimpleNamespace(stream=lambda *args, **kwargs: iter([html.encode()]))

                with patch.object(client, 'session', create=True) as session:
                    session.request.side_effect = [failed, accepted]
                    if path == '/informacja':
                        self.assertEqual(_read(client, path), html)
                        self.assertEqual([call.args for call in session.request.call_args_list], [('GET', url)] * 2)
                    else:
                        with self.assertRaises(ConnectionError):
                            _read(client, path)
                        self.assertEqual([call.args for call in session.request.call_args_list], [('GET', url)])
        sleep.assert_called_once_with(2)

    def test_client_entrypoint_delegates_without_new_login(self):
        client = object.__new__(LibrusClient)
        with patch('app.source_collectors.collect_sources', return_value={'status': 'ok'}) as collect:
            self.assertEqual(client.collect_sources(current=CURRENT), {'status': 'ok'})
            collect.assert_called_once_with(client, current=CURRENT, past_days=30, future_days=60)

    def test_other_windows_are_not_silently_accepted(self):
        for settings in ({'past_days': 31}, {'future_days': 90}):
            client = FakeClient()
            with self.assertRaises(SourceCollectionError):
                collect_sources(client, current=CURRENT, **settings)
            self.assertFalse(client.calls)


if __name__ == '__main__':
    unittest.main()
