from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.check_docs import (
    AREAS, DOCUMENTS, INDEX, REQUIRED, area_for, changed_files, check_impact, check_structure, main,
)


BODY = '## Wpływ na dokumentację\n\n'
SOURCES = (
    '.agents/skills/fixture/SKILL.md', '.github/workflows/docs.yml',
    'app/schemas/agenda_plan.json', 'app/planner.py', 'app/responses_planner.py',
    'app/agenda.py', 'app/agenda_compact.py', 'app/agenda_incremental.py',
    'app/calendar_plan.py', 'app/runtime_contract.py',
    'app/web.py', 'app/templates/agenda.html', 'app/static/agenda.js',
    'app/panel.py', 'app/activity_view.py', 'app/review_form.py',
    'deploy/librus-sync.service', 'scripts/deploy.py', 'scripts/release_dev.py',
    'scripts/install_linux.sh', 'scripts/import_credentials.py', 'scripts/probe_runtime.py',
    'app/config.py', 'app/dev_socket.py', 'app/instance.py', 'app/monitoring.py', 'app/health_state.py',
    'app/google_calendar.py', 'app/librus_client.py', 'app/sentrybox.py', 'app/source_collectors.py',
    'local_eval/__main__.py', 'app/evaluation_cli.py', 'app/sync.py',
    'tests/test_sync.py', 'scripts/agenda_checks.cjs', 'scripts/ui_fixture.py', 'scripts/render_demo.cjs',
    'scripts/run_tests.py', 'pyproject.toml', 'requirements.lock', '.gitignore',
)


class DocsFixture:
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        for path in REQUIRED:
            self.write(path, '# Dokument\n')
        for path in SOURCES:
            self.write(path, '# Fixture\n')
        self.write(INDEX, '\n'.join(f'- [{Path(path).stem}]({Path(path).name})' for path in sorted(DOCUMENTS - {INDEX})))

    def write(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')


class DocsStructureTests(DocsFixture, unittest.TestCase):
    def test_clean_source_copy_with_polish_anchors_links_assets_and_history(self):
        self.write('docs/product.md', (
            '# Źródła i zgłoszenia\n## Zwykła czynność!\n## Zwykła czynność!\n'
            '[Grafika](<assets/zdjęcie 1.svg>)\n'
            '[Nagłówek](#zwyk%C5%82a-czynno%C5%9B%C4%87-1)\n'
            '```markdown\n[Przykład](brak.md)\n```\n'
            '<!-- [Komentarz](brak.md) -->\n'
        ))
        self.write('docs/assets/zdjęcie 1.svg', '<svg/>')
        self.write('docs/history.md', '[Archiwum](https://github.com/pbuchman/librus-calendar/blob/0123456/docs/setup.md)\n')
        self.write('.agents/skills/fixture/SKILL.md',
                   '[Produkt][opis]\n\n[opis]: ../../../docs/product.md#źródła-i-zgłoszenia\n')
        self.assertEqual(check_structure(self.root), [])
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(['--root', str(self.root)]), 0)
        self.assertIn('pomyślnie', output.getvalue())

    def test_incomplete_index_broken_links_and_retired_mentions(self):
        self.write(INDEX, '[Produkt](product.md#nieistniejący)\n[Brak](../missing.py)\n')
        self.write('AGENTS.md', 'Stare odsyłacze: `docs/setup.md` oraz [instrukcja](README.pl.md).\n')
        self.write('README.pl.md', '# Wycofany\n')
        self.write('.agents/skills/fixture/SKILL.md', '[Stary](../../../local_eval/README.md)\n')
        self.write('docs/history.md', '[Gałąź](https://github.com/pbuchman/librus-calendar/blob/main/docs/setup.md)\n')
        (self.root / 'docs/contracts.md').unlink()
        problems = '\n'.join(check_structure(self.root))
        for expected in (
            'Brak pliku w repozytorium lub ścieżka prowadzi poza nie — docs/contracts.md',
            'docs/README.md:1 Brak nagłówka',
            'docs/README.md:2 Brak celu',
            'Brakuje drogi z docs/README.md do docs/architecture.md.',
            'AGENTS.md:1 Odwołanie do wycofanego dokumentu — docs/setup.md',
            'Usuń wycofany dokument README.pl.md.',
            'docs/history.md:1 Użyj archiwalnego odsyłacza',
            '.agents/skills/fixture/SKILL.md:1 Odsyłacz prowadzi do wycofanego dokumentu',
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, problems)

    def test_relative_paths_cannot_escape_repository(self):
        with TemporaryDirectory() as external:
            (self.root / 'external').symlink_to(external, target_is_directory=True)
            self.write('README.md', (
                '[Przejście](%2e%2e/inny/README.md)\n'
                '[Symlink](external/README.md)\n'
                '[Plik](file:///sample/README.md)\n'
            ))
            problems = '\n'.join(check_structure(self.root))
        self.assertEqual(problems.count('Odsyłacz prowadzi poza repozytorium'), 3)

    def test_examples_and_comments_do_not_hide_links_after_their_end(self):
        self.write('README.md', (
            '```markdown\n<!-- Niedomknięty komentarz w przykładzie\n'
            '[Przykład](example.py)\n```\n'
            '<!--\n~~~markdown\n[Ukryty przykład](hidden.py)\n-->\n'
            '[Rzeczywisty odsyłacz](missing.py)\n'
        ))
        self.assertEqual(check_structure(self.root), ["README.md:9 Brak celu odsyłacza — 'missing.py'"])

    def test_index_can_reach_a_document_through_another_section(self):
        self.write(INDEX, '\n'.join(
            f'- [Dział]({Path(path).name})' for path in sorted(DOCUMENTS - {INDEX, 'docs/decisions.md'})
        ))
        self.write('docs/architecture.md', '[Decyzje](decisions.md)')
        self.assertEqual(check_structure(self.root), [])

    def test_area_map_rejects_stale_paths_and_unknown_document_targets(self):
        (self.root / 'app/source_collectors.py').unlink()
        self.write('app/private/dummy.py', '# Fixture')
        self.write('scripts/.venv/dummy.py', '# Fixture')
        self.write('.agents/private/AGENTS.md', '[Błędny odsyłacz](missing.md)')
        additions = (
            ('fixture', ('typo',), ('app/private/*', 'scripts/.venv/*')),
        )
        with patch('scripts.check_docs.AREAS', additions + AREAS):
            problems = '\n'.join(check_structure(self.root))
        for expected in ('app/source_collectors.py', 'docs/typo.md', 'app/private/*', 'scripts/.venv/*'):
            self.assertIn(expected, problems)
        self.assertNotIn('.agents/private/AGENTS.md', problems)

    def test_area_map_discovers_new_root_files_and_directories_from_patterns(self):
        self.write('Dockerfile', '# Fixture')
        self.write('integration/runner.py', '# Fixture')
        self.write('integration/AGENTS.md', '[Dokumentacja](../docs/development.md)')
        self.write('unrelated/AGENTS.md', '[Ignorowany przykład](missing.md)')
        additions = (
            (area, sections, patterns + ('Dockerfile', 'integration/*') if area == 'tooling' else patterns)
            for area, sections, patterns in AREAS
        )
        with patch('scripts.check_docs.AREAS', tuple(additions)):
            self.assertEqual(area_for('Dockerfile'), 'tooling')
            self.assertEqual(area_for('integration/runner.py'), 'tooling')
            self.assertEqual(area_for('integration/AGENTS.md'), 'skills')
            self.assertEqual(check_structure(self.root), [])
            changed = {'Dockerfile', 'integration/runner.py', 'docs/development.md'}
            self.assertEqual(check_impact(changed, changed, None), [])


class DocsImpactTests(unittest.TestCase):
    def test_each_affected_area_has_a_relevant_doc_or_a_matching_reason(self):
        paths = {'app/agenda.py', 'app/web.py', 'deploy/sync.service', 'tests/test_agenda.py', 'docs/product.md'}
        impacted = check_impact(paths, paths, None)
        self.assertEqual(len(impacted), 2)
        self.assertIn('`operations`', impacted[0])
        self.assertIn('`tests`', impacted[1])
        reasons = BODY + '- `operations` — `deploy/sync.service` — Uporządkowano komentarze opisujące ten sam harmonogram.\n'
        self.assertEqual(check_impact(paths, paths | {'docs/testing.md'}, reasons), [])

    def test_planner_evaluation_and_ui_testing_require_the_matching_doc_and_pr_summary(self):
        cases = (
            ('planner', 'app/agenda.py', 'docs/evaluation.md', 'docs/testing.md'),
            ('ui', 'app/web.py', 'docs/testing.md', 'docs/evaluation.md'),
        )
        for area, source, document, wrong_document in cases:
            paths = {source, document}
            with self.subTest(area=area, case='matching document'):
                self.assertEqual(check_impact(paths, paths, BODY + f'- `{document}`'), [])

            with self.subTest(area=area, case='wrong document'):
                wrong_paths = {source, wrong_document}
                problems = check_impact(wrong_paths, wrong_paths, BODY + f'- `{wrong_document}`')
                self.assertEqual(len(problems), 1)
                self.assertIn(f'Obszar `{area}`', problems[0])

            with self.subTest(area=area, case='empty PR section'):
                problems = check_impact(paths, paths, BODY)
                self.assertIn('Uzupełnij sekcję „Wpływ na dokumentację”', '\n'.join(problems))

    def test_generic_rationales_wrong_paths_checkboxes_and_examples_do_not_count(self):
        valid = '- `planner` — `app/planner.py` — Uproszczono nazwy zmiennych wewnątrz walidatora odpowiedzi.'
        paths = {'app/planner.py'}
        invalid = (
            '`planner` — `app/planner.py` — Uproszczono nazwy zmiennych wewnątrz walidatora odpowiedzi.',
            valid.replace('- ', '- [x] ', 1),
            valid.replace('app/planner.py', 'app/agenda.py'),
            valid.replace('Uproszczono nazwy zmiennych wewnątrz walidatora odpowiedzi.', 'TODO'),
            valid.replace('Uproszczono nazwy zmiennych wewnątrz walidatora odpowiedzi.', 'Brak wpływu na dokumentację tego projektu.'),
            valid.replace('Uproszczono nazwy zmiennych wewnątrz walidatora odpowiedzi.',
                          'Opisz, co zmieniono i dlaczego dokumentacja nadal jest aktualna.'),
            f'<!--\n{valid}\n-->',
            f'```markdown\n{valid}\n```',
            f'## Inna sekcja\n{valid}',
        )
        for line in invalid:
            with self.subTest(line=line):
                self.assertTrue(check_impact(paths, paths, BODY + line))
        self.assertTrue(check_impact(paths, paths, valid))
        self.assertEqual(check_impact(paths, paths, BODY + valid), [])
        self.assertEqual(check_impact(paths, paths, BODY + valid.replace(
            'Uproszczono nazwy zmiennych wewnątrz walidatora odpowiedzi.',
            'Brak wpływu na kontrakt, ponieważ zmieniono wyłącznie nazwy zmiennych lokalnych.',
        )), [])

    def test_actual_docs_update_still_needs_a_populated_pr_section(self):
        paths = {'app/agenda.py', 'docs/product.md'}
        self.assertEqual(check_impact(paths, paths, None), [])
        for body in ('', '## Zmiana\nZaktualizowano opis planera.', BODY + '<!-- Przykład -->',
                     BODY + '- [x] Zaktualizowano dokumentację', BODY + 'Dokumentacja jest aktualna.',
                     BODY + '### Proszę oczekiwać na uzupełnienie',
                     BODY + 'Proszę oczekiwać na uzupełnienie.',
                     BODY + '- `docs/contracts.md` — Opisano nowy format odpowiedzi.'):
            with self.subTest(body=body):
                self.assertEqual(len(check_impact(paths, paths, body)), 1)
        self.assertEqual(check_impact(paths, paths, BODY + '- `docs/product.md`'), [])
        self.assertEqual(check_impact(paths, paths, BODY + '- [Zasady produktu](docs/product.md)'), [])
        self.assertEqual(check_impact(paths, paths, BODY + 'Zaktualizowano opis planera.'), [])
        with_operations = paths | {'deploy/librus-sync.service'}
        problems = check_impact(with_operations, with_operations, BODY + '- `docs/product.md`')
        self.assertEqual(len(problems), 1)
        self.assertIn('`operations`', problems[0])

    def test_unmapped_source_requires_map_entry_and_known_docs_are_exempt(self):
        unknown = {'Dockerfile', 'Makefile', 'integration/runner.py', '.scratch-work/AGENTS.md'}
        known = {
            'LICENSE', 'README.md', 'docs/assets/scheme.png', 'docs/product.md',
            'docs/setup.md', 'local_eval/README.md', 'app/CONTRACT.md',
        }
        impacted = check_impact(unknown | known, unknown | known, BODY + '- `docs/product.md`')
        self.assertEqual(len(impacted), len(unknown))
        for path in unknown:
            self.assertIn(f'Dodaj w scripts/check_docs.py regułę mapy obszarów dla zmienionej ścieżki {path!r}.', impacted)

    def test_areas_follow_repo_conventions(self):
        samples = {
            'app/schemas/agenda_plan.json': 'planner',
            'app/templates/agenda.html': 'ui',
            'app/sync.py': 'runtime',
            'app/google_calendar.py': 'operations',
            'deploy/netdata/librus.chart.py': 'operations',
            'local_eval/__main__.py': 'evaluation',
            'app/evaluation_cli.py': 'evaluation',
            'tests/test_sync.py': 'tests',
            'scripts/agenda_checks.cjs': 'tests',
            'scripts/render_demo.cjs': 'tests',
            'scripts/ui_fixture.py': 'tests',
            'scripts/release_dev.py': 'operations',
            'scripts/run_tests.py': 'tooling',
            '.github/workflows/docs.yml': 'tooling',
            '.agents/skills/librus-gmail-alerts/SKILL.md': 'skills',
            'app/example/AGENTS.md': 'skills',
            'AGENTS.md': 'skills',
            'docs/product.md': None,
            'app/CONTRACT.md': None,
        }
        for path, area in samples.items():
            with self.subTest(path=path):
                self.assertEqual(area_for(path), area)


class DocsGitTests(DocsFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.git('init', '-q', '-b', 'main')
        self.git('config', 'user.name', 'Synthetic Docs')
        self.git('config', 'user.email', 'docs@example.invalid')

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.root), *args], text=True).strip()

    def commit(self):
        self.git('add', '--all')
        self.git('commit', '-qm', 'Fixture')
        return self.git('rev-parse', 'HEAD')

    def test_merge_base_diff_covers_renames_and_deletions(self):
        self.write('app/planner.py', 'synthetic = True\n')
        self.write('deploy/monitor.service', '[Unit]\nDescription=Fixture')
        base = self.commit()
        self.git('checkout', '-qb', 'change')
        self.git('mv', 'app/planner.py', 'local_eval/fixture.py')
        self.git('rm', 'deploy/monitor.service', 'docs/operations.md')
        head = self.commit()
        self.git('checkout', '-q', 'main')
        self.write('docs/product.md', '# Zmiana w bazie\n')
        new_base = self.commit()
        self.assertNotEqual(base, new_base)
        affected, updated = changed_files(self.root, new_base, head, False)
        self.assertEqual(affected, {'app/planner.py', 'local_eval/fixture.py', 'deploy/monitor.service', 'docs/operations.md'})
        self.assertEqual(updated, {'local_eval/fixture.py'})
        self.assertEqual(len(check_impact(affected, updated, None)), 3)

    def test_working_tree_includes_tracked_and_new_files(self):
        self.write('app/planner.py', 'synthetic = True\n')
        base = self.commit()
        self.write('app/planner.py', 'synthetic = False\n')
        self.git('add', 'app/planner.py')
        self.write('docs/contracts.md', '# Nowy opis\n')
        self.write('tests/test_new.py', '# Nowy plik testowy\n')
        expected = {'app/planner.py', 'docs/contracts.md', 'tests/test_new.py'}
        self.assertEqual(changed_files(self.root, base, 'HEAD', True), (expected, expected))
        self.assertEqual(changed_files(self.root, base, 'HEAD', False), (set(), set()))

    def test_working_tree_filters_untracked_hidden_dirs_but_keeps_tracked_changes(self):
        base = self.commit()
        self.write('.scratch-work/tracked.py', '# Fixture')
        self.commit()
        self.write('.scratch-work/untracked.py', '# Fixture')
        self.write('.local-output/AGENTS.md', '# Fixture')
        self.write('.agents/skills/fixture/extra.md', '# Fixture')
        self.write('.github/workflows/extra.yml', '# Fixture')
        self.write('integration/untracked.py', '# Fixture')
        self.write('.dockerignore', '# Fixture')
        tracked = {'.scratch-work/tracked.py'}
        expected = tracked | {
            '.agents/skills/fixture/extra.md', '.github/workflows/extra.yml',
            'integration/untracked.py', '.dockerignore',
        }
        self.assertEqual(changed_files(self.root, base, 'HEAD', True), (expected, expected))
        self.assertEqual(changed_files(self.root, base, 'HEAD', False), (tracked, tracked))

    def test_pr_event_rerun_uses_the_current_body_as_data(self):
        base = self.commit()
        self.write('app/planner.py', 'synthetic = True\n')
        head = self.commit()

        def run_event(body):
            self.write('event.json', json.dumps({'pull_request': {
                'base': {'sha': base}, 'head': {'sha': head}, 'body': body,
            }}))
            output = StringIO()
            with redirect_stdout(output), redirect_stderr(output):
                code = main(['--root', str(self.root), '--event', str(self.root / 'event.json')])
            return code, output.getvalue()

        code, output = run_event('$(printf injected)\n::example-workflow-command::')
        self.assertEqual(code, 1)
        self.assertNotIn('injected', output)
        self.assertNotIn('::example-workflow-command::', output)
        code, output = run_event(
            BODY + '- `planner` — `app/planner.py` — Uproszczono nazwy zmiennych wewnątrz walidatora odpowiedzi.'
        )
        self.assertEqual(code, 0, output)

    def test_pr_event_checks_section_even_when_docs_changed(self):
        base = self.commit()
        self.write('app/planner.py', 'synthetic = True\n')
        self.write('docs/contracts.md', '# Kontrakt fikcyjny\n')
        head = self.commit()
        event = {'pull_request': {'base': {'sha': base}, 'head': {'sha': head}, 'body': None}}
        for body, expected in ((None, 1), (BODY + '- `docs/contracts.md`', 0)):
            with self.subTest(body=body):
                event['pull_request']['body'] = body
                self.write('event.json', json.dumps(event))
                output = StringIO()
                with redirect_stdout(output), redirect_stderr(output):
                    code = main(['--root', str(self.root), '--event', str(self.root / 'event.json')])
                self.assertEqual(code, expected, output.getvalue())


if __name__ == '__main__':
    unittest.main()
