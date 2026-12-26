"""Verify the UI inventory and shared Material 3 contracts offline."""

import ast
from contextlib import closing
import inspect
import re
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from jinja2 import Environment, meta, nodes

from app.web import create_app
from local_eval import web as viewer
from scripts.ui_fixture import DEMO_CONFIG, make_demo_app, seed_store


ROOT = Path(__file__).resolve().parents[1]
INVENTORY = ROOT / 'docs/material-inventory.md'
JINJA = Environment()
MATERIAL = 'app/templates/material.html'
CONTROLS = 'app/templates/controls.html'
STYLE = 'app/static/style.css'
SCREENS = {'collection', 'detail', 'dashboard', 'diagnostic', 'form', 'settings'}
CONTROL_VALUES = {
    'button': {'intent': {'primary', 'secondary', 'danger', 'text'}, 'type': {'button', 'submit', 'reset'}},
    'input': {'type': {'text', 'search', 'date', 'time', 'datetime-local', 'checkbox', 'radio'}},
}


def require(condition, message):
    if not condition:
        raise AssertionError(message)


@lru_cache(maxsize=None)
def python_tree(path):
    return ast.parse((ROOT / path).read_text(encoding='utf-8'), filename=path)


def records(section, headers):
    content = INVENTORY.read_text(encoding='utf-8')
    body = content.split(f'\n## {section}\n', 1)[1].split('\n## ', 1)[0]
    rows = [[value.strip().strip('`') for value in line.strip('|').split('|')]
            for line in body.splitlines() if line.startswith('|')]
    require(rows[0] == list(headers), f'{section}: nagłówki {rows[0]}')
    for row in rows[2:]:
        require(len(row) == len(headers) and all(row), f'{section}: niepełny wiersz {row}')
    return [dict(zip(headers, row, strict=True)) for row in rows[2:]]


def keyed(rows, *columns):
    keyed_rows = {}
    for row in rows:
        key = tuple(row[column] for column in columns)
        require(key not in keyed_rows, f'Powtórzony wiersz rejestru: {key}')
        keyed_rows[key] = row
    return keyed_rows


def same_keys(declared, discovered, label):
    missing = sorted(set(discovered) - set(declared))
    surplus = sorted(set(declared) - set(discovered))
    require(not missing and not surplus, f'{label}. Brak wpisów {missing}. Nadmiarowe wpisy {surplus}.')


def is_test(reference):
    parts = reference.split('::')
    if len(parts) != 3:
        return False
    path, class_name, test_name = parts
    if not re.fullmatch(r'tests/test_\w+\.py', path) or not test_name.startswith('test_'):
        return False
    if not (ROOT / path).is_file():
        return False
    for case in python_tree(path).body:
        if isinstance(case, ast.ClassDef) and case.name == class_name:
            return any(isinstance(method, ast.FunctionDef) and method.name == test_name for method in case.body)
    return False


def name_of(expression):
    if isinstance(expression, ast.Name):
        return expression.id
    if isinstance(expression, ast.Attribute):
        return expression.attr
    return None


def browser_response(endpoint, functions, seen=frozenset()):
    """Follow returned response constructors through the local FastAPI handlers."""
    if endpoint in seen or endpoint not in functions:
        return False
    for node in ast.walk(functions[endpoint]):
        # `page` assigns TemplateResponse before setting its CSRF cookie.
        if isinstance(node, ast.Call):
            if name_of(node.func) in {'TemplateResponse', 'HTMLResponse', 'RedirectResponse'}:
                return True
            if any(arg.arg == 'media_type' and isinstance(arg.value, ast.Constant)
                   and arg.value.value == 'text/html' for arg in node.keywords):
                return True
        if isinstance(node, (ast.Assign, ast.Return)) and isinstance(node.value, ast.Call):
            if browser_response(name_of(node.value.func), functions, seen | {endpoint}):
                return True
    return False


def app_routes():
    # Route registration alone needs no store methods, grants, credentials or provider requests.
    oauth = SimpleNamespace(host='inventory.example.test', settings=SimpleNamespace(tailnet_owner='owner@example.test'))
    with patch.dict('os.environ', {'LIBRUS_SYNC_MINUTE': '0'}):
        demo = create_app(store=object(), config=DEMO_CONFIG, sync_request=lambda: None,
                          demo_mode=True, evaluation=object())
        private = create_app(store=object(), config=DEMO_CONFIG, owner='owner@example.test', hosts={oauth.host},
                             allow_local=False, trusted_serve=lambda request: False, google_integration=oauth)
    factory = ast.parse(inspect.getsource(create_app)).body[0]
    functions = {entry.name: entry for entry in ast.walk(factory)
                 if isinstance(entry, (ast.FunctionDef, ast.AsyncFunctionDef))}
    return browser_routes((demo, private), functions)


def browser_routes(applications, functions):
    return {('Panel', f'{method} {route.path}', route.endpoint.__name__)
            for application in applications
            for route in application.routes
            if isinstance(route, APIRoute) and (
                getattr(route.response_class, 'media_type', None) == 'text/html'
                or browser_response(route.endpoint.__name__, functions))
            for method in route.methods}


def viewer_routes():
    renderer = ast.parse(inspect.getsource(viewer.render))
    default = next(call.args[1].value for call in ast.walk(renderer)
                   if isinstance(call, ast.Call) and name_of(call.func) == 'get' and len(call.args) == 2
                   and isinstance(call.args[0], ast.Constant) and call.args[0].value == 'page')
    require(default in viewer.PAGES, f'Domyślna karta spoza PAGES: {default}')
    return {('Ewaluacja lokalna', f'GET {entry}', 'Handler.do_GET')
            for entry in ['/', *(f'/?page={name}' for name in viewer.PAGES)]}


def literal_statuses(tree, constructor):
    statuses = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or name_of(node.func) != constructor:
            continue
        status = next((arg.value for arg in node.keywords if arg.arg == 'status_code'), None)
        if status is None and node.args and constructor != 'PlainTextResponse':
            status = node.args[0]
        if isinstance(status, ast.Constant) and isinstance(status.value, int) and status.value >= 400:
            statuses.add(str(status.value))
        if isinstance(status, ast.Attribute):
            symbolic = re.fullmatch(r'HTTP_([45][0-9]{2})_\w+', status.attr)
            if symbolic:
                statuses.add(symbolic[1])
    return statuses


def templates_in(root):
    return {path.relative_to(root).as_posix(): path.read_text(encoding='utf-8')
            for folder in ('app/templates', 'local_eval') for path in (root / folder).rglob('*.html')}


def rendered_templates(path, constructor, argument):
    for call in ast.walk(python_tree(path)):
        if not isinstance(call, ast.Call) or name_of(call.func) != constructor:
            continue
        values = [item.value for item in call.keywords if item.arg == argument] if argument else call.args[:1]
        for value in values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                yield value.value


def check_template_graph(trees):
    entries = {f'app/templates/{name}' for name in rendered_templates('app/web.py', 'TemplateResponse', 'name')}
    entries.update(f'local_eval/{name}' for name in rendered_templates('local_eval/web.py', 'get_template', None))
    entries.update(f'local_eval/{page}.html' for page in viewer.PAGES)
    reached = set()
    while entries:
        path = entries.pop()
        require(path in trees, f'Brak szablonu {path}')
        reached.add(path)
        for referenced in meta.find_referenced_templates(trees[path]):
            require(referenced is not None, f'{path}: odwołanie do szablonu musi być jawne')
            local = (Path(path).parent / referenced).as_posix()
            target = local if local in trees else f'app/templates/{referenced}'
            if target not in reached:
                entries.add(target)
    same_keys(trees, reached, 'Osiągalne szablony Jinja')


def shared_macro_calls(tree, library):
    namespaces = set()
    direct = {}
    for node in tree.find_all((nodes.Import, nodes.FromImport)):
        if not isinstance(node.template, nodes.Const) or node.template.value != library:
            continue
        if isinstance(node, nodes.Import):
            namespaces.add(node.target)
        else:
            for name in node.names:
                exported, alias = name if isinstance(name, tuple) else (name, name)
                direct[alias] = exported
    imported = namespaces | direct.keys()
    for assignment in tree.find_all(nodes.Assign):
        source = assignment.node
        if isinstance(source, (nodes.Getattr, nodes.Getitem)):
            source = source.node
        require(not (isinstance(source, nodes.Name) and source.name in imported),
                f'{library}:{assignment.lineno}: wybierz alias w instrukcji import')
    for node in tree.find_all(nodes.Call):
        target = node.node
        if isinstance(target, nodes.Name) and target.name in direct:
            yield direct[target.name], node
        if isinstance(target, (nodes.Getattr, nodes.Getitem)) and isinstance(target.node, nodes.Name):
            if target.node.name not in namespaces:
                continue
            if isinstance(target, nodes.Getattr):
                yield target.attr, node
            else:
                require(isinstance(target.arg, nodes.Const), f'{library}:{node.lineno}: wybierz jawne makro')
                yield target.arg.value, node


def macro_arguments(call, macro, label):
    names = [arg.name for arg in macro.args]
    require(call.dyn_args is None and call.dyn_kwargs is None, f'{label}: argumenty muszą być jawne')
    supplied = names[:len(call.args)] + [keyword.key for keyword in call.kwargs]
    required = names[:len(names) - len(macro.defaults)]
    require(len(call.args) <= len(names) and set(supplied) <= set(names)
            and len(set(supplied)) == len(supplied) and set(required) <= set(supplied),
            f'{label}: argumenty {supplied} nie pasują do {names}')
    return dict(zip(supplied, [*call.args, *(keyword.value for keyword in call.kwargs)], strict=True))


def choices(expression):
    """Get literal alternatives without evaluating any domain data or predicates."""
    if isinstance(expression, nodes.Const):
        return {expression.value}
    if isinstance(expression, nodes.CondExpr):
        return choices(expression.expr1) | choices(expression.expr2)
    return set()


def explicit_choices(expression):
    if isinstance(expression, nodes.CondExpr):
        return explicit_choices(expression.expr1) and explicit_choices(expression.expr2)
    return isinstance(expression, nodes.Const)


def check_shared_calls(trees, expected):
    for owner in (MATERIAL, CONTROLS):
        require(owner in trees, f'Brak właściciela makr {owner}')
        macros = {macro.name: macro for macro in trees[owner].find_all(nodes.Macro)}
        for name, macro in macros.items():
            appearance = {'style', 'style_class', 'class', 'class_name', 'color', 'background', 'css'}
            require(not appearance.intersection(arg.name for arg in macro.args), f'{owner}:{name}: argument wyglądu')
        library = Path(owner).name
        for path, tree in sorted(trees.items()):
            kinds = []
            call_blocks = [caller.call for caller in tree.find_all(nodes.CallBlock)]
            for name, call in shared_macro_calls(tree, library):
                label = f'{path}:{call.lineno} {library}::{name}'
                require(name in macros, f'{label}: brak publicznego makra')
                arguments = macro_arguments(call, macros[name], label)
                if name == 'screen' and owner == MATERIAL:
                    options = choices(arguments.get('kind'))
                    require(explicit_choices(arguments.get('kind')) and options <= SCREENS and call in call_blocks,
                            f'{label}: wybierz jawny typ ekranu i użyj bloku call')
                    kinds.extend(options)
                elif owner == CONTROLS:
                    for field, variants in CONTROL_VALUES.get(name, {}).items():
                        require(choices(arguments.get(field)) <= variants, f'{label}: niedozwolona wartość {field}')
                    if name == 'select':
                        require(call in call_blocks, f'{label}: opcje należą do bloku call')
            if owner == MATERIAL:
                require(set(kinds) == expected.get(path, set()),
                        f'{path}: zastosowane typy ekranów {sorted(kinds)}, oczekiwane {sorted(expected.get(path, set()))}')


def template_markup(source):
    # Keep HTML data from both branches and replace expressions inside attributes.
    for _, token, value in JINJA.lex(source):
        if token == 'data':
            yield value
        elif token == 'variable_begin':
            yield '__jinja__'


class Markup(HTMLParser):
    def __init__(self, path, source):
        super().__init__()
        self.path = path
        self.brand = False
        self.svg = False
        self.brand_marks = 0
        self.overlays = 0
        self.stylesheets = []
        self.violations = []
        self.feed(''.join(template_markup(source)))
        self.close()

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == 'a':
            self.brand = attributes.get('id') == 'site-home' and self.path == 'app/templates/inbox.html'
        if tag == 'svg':
            self.svg = self.brand
            if self.svg:
                self.brand_marks += 1
                if self.brand_marks > 1:
                    self.violations.append('drugi znak marki')
            elif self.path != MATERIAL:
                self.violations.append('SVG poza znakiem marki')
        if 'style' in attributes or tag == 'style':
            self.violations.append('styl lokalny')
        if tag == 'script' and not attributes.get('src'):
            self.violations.append('skrypt w szablonie')
        presentation = {'fill', 'stroke', 'stroke-width', 'font-size', 'font-family',
                        'color', 'bgcolor', 'align', 'width', 'height'}
        if not self.svg and presentation.intersection(attributes):
            self.violations.append(f'atrybut wyglądu <{tag}>')
        if tag == 'meta' and attributes.get('name') == 'theme-color':
            self.violations.append('kolor motywu wpisany w szablon')
        if tag == 'link' and 'stylesheet' in (attributes.get('rel') or '').lower().split():
            self.stylesheets.append(attributes.get('href'))
        if self.path != CONTROLS:
            hidden = tag == 'input' and [value for key, value in attrs if key == 'type'] == ['hidden']
            if tag in {'button', 'input', 'select', 'textarea'} and not hidden:
                self.violations.append(f'surowa kontrolka <{tag}>')
        if tag == 'h1' and self.path != MATERIAL:
            self.violations.append('nagłówek h1 poza material.html')
        if tag in {'details', 'dialog'} or attributes.get('role') in {'dialog', 'alertdialog'} or 'popover' in attributes:
            self.overlays += 1

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag == 'svg':
            self.svg = False
        if tag == 'a':
            self.brand = False


def check_stylesheet(source):
    marker = '/* Components */'
    require(source.count(marker) == 1, f'{STYLE}: wymagana jedna granica tokenów {marker}')
    tokens, components = (re.sub(r'/\*.*?\*/', '', part, flags=re.S) for part in source.split(marker))
    require(re.search(r':root\s*\{', tokens) and 'prefers-color-scheme: dark' in tokens,
            f'{STYLE}: role jasne i ciemne muszą poprzedzać komponenty')
    require(not re.search(r'@import\b', tokens + components, re.I), f'{STYLE}: dodatkowy arkusz w @import')
    definitions = r'(?<![\w-])(--[\w-]+)\s*:'
    layout_properties = {'--rail'}  # Grid track for the day, scoped to the agenda layout.
    declared = set(re.findall(definitions, components))
    require(declared <= layout_properties, f'{STYLE}: token zdefiniowany w komponentach: {declared - layout_properties}')
    references = set(re.findall(r'var\(\s*(--[\w-]+)', tokens + components))
    defined = set(re.findall(definitions, tokens)) | declared
    require(references <= defined, f'{STYLE}: niezdefiniowane tokeny {sorted(references - defined)}')
    # Inspect declarations without confusing anchors and ID selectors with colors.
    values = re.findall(r'(?:^|[;{])\s*([\w-]+)\s*:\s*([^{};]+)', components)
    literal = re.compile(r'(?<![\w-])(?:#[0-9a-f]{3,8}\b|'
                         r'(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch|color(?:-mix)?)\s*\(|'
                         r'(?:black|white|red|blue|gray|grey|green|rebeccapurple)\b)', re.I)
    neutral = {'inherit', 'initial', 'unset', 'revert', 'revert-layer', 'none', 'auto', 'transparent',
               'currentcolor', 'canvas', 'canvastext', 'buttonface', 'buttontext', 'linktext',
               'highlight', 'highlighttext', 'graytext', 'field', 'fieldtext'}
    for prop, value in values:
        require(not literal.search(value), f'{STYLE}: kolor wpisany poza tokenami: {value.strip()}')
        if prop.endswith('color') or prop in {'fill', 'stroke'}:
            value = value.strip()
            composed = re.sub(r'var\(\s*--[\w-]+\s*\)', 'inherit', value)
            require(set(composed.lower().split()) <= neutral, f'{STYLE}: {prop} poza tokenami: {value}')


class MaterialInventoryTests(unittest.TestCase):
    def test_routes_match_registered_responses(self):
        rows = records('Trasy', ('Renderer', 'Wejście', 'Handler', 'Właściciel', 'Warianty i powrót', 'Test'))
        registered = keyed(rows, 'Renderer', 'Wejście', 'Handler')
        discovered = app_routes() | viewer_routes()
        same_keys(registered, discovered, 'Trasy przeglądarki')
        sources = templates_in(ROOT)
        for row in rows:
            with self.subTest(entry=row['Wejście']):
                self.assertIn(row['Właściciel'], sources)
                self.assertTrue(is_test(row['Test']), row['Test'])

    def test_templates_match_inventory_and_shared_contracts(self):
        rows = records('Widoki i fragmenty', ('Szablon', 'Typ Material', 'Rozwinięcia', 'Scenariusz i powrót', 'Test'))
        registered = keyed(rows, 'Szablon')
        sources = templates_in(ROOT)
        same_keys(registered, {(path,) for path in sources}, 'Szablony Jinja')
        trees = {path: JINJA.parse(source) for path, source in sources.items()}
        check_template_graph(trees)
        check_shared_calls(trees, {row['Szablon']: set(row['Typ Material'].split(', ')) for row in rows
                                  if row['Typ Material'] != '—'})
        for row in rows:
            path = row['Szablon']
            with self.subTest(template=path):
                self.assertTrue(is_test(row['Test']), row['Test'])
                markup = Markup(path, sources[path])
                self.assertFalse(markup.violations, markup.violations)
                self.assertEqual(markup.overlays, int(row['Rozwinięcia']))
                css_links = ['/static/style.css'] if path in {'app/templates/inbox.html', 'local_eval/base.html'} else []
                self.assertEqual(markup.stylesheets, css_links)

    def test_default_errors_match_discovered_statuses(self):
        rows = records('Odpowiedzi błędów', ('Renderer', 'HTTP', 'Odpowiedź', 'Scenariusz i powrót', 'Test'))
        registered = keyed(rows, 'Renderer', 'HTTP', 'Odpowiedź')
        app = python_tree('app/web.py')
        discovered = ({('Panel', status, 'JSON') for status in literal_statuses(app, 'HTTPException') | {'404', '405', '422'}}
                      | {('Panel', status, 'Tekst') for status in literal_statuses(app, 'PlainTextResponse') | {'500'}}
                      | {('Ewaluacja lokalna', status, 'HTML Material') for status in literal_statuses(
                          python_tree('local_eval/web.py'), 'error_page')})
        same_keys(registered, discovered, 'Odpowiedzi błędów poza szablonami')
        for row in rows:
            self.assertTrue(is_test(row['Test']), row['Test'])

    def test_panel_error_formats_and_events_alias(self):
        with TemporaryDirectory() as folder, closing(seed_store(Path(folder) / 'fake.sqlite3')) as store:
            app = make_demo_app(store)
            with TestClient(app, client=('127.0.0.1', 1234), raise_server_exceptions=False) as client:
                self.assertEqual(client.get('/').text, client.get('/events').text)
                for path, status in (('/activity?history=1&history=0', 400), ('/unmapped', 404),
                                     ('/writes', 405), ('/sources?offset=-1', 422)):
                    response = client.get(path)
                    self.assertEqual(response.status_code, status)
                    self.assertEqual(response.headers['content-type'], 'application/json')
                with patch('app.web.read_agenda', side_effect=RuntimeError('synthetic private detail')):
                    response = client.get('/')
                self.assertEqual(response.status_code, 500)
                self.assertEqual(response.text, 'Internal Server Error')

    def test_styles_have_one_owner(self):
        files = {path.relative_to(ROOT).as_posix() for directory in ('app', 'local_eval')
                 for path in (ROOT / directory).rglob('*.css')}
        self.assertEqual(files, {STYLE})
        check_stylesheet((ROOT / STYLE).read_text(encoding='utf-8'))
        injection = re.compile(r'\.style\s*(?:=|\[[^]]+\]\s*=|\.\w+\s*=|\.setProperty\s*\()|'
                               r'\.setAttribute\s*\(\s*["\']style["\']', re.I)
        for directory in ('app/static', 'local_eval'):
            for path in (ROOT / directory).rglob('*.js'):
                self.assertIsNone(injection.search(path.read_text(encoding='utf-8')), str(path))

    def test_rejects_unregistered_routes_templates_and_non_test_references(self):
        app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

        @app.get('/new', response_class=HTMLResponse)
        def new_view():
            return '<p>Fikcyjny widok</p>'

        with self.assertRaisesRegex(AssertionError, 'GET /new'):
            same_keys(set(), browser_routes((app,), {}), 'Trasy')
        with TemporaryDirectory() as folder:
            root = Path(folder)
            template = root / 'app/templates/new.html'
            template.parent.mkdir(parents=True)
            template.write_text('<p>Fikcyjny widok</p>', encoding='utf-8')
            with self.assertRaisesRegex(AssertionError, 'new.html'):
                same_keys(set(), templates_in(root), 'Szablony')
        self.assertFalse(is_test('tests/test_web.py::WebTests::tearDown'))
        self.assertFalse(is_test('tests/test_web.py::OtherTest::test_sync_uses_only_fixed_callback'))

    def test_rejects_local_markup_styles_and_raw_controls(self):
        for source in ('<BUTTON>OK</BUTTON>', '<input type="{{ kind }}">', '<select><option>1</option></select>',
                       '<textarea></textarea>', '<p STYLE="color: #111">A</p>', '<h1>Ekran</h1>',
                       '<style>x{color:white}</style>', '<svg><path fill="#fff"/></svg>'):
            with self.subTest(source=source):
                self.assertTrue(Markup('app/templates/added.html', source).violations)
        self.assertFalse(Markup('app/templates/added.html', '<input type="hidden" name="csrf">').violations)

    def test_rejects_bad_shared_calls_including_aliases(self):
        shared = {
            MATERIAL: JINJA.parse('{% macro screen(kind, title) %}{{ caller() }}{% endmacro %}'),
            CONTROLS: JINJA.parse('{% macro button(label, intent) %}{{ label }}{% endmacro %}'),
        }
        path = 'app/templates/added.html'
        scenarios = [
            ("{% import 'material.html' as alias %}{% call alias.screen('dashboard', 'T') %}{% endcall %}", 'typy ekranów'),
            ("{% from 'material.html' import screen as page %}{% call page(kind, 'T') %}{% endcall %}", 'jawny typ'),
            ("{% import 'material.html' as ui %}{% call ui.screen('detail', 'T', **props) %}{% endcall %}", 'jawne'),
            ("{% from 'material.html' import screen as page %}{% call page('detail', 'T', style='color:red') %}{% endcall %}", 'argumenty'),
        ]
        for source, reason in scenarios:
            with self.subTest(source=source), self.assertRaisesRegex(AssertionError, reason):
                check_shared_calls({**shared, path: JINJA.parse(source)}, {path: {'detail'}})
        source = "{% from 'controls.html' import button as submit %}{{ submit('T', 'highlight') }}"
        with self.assertRaisesRegex(AssertionError, 'wartość intent'):
            check_shared_calls({**shared, path: JINJA.parse(source)}, {})

    def test_rejects_noncanonical_css_values(self):
        valid = ':root { --ink: #123; } @media (prefers-color-scheme: dark) { :root { --ink: #fef; } }\n/* Components */\n'
        check_stylesheet(valid + '#abc { color: var(--ink); }')
        for invalid in ('p { color: #abc; }', 'p { color: oklch(.3 .2 33); }', 'p { color: tomato; }',
                        'p { --ink: #abc; }', 'p { color: var(--missing); }', '@import "theme.css";'):
            with self.subTest(invalid=invalid), self.assertRaises(AssertionError):
                check_stylesheet(valid + invalid)
