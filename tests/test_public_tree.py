"""Privacy guard regressions use generated fixtures and temporary local Git only."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zlib

from scripts.check_public_tree import MAX_BYTES, PROJECT_COMMIT_EMAIL, main


LEGACY_EMAIL = '368465+pbuchman@users.noreply.github.com'


def synthetic_token():
    # Assemble a fake recognizable token so scanner source has no token literal.
    return 'gh' + 'p_' + 'A' * 36


def png(*extra):
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 1, 1, 8, 2, 0, 0, 0))
            + b''.join(chunk(kind, data) for kind, data in extra)
            + chunk(b'IDAT', zlib.compress(b'\x00\x00\x00\x00')) + chunk(b'IEND', b''))


class PublicTreeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / 'source'
        self.root.mkdir()
        self.external = Path(self.tmp.name) / 'denylist.json'

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode('utf-8'))
        return path

    def run_scan(self, *flags):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            code = main(['--root', str(self.root), *flags])
        return code, output.getvalue() + errors.getvalue()

    def git(self, *args, **kwargs):
        # Fixture repositories have no remote and never involve GitHub authentication.
        result = subprocess.run(['git', '-C', str(self.root), *args], stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, check=True, **kwargs)
        return result.stdout.decode().strip()

    def init_git(self):
        self.git('init', '-q', '-b', 'main')
        self.git('config', 'user.name', 'Synthetic Author')
        self.git('config', 'user.email', 'synthetic@example.invalid')

    def commit(self, message='Synthetic fixture commit'):
        self.git('add', '--all')
        return self.git('commit', '-q', '-m', message) or self.git('rev-parse', 'HEAD')

    def test_clean_pre_git_tree_and_intentional_public_owner(self):
        self.write('README.md', 'https://github.com/pbuchman/librus-calendar\nowner@example.com\n'
                   '368465+pbuchman@users.noreply.github.com\nhttp://127.0.0.1:8080\n')
        self.write('deploy/web.env.example', 'LIBRUS_CALENDAR_ID=primary\nWEB_TOKEN=<replace-me>\n')
        self.assertEqual(self.run_scan()[0], 0)

    def test_external_literals_are_case_insensitive_and_literal_not_regex(self):
        literal = 'Synthetic [Private] Person'
        self.external.write_text(json.dumps({'patterns': [literal]}))
        self.write('README.md', literal.upper())
        code, output = self.run_scan('--denylist', str(self.external))
        self.assertEqual(code, 1)
        self.assertIn('working-tree:README.md:1: private-literal', output)
        self.assertNotIn(literal.lower(), output.lower())
        self.write('README.md', 'Synthetic P Person')
        self.assertEqual(self.run_scan('--denylist', str(self.external))[0], 0)

    def test_private_literal_in_filename_is_redacted(self):
        literal = 'synthetic-private-parent'
        self.external.write_text(json.dumps({'patterns': [literal]}))
        self.write(literal + '.txt', 'innocent text')
        code, output = self.run_scan('--denylist', str(self.external))
        self.assertEqual(code, 1)
        self.assertIn('redacted-location:', output)
        self.assertNotIn(literal, output)

    def test_denylist_inside_tree_is_rejected(self):
        path = self.write('audit.json', json.dumps({'patterns': ['synthetic-private']}))
        code, output = self.run_scan('--denylist', str(path))
        self.assertEqual(code, 2)
        self.assertIn('outside', output)

    def test_missing_or_invalid_denylist_fails_closed(self):
        self.assertEqual(self.run_scan('--denylist', str(self.external))[0], 2)
        for data in ('not JSON', '{}', '{"patterns": [""]}', '{"patterns": [1]}'):
            self.external.write_text(data)
            self.assertEqual(self.run_scan('--denylist', str(self.external))[0], 2)

    def test_secret_patterns_never_print_values(self):
        token = synthetic_token()
        self.write('config.txt', token + '\n' + 'pass' + 'word = "' + 'nonplaceholder-value"\n')
        code, output = self.run_scan()
        self.assertEqual(code, 1)
        self.assertIn('github-token', output)
        self.assertIn('credential-assignment', output)
        self.assertNotIn(token, output)
        self.assertNotIn('nonplaceholder-value', output)

    def test_clearly_marked_synthetic_credentials_are_allowed(self):
        self.write('fixture.py', 'password = "synthetic-password"\nweb_token = "test-token"\n'
                   'password = "YOUR_LIBRUS_PASSWORD"\n')
        self.assertEqual(self.run_scan()[0], 0)

    def test_personal_contact_private_host_address_and_home_path(self):
        private_values = ['parent' + '@school' + '.edu', '100.' + '80.90.10',
                          'machine.' + 'taila1b2.' + 'ts.net', '/Users/' + 'synthetic-person/source']
        self.write('notes.txt', '\n'.join(private_values))
        code, output = self.run_scan()
        self.assertEqual(code, 1)
        for category in ('contact-address', 'private-network-address', 'private-host', 'personal-home-path'):
            self.assertIn(category, output)
        for value in private_values:
            self.assertNotIn(value, output)

    def test_runtime_filenames_and_binary_data_are_rejected(self):
        self.write('private/messages.json', '{}')
        self.write('state.sqlite3-wal', b'\x00\xffsample')
        self.write('archive.zip', b'\x00\xffsample')
        code, output = self.run_scan()
        self.assertEqual(code, 1)
        self.assertIn('private-or-generated-directory', output)
        self.assertIn('private-or-runtime-file', output)
        self.assertIn('unreviewed-binary', output)

    def test_pre_git_generated_dependency_cache_is_excluded(self):
        self.write('.venv/package/credentials.json', synthetic_token())
        self.write('__pycache__/example.pyc', b'\x00\xffsample')
        self.write('README.md', 'Safe public source')
        self.assertEqual(self.run_scan()[0], 0)

    def test_ignored_runtime_is_excluded_but_tracked_ignored_file_is_checked(self):
        self.init_git()
        self.write('.gitignore', 'private/\n.venv/\n')
        self.write('private/credentials.json', synthetic_token())
        self.assertEqual(self.run_scan()[0], 0)
        self.git('add', '-f', 'private/credentials.json')
        code, output = self.run_scan()
        self.assertEqual(code, 1)
        self.assertIn('private-or-generated-directory', output)
        self.assertIn('github-token', output)

    def test_staged_secret_is_checked_after_clean_working_edit(self):
        self.init_git()
        self.write('config.txt', synthetic_token())
        self.git('add', 'config.txt')
        self.write('config.txt', 'clean working content')
        code, output = self.run_scan()
        self.assertEqual(code, 1)
        self.assertIn('index:config.txt', output)

    def test_history_includes_deleted_secret_and_ignored_path(self):
        self.init_git()
        self.write('private/deleted.txt', synthetic_token())
        self.commit()
        self.git('rm', 'private/deleted.txt')
        self.write('.gitignore', 'private/\n')
        self.commit('Remove synthetic secret fixture')
        self.assertEqual(self.run_scan()[0], 0)
        code, output = self.run_scan('--all-history')
        self.assertEqual(code, 1)
        self.assertIn('history:', output)
        self.assertIn('github-token', output)
        self.assertIn('private-or-generated-directory', output)

    def test_history_includes_other_branch_and_commit_metadata(self):
        self.init_git()
        self.write('README.md', 'clean')
        self.commit()
        self.git('checkout', '-q', '-b', 'fixture-branch')
        self.write('branch-only.txt', synthetic_token())
        self.commit('Synthetic branch metadata ' + synthetic_token())
        self.git('checkout', '-q', 'main')
        code, output = self.run_scan('--all-history')
        self.assertEqual(code, 1)
        self.assertIn('history:', output)
        self.assertIn('commit:', output)

    def test_history_personal_author_email_is_rejected(self):
        self.init_git()
        address = 'synthetic' + '@personal' + '.edu'
        self.git('config', 'user.email', address)
        self.write('README.md', 'clean')
        self.commit()
        code, output = self.run_scan('--all-history')
        self.assertEqual(code, 1)
        self.assertIn('commit:', output)
        self.assertIn('contact-address', output)
        self.assertNotIn(address, output)

    def test_project_address_is_allowed_in_commit_identity_headers(self):
        self.init_git()
        self.git('config', 'user.email', PROJECT_COMMIT_EMAIL)
        self.write('README.md', 'clean')
        self.commit()
        code, output = self.run_scan('--all-history')
        self.assertEqual(code, 0, output)

    def test_project_address_outside_identity_headers_is_rejected(self):
        self.init_git()
        self.git('config', 'user.name', PROJECT_COMMIT_EMAIL)
        self.git('config', 'user.email', PROJECT_COMMIT_EMAIL)
        self.write('README.md', PROJECT_COMMIT_EMAIL)
        commit = self.commit('author Synthetic Author <' + PROJECT_COMMIT_EMAIL + '> 1234567890 +0000')
        code, output = self.run_scan('--all-history')
        self.assertEqual(code, 1)
        self.assertIn('working-tree:README.md:1: contact-address', output)
        for line in (2, 3, 5):
            self.assertIn(f'commit:{commit[:12]}:{line}: contact-address', output)
        self.assertNotIn(PROJECT_COMMIT_EMAIL, output)

    def test_identity_policy_checks_detached_merge_and_new_side_commits(self):
        self.init_git()
        self.git('config', 'user.email', LEGACY_EMAIL)
        self.write('README.md', 'clean')
        old_main = self.commit()
        self.git('checkout', '-qb', 'old-side')
        self.write('side.txt', 'clean')
        old_side = self.commit()
        self.git('checkout', '--detach', 'main')
        self.git('config', 'user.email', PROJECT_COMMIT_EMAIL)
        with patch('scripts.check_public_tree.LEGACY_COMMIT_TIPS', (old_main, old_side)):
            self.git('merge', '-q', '--no-ff', '--no-edit', 'old-side',
                     env={**os.environ, 'GIT_COMMITTER_EMAIL': LEGACY_EMAIL})
            invalid = self.git('rev-parse', 'HEAD')
            code, output = self.run_scan('--all-history', '--check-commit-identity')
            self.assertEqual(code, 1)
            self.assertIn(f'commit:{invalid[:12]}: commit-identity', output)

            self.git('checkout', '--detach', old_main)
            self.git('merge', '-q', '--no-ff', '--no-edit', 'old-side')
            code, output = self.run_scan('--all-history', '--check-commit-identity')
            self.assertEqual(code, 0, output)
            self.assertIn('3 commits', output)

            self.git('checkout', '-qb', 'new-side')
            self.write('new.txt', 'clean')
            side = self.git('rev-parse', 'HEAD')
            self.git('add', 'new.txt')
            self.git('commit', '-qm', 'New side commit', env={**os.environ, 'GIT_COMMITTER_EMAIL': LEGACY_EMAIL})
            invalid = self.git('rev-parse', 'HEAD')
            self.git('checkout', '--detach', side)
            self.git('merge', '-q', '--no-ff', '--no-edit', 'new-side')
            code, output = self.run_scan('--all-history', '--check-commit-identity')
            self.assertEqual(code, 1)
            self.assertIn(f'commit:{invalid[:12]}: commit-identity', output)

    def test_identity_policy_rejects_legacy_email_in_either_role(self):
        self.init_git()
        self.write('README.md', 'clean')
        legacy = self.commit()
        self.git('config', 'user.email', PROJECT_COMMIT_EMAIL)
        for role in ('AUTHOR', 'COMMITTER'):
            self.git('commit', '-qm', 'Wrong ' + role, '--allow-empty',
                     env={**os.environ, f'GIT_{role}_EMAIL': LEGACY_EMAIL})
            invalid = self.git('rev-parse', 'HEAD')
            with patch('scripts.check_public_tree.LEGACY_COMMIT_TIPS', (legacy,)):
                code, output = self.run_scan('--all-history', '--check-commit-identity')
            self.assertEqual(code, 1)
            self.assertIn(f'commit:{invalid[:12]}: commit-identity', output)

    def test_published_merge_exception_does_not_exempt_later_commits(self):
        self.init_git()
        self.git('config', 'user.email', PROJECT_COMMIT_EMAIL)
        self.write('README.md', 'clean')
        legacy = self.commit()
        self.git('checkout', '-qb', 'side')
        self.write('side.md', 'clean')
        self.commit()
        self.git('checkout', '-q', 'main')
        author = 'fixture-author' + '@personal' + '.edu'
        committer = 'fixture-committer' + '@personal' + '.edu'
        identities = {**os.environ, 'GIT_AUTHOR_EMAIL': author, 'GIT_COMMITTER_EMAIL': committer}
        self.git('merge', '-q', '--no-ff', '--no-edit', 'side', env=identities)
        merge = self.git('rev-parse', 'HEAD')
        with (patch('scripts.check_public_tree.LEGACY_COMMIT_TIPS', (legacy,)),
              patch('scripts.check_public_tree.HISTORICAL_IDENTITY_EXCEPTIONS', frozenset({merge}))):
            for flags in (('--all-history',), ('--check-commit-identity',)):
                code, output = self.run_scan(*flags)
                self.assertEqual(code, 0, output)

            self.git('commit', '-qm', 'New commit with the same addresses', '--allow-empty', env=identities)
            later = self.git('rev-parse', 'HEAD')
            code, output = self.run_scan('--check-commit-identity')
        self.assertEqual(code, 1)
        self.assertNotIn(f'commit:{merge[:12]}', output)
        self.assertIn(f'commit:{later[:12]}: commit-identity', output)
        for line in (3, 4):
            self.assertIn(f'commit:{later[:12]}:{line}: contact-address', output)
        for address in (author, committer):
            self.assertNotIn(address, output)

    def test_published_merge_exception_covers_email_fields_only(self):
        self.init_git()
        address = 'fixture-address' + '@personal' + '.edu'
        self.git('config', 'user.name', address)
        self.git('config', 'user.email', address)
        self.write('README.md', address)
        commit = self.commit(f'author Synthetic Author <{address}> 1234567890 +0000')
        self.git('branch', address)
        self.git('config', 'user.name', 'Synthetic Author')
        self.git('config', 'user.email', PROJECT_COMMIT_EMAIL)
        self.write('README.md', 'clean')
        self.commit()
        self.write('README.md', 'working copy with ' + address)
        with patch('scripts.check_public_tree.HISTORICAL_IDENTITY_EXCEPTIONS', frozenset({commit})):
            code, output = self.run_scan('--all-history')
        self.assertEqual(code, 1)
        for line in (2, 3, 5):
            self.assertIn(f'commit:{commit[:12]}:{line}: contact-address', output)
        self.assertEqual(sum(f'commit:{commit[:12]}:' in line for line in output.splitlines()), 3)
        self.assertIn(f'history:{commit[:12]}:README.md:1: contact-address', output)
        self.assertIn('working-tree:README.md:1: contact-address', output)
        self.assertIn('[redacted-location:', output)
        self.assertNotIn(address, output)

    def test_annotated_tag_metadata_and_ref_names_are_checked_and_redacted(self):
        self.init_git()
        self.write('README.md', 'clean')
        self.commit()
        self.git('tag', '-a', 'fixture-tag', '-m', synthetic_token())
        literal = 'synthetic-private-ref'
        self.git('branch', literal)
        self.external.write_text(json.dumps({'patterns': [literal]}))
        code, output = self.run_scan('--all-history', '--denylist', str(self.external))
        self.assertEqual(code, 1)
        self.assertIn('tag:', output)
        self.assertIn('redacted-location:', output)
        self.assertNotIn(literal, output)

    def test_project_address_is_allowed_in_direct_and_nested_tagger_email_fields(self):
        self.init_git()
        self.write('README.md', 'clean')
        self.commit()
        self.git('config', 'user.email', PROJECT_COMMIT_EMAIL)
        self.git('tag', '-a', 'fixture-inner', '-m', 'Synthetic inner tag')
        inner = self.git('rev-parse', 'fixture-inner')
        self.git('tag', '-a', 'fixture-outer', 'fixture-inner', '-m', 'Synthetic outer tag')
        outer = self.git('rev-parse', 'fixture-outer')
        self.git('tag', '-d', 'fixture-inner')

        code, output = self.run_scan('--all-history')
        self.assertEqual(code, 0, output)
        self.external.write_text(json.dumps({'patterns': [PROJECT_COMMIT_EMAIL]}))
        code, output = self.run_scan('--all-history', '--denylist', str(self.external))
        self.assertEqual(code, 1)
        for oid in (inner, outer):
            self.assertIn(f'tag:{oid[:12]}:4: private-literal', output)
        self.assertNotIn('contact-address', output)
        self.assertNotIn(PROJECT_COMMIT_EMAIL, output)

    def test_project_address_in_tag_name_tagger_name_and_body_is_still_rejected(self):
        self.init_git()
        self.write('README.md', 'clean')
        self.commit()
        self.git('config', 'user.email', PROJECT_COMMIT_EMAIL)
        self.git('config', 'user.name', PROJECT_COMMIT_EMAIL)
        self.git('tag', '-a', PROJECT_COMMIT_EMAIL, '-m',
                 f'tagger Synthetic Author <{PROJECT_COMMIT_EMAIL}> 1234567890 +0000')
        oid = self.git('rev-parse', PROJECT_COMMIT_EMAIL)

        code, output = self.run_scan('--all-history')
        self.assertEqual(code, 1)
        for line in (3, 4, 6):
            self.assertIn(f'tag:{oid[:12]}:{line}: contact-address', output)
        self.assertIn('redacted-location:', output)
        self.assertNotIn(PROJECT_COMMIT_EMAIL, output)

    def test_tagger_email_must_match_project_address_exactly(self):
        self.init_git()
        self.write('README.md', 'clean')
        self.commit()
        for name, address in (('case', PROJECT_COMMIT_EMAIL.upper()), ('other', 'fixture' + '@personal' + '.edu')):
            self.git('-c', f'user.email={address}', 'tag', '-a', name, '-m', 'Synthetic tag')

        code, output = self.run_scan('--all-history')
        self.assertEqual(code, 1)
        for name in ('case', 'other'):
            oid = self.git('rev-parse', name)
            self.assertIn(f'tag:{oid[:12]}:4: contact-address', output)

    def test_direct_blob_ref_is_checked(self):
        self.init_git()
        oid = self.git('hash-object', '-w', '--stdin', input=synthetic_token().encode())
        self.git('update-ref', 'refs/audit/fixture', oid)
        code, output = self.run_scan('--all-history')
        self.assertEqual(code, 1)
        self.assertIn('history-object:', output)
        self.assertIn('github-token', output)

    def test_shallow_history_is_rejected(self):
        self.init_git()
        self.write('README.md', 'clean')
        self.commit()
        self.write('.git/shallow', self.git('rev-parse', 'HEAD') + '\n')
        code, output = self.run_scan('--all-history')
        self.assertEqual(code, 2)
        self.assertIn('shallow', output)

    def test_missing_git_history_is_error_but_empty_git_repo_is_supported(self):
        self.assertEqual(self.run_scan('--all-history')[0], 2)
        self.init_git()
        code, output = self.run_scan('--all-history')
        self.assertEqual(code, 0)
        self.assertIn('0 commits', output)

    def test_png_pixel_fixture_allowed_only_in_documented_screenshot_directory(self):
        self.write('docs/screenshots/fixture.png', png())
        self.assertEqual(self.run_scan()[0], 0)
        self.write('unreviewed.png', png())
        self.assertIn('unreviewed-binary', self.run_scan()[1])

    def test_png_text_exif_and_trailing_payload_are_rejected(self):
        for kind in (b'tEXt', b'zTXt', b'iTXt', b'eXIf'):
            self.write('docs/screenshots/fixture.png', png((kind, b'Synthetic metadata')))
            code, output = self.run_scan()
            self.assertEqual(code, 1)
            self.assertIn('image-metadata', output)
        self.write('docs/screenshots/fixture.png', png() + b'trailing private payload')
        self.assertEqual(self.run_scan()[0], 2)

    def test_oversized_file_fails_instead_of_silently_skipping(self):
        self.write('large.txt', b'a' * (MAX_BYTES + 1))
        self.assertEqual(self.run_scan()[0], 2)

    def test_symlink_is_rejected_without_reading_external_target(self):
        self.external.write_text(synthetic_token())
        (self.root / 'link.txt').symlink_to(self.external)
        code, output = self.run_scan()
        self.assertEqual(code, 1)
        self.assertIn('symlink', output)
        self.assertNotIn(synthetic_token(), output)

    def test_submodule_fails_instead_of_claiming_coverage(self):
        self.init_git()
        self.write('README.md', 'clean')
        self.commit()
        self.git('update-index', '--add', '--cacheinfo', '160000,' + self.git('rev-parse', 'HEAD') + ',vendor')
        code, output = self.run_scan()
        self.assertEqual(code, 1)
        self.assertIn('unscanned-submodule', output)


if __name__ == '__main__':
    unittest.main()
