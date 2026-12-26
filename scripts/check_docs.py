#!/usr/bin/env python3
"""Sprawdza dokumentację lokalnie i jej aktualizację w pull requeście."""

from __future__ import annotations

import argparse
from collections import defaultdict
from fnmatch import fnmatchcase
from html import unescape
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import unicodedata
from urllib.parse import unquote, urlsplit


ROOT = Path(__file__).resolve().parents[1]
INDEX = 'docs/README.md'
SECTIONS = (
    'product', 'architecture', 'contracts', 'development', 'testing',
    'evaluation', 'operations', 'decisions', 'history',
    'material', 'material-controls', 'material-inventory', 'material-audit', 'material-viewer',
)
DOCUMENTS = {INDEX, *(f'docs/{name}.md' for name in SECTIONS)}
REQUIRED = DOCUMENTS | {'README.md', 'AGENTS.md'}
RETIRED = {'README.pl.md', 'app/CONTRACT.md', 'local_eval/README.md'}
LEGACY_NAMES = {
    'architecture.pl.md', 'demo.md', 'demo.pl.md', 'direct-integrations.md',
    'incremental-agenda-contract.md', 'setup.md', 'setup.pl.md', 'simple-agenda-plan.pl.md',
}

# First match wins. Put specific app and tooling paths above their fallbacks.
AREAS = (
    ('skills', ('development', 'testing', 'evaluation', 'operations'), ('.agents/*',)),
    ('planner', ('architecture', 'contracts', 'product', 'evaluation'), (
        'app/schemas/*', 'app/planner*.py', 'app/responses_planner.py',
        'app/agenda.py', 'app/agenda_compact.py', 'app/agenda_incremental.py',
        'app/calendar_plan.py', 'app/runtime_contract.py',
    )),
    ('ui', ('product', 'contracts', 'testing'), (
        'app/web.py', 'app/templates/*', 'app/static/*', 'app/panel.py',
        'app/*_view.py', 'app/review_form.py',
    )),
    ('operations', ('operations', 'contracts'), (
        'deploy/*', 'scripts/deploy.py', 'scripts/release*.py', 'scripts/install_linux.sh',
        'scripts/import_credentials.py', 'scripts/probe_runtime.py', 'app/config.py',
        'app/dev_socket.py', 'app/instance.py', 'app/monitoring.py', 'app/health_state.py',
        'app/google_*.py', 'app/librus_client.py', 'app/sentry*.py', 'app/source_collectors.py',
    )),
    ('evaluation', ('evaluation', 'contracts'), ('local_eval/*', 'app/evaluation_*.py')),
    ('runtime', ('architecture', 'contracts', 'development', 'product'), ('app/*',)),
    ('tests', ('testing', 'evaluation'), (
        'tests/*', 'scripts/agenda_*checks.cjs', 'scripts/*fixture.py', 'scripts/render_demo.*',
    )),
    ('tooling', ('development', 'testing'), (
        'scripts/*', '.github/*',
        'pyproject.toml', 'requirements.*', '.gitignore',
    )),
)
EXCLUDED_DIRS = {
    'private', 'runtime', 'state', 'backups', 'exports', 'logs', 'secrets',
    'venv', '__pycache__', 'build', 'dist', 'node_modules',
}

FENCE = re.compile(r'^ {0,3}(`{3,}|~{3,})')
CODE = re.compile(r'(`+)(?!`).+?(?<!`)\1(?!`)')
HEADING = re.compile(r'^ {0,3}#{1,6}[ \t]+(.+?)\s*#*\s*$', re.M)
LABEL = r'\[(?:[^\[\]\n]|\[[^\[\]\n]*\])*\]'
DESTINATION = r'(?:<([^>\n]*)>|((?:\\.|[^<>\s()\\]|\([^()\n]*\))*))'
INLINE = re.compile(r'(?<!\\)' + LABEL + r'\([ \t]*' + DESTINATION + r'''(?:[ \t]+(?:"[^"\n]*"|'[^'\n]*'|\([^()\n]*\)))?[ \t]*\)''')
DEFINITION = re.compile(r'^ {0,3}\[([^\[\]\n]+)\]:[ \t]*' + DESTINATION, re.M)
REFERENCE = re.compile(LABEL + r'(?:\[([^\[\]\n]*)\])?')
EXTERNAL = re.compile(r'(?:[\w+.-]+:)?//[^\s<>`"]+')
LIVE_GITHUB_PATH = re.compile(r'^/pbuchman/librus-calendar/(?:blob|tree)/(?:main|HEAD)/(.+)$')
LEGACY_TEXT = re.compile(
    r'(?<![\w./-])(?:README\.pl\.md|app/CONTRACT\.md|local_eval/README\.md|'
    r'docs/(?:[\w.-]+/)*[\w.-]+\.md)(?![\w.-])'
)
HTML_LINK = re.compile(r'''<(?:a|img)\b[^>]*?\s(?:href|src)\s*=\s*(['"])(.*?)\1''', re.I)
HTML_ANCHOR = re.compile(r'''<a\b[^>]*?\s(?:id|name)\s*=\s*(['"])(.*?)\1''', re.I)
RATIONALE_HEADING = '## Wpływ na dokumentację'
RATIONALE = re.compile(r'^\s*[-*] `([a-z]+)` — `([^`]+)` — (.+?)\s*$')
PLACEHOLDER = re.compile(
    r'^(?:todo\b|tbd\b|n/?a\b|uzupełnij\b|do uzupełnienia\b|przykład\b|opisz\b|'
    r'placeholder\b|wstaw\b|uzasadnienie\b|zobacz powyżej\b|'
    r'(?:proszę )?oczekiwać na uzupełnienie\b|brak[.!?]?\s*$)',
    re.I,
)
GENERIC_REASON = re.compile(
    r'^(?:brak (?:wpływu|zmian)\b|bez (?:wpływu|zmian)\b|nie dotyczy\b|'
    r'dokumentacja (?:jest aktualna|bez zmian|nie wymaga zmian)\b|'
    r'(?:ta )?zmiana nie wpływa na dokumentację\b|no (?:impact|changes?)\b)',
    re.I,
)
REASON_CLAUSE = re.compile(r'(?:\b(?:bo|ponieważ|gdyż|because)\b|[.;])\s+\S+', re.I)


def blank(match: re.Match) -> str:
    return mask(match[0])


def mask(text: str) -> str:
    return re.sub(r'[^\n]', ' ', text)


def markdown_source(text: str) -> str:
    """Keep offsets while removing comments and fenced examples."""
    lines = []
    fence = None
    in_comment = False
    for line in text.splitlines(keepends=True):
        opening = FENCE.match(line) if not in_comment else None
        if fence:
            if opening and opening[1].startswith(fence) and not line[opening.end():].strip():
                fence = None
            lines.append(mask(line))
        elif opening:
            fence = opening[1]
            lines.append(mask(line))
        else:
            offset = 0
            while offset < len(line):
                if in_comment:
                    closing = line.find('-->', offset)
                    end = closing + 3 if closing >= 0 else len(line)
                    lines.append(mask(line[offset:end]))
                    offset = end
                    in_comment = closing < 0
                else:
                    start = line.find('<!--', offset)
                    end = start if start >= 0 else len(line)
                    lines.append(line[offset:end])
                    offset = end
                    in_comment = start >= 0
    return ''.join(lines)


def anchors(text: str) -> set[str]:
    result = {unescape(match[2]) for match in HTML_ANCHOR.finditer(text)}
    for match in HEADING.finditer(text):
        title = re.sub(r'!?\[([^\[\]]+)\]\([^)]*\)', r'\1', match[1])
        title = unescape(re.sub(r'<[^>]+>', '', title)).lower()
        title = re.sub(r'(?<!\w)(_+)([^_]+)\1(?!\w)', r'\2', title)
        slug = ''.join(
            '-' if char == ' ' else char for char in title
            if char in ' -_' or unicodedata.category(char)[0] in 'LMN'
        )
        anchor = slug
        suffix = 1
        while anchor in result:
            anchor = f'{slug}-{suffix}'
            suffix += 1
        result.add(anchor)
    return result


def reference_key(label: str) -> str:
    return ' '.join(label.casefold().split())


def links(text: str):
    source = CODE.sub(blank, text)
    definitions = {}
    for match in DEFINITION.finditer(source):
        destination = match[2] if match[2] is not None else match[3]
        definitions.setdefault(reference_key(match[1]), destination)
        yield match.start(), destination, False
    source = DEFINITION.sub(blank, source)
    for match in INLINE.finditer(source):
        destination = match[1] if match[1] is not None else match[2]
        yield match.start(), destination, True
    for match in HTML_LINK.finditer(source):
        yield match.start(), match[2], True
    for match in REFERENCE.finditer(INLINE.sub(blank, source)):
        label = match[1] or match[0].split(']')[0][1:]
        key = reference_key(label)
        if key in definitions:
            yield match.start(), definitions[key], True
        elif match[1] is not None:
            yield match.start(), None, False


def retired(path: str) -> bool:
    return path in RETIRED or (
        path.startswith('docs/') and path.endswith('.md') and path not in DOCUMENTS
        and not path.startswith('docs/assets/')
    )


def check_structure(root: Path) -> list[str]:
    sources = source_paths(root)
    problems = check_area_map(root, sources)
    graph = defaultdict(set)
    documents = {}
    instructions = {
        path for path in sources if path.endswith('/AGENTS.md')
        or (path.startswith(('.agents/', '.github/')) and path.endswith('.md'))
    }
    for path in sorted(REQUIRED | instructions):
        target = root / path
        if not target.resolve().is_relative_to(root) or not target.is_file():
            problems.append(f'Brak pliku w repozytorium lub ścieżka prowadzi poza nie — {path}')
            continue
        documents[path] = markdown_source(target.read_text(encoding='utf-8'))
    for path in sorted(RETIRED | {
        entry.relative_to(root).as_posix() for entry in (root / 'docs').rglob('*.md')
    }):
        if retired(path) and (root / path).exists():
            problems.append(f'Usuń wycofany dokument {path}.')

    heading_ids = {}
    for path, source in documents.items():
        for offset, raw, linked in links(source):
            at = f'{path}:{source.count(chr(10), 0, offset) + 1}'
            if raw is None:
                problems.append(f'{at} Brak definicji odsyłacza Markdown.')
                continue
            url = urlsplit(unescape(re.sub(r'\\([^\w\s])', r'\1', raw)))
            if url.scheme == 'file':
                problems.append(f'{at} Odsyłacz prowadzi poza repozytorium — {raw!r}')
                continue
            if url.scheme or url.netloc:
                live = LIVE_GITHUB_PATH.match(url.path) if url.hostname == 'github.com' else None
                if live and retired(unquote(live[1])):
                    problems.append(f'{at} Użyj archiwalnego odsyłacza GitHub do rewizji wycofanego dokumentu.')
                continue
            local = unquote(url.path)
            candidate = (root / path).parent / local if local else root / path
            if local.startswith('/') or not Path(os.path.abspath(candidate)).is_relative_to(root):
                problems.append(f'{at} Odsyłacz prowadzi poza repozytorium — {raw!r}')
                continue
            target = candidate.resolve()
            if not target.is_relative_to(root):
                problems.append(f'{at} Odsyłacz prowadzi poza repozytorium — {raw!r}')
                continue
            relative = target.relative_to(root).as_posix()
            if retired(relative):
                problems.append(f'{at} Odsyłacz prowadzi do wycofanego dokumentu — {raw!r}')
                continue
            if not target.exists():
                problems.append(f'{at} Brak celu odsyłacza — {raw!r}')
                continue
            if url.fragment and target.suffix.lower() == '.md' and target.is_file():
                if relative not in heading_ids:
                    target_source = documents.get(relative)
                    if target_source is None:
                        target_source = markdown_source(target.read_text(encoding='utf-8'))
                    heading_ids[relative] = anchors(target_source)
                if unquote(url.fragment) not in heading_ids[relative]:
                    problems.append(f'{at} Brak nagłówka lub kotwicy — {raw!r}')
            if linked and relative in DOCUMENTS:
                graph[path].add(relative)

        # Also catch path mentions in prose and inline code, outside external URLs.
        prose = HTML_LINK.sub(blank, INLINE.sub(blank, DEFINITION.sub(blank, EXTERNAL.sub(blank, source))))
        for match in LEGACY_TEXT.finditer(prose):
            if retired(match[0]):
                line = source.count('\n', 0, match.start()) + 1
                problems.append(f'{path}:{line} Odwołanie do wycofanego dokumentu — {match[0]}')
        for match in CODE.finditer(prose):
            literal = match[0].strip('`')
            name = PurePosixPath(literal).name
            if name in LEGACY_NAMES and (literal == name or literal.startswith(('./', '../'))):
                line = source.count('\n', 0, match.start()) + 1
                problems.append(f'{path}:{line} Odwołanie do wycofanego dokumentu — {literal}')

    reached = {INDEX}
    pending = [INDEX]
    while pending:
        for path in graph[pending.pop()] - reached:
            reached.add(path)
            pending.append(path)
    for missing in sorted(DOCUMENTS - reached):
        problems.append(f'Brakuje drogi z {INDEX} do {missing}.')
    return problems


def read_git(root: Path, *args: str) -> bytes:
    result = subprocess.run(
        ['git', '-C', str(root), *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )
    if result.returncode:
        raise ValueError(f'Nie udało się odczytać danych Git poleceniem {args[0]}. Sprawdź rewizje i dostępną historię.')
    return result.stdout


def changed_files(root: Path, base: str, head: str, working_tree: bool) -> tuple[set[str], set[str]]:
    revisions = [
        read_git(root, 'rev-parse', '--verify', '--end-of-options', f'{ref}^{{commit}}').decode('ascii').strip()
        for ref in (base, head)
    ]
    base_oid, head_oid = revisions
    diff_range = f'{base_oid}...{head_oid}'
    if working_tree:
        diff_range = read_git(root, 'merge-base', base_oid, head_oid).decode('ascii').strip()
    output = read_git(root, 'diff', '--no-ext-diff', '--name-status', '-z', '--find-renames', diff_range, '--')
    changes = iter(output.decode('utf-8', errors='surrogateescape').split('\0')[:-1])
    affected = set()
    updated = set()
    for status in changes:
        path = next(changes)
        affected.add(path)
        if status.startswith(('R', 'C')):
            path = next(changes)
            affected.add(path)
        if status != 'D':
            updated.add(path)
    if working_tree:
        # Local hidden directories may contain unrelated files. Tracked paths
        # still come from the diff above, even under an unfamiliar directory.
        _, directory_patterns = top_level_patterns()
        include = [f'--exclude=!/{pattern}/' for pattern in sorted(directory_patterns) if pattern.startswith('.')]
        untracked = read_git(
            root, 'ls-files', '--others', '--exclude-standard', '--exclude=/.*/', *include, '-z',
        )
        new_paths = set(untracked.decode('utf-8', errors='surrogateescape').split('\0')[:-1])
        affected.update(new_paths)
        updated.update(new_paths)
    return affected, updated


def area_for(path: str) -> str | None:
    if path == 'README.md' or retired(path):
        return None
    if PurePosixPath(path).name == 'AGENTS.md':
        _, directory_patterns = top_level_patterns()
        if path == 'AGENTS.md' or any(fnmatchcase(path.split('/', 1)[0], pattern) for pattern in directory_patterns):
            return 'skills'
    for area, _, patterns in AREAS:
        if any(fnmatchcase(path, pattern) for pattern in patterns):
            return area
    return None


def top_level_patterns() -> tuple[set[str], set[str]]:
    files = {'AGENTS.md'}
    directories = set()
    for _, _, patterns in AREAS:
        for pattern in patterns:
            first, slash, _ = pattern.partition('/')
            (directories if slash else files).add(first)
    return files, directories


def source_paths(root: Path) -> set[str]:
    files, directories = top_level_patterns()
    existing = set()
    for start in root.iterdir() if root.is_dir() else ():
        name = start.name
        if any(fnmatchcase(name, pattern) for pattern in files) and start.is_file():
            existing.add(name)
        if name.lstrip('.') in EXCLUDED_DIRS or not any(
            fnmatchcase(name, pattern) and (not name.startswith('.') or pattern.startswith('.'))
            for pattern in directories
        ):
            continue
        if start.is_symlink() or not start.is_dir():
            continue
        for directory, children, names in os.walk(start):
            children[:] = [name for name in children if not name.startswith('.') and name not in EXCLUDED_DIRS]
            existing.update((Path(directory) / name).relative_to(root).as_posix() for name in names)
    return existing


def check_area_map(root: Path, sources: set[str]) -> list[str]:
    paths_by_area = defaultdict(set)
    for path in sources:
        if not retired(path):
            paths_by_area[area_for(path)].add(path)
    problems = [f'Brak obszaru dla ścieżki {path}.' for path in sorted(paths_by_area[None])]
    for area, sections, patterns in AREAS:
        for section in sections:
            target = f'docs/{section}.md'
            if target not in DOCUMENTS or not (root / target).is_file():
                problems.append(f'Mapa obszaru `{area}` wskazuje nieznany lub brakujący dokument {target}.')
        for pattern in patterns:
            if not any(fnmatchcase(path, pattern) for path in paths_by_area[area]):
                problems.append(f'Wzorzec {pattern!r} w obszarze `{area}` nie pasuje do żadnej ścieżki tego obszaru.')
    return problems


def impact_lines(body: str):
    in_section = False
    for line in markdown_source(body).splitlines():
        if heading := re.match(r'^ {0,3}(#{1,6})[ \t]+', line):
            if len(heading[1]) <= 2:
                in_section = line.strip() == RATIONALE_HEADING
            continue
        if in_section and line.strip():
            yield line


def meaningful(text: str, minimum_words: int) -> bool:
    if PLACEHOLDER.match(text) or len(re.findall(r'[^\W\d_]+', text)) < minimum_words:
        return False
    return not GENERIC_REASON.match(text) or bool(REASON_CLAUSE.search(text))


def check_impact(affected: set[str], updated: set[str], body: str | None) -> list[str]:
    changed_by_area = defaultdict(set)
    reasons = defaultdict(set)
    for path in affected:
        changed_by_area[area_for(path)].add(path)
    has_summary = False
    for line in impact_lines(body or ''):
        if match := RATIONALE.fullmatch(line):
            area, path, reason = match.groups()
            if path in changed_by_area[area] and meaningful(reason, 5):
                reasons[area].add(path)
            continue
        summary = re.sub(r'^\s*(?:[-*+]\s+|\d+[.)]\s+)?', '', line)
        if re.match(r'\[[ xX]\](?:\s|$)', summary) or PLACEHOLDER.match(summary):
            continue
        if mentioned := LEGACY_TEXT.findall(summary):
            has_summary |= bool(updated.intersection(DOCUMENTS, mentioned))
        else:
            has_summary |= meaningful(summary, 3)

    problems = [
        f'Dodaj w scripts/check_docs.py regułę mapy obszarów dla zmienionej ścieżki {path!r}.'
        for path in sorted(changed_by_area[None])
        if path not in DOCUMENTS and path not in {'LICENSE', 'README.md'}
        and not path.startswith('docs/assets/') and not retired(path)
    ]
    if body is not None and not has_summary and not reasons:
        problems.append(f'Uzupełnij sekcję „{RATIONALE_HEADING[3:]}” opisu PR o listę zmian w dokumentacji lub uzasadnienie.')
    for area, sections, _ in AREAS:
        paths = changed_by_area[area]
        if not paths or updated.intersection(f'docs/{name}.md' for name in sections):
            continue
        if paths & reasons[area]:
            continue
        documents = ', '.join(f'docs/{name}.md' for name in sections)
        example = ascii(sorted(paths)[0])[1:-1]
        problems.append(
            f'Obszar `{area}` (`{example}`). Zaktualizuj jeden z dokumentów ({documents}) '
            f'lub uzasadnij brak wpływu w sekcji „{RATIONALE_HEADING[3:]}” opisu PR.'
        )
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT, help='katalog główny repozytorium')
    parser.add_argument('--base', help='rewizja bazowa porównania w Git')
    parser.add_argument('--head', help='sprawdzana rewizja (domyślnie HEAD)')
    parser.add_argument('--working-tree', action='store_true', help='uwzględnij lokalne zmiany i nowe pliki')
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument('--pr-body', type=Path, help='plik UTF-8 z opisem PR')
    inputs.add_argument('--event', type=Path, help='zdarzenie pull_request z GitHub Actions w JSON')
    args = parser.parse_args(argv)
    if args.event and (args.base or args.head or args.working_tree):
        parser.error('--event podaje rewizje i opis PR')
    if not args.base and (args.head or args.pr_body or args.working_tree):
        parser.error('--head, --pr-body i --working-tree wymagają --base')
    if args.head and args.working_tree:
        parser.error('--working-tree porównuje katalog roboczy na bieżącym HEAD')

    root = args.root.resolve()
    try:
        problems = check_structure(root)
        base, head, body = args.base, args.head or 'HEAD', None
        if args.event:
            pr = json.loads(args.event.read_text(encoding='utf-8'))['pull_request']
            base, head, body = pr['base']['sha'], pr['head']['sha'], pr.get('body') or ''
            if not all(isinstance(sha, str) and re.fullmatch(r'[0-9a-f]{40}(?:[0-9a-f]{24})?', sha) for sha in (base, head)):
                raise ValueError('Zdarzenie GitHub nie zawiera prawidłowych SHA pull requesta.')
        elif args.pr_body:
            body = args.pr_body.read_text(encoding='utf-8')
        if base:
            affected, updated = changed_files(root, base, head, args.working_tree)
            problems.extend(check_impact(affected, updated, body))
    except (OSError, RuntimeError, TypeError, ValueError, KeyError) as error:
        print(f'Nie udało się ukończyć sprawdzania dokumentacji ({str(error)!r}).', file=sys.stderr)
        return 2
    for problem in problems:
        # A filename can contain line breaks and workflow-command markers.
        safe = ''.join(char if char.isprintable() else ascii(char)[1:-1] for char in problem)
        print(f'  {safe}', file=sys.stderr)
    if problems:
        return 1
    print('Kontrola dokumentacji zakończona pomyślnie.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
