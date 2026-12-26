"""Shared controls keep native semantics and a closed template API."""

from html.parser import HTMLParser
from pathlib import Path
from unittest import TestCase

from jinja2 import Environment, FileSystemLoader, UndefinedError


class Markup(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.tags = []
        self.text = ''
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def handle_data(self, data):
        self.text += data


class MaterialControlsTests(TestCase):
    def setUp(self):
        directory = Path(__file__).resolve().parents[1] / 'app' / 'templates'
        self.env = Environment(loader=FileSystemLoader(directory), autoescape=True)

    def render(self, template, **values):
        imports = "{% from 'controls.html' import button, input, select, textarea %}"
        return Markup(self.env.from_string(imports + template).render(**values))

    def test_button_intents_and_types_are_explicit(self):
        for intent, type_, css_class in (
            ('primary', 'submit', 'primary'), ('secondary', 'submit', 'subtle'),
            ('danger', 'submit', 'primary'), ('text', 'reset', 'subtle'),
        ):
            with self.subTest(intent=intent, type=type_):
                result = self.render("{{ button('Wybierz', intent, type) }}", intent=intent, type=type_)
                self.assertEqual(result.tags, [('button', {
                    'type': type_, 'class': css_class, 'data-control': 'button', 'data-intent': intent,
                })])
                self.assertEqual(result.text, 'Wybierz')
        result = self.render("{{ button('Pokaż', 'text') }}")
        self.assertEqual(result.tags[0][1]['type'], 'button')

    def test_button_preserves_submission_and_accessible_name(self):
        result = self.render(
            "{{ button(label, 'secondary', 'submit', name='decision', value='', aria_label=label,"
            " describedby='scope effect', formnovalidate=true, disabled=true) }}",
            label='<Odrzuć> "ofertę"',
        )
        self.assertEqual(len(result.tags), 1)
        self.assertEqual(result.text, '<Odrzuć> "ofertę"')
        self.assertEqual(result.tags[0][1], {
            'class': 'subtle', 'type': 'submit', 'data-control': 'button', 'data-intent': 'secondary',
            'name': 'decision', 'value': '', 'aria-label': result.text, 'aria-describedby': 'scope effect',
            'formnovalidate': None, 'disabled': None,
        })

    def test_input_preserves_types_and_native_field_attributes(self):
        for type_ in ('text', 'search', 'date', 'time', 'datetime-local', 'checkbox', 'radio'):
            with self.subTest(type=type_):
                result = self.render("{{ input('choice', type) }}", type=type_)
                self.assertEqual(result.tags, [('input', {
                    'type': type_, 'name': 'choice', 'data-control': 'input',
                })])
        date_input = self.render(
            "{{ input('day', 'date', value='2030-07-12', required=true,"
            " min='2030-07-01', max='2030-07-31') }}",
        )
        self.assertEqual(date_input.tags[0][1], {
            'type': 'date', 'name': 'day', 'data-control': 'input', 'value': '2030-07-12',
            'required': None, 'min': '2030-07-01', 'max': '2030-07-31',
        })
        time_input = self.render(
            "{{ input('time', 'time', value='', original='12:30', step='any',"
            " describedby='error-time', invalid=true) }}",
        )
        self.assertEqual(time_input.tags[0][1], {
            'type': 'time', 'name': 'time', 'data-control': 'input', 'value': '', 'data-original': '12:30',
            'aria-describedby': 'error-time', 'aria-invalid': 'true', 'step': 'any',
        })
        checked = self.render("{{ input('all_day', 'checkbox', value='true', checked=true) }}")
        self.assertIn('checked', checked.tags[0][1])

    def test_select_keeps_native_option_states(self):
        result = self.render(
            "{% call select('calendar', required=true, describedby='calendar-hint') %}"
            '<option value="" selected disabled>Wybierz</option><option value="{{ key }}">{{ label }}</option>'
            '{% endcall %}',
            key='"><img src=x>', label='<Nowy kalendarz>',
        )
        self.assertEqual(result.tags, [
            ('select', {'name': 'calendar', 'data-control': 'select',
                        'required': None, 'aria-describedby': 'calendar-hint'}),
            ('option', {'value': '', 'selected': None, 'disabled': None}),
            ('option', {'value': '"><img src=x>'}),
        ])
        self.assertEqual(result.text, 'Wybierz<Nowy kalendarz>')

    def test_textarea_preserves_text_as_content(self):
        initial = '\nWpis <b>demonstracyjny</b>'
        result = self.render(
            "{{ textarea('note', value=initial, required=true, maxlength=300, describedby='note-hint') }}",
            initial=initial,
        )
        self.assertEqual(result.tags, [('textarea', {
            'name': 'note', 'data-control': 'textarea', 'required': None,
            'maxlength': '300', 'aria-describedby': 'note-hint',
        })])
        # HTML parsing consumes the template's first newline after the opening tag.
        self.assertEqual(result.text.removeprefix('\n'), initial)

    def test_api_rejects_unrecognized_intents_and_types(self):
        for template in (
            "{{ button('Wybierz', 'outline') }}",
            "{{ button('Wybierz', 'primary', 'image') }}",
            "{{ input('csrf', 'hidden') }}",
        ):
            with self.subTest(template=template), self.assertRaises(UndefinedError):
                self.render(template)

    def test_api_has_no_class_or_attribute_passthrough(self):
        for template in (
            "{{ button('Wybierz', 'primary', class='custom') }}",
            "{{ input('choice', attrs={'onclick': 'custom'}) }}",
            "{% call select('choice', style='color: red') %}{% endcall %}",
            "{{ textarea('note', attrs={}) }}",
        ):
            with self.subTest(template=template), self.assertRaises(TypeError):
                self.render(template)
