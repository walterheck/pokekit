import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from rename import EndOfCollection, Runner, StopRun, parse_args
from terminal_log import color_enabled, format_event


class RunDefaultsTests(unittest.TestCase):
    def test_defaults_and_overrides(self):
        _, args = parse_args([])
        self.assertTrue(args.apply)
        self.assertEqual(args.verify, 'visual')
        self.assertIsNone(args.limit)
        _, args = parse_args(['--dry-run', '--limit', '3', '--verify', 'editor'])
        self.assertFalse(args.apply)
        self.assertEqual(args.verify, 'editor')
        self.assertEqual(args.limit, 3)

    def test_console_distinguishes_the_kind_of_confirmation(self):
        for mode, label in [('visual', 'confirmed on detail page'), ('editor', 'verified in editor'),
                            ('editor_fallback', 'verified in editor (fallback)')]:
            with self.subTest(mode=mode):
                text = format_event(dict(status='renamed', verification=mode,
                                         old_name='Pikachu', new_name='Pikachu♀98'))
                self.assertIn(label, text)

    def test_editor_fallback_shows_the_reason_without_echoing_ocr(self):
        text = format_event(dict(status='verification_fallback', reason='percentage_unreadable'))
        self.assertIn('CHECK', text)
        self.assertIn('Percentage crop unreadable · checking editor', text)
        self.assertNotIn('PRIVATE', format_event(dict(status='verification_fallback', reason='PRIVATE')))

    def runner(self, limit=None):
        runner = object.__new__(Runner)
        runner.args = SimpleNamespace(apply=True, limit=limit, serial='test')
        runner.run_dir = 'test-run'
        runner.counter = dict(visited=0, renamed=0, skipped=0, previewed=0)
        runner.event = Mock()
        runner.snapshot = Mock(return_value=Mock(detail=Mock(return_value=({'text': 'Custom nickname'}, ()))))
        return runner

    def test_unlimited_continues_past_ten_and_cleans_up_at_end(self):
        runner = self.runner()
        runner.advance = Mock(side_effect=[runner.snapshot.return_value] * 11 + [EndOfCollection('End')])
        with patch('rename.ScrcpyClipboard') as control:
            runner.run()
            control.return_value.close.assert_called_once()
        self.assertEqual(runner.counter['visited'], 12)
        self.assertEqual(runner.event.call_args.args, ('batch_complete',))
        self.assertEqual(runner.event.call_args.kwargs['reason'], 'End')

    def test_optional_limit_stops_without_extra_swipe(self):
        runner = self.runner(3)
        runner.advance = Mock(return_value=runner.snapshot.return_value)
        with patch('rename.ScrcpyClipboard'):
            runner.run()
        self.assertEqual(runner.counter['visited'], 3)
        self.assertEqual(runner.advance.call_count, 2)

    def test_real_failure_is_not_reported_as_completion(self):
        runner = self.runner()
        runner.advance = Mock(side_effect=StopRun('Unexpected screen'))
        with patch('rename.ScrcpyClipboard') as control, self.assertRaises(StopRun):
            runner.run()
        control.return_value.close.assert_called_once()
        self.assertNotIn('batch_complete', [c.args[0] for c in runner.event.call_args_list])

    def test_end_waits_for_slow_transition(self):
        runner = self.runner()
        old = runner.snapshot.return_value
        new = Mock(detail=Mock(return_value=({'text': 'Another nickname'}, ())))
        runner.snapshot.side_effect = [old, new]
        runner.foreground = Mock()
        runner.clipboard = Mock()
        self.assertIs(runner.advance(old), new)
        runner.clipboard.swipe.assert_called_once()

    def test_unchanged_navigation_finishes_after_settling(self):
        runner = self.runner()
        runner.foreground = Mock()
        runner.clipboard = Mock()
        with self.assertRaises(EndOfCollection):
            runner.advance(runner.snapshot.return_value)
        runner.clipboard.swipe.assert_called_once()

    def test_console_color_does_not_enter_json_log(self):
        runner = self.runner()
        runner.args.color = 'always'
        runner.log = io.StringIO()
        with patch('sys.stdout', new_callable=io.StringIO) as out:
            Runner.event(runner, 'renamed', old_name='Pikachu', new_name='Pikachu♀98')
        self.assertIn('\033[32m', out.getvalue())
        self.assertIn('Pikachu → Pikachu♀98', out.getvalue())
        self.assertEqual(json.loads(runner.log.getvalue())['new_name'], 'Pikachu♀98')
        self.assertNotIn('\033', runner.log.getvalue())

    def test_plain_logging_and_no_color(self):
        text = format_event(dict(status='stopped', reason='Disconnected', visited=4, renamed=2))
        self.assertIn('Disconnected', text)
        self.assertNotIn('\033', text)
        with patch('sys.stdout.isatty', return_value=True), patch.dict('os.environ', {'NO_COLOR': '1'}):
            self.assertFalse(color_enabled())
            self.assertTrue(color_enabled('always'))

    def test_run_directories_are_unique_even_with_identical_timestamps(self):
        with TemporaryDirectory() as root, patch('rename.ROOT', Path(root)), patch('rename.datetime') as date:
            date.now.return_value.strftime.return_value = '20261017-120000'
            first = Runner(SimpleNamespace(serial='test'))
            second = Runner(SimpleNamespace(serial='test'))
            try:
                self.assertNotEqual(first.run_dir, second.run_dir)
                self.assertTrue(first.run_dir.is_dir())
                self.assertTrue(second.run_dir.is_dir())
            finally:
                first.log.close()
                second.log.close()

    def test_preview_and_custom_species_skip_verify_detail_after_dismissal(self):
        for actual_species, expected_counter in [('Pikachu', 'previewed'), ('Eevee', 'skipped')]:
            with self.subTest(actual_species=actual_species):
                runner = self.runner(1)
                runner.args.apply = False
                identity = ('CP424', '78/78HP', ())
                screen = Mock(detail=Mock(return_value=({'text': 'Pikachu'}, identity)))
                runner.wait_detail = Mock(return_value=screen)
                runner.read_appraisal = Mock(return_value=(SimpleNamespace(ivs=(15, 14, 12), bars=[]),
                                                          '♂', actual_species))
                runner.press = Mock()
                runner.rename = Mock()
                runner.advance = Mock()
                with patch('rename.ScrcpyClipboard'):
                    runner.run()
                runner.wait_detail.assert_called_with(expected_name='Pikachu', expected_identity=identity)
                runner.press.assert_called_once_with(350, 2250)
                runner.rename.assert_not_called()
                runner.advance.assert_not_called()
                self.assertEqual(runner.counter[expected_counter], 1)

    def test_preview_and_skip_stop_if_dismissal_does_not_restore_identity(self):
        for actual_species in ('Pikachu', 'Eevee'):
            runner = self.runner(2)
            runner.args.apply = False
            screen = Mock(detail=Mock(return_value=({'text': 'Pikachu'}, ('CP424', '78/78HP', ()))))
            runner.wait_detail = Mock(side_effect=[screen, StopRun('identity changed')])
            runner.read_appraisal = Mock(return_value=(SimpleNamespace(ivs=(15, 14, 12), bars=[]),
                                                      '♂', actual_species))
            runner.press = Mock()
            runner.advance = Mock()
            with self.subTest(actual_species=actual_species), patch('rename.ScrcpyClipboard') as control:
                with self.assertRaisesRegex(StopRun, 'identity changed'):
                    runner.run()
                control.return_value.close.assert_called_once()
            runner.advance.assert_not_called()


if __name__ == '__main__':
    unittest.main()
