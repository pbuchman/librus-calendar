"""Bounded, inert Synergia announcement/calendar reads for the active learner.

Only the four known source routes and observed calendar detail routes are read.
Links, images, attachments and scripts are never followed. An optional private
sink inspects the parsed document in process; persisted technical descriptors
exclude raw HTML, field values and session URLs. Unknown markup is a failed collection,
not evidence that a source disappeared.
"""
from calendar import monthrange
from .health_state import (collection_attempt, failure_diagnostic, STRUCTURE_TAGS, STRUCTURE_ATTRIBUTES,
                           MAX_FORM_DESCRIPTORS, FORM_CONTROL_TYPES, FORM_METHODS)
from datetime import date, datetime, timedelta, timezone
import hashlib
from html import escape
from html.parser import HTMLParser
import json
import re
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo

from .core import as_datetime
from .librus_client import MAX_BODY, PocError, TextOnly, clean_text, html_to_text
from .source_incidents import classified, note_http_request, note_http_response, observe_source_failure, shape, source_step

ORIGIN = 'https://synergia.librus.pl'
WARSAW = ZoneInfo('Europe/Warsaw')
KINDS = ('announcement', 'school_event', 'substitution')
CALENDAR_KINDS = ('school_event', 'substitution')
MAX_ANNOUNCEMENTS = 500
MAX_CALENDAR_ITEMS = 1000
MAX_MONTHS = 5
VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'}
FORM_ASSOCIATED_TAGS = {'button', 'fieldset', 'input', 'object', 'output', 'select', 'textarea'}
PUBLICATION_STAMP = re.compile(r'Data dodania:\s*(\d{4}-\d{2}-\d{2} \d{2}:\d{2}(?::\d{2})?)', re.I)


class SourceCollectionError(PocError):
    """An allowlisted category, containing no provider content or request data."""
    code = 'source_collection_failed'

    def __init__(self, code='source_collection_failed', *, diagnostic_code=None, http_status=None, evidence=None,
                 private_capture_status=None, private_capture_id=None):
        self.code = code
        self.diagnostic_code = diagnostic_code or code
        self.http_status = http_status
        self.evidence = evidence
        self.private_capture_status = private_capture_status
        self.private_capture_id = private_capture_id
        super().__init__(code)


from .health_state import SOURCE_ERROR_CODES


def _structural_error(code, expected, actual, **evidence):
    return classified(SourceCollectionError(code), code, expected=expected, actual=actual, **evidence)


class Node:
    def __init__(self, tag='', attrs=(), parent=None):
        self.tag, self.attrs, self.parent = tag, dict(attrs), parent
        self.children = []

    def walk(self, tag=None):
        for child in self.children:
            if isinstance(child, Node):
                if tag is None or child.tag == tag:
                    yield child
                yield from child.walk(tag)

    def ancestor(self, tag):
        node = self.parent
        while node is not None:
            if node.tag == tag:
                return node
            node = node.parent

    def has_class(self, name):
        return name in (self.attrs.get('class') or '').split()

    def inert_html(self):
        # Reconstruct only for the existing TextOnly decoder. Attributes are
        # deliberately omitted: URLs and event handlers are not text content.
        if self.tag in TextOnly.DROP:
            return ''
        value = ''.join(child.inert_html() if isinstance(child, Node) else escape(child)
                        for child in self.children)
        return f'<{self.tag}>{value}</{self.tag}>' if self.tag else value

    def text(self):
        return html_to_text(self.inert_html())


class Document(HTMLParser):
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.root, self.closed_html = Node(), False
        self.current = self.root
        if not isinstance(html, str) or len(html.encode('utf-8')) > MAX_BODY:
            raise _structural_error('source_response_limit', 'complete_html_document',
                                    'above_limit' if isinstance(html, str) else shape(html))
        self.feed(html)
        self.close()
        if not self.closed_html or len(list(self.root.walk('html'))) != 1 or len(list(self.root.walk('body'))) != 1:
            raise _structural_error('source_markup_invalid', 'complete_html_document', 'other')

    def handle_starttag(self, tag, attrs):
        node = Node(tag, attrs, self.current)
        self.current.children.append(node)
        if tag not in VOID:
            self.current = node

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        node = self.current
        while node.parent is not None:
            if node.tag == tag:
                if tag == 'html':
                    self.closed_html = True
                self.current = node.parent
                return
            node = node.parent

    def handle_data(self, value):
        self.current.children.append(value)


def _norm(value):
    return re.sub(r'\s+', ' ', clean_text(value)).strip()


def _label(value):
    return _norm(value).casefold().rstrip(':').strip()


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, separators=(',', ':'), sort_keys=True).encode()).hexdigest()


def _rows(table):
    for row in table.walk('tr'):
        if row.ancestor('table') is table:
            cells = [node for node in row.children if isinstance(node, Node) and node.tag in {'td', 'th'}]
            if cells:
                yield cells


def _fields(table, ambiguous=None):
    fields, seen = {}, set()
    for cells in _rows(table):
        if len(cells) == 2:
            key = _label(cells[0].text())
            if key in seen:
                if ambiguous is None:
                    raise _structural_error('source_fields_ambiguous', 'single_field_value', 'conflicting_values')
                ambiguous.add(key)
                fields.pop(key, None)
            else:
                seen.add(key)
                fields[key] = cells[1]
    return fields


def _date(value, *, with_time=False):
    value = _norm(value)
    pattern = r'\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2}(?::\d{2})?)?' if with_time else r'\d{4}-\d{2}-\d{2}'
    if not re.fullmatch(pattern, value):
        raise _structural_error('source_date_invalid', 'valid_date', 'invalid_date')
    try:
        if ' ' in value:
            return datetime.fromisoformat(value).replace(tzinfo=WARSAW).isoformat()
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise _structural_error('source_date_invalid', 'valid_date', 'invalid_date') from None


def _no_pagination(document, path):
    for node in document.root.walk():
        if node.has_class('pagination') or node.has_class('pager') or node.attrs.get('rel') == 'next':
            raise _structural_error('source_pagination_unsupported', 'unpaginated_view', 'pagination_detected')
        try:
            parsed = urlsplit(urljoin(ORIGIN + path, node.attrs.get('href') or ''))
        except ValueError:
            continue
        if parsed.hostname == 'synergia.librus.pl' and parsed.path.rstrip('/') == path and parsed.query:
            raise _structural_error('source_pagination_unsupported', 'unpaginated_view', 'pagination_detected')


def _unprocessed_media_counts(node):
    """Count visible image/document references without requesting their targets."""
    images = len(list(node.walk('img')))
    document_links = 0
    for link in node.walk('a'):
        try:
            path = urlsplit(link.attrs.get('href') or '').path.casefold()
        except ValueError:
            continue
        if re.search(r'\.(?:pdf|docx?|xlsx?|pptx?|od[tps]|rtf|txt|csv|zip|jpe?g|png|gif|webp|svg|mp[34]|wav|ogg|webm)$', path):
            document_links += 1
    return {'image_count': images, 'document_link_count': document_links,
            'link_count': len(list(node.walk('a'))), 'attachment_count': images + document_links}


def parse_announcements(html, *, learner_id, fetched_at, report=None):
    """Parse every current announcement using labels, never positional values."""
    doc = Document(html)
    try:
        _no_pagination(doc, '/ogloszenia')
    except SourceCollectionError as error:
        if report is None:
            raise
        report(error, ('announcement',), list_gap=True)
    tables = [table for table in doc.root.walk('table')
              if table.has_class('printable') and table.has_class('decorated')]
    if not tables:
        if _norm(next(doc.root.walk('body')).text()).casefold() == 'brak ogłoszeń':
            return []
        raise _structural_error('announcement_markup_invalid', 'announcement_table', 'missing')
    if len(tables) > MAX_ANNOUNCEMENTS:
        raise classified(SourceCollectionError('announcement_limit'), 'announcement_limit',
                         limit=MAX_ANNOUNCEMENTS, observed_count=len(tables))
    expected_fields = {'dodał': 'announcement_sender', 'data publikacji': 'announcement_publication',
                       'treść': 'announcement_body'}
    result, seen = {}, set()
    for table in tables:
        source_id, gap_fields = '', ()
        try:
            ambiguous = set() if report is not None else None
            fields = _fields(table, ambiguous)
            missing = expected_fields.keys() - fields.keys()
            missing_error = None
            if missing:
                missing_error = _structural_error('announcement_markup_invalid', 'announcement_table', 'missing_fields',
                    expected_fields=list(expected_fields.values()),
                    missing_fields=sorted(expected_fields[key] for key in missing),
                    unknown_count=len(fields.keys() - expected_fields.keys()))
                if report is None or missing != {'treść'}:
                    names = {'dodał': 'sender', 'data publikacji': 'published_at', 'treść': 'text'}
                    gap_fields = tuple(names[key] for key in missing)
                    raise missing_error
            titles = [cells[0].text() for cells in _rows(table)
                      if len(cells) == 1 and cells[0].attrs.get('colspan') == '2' and cells[0].text()]
            if len(titles) != 1:
                gap_fields = ('title',)
                raise classified(SourceCollectionError('announcement_markup_invalid'), 'announcement_markup_invalid',
                                 expected='one_title', expected_count=1, observed_count=len(titles))
            title, sender = _norm(titles[0]), _norm(fields['dodał'].text())
            if not title or not sender:
                gap_fields = ('title',) if not title else ('sender',)
                raise _structural_error('announcement_markup_invalid', 'title_and_sender', 'empty')
            gap_fields = ('published_at',)
            published = _date(fields['data publikacji'].text())
            upstream_id = 'metadata:' + _digest([title, sender, published])
            source_id, gap_fields = 'announcement:' + upstream_id, ('identity',)
            if upstream_id in seen:
                result.pop(upstream_id, None)
                raise _structural_error('announcement_identity_ambiguous', 'stable_identity', 'duplicate_identity')
            seen.add(upstream_id)
        except SourceCollectionError as error:
            if report is None:
                raise
            report(error, ('announcement',), source_id, gap_fields, skipped=True, list_gap=True)
            continue
        body = fields['treść'].text() if 'treść' in fields else ''
        metadata = {'identity_basis': 'metadata_key', 'identity_ambiguous': True,
                    'publication_precision': 'date', 'content_hash': _digest([title, sender, published, body]),
                    'scope': 'all_current_announcements'}
        if missing_error is not None:
            metadata['partial_fields'] = ['text']
            report(missing_error, ('announcement',), source_id, ('text',))
        else:
            metadata.update(_unprocessed_media_counts(fields['treść']))
        result[upstream_id] = {'id': source_id, 'kind': 'announcement', 'upstream_id': upstream_id,
                              'learner_id': learner_id, 'title': title, 'sender': sender, 'published_at': published,
                              'updated_at': None, 'fetched_at': fetched_at, 'text': body, 'deleted': False,
                              'metadata': metadata}
    return list(result.values())


def parse_learner_context(html):
    """Read only the active profile; no account/child selection is performed."""
    doc = Document(html)
    observed = {}
    accepted = {'imię i nazwisko ucznia', 'imię i nazwisko', 'imię', 'nazwisko', 'klasa', 'oddział', 'szkoła', 'nazwa szkoły', 'identyfikator ucznia', 'id ucznia'}
    for table in doc.root.walk('table'):
        for cells in _rows(table):
            if len(cells) != 2:
                continue
            key = _label(cells[0].text())
            if key not in accepted:
                continue
            value = _norm(cells[1].text())
            if key in observed and observed[key] != value:
                raise _structural_error('learner_context_ambiguous', 'single_profile_value', 'conflicting_values')
            observed[key] = value
    name = observed.get('imię i nazwisko ucznia') or observed.get('imię i nazwisko') or _norm(observed.get('imię', '') + ' ' + observed.get('nazwisko', ''))
    class_name = observed.get('klasa') or observed.get('oddział')
    school = observed.get('szkoła') or observed.get('nazwa szkoły')
    provider_id = observed.get('identyfikator ucznia') or observed.get('id ucznia')
    if not name or not class_name or (not provider_id and not school):
        fields = {'learner_name': name, 'learner_class': class_name, 'learner_identity_basis': provider_id or school}
        raise _structural_error('learner_context_unverified', 'learner_profile', 'missing_fields',
                                expected_fields=list(fields), missing_fields=[key for key, value in fields.items() if not value])
    if provider_id and not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', provider_id):
        raise _structural_error('learner_context_unverified', 'valid_provider_identity', 'other')
    learner_id = 'synergia:student:' + provider_id if provider_id else 'synergia:profile:' + _digest([name, school])
    class_match = re.search(r'(?<!\d)(1[0-3]|[1-9])\s*([a-z])\b', class_name, re.I)
    class_id = (class_match.group(1) + class_match.group(2)).lower() if class_match else _norm(class_name).casefold()
    return {'id': learner_id, 'class_id': class_id, 'class_name': class_name,
            'name': name, 'school': school,
            'identity_basis': 'provider_id' if provider_id else 'profile_name_school',
            'selected_only': True}


def _verify_observed_learner(expected, observed):
    if observed == expected:
        return
    roles = {'id': 'learner_identity', 'name': 'learner_name', 'class_id': 'learner_class',
             'class_name': 'learner_class', 'school': 'learner_school', 'identity_basis': 'learner_identity_basis'}
    changed = {role for key, role in roles.items() if observed.get(key) != expected.get(key)} if isinstance(expected, dict) else set()
    actual = 'other_learner' if 'learner_identity' in changed else 'context_changed'
    raise _structural_error('learner_context_changed', 'bound_learner', actual, changed_fields=sorted(changed))


def _form_action_category(form):
    # The same strict origin/route rules as collection; never expose the URL.
    try:
        action = form.attrs.get('action', '')
        if not isinstance(action, str):
            return 'invalid'
        target = urlsplit(urljoin(ORIGIN + '/terminarz', action))
        if _trusted_view_url(target.geturl(), '/terminarz'):
            return 'calendar'
        if any(_trusted_view_url(target.geturl(), path) for path in ('/ogloszenia', '/informacja', '/rodzic/index')):
            return 'known_source'
        if (target.scheme == 'https' and target.hostname == 'synergia.librus.pl'
                and target.port in (None, 443) and target.username is None and target.password is None):
            return 'same_origin_other'
        return 'untrusted'
    except (ValueError, TypeError):
        return 'invalid'


def _calendar_forms_evidence(forms):
    """Inert, bounded form signatures; recognition never authorizes a form."""
    descriptors = []
    for position, form in enumerate(forms[:MAX_FORM_DESCRIPTORS], 1):
        path, current = [], form
        while current is not None and current.tag and len(path) < 8:
            path.append(current.tag if current.tag in STRUCTURE_TAGS else 'other')
            current = current.parent
        control_types, fields = {}, {}
        for node in form.walk():
            if node.tag not in {'input', 'select', 'button', 'textarea'} or node.ancestor('form') is not form:
                continue
            control_type = node.tag
            if node.tag == 'input':
                input_type = node.attrs.get('type', 'text')
                control_type = 'input_' + input_type.casefold() if isinstance(input_type, str) else 'input_other'
                if control_type not in FORM_CONTROL_TYPES:
                    control_type = 'input_other'
            control_types[control_type] = control_types.get(control_type, 0) + 1
            field = 'other'
            if node.tag == 'select':
                field = {'miesiac': 'month', 'rok': 'year'}.get(node.attrs.get('name'), 'other')
                if node.attrs.get('id') == 'language' and node.attrs.get('name') == 'Język':
                    field = 'language'
            elif control_type == 'input_hidden' and node.attrs.get('name') == 'requestkey':
                field = 'request_token'
            fields[field] = fields.get(field, 0) + 1
        raw_method = form.attrs.get('method', 'get')
        method = raw_method.lower() if isinstance(raw_method, str) else 'other'
        descriptors.append(dict(position=position,
            identity_category='expected_calendar_id' if form.attrs.get('id') == 'scheduleForm'
                else ('other_id' if form.attrs.get('id') else 'missing_id'),
            action_category=_form_action_category(form), method=method if method in FORM_METHODS else 'other',
            tag_path=list(reversed(path)), control_count=sum(control_types.values()),
            control_types=control_types, field_categories=fields))
    return dict(form_count=len(forms), forms=descriptors, omitted_form_count=len(forms) - len(descriptors))


def _calendar_form(doc, private_form_sink=None):
    try:
        return _validated_calendar_form(doc)
    except SourceCollectionError as error:
        if error.diagnostic_code.startswith('calendar_form_'):
            try:
                structure = error.evidence or _calendar_forms_evidence(list(doc.root.walk('form')))
                classified(error, error.diagnostic_code, expected='calendar_form', structure=structure)
            except Exception:
                pass
            error.private_capture_status = 'not_configured'
            if private_form_sink is not None:
                try:
                    artifact_id = private_form_sink(doc, error.diagnostic_code)
                    if not isinstance(artifact_id, str) or not re.fullmatch(r'[a-f0-9]{32}', artifact_id):
                        raise ValueError('Invalid private capture reference.')
                    error.private_capture_status = 'written'
                    error.private_capture_id = artifact_id
                except Exception:
                    error.private_capture_status = 'capture_failed'
        raise


def _grade_form_input(form, doc):
    """Recognize the grade-view form solely to ignore its hidden input."""
    if form.ancestor('form') is not None or (form.attrs.get('method') or '').lower() != 'post':
        return None
    try:
        target = urljoin(ORIGIN + '/terminarz', form.attrs.get('action') or '')
    except ValueError:
        return None
    if not _trusted_view_url(target, '/przegladaj_oceny/uczen'):
        return None
    for table in doc.root.walk('table'):
        if table.has_class('kalendarz') and (table.ancestor('form') is form or form in table.walk('form')):
            return None
    controls = [node for node in form.walk() if node.tag in FORM_ASSOCIATED_TAGS]
    if len(controls) != 1:
        return None
    control, = controls
    if control.tag == 'input' and (control.attrs.get('type') or '').casefold() == 'hidden':
        return control
    return None


def _validated_calendar_form(doc):
    forms = list(doc.root.walk('form'))
    form = next((candidate for candidate in forms if candidate.attrs.get('id') == 'scheduleForm'), None)
    grade_input = None
    if len(forms) == 2 and form is not None and form.ancestor('form') is None:
        other = forms[0] if forms[1] is form else forms[1]
        if other.attrs.get('id') != 'scheduleForm':
            grade_input = _grade_form_input(other, doc)
    if len(forms) != 1 and grade_input is None:
        raise SourceCollectionError('calendar_form_invalid', diagnostic_code='calendar_form_count',
                                    evidence=_calendar_forms_evidence(forms))
    if form is None:
        raise SourceCollectionError('calendar_form_invalid', diagnostic_code='calendar_form_id')
    target = urlsplit(urljoin(ORIGIN + '/terminarz', form.attrs.get('action', '')))
    if not _trusted_view_url(target.geturl(),'/terminarz'):
        raise SourceCollectionError('calendar_form_invalid', diagnostic_code='calendar_form_target')
    if form.attrs.get('method', 'get').lower() != 'post':
        raise SourceCollectionError('calendar_form_invalid', diagnostic_code='calendar_form_method')
    selected, choices = {}, {}
    external_languages=0
    for node in doc.root.walk():
        if grade_input is not None and node.tag in FORM_ASSOCIATED_TAGS and 'form' in node.attrs:
            raise SourceCollectionError('calendar_form_invalid', diagnostic_code='calendar_form_external_control')
        if node.tag in {'button','textarea'}:
            raise SourceCollectionError('calendar_form_invalid', diagnostic_code='calendar_form_' + node.tag)
        if node.tag in {'input', 'select'} and node is not grade_input and node.ancestor('form') is not form:
            if node.tag!='select':
                raise SourceCollectionError('calendar_form_invalid', diagnostic_code='calendar_form_external_control')
            if node.ancestor('form') is not None:
                raise SourceCollectionError('calendar_form_invalid', diagnostic_code='calendar_form_external_form')
            if node.attrs.get('id')!='language':
                raise SourceCollectionError('calendar_form_invalid', diagnostic_code='calendar_form_language_id')
            if node.attrs.get('name')!='Język':
                raise SourceCollectionError('calendar_form_invalid', diagnostic_code='calendar_form_language_name')
            external_languages+=1
            if external_languages>1:
                raise SourceCollectionError('calendar_form_invalid', diagnostic_code='calendar_form_language_duplicate')
            if len(list(node.walk('option'))) < 1:
                raise SourceCollectionError('calendar_form_invalid', diagnostic_code='calendar_form_language_empty')
            if len(list(node.walk('option'))) > 32:
                raise SourceCollectionError('calendar_form_invalid', diagnostic_code='calendar_form_language_limit')
        for attribute in ('href','onclick','onchange'):
            value=(node.attrs.get(attribute) or '').casefold()
            if re.search(r'(?:switch.{0,20}(?:child|student|user)|(?:zmien|zmień|wybierz).{0,30}(?:uczn|dziec|klas|oddzia))',value):
                raise SourceCollectionError('calendar_form_invalid', diagnostic_code='calendar_form_learner_switch')
    for select in form.walk('select'):
        key = select.attrs.get('name')
        if key not in {'miesiac', 'rok'}:
            raise SourceCollectionError('calendar_form_invalid', diagnostic_code='calendar_form_select_name')
        if key in selected:
            raise SourceCollectionError('calendar_form_invalid', diagnostic_code='calendar_form_select_duplicate')
        options = list(select.walk('option'))
        values = [node.attrs.get('value', '') for node in options if 'selected' in node.attrs]
        if len(values) != 1:
            raise SourceCollectionError('calendar_form_invalid', diagnostic_code='calendar_form_selected_count')
        if not values[0].isdigit():
            raise SourceCollectionError('calendar_form_invalid', diagnostic_code='calendar_form_selected_value')
        selected[key] = int(values[0])
        choices[key] = {node.attrs.get('value', '') for node in options}
    if 'miesiac' not in selected:
        raise SourceCollectionError('calendar_form_invalid', diagnostic_code='calendar_form_month_missing')
    if 'rok' not in selected:
        raise SourceCollectionError('calendar_form_invalid', diagnostic_code='calendar_form_year_missing')
    if not 1 <= selected['miesiac'] <= 12:
        raise SourceCollectionError('calendar_form_invalid', diagnostic_code='calendar_form_month_range')
    if not 1900 <= selected['rok'] <= 2200:
        raise SourceCollectionError('calendar_form_invalid', diagnostic_code='calendar_form_year_range')
    hidden = {}
    for node in form.walk('input'):
        name = node.attrs.get('name')
        if not name:
            raise SourceCollectionError('calendar_form_invalid', diagnostic_code='calendar_form_hidden_name')
        if node.attrs.get('type', '').casefold() != 'hidden':
            raise SourceCollectionError('calendar_form_invalid', diagnostic_code='calendar_form_hidden_type')
        if name not in {'requestkey'}:
            raise SourceCollectionError('calendar_form_invalid', diagnostic_code='calendar_form_hidden_field')
        if name in hidden:
            raise SourceCollectionError('calendar_form_invalid', diagnostic_code='calendar_form_hidden_duplicate')
        hidden[name] = node.attrs.get('value', '')
    if not hidden.get('requestkey'):
        raise SourceCollectionError('calendar_form_invalid', diagnostic_code='calendar_form_token_missing')
    return {'year': selected['rok'], 'month': selected['miesiac'], 'hidden': hidden, 'choices': choices}


def _is_cancellation_notice(cell, day):
    """Only the observed provider-labelled, inert single-cell day-table row."""
    row = cell.parent
    if row is None or row.tag != 'tr' or row.attrs:
        return False
    parent = row.parent
    if parent is not None and parent.tag == 'tbody' and not parent.attrs:
        parent = parent.parent
    if (parent is None or parent.tag != 'table' or parent.parent is not day
            or set(parent.attrs) - {'class', 'style'}
            or set(cell.attrs) - {'style'}
            or [node for node in row.children if isinstance(node, Node)] != [cell]
            or any(isinstance(node, str) and node.strip() for node in row.children)):
        return False
    children = [node for node in cell.children if isinstance(node, Node)]
    if len(children) != 1 or children[0].tag != 'br' or children[0].attrs or children[0].children:
        return False
    separator = cell.children.index(children[0])
    heading = _norm(''.join(cell.children[:separator]))
    body = _norm(''.join(cell.children[separator + 1:]))
    return heading == 'Odwołane zajęcia' and bool(body)


def _calendar_cell_evidence(cell, day):
    """Reduce provider markup to fixed enums and counts, excluding all values."""
    path, current = [], cell
    while current is not None:
        path.append(current.tag if current.tag in STRUCTURE_TAGS else 'other')
        if current is day or len(path) == 8:
            break
        current = current.parent
    children = [node for node in cell.children if isinstance(node, Node)]
    descendants = [cell, *cell.walk()]
    attributes = {key if key in STRUCTURE_ATTRIBUTES else 'other' for node in descendants for key in node.attrs}
    heading = []
    for child in cell.children:
        if isinstance(child, Node):
            if child.tag != 'br':
                heading = []
            break
        heading.append(child)
    provider_type = {'Odwołane zajęcia': 'cancelled_lessons', 'Zastępstwo': 'substitution'}.get(_norm(''.join(heading)), 'unknown')
    row = cell.parent
    return {'tag_path': list(reversed(path)),
            'child_tags': sorted({node.tag if node.tag in STRUCTURE_TAGS else 'other' for node in children}),
            'attribute_categories': sorted(attributes), 'provider_type': provider_type,
            'child_count': len(children),
            'row_cell_count': sum(isinstance(node, Node) and node.tag in {'td', 'th'} for node in row.children) if row and row.tag == 'tr' else 0}


def _calendar_entry(cell, day, title, when, report):
    raw_onclick = cell.attrs.get('onclick', '')
    onclick = (raw_onclick or '').strip()
    match = re.fullmatch(r'''location\.href\s*=\s*['"](/terminarz/(szczegoly|szczegoly_wolne)/(\d+))['"];?''', onclick)
    # The rendered text can concatenate the type and following lesson
    # number without whitespace ("Zastępstwo4."). This is the observed
    # type label inside a validated calendar event cell, not prose.
    is_substitution = bool(re.search(r'zastępstwo', title, re.I)) or _is_cancellation_notice(cell, day)
    if raw_onclick is None or onclick and not match:
        structure = _calendar_cell_evidence(cell, day)
        raise classified(SourceCollectionError('calendar_detail_route_invalid', evidence=structure),
                         'calendar_detail_route_invalid', expected='calendar_detail_action',
                         actual='unexpected_detail_action', structure=structure)
    # Historical calendar entries can remain visible after their detail
    # action disappears. Accept only their observed event-cell shape,
    # retaining an explicitly ambiguous metadata identity for review.
    is_unlinked_event = (cell.has_class('no-border-left') and cell.has_class('no-border-right'))
    if not match and not is_substitution and not is_unlinked_event:
        structure = _calendar_cell_evidence(cell, day)
        raise classified(SourceCollectionError('calendar_identity_unverified', evidence=structure),
                         'calendar_identity_unverified', expected='calendar_event_cell',
                         actual='unknown_event_cell', structure=structure)
    tooltip = html_to_text(cell.attrs.get('title') or '')
    published = PUBLICATION_STAMP.search(tooltip)
    kind = 'substitution' if is_substitution else 'school_event'
    upstream_id = (('holiday:' if match.group(2) == 'szczegoly_wolne' else 'detail:') + match.group(3)) if match else 'metadata:' + _digest([when.isoformat(), title])
    identity = kind + ':' + upstream_id
    partial_fields = []
    try:
        if published:
            published = _date(published.group(1), with_time=True)
        elif re.search(r'Data dodania:', tooltip, re.I):
            raise _structural_error('source_date_invalid', 'valid_date', 'invalid_date')
    except SourceCollectionError as error:
        if report is None:
            raise
        report(error, (kind,), identity, ('published_at',))
        partial_fields.append('published_at')
        # Preserve unrelated visible tooltip lines without the malformed date.
        tooltip = '\n'.join(line for line in tooltip.splitlines() if not re.search(r'Data dodania:', line, re.I))
        published = None
    entry = {'kind': kind, 'upstream_id': upstream_id, 'title': title,
             'event_start': when.isoformat(), 'tooltip': tooltip,
             'published_at': published, 'detail_path': match.group(1) if match else None}
    if partial_fields:
        entry['partial_fields'] = partial_fields
    return entry


def parse_calendar_month(html, *, start, end, private_form_sink=None, report=None):
    doc = Document(html)
    form = _calendar_form(doc, private_form_sink)
    tables = [node for node in doc.root.walk('table') if node.has_class('kalendarz')]
    if len(tables) != 1:
        raise classified(SourceCollectionError('calendar_markup_invalid'), 'calendar_markup_invalid',
                         expected='one_calendar_table', expected_count=1, observed_count=len(tables))
    days, ambiguous_days, entries = set(), set(), []
    observed_cells = 0
    for day in tables[0].walk('div'):
        if not day.has_class('kalendarz-dzien'):
            continue
        match = re.match(r'\s*(\d{1,2})(?:\D|$)', day.text())
        try:
            if not match:
                raise _structural_error('calendar_markup_invalid', 'valid_calendar_day', 'missing')
            try:
                when = date(form['year'], form['month'], int(match.group(1)))
            except ValueError:
                raise _structural_error('calendar_date_invalid', 'valid_calendar_day', 'invalid_date') from None
            if when.day in days:
                ambiguous_days.add(when.isoformat())
                raise _structural_error('calendar_markup_invalid', 'unique_calendar_day', 'duplicate_calendar_day')
        except SourceCollectionError as error:
            if report is None:
                raise
            report(error, CALENDAR_KINDS, '', ('event_start',), list_gap=True)
            continue
        days.add(when.day)
        for cell in day.walk('td'):
            title = _norm(cell.text())
            if not title:
                continue
            if not start <= when <= end:
                continue
            observed_cells += 1
            if observed_cells > MAX_CALENDAR_ITEMS:
                raise SourceCollectionError('calendar_limit')
            try:
                entries.append(_calendar_entry(cell, day, title, when, report))
            except SourceCollectionError as error:
                if report is None:
                    raise
                report(error, CALENDAR_KINDS, '', (), skipped=True, list_gap=True)
    expected_days = monthrange(form['year'], form['month'])[1]
    if days != set(range(1, expected_days + 1)):
        error = _structural_error('calendar_month_incomplete', 'full_month', 'incomplete_month',
                                  expected_count=expected_days, observed_count=len(days))
        if report is None:
            raise error
        report(error, CALENDAR_KINDS, '', (), list_gap=True)
    return form, [entry for entry in entries if entry['event_start'] not in ambiguous_days]


def _calendar_detail_time_range(day, rows):
    error = _structural_error('calendar_detail_markup_invalid', 'valid_time_range', 'invalid_time_range',
                              observed_fields=['detail_time_range'])
    if len(rows) != 1 or [cell.tag for cell in rows[0]] != ['th', 'td'] or any(rows[0][1].walk()):
        raise error
    match = re.fullmatch(r'([0-9]{1,2}:[0-9]{2})\s*[-–]\s*([0-9]{1,2}:[0-9]{2})', rows[0][1].text())
    if not match:
        raise error
    day = _date(day)
    try:
        start, end = (as_datetime(f'{day}T{clock.zfill(5)}') for clock in match.groups())
    except ValueError:
        raise error from None
    if start >= end:
        raise error
    return start.isoformat(), end.isoformat()


DETAIL_FIELDS = {'data': 'event_start', 'data dodania': 'published_at', 'nauczyciel': 'sender',
                 'nr lekcji': 'lesson', 'opis': 'description', 'przedmiot': 'subject',
                 'rodzaj': 'type', 'zakres': 'scope', 'przedział czasu': 'event_range'}


def parse_calendar_detail(html, *, holiday=False, report=None):
    doc = Document(html)
    roles = {'data': 'detail_date', 'data dodania': 'detail_publication', 'nauczyciel': 'detail_teacher',
             'nr lekcji': 'detail_lesson', 'opis': 'detail_description', 'przedmiot': 'detail_subject',
             'rodzaj': 'detail_type', 'zakres': 'detail_scope'}
    time_label = 'przedział czasu'
    if not holiday:
        roles[time_label] = 'detail_time_range'
    candidates = []
    for table in doc.root.walk('table'):
        ambiguous = set() if report is not None else None
        fields = _fields(table, ambiguous)
        observed = fields.keys() | (ambiguous or set())
        required = {'zakres', 'data dodania'} if holiday else {'data', 'rodzaj', 'opis'}
        if holiday:
            recognized = (bool(required & observed) if report is not None else required <= observed)
        else:
            recognized = len(required & observed) >= 2 if report is not None else (
                'data' in observed and bool({'rodzaj', 'opis'} & observed))
        if recognized:
            candidates.append((table, fields, ambiguous))
    if len(candidates) != 1:
        raise classified(SourceCollectionError('calendar_detail_markup_invalid'), 'calendar_detail_markup_invalid',
                         expected='one_detail_table', expected_count=1, observed_count=len(candidates))
    table, fields, ambiguous = candidates[0]
    time_rows = [cells for cells in _rows(table) if _label(cells[0].text()) == time_label]
    if ambiguous:
        report(_structural_error('source_fields_ambiguous', 'single_field_value', 'conflicting_values'),
               tuple(DETAIL_FIELDS.get(key, 'fields') for key in ambiguous))
    if not fields.keys() <= roles.keys() or (holiday and time_rows):
        error = _structural_error('calendar_detail_markup_invalid', 'one_detail_table', 'unknown_fields',
                                  observed_fields=sorted(roles[key] for key in fields if key in roles))
        if report is None:
            raise error
        report(error, ('fields',))
    result = {key: node.text() for key, node in fields.items() if key in roles}
    for label in ('zakres', 'data dodania') if holiday else ('data',):
        if result.get(label):
            continue
        error = _structural_error('calendar_detail_markup_invalid', 'one_detail_table', 'empty',
                                  missing_fields=[roles[label]])
        if report is None:
            raise error
        report(error, (DETAIL_FIELDS[label],))
        result.pop(label, None)
    if time_rows and not holiday:
        try:
            result['event_range'] = _calendar_detail_time_range(result.get('data', ''), time_rows)
        except SourceCollectionError as error:
            if report is None:
                raise
            report(error, ('event_range',))
            result.pop(time_label, None)
    if 'data dodania' in result:
        try:
            result['published_at'] = _date(result['data dodania'], with_time=True)
        except SourceCollectionError as error:
            if report is None:
                raise
            report(error, ('published_at',))
            result.pop('data dodania')
    return result


def _trusted_view_url(value,path):
    try:
        final=urlsplit(value)
        return (final.scheme=='https'and final.hostname=='synergia.librus.pl'and final.port in (None,443)
                and final.username is None and final.password is None and final.path==path
                and not final.query and not final.fragment)
    except (ValueError,TypeError):return False


def _checked_response(response,path):
    status = getattr(response, 'status_code', None)
    if (status != 200 or (redirected := getattr(response, 'is_redirect', False))
            or not _trusted_view_url(getattr(response, 'url', ''), path)):
        evidence = {}
        if type(status) is int and 100 <= status <= 599:
            evidence['http_status'] = status
        actual = 'unexpected_status' if status != 200 else 'redirect_response' if redirected else 'unexpected_destination'
        raise classified(SourceCollectionError('source_session_invalid', http_status=status), 'source_session_invalid',
                         expected='trusted_response', actual=actual, **evidence)
    return response.text


def _get_source_response(client, path):
    note_http_request('GET')
    reader = getattr(client, 'read_source', None)
    return reader(path) if reader is not None else client.follow(ORIGIN + path)


def _read(client, path):
    try:
        response = _get_source_response(client, path)
    except Exception as error:
        if path not in {'/rodzic/index', '/informacja'}:
            raise
        from requests.exceptions import ConnectionError

        if path == '/rodzic/index':
            # Requests uses ConnectionError subclasses for TLS and proxy failures.
            if not isinstance(error, ConnectionResetError) and type(error) is not ConnectionError:
                raise
        else:
            from requests.exceptions import Timeout
            from urllib3.exceptions import ReadTimeoutError

            # Requests wraps timeouts while consuming the response body.
            body_timed_out = (type(error) is ConnectionError and len(error.args) == 1
                              and isinstance(error.args[0], ReadTimeoutError))
            if not isinstance(error, (TimeoutError, Timeout)) and not body_timed_out:
                raise
        response = _get_source_response(client, path)
    note_http_response(response, 'GET')
    return _checked_response(response, path)


def _select_month(client, form, year, month):
    try:
        if str(month) not in form['choices']['miesiac'] or str(year) not in form['choices']['rok']:
            raise _structural_error('calendar_window_unsupported', 'available_selection', 'unsupported_selection')
        data = dict(form['hidden'], miesiac=str(month), rok=str(year))
        note_http_request('POST')
        response = client.request('POST', ORIGIN + '/terminarz', data=data)
        note_http_response(response, 'POST')
        html=_checked_response(response,'/terminarz')
        # A successful POST is not proof that the view changed. Parse and verify it.
        selected = _calendar_form(Document(html), getattr(client, 'private_form_diagnostic_sink', None))
        if (selected['year'], selected['month']) != (year, month):
            raise _structural_error('calendar_selection_failed', 'selected_month', 'different_selection',
                                    year_matches=selected['year'] == year, month_matches=selected['month'] == month)
        return html, selected
    except Exception as error:
        error.collection_step = 'calendar_select'
        raise

def _months(start, end, *, history=False):
    year, month = start.year, start.month
    result = []
    while (year, month) <= (end.year, end.month):
        result.append((year, month))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    if len(result) > (12 if history else MAX_MONTHS):
        raise SourceCollectionError('calendar_window_unsupported')
    return result


def _set_holiday_dates(source, dates, detail_text):
    """Represent only observed dates; gaps are distinct exclusive-end periods."""
    dates = sorted(set(dates))
    periods = []
    for value in dates:
        day = date.fromisoformat(value)
        if periods and periods[-1]['end'] == value:
            periods[-1]['end'] = (day + timedelta(days=1)).isoformat()
        else:
            periods.append({'start': value, 'end': (day + timedelta(days=1)).isoformat()})
    metadata = source['metadata']
    metadata.update(event_dates=dates, event_periods=periods, event_start=dates[0],
                    event_end=periods[0]['end'] if len(periods) == 1 else None)
    source['text'] = detail_text + '\nObserved event dates: ' + ', '.join(dates)
    metadata['content_hash'] = _digest([source['title'], source['text'], source['published_at'], dates])


def calendar_detail_body(fields):
    return '\n'.join(f'{key}: {value}' for key, value in fields.items())


def _calendar_source(client, entry, identity, *, learner_id, fetched_at, start, end, holiday, report):
    detail = {}
    partial_fields = set(entry.get('partial_fields', ()))

    def detail_gap(error, fields, *, proof_fields=None):
        if report is None:
            raise error
        partial_fields.update(fields)
        report(error, (entry['kind'],), identity, fields if proof_fields is None else proof_fields)

    if entry['detail_path']:
        with source_step('calendar_detail', 'skip_kind', step='read_detail'):
            try:
                detail = parse_calendar_detail(_read(client, entry['detail_path']), holiday=holiday, report=detail_gap if report else None)
            except Exception as error:
                status = getattr(getattr(error, 'response', None), 'status_code', None)
                if (report is None or status in {401, 403}
                        or (isinstance(error, SourceCollectionError) and error.code == 'source_session_invalid')):
                    raise
                unavailable = ['text', 'fields', 'sender', 'event_range', 'description']
                if entry['published_at'] is None:
                    unavailable.append('published_at')
                detail_gap(error, unavailable, proof_fields=('text',))
            if detail.get('published_at') and entry['published_at'] and detail['published_at'] != entry['published_at']:
                error = _structural_error('calendar_publication_ambiguous', 'matching_publication', 'different_publication')
                detail_gap(error, ('published_at',))
                for field in ('published_at', 'data dodania'):
                    detail.pop(field, None)
            if detail.get('data') and detail['data'] != entry['event_start']:
                detail_gap(_structural_error('calendar_detail_markup_invalid', 'matching_event_date', 'different_event_date'),
                           ('event_start', 'event_range'))
                for field in ('event_range', 'data', 'przedział czasu'):
                    detail.pop(field, None)
    publication = None if 'published_at' in partial_fields else detail.get('published_at') or entry['published_at']
    fields = {key: value for key, value in detail.items() if key not in {'published_at', 'event_range'}}
    event_start, event_end = detail.get('event_range', (entry['event_start'], None))
    tooltip_text = PUBLICATION_STAMP.sub('', entry['tooltip']).strip()
    visible_text = '\n'.join(dict.fromkeys(filter(None, (entry['title'], tooltip_text))))
    body = calendar_detail_body(fields) or entry['tooltip'] or entry['title']
    if 'text' in partial_fields:
        body = ''
    metadata = {'identity_basis': 'provider_id' if entry['detail_path'] else 'metadata_key',
                'identity_ambiguous': not bool(entry['detail_path']),
                'event_start': event_start, 'event_end': event_end, 'event_precision': 'minute' if event_end else 'date',
                'publication_precision': 'second' if publication and 'T' in publication else 'date' if publication else 'unknown',
                'window_start': start.isoformat(), 'window_end': end.isoformat(), 'scope': 'event_date_window',
                'fields': fields, 'content_hash': _digest([entry['title'], body, publication])}
    if partial_fields:
        metadata['partial_fields'] = sorted(partial_fields)
    if 'text' in partial_fields:
        metadata['visible_text'] = visible_text
    return {'id': identity, 'kind': entry['kind'], 'upstream_id': entry['upstream_id'],
            'learner_id': learner_id, 'title': entry['title'], 'sender': detail.get('nauczyciel', ''),
            'published_at': publication, 'updated_at': None, 'fetched_at': fetched_at,
            'text': body, 'deleted': False, 'metadata': metadata,
            '_listing_digest': _digest(visible_text)}


def collect_calendar(client, *, learner_id, fetched_at, start, end, learner=None, report=None, history=False):
    sink = getattr(client, 'collection_diagnostic_sink', None)
    private_sink = getattr(client, 'private_form_diagnostic_sink', None)
    with collection_attempt(sink, collection_step='calendar_initial'):
        with source_step('calendar_initial', 'skip_kind', step='read_calendar'):
            html = _read(client, '/terminarz')
            form = _calendar_form(Document(html), private_sink)
    original = (form['year'], form['month'])
    moved = False
    result, seen, holidays, conflicting = {}, set(), {}, set()
    primary_error = None
    salvaged = False
    try:
        with collection_attempt(sink, collection_step='calendar_collect'), source_step('calendar_scan', 'skip_kind'):
            for year, month in _months(start, end, history=history):
                selected = False
                if (form['year'], form['month']) != (year, month):
                    # A failed POST may still change the session view. Restore in
                    # finally even when parsing/verifying its response failed.
                    moved = True
                    with source_step('calendar_select', 'skip_kind', step='select_month'):
                        html, form = _select_month(client, form, year, month)
                    selected = True
                try:
                    operation = 'calendar_select' if selected else 'calendar_scan'
                    with source_step(operation, 'skip_kind', step='read_calendar'):
                        form, entries = parse_calendar_month(html, start=start, end=end, private_form_sink=private_sink, report=report)
                except SourceCollectionError as error:
                    if report is not None and error.code == 'calendar_markup_invalid':
                        report(error, CALENDAR_KINDS, list_gap=True)
                        continue
                    if selected:
                        error.collection_step = 'calendar_select'
                    raise
                if learner is not None:
                    with source_step('calendar_scan', 'skip_kind', step='verify_learner'):
                        _verify_observed_learner(learner, parse_learner_context(_read(client, '/informacja')))
                for entry in entries:
                    identity = entry['kind'] + ':' + entry['upstream_id']
                    holiday = entry['detail_path'] is not None and entry['upstream_id'].startswith('holiday:')
                    if identity in conflicting:
                        continue
                    if identity in seen and not holiday:
                        error = _structural_error('calendar_identity_ambiguous', 'stable_identity', 'duplicate_identity')
                        if report is None:
                            raise error
                        conflicting.add(identity)
                        result.pop(identity, None)
                        report(error, (entry['kind'],), identity, ('identity',), skipped=True, list_gap=True)
                        continue
                    seen.add(identity)
                    source = _calendar_source(client, entry, identity, learner_id=learner_id,
                        fetched_at=fetched_at, start=start, end=end, holiday=holiday, report=report)
                    if holiday:
                        metadata, body = source['metadata'], source['text']
                        signature = _digest([entry['kind'], entry['title'], metadata['fields'], source['published_at'],
                                             metadata.get('partial_fields', ())])
                        if identity in holidays:
                            previous, previous_signature = holidays[identity]
                            if (previous_signature != signature
                                    or entry['event_start'] in previous['metadata']['event_dates']):
                                error = _structural_error('calendar_identity_ambiguous', 'stable_identity', 'duplicate_identity')
                                if report is None:
                                    raise error
                                conflicting.add(identity)
                                result.pop(identity, None)
                                report(error, (entry['kind'],), identity, ('identity',), skipped=True, list_gap=True)
                                continue
                            _set_holiday_dates(previous, previous['metadata']['event_dates'] + [entry['event_start']], body)
                            continue
                        _set_holiday_dates(source, [entry['event_start']], body)
                        holidays[identity] = (source, signature)
                    result[identity] = source
                    if len(result) > MAX_CALENDAR_ITEMS:
                        raise SourceCollectionError('calendar_limit')
    except BaseException as error:
        primary_error = error
        code = error.code if isinstance(error, SourceCollectionError) else ''
        status = getattr(getattr(error, 'response', None), 'status_code', None)
        if (report is None or not isinstance(error, Exception) or code.startswith('learner_context_')
                or code in {'source_session_invalid', 'calendar_limit'} or status in {401, 403}):
            raise
        # A later month failed to verify. Earlier entries were read only after
        # validating their own month, route and learner, and cannot prove absence.
        salvaged = True
        report(error, CALENDAR_KINDS, list_gap=True, fallback='school_event_collection_failed')
    finally:
        if moved:
            try:
                with collection_attempt(sink, collection_step='calendar_restore'):
                    # Obtain fresh form state after a failed request; never replay an
                    # earlier requestkey. Restore only this temporary session's view.
                    primary_failed = primary_error is not None
                    with source_step('calendar_restore', 'restore_failed', step='restore_view', primary_failed=primary_failed):
                        latest_html = _read(client, '/terminarz')
                        latest = _calendar_form(Document(latest_html), private_sink)
                    if (latest['year'], latest['month']) != original:
                        try:
                            with source_step('calendar_restore', 'restore_failed', step='select_month', primary_failed=primary_failed):
                                _select_month(client, latest, *original)
                        except Exception as error:
                            raise SourceCollectionError('calendar_restore_failed',
                                diagnostic_code=getattr(error, 'diagnostic_code', 'calendar_restore_failed'),
                                http_status=failure_diagnostic(error).get('http_status'),
                                evidence=failure_diagnostic(error).get('evidence'),
                                private_capture_status=getattr(error, 'private_capture_status', None),
                                private_capture_id=getattr(error, 'private_capture_id', None)) from None
                    if learner is not None:
                        with source_step('calendar_restore', 'restore_failed', step='verify_learner', primary_failed=primary_failed):
                            _verify_observed_learner(learner, parse_learner_context(_read(client, '/informacja')))
            except Exception as error:
                if (primary_error is None or (isinstance(primary_error, Exception)
                        and isinstance(error, SourceCollectionError) and error.code.startswith('learner_context_'))):
                    raise
                if salvaged:
                    raise primary_error from None
    return list(result.values())


def collect_sources(client, *, current=None, past_days=30, future_days=60):
    """Collect validated rows and independent evidence of listing completeness."""
    if past_days != 30 or future_days != 60:
        raise SourceCollectionError('source_window_invalid')
    current = current or datetime.now(WARSAW)
    if not isinstance(current, datetime):
        raise SourceCollectionError('source_window_invalid')
    if current.tzinfo is None:
        current = current.replace(tzinfo=WARSAW)
    current = current.astimezone(WARSAW)
    return _collect_window(client, current.date() - timedelta(days=30), current.date() + timedelta(days=60))


def collect_history(client, start, end):
    """Explicit school-year history; the normal 30-day synchronization is unchanged."""
    if not isinstance(start, date) or not isinstance(end, date) or not 0 < (end - start).days <= 366:
        raise SourceCollectionError('source_window_invalid')
    return _collect_window(client, start, end - timedelta(days=1), history=True)


def _collect_window(client, start, end, *, history=False):
    fetched_at = datetime.now(timezone.utc).isoformat()
    coverage = {kind: {'complete': 0, 'partial': 0, 'skipped': 0, 'list_complete': True} for kind in KINDS}
    result = {'sources': [], 'complete_kinds': [], 'learner': None, 'status': 'partial', 'errors': [],
              'coverage': coverage, 'gaps': [],
              'kind_errors': {}, 'fetched_at': fetched_at, 'window_start': start.isoformat(),
              'window_end': end.isoformat()}
    sink = getattr(client, 'collection_diagnostic_sink', None)

    def report(error, kinds, source_id='', fields=(), *, skipped=False, list_gap=False, fallback='source_collection_failed'):
        observe_source_failure(error, decision='skip_row' if skipped else 'continue_fetch')
        code = error.code if isinstance(error, SourceCollectionError) else fallback
        if code not in result['errors']:
            result['errors'].append(code)
        fields = sorted(set(fields))
        for kind in kinds:
            result['kind_errors'].setdefault(kind, code)
            if list_gap:
                coverage[kind]['list_complete'] = False
            if skipped:
                coverage[kind]['skipped'] += 1
            for identity in ('', source_id) if list_gap and source_id else (source_id,):
                gap = {'kind': kind, 'source_id': identity, 'code': code, 'fields': fields,
                       'blocking': list_gap or not fields or bool(set(fields) - {'published_at', 'sender'})}
                if gap not in result['gaps']:
                    result['gaps'].append(gap)

    def discard_batch(error):
        result['learner'], result['sources'], result['gaps'] = None, [], []
        result['kind_errors'].clear()
        for kind in KINDS:
            coverage[kind].update(complete=0, partial=0, skipped=0, list_complete=False)
        report(error, KINDS, list_gap=True, fallback='learner_collection_failed')

    try:
        with collection_attempt(sink, collection_step='learner'):
            with source_step('learner_profile', 'abort_collection', step='open_view'):
                _read(client, '/rodzic/index')
            with source_step('learner_profile', 'abort_collection', step='read_profile'):
                learner = parse_learner_context(_read(client, '/informacja'))
            result['learner'] = learner
    except Exception as error:
        discard_batch(error)
        return result
    for kinds, collect in (
        (('announcement',), lambda: parse_announcements(_read(client, '/ogloszenia'), learner_id=learner['id'], fetched_at=fetched_at, report=report)),
        (CALENDAR_KINDS, lambda: collect_calendar(client, learner_id=learner['id'], fetched_at=fetched_at,
            start=date.fromisoformat(result['window_start']), end=date.fromisoformat(result['window_end']), learner=learner, report=report, history=history)),
    ):
        try:
            if kinds == ('announcement',):
                with collection_attempt(sink, source_kind='announcement', collection_step='announcement'):
                    with source_step('announcement', 'skip_kind', step='read_announcement'):
                        sources = collect()
            else:
                sources = collect()
            result['sources'].extend(sources)
        except Exception as error:
            if isinstance(error, SourceCollectionError) and error.code.startswith('learner_context_'):
                discard_batch(error)
                return result
            report(error, kinds, list_gap=True, fallback=kinds[0] + '_collection_failed')
    try:
        with collection_attempt(sink, collection_step='learner_check'):
            with source_step('learner_recheck', 'discard_batch', step='open_view'):
                _read(client, '/rodzic/index')
            with source_step('learner_recheck', 'discard_batch', step='verify_learner'):
                _verify_observed_learner(learner, parse_learner_context(_read(client, '/informacja')))
    except Exception as error:
        discard_batch(error)
        return result
    from .source_audience import AUDIENCE_KEY, mint_calendar_audience
    for source in result['sources']:
        kind = source['kind']
        if kind == 'school_event':
            source['metadata'][AUDIENCE_KEY] = mint_calendar_audience(source, learner)
        count = 'partial' if source['metadata'].get('partial_fields') else 'complete'
        coverage[kind][count] += 1
    result['complete_kinds'] = [kind for kind in KINDS if kind not in result['kind_errors']]
    result['status'] = 'ok' if not result['errors'] and set(result['complete_kinds']) == set(KINDS) else 'partial'
    return result
