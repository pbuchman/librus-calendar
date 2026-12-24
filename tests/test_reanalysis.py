"""A legacy cached-subset API cannot bypass the complete agenda snapshot."""
from contextlib import redirect_stdout
from io import StringIO
import tempfile
from pathlib import Path
import unittest
from app.cli import main
from app.core import AppStore
from app.sync import SyncController, reanalyze_cached
from test_support import TEST_CONFIG


class ReanalysisTests(unittest.TestCase):
    def cli_help_text(self, *command):
        output = StringIO()
        with redirect_stdout(output), self.assertRaises(SystemExit) as exit_context:
            main([*command, '--help'])
        self.assertEqual(exit_context.exception.code, 0)
        return ' '.join(output.getvalue().split())

    def test_retired_commands_point_to_full_agenda_preview_in_help(self):
        general_help = self.cli_help_text()
        for command in ('reanalyze', 'source-activate'):
            with self.subTest(command=command):
                self.assertIn(f'{command} Retired. Use agenda-preview', general_help)
                command_help = self.cli_help_text(command)
                for phrase in ('Retired.', 'agenda-preview', 'whole agenda', 'Google Calendar', 'paid model'):
                    self.assertIn(phrase, command_help)

    def test_agenda_preview_help_describes_partial_data_and_external_calls(self):
        for command in ((), ('agenda-preview',)):
            with self.subTest(command=command):
                help_text = self.cli_help_text(*command)
                for phrase in ('SQLite', 'partial collections', 'Google Calendar', 'paid model'):
                    self.assertIn(phrase, help_text)

    def test_legacy_subset_preview_and_apply_refuse_without_runtime_or_mutation(self):
        with tempfile.TemporaryDirectory() as directory:
            store = AppStore(Path(directory) / 'state.sqlite3', config=TEST_CONFIG)
            try:
                store.save_message({'id': 'fictional-message', 'text': 'Fikcyjna wiadomość.'})
                before = {table: [tuple(row) for row in store.db.execute('SELECT * FROM ' + table)]
                          for table in ('messages', 'proposals', 'operations', 'events', 'decision_intents', 'settings')}
                controller = SyncController(store, runtime_factory=lambda: self.fail('No provider for retired path'))
                for apply in (False, True):
                    self.assertEqual(controller.reanalyze(['fictional-message'], apply=apply)['status'], 'refused')
                    self.assertEqual(reanalyze_cached(store.path, ['fictional-message'], apply=apply,
                        runtime_factory=lambda: self.fail('No provider'), config=TEST_CONFIG)['status'], 'refused')
                self.assertEqual(before, {table: [tuple(row) for row in store.db.execute('SELECT * FROM ' + table)] for table in before})
            finally:
                store.close()
