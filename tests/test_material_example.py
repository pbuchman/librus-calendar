"""Render isolated UI samples without registering a route or touching application state."""
import argparse
from pathlib import Path
import sys
import unittest

from jinja2 import Environment, FileSystemLoader, StrictUndefined, UndefinedError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.panel import DELIVERIES, delivery

EXAMPLE = Path(__file__).with_name('material_example.jinja')


def render(source):
    env = Environment(loader=FileSystemLoader(ROOT / 'app/templates'), autoescape=True, undefined=StrictUndefined)
    env.globals.update(deliveries=DELIVERIES, delivery_label=delivery)
    body = env.from_string(source).render()
    css = (ROOT / 'app/static/style.css').as_uri()
    return f'''<!doctype html>
<html lang="pl"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Szkolny terminarz · przykład</title><link rel="stylesheet" href="{css}">
<body><main id="main" class="wrap">{body}</main></body></html>'''


class MaterialExampleTests(unittest.TestCase):
    def test_collection_contract_and_edit(self):
        html = render(EXAMPLE.read_text())
        self.assertEqual(html.count('<h1'), 1)
        self.assertEqual(html.count('<details class="record">'), 2)
        self.assertNotIn('<form', html)
        self.assertNotIn(' open', html)
        self.assertIn('<span class="state confirmed">W kalendarzu</span>', html)
        self.assertIn('<span class="state review">Do sprawdzenia</span>', html)
        self.assertLess(html.index('Wybierz godzinę'), html.index('<strong>Sala</strong> Aula'))

    def test_labels_and_unknown_fallback(self):
        for key, label in [*DELIVERIES.items(), ('future-value', DELIVERIES['unconfirmed'])]:
            with self.subTest(key=key):
                html = render("{% import 'material.html' as ui with context %}{{ ui.status(dict(delivery='" + key + "')) }}")
                expected = key if key in DELIVERIES else 'unconfirmed'
                self.assertIn(f'class="state {expected}">{label}</span>', html)

    def test_missing_delivery_in_strict_example(self):
        html = render("""{% import 'material.html' as ui with context %}
            {{ ui.record(dict(title='Fotografia'), 'Zabierz aparat.') }}""")
        self.assertIn('<span class="state unconfirmed">Brak potwierdzenia zapisu</span>', html)

    def test_unsupported_screen_and_incomplete_navigation_fail(self):
        for args in ["'invented', 'Tytuł'", "'detail', 'Tytuł', '/review'"]:
            with self.assertRaises(UndefinedError):
                render("{% import 'material.html' as ui %}{% call ui.screen(" + args + ") %}{% endcall %}")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--source', type=Path, default=EXAMPLE)
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(ROOT):
        parser.error('Choose an output outside the checkout.')
    with args.output.open('x', encoding='utf-8') as file:
        file.write(render(args.source.read_text(encoding='utf-8')))
