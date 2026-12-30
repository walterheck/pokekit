"""Continuous-mode contracts using synthetic screens and no device control."""
import subprocess
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from rename import EndOfCollection, ReadError, Runner, StopRun, normalized, parse_args


def detail(name='Custom nickname', cp='CP424'):
    return Mock(detail=Mock(return_value=({'text': name}, (cp, '78/78HP', ()))))


def invalid():
    return Mock(detail=Mock(side_effect=StopRun('Not a detail page')))


def fingerprint(screen):
    entry, identity = screen.detail()
    return normalized(entry['text']), identity


def runner(frames, limit=None):
    result = object.__new__(Runner)
    result.args = SimpleNamespace(continuous=True, apply=True, limit=limit, serial='test')
    result.counter = dict(visited=0, renamed=0, skipped=0, previewed=0)
    result.run_dir = 'test-run'
    result.event = Mock()
    result.snapshot = Mock(side_effect=frames)
    result.clipboard = None
    result.current = None
    return result


class ContinuousTests(unittest.TestCase):
    def test_continuous_is_opt_in_and_composes_with_preview_and_limit(self):
        self.assertFalse(parse_args([])[1].continuous)
        args = parse_args(['--continuous', '--preview', '--limit', '5'])[1]
        self.assertTrue(args.continuous)
        self.assertFalse(args.apply)
        self.assertEqual(args.limit, 5)

    def test_wait_requires_consecutive_stable_identity_and_name(self):
        first, changed_name, changed_identity = detail(), detail('Other nickname'), detail('Other nickname', 'CP999')
        ready = detail('Other nickname', 'CP999')
        r = runner([first, invalid(), first, changed_name, changed_identity, ready])
        with patch('rename.time.sleep') as sleep, patch('rename.ScrcpyClipboard') as control:
            self.assertIs(r.wait_for_open_detail(), ready)
        self.assertIs(r.current, ready)
        self.assertEqual(r.snapshot.call_count, 6)
        self.assertEqual(sleep.call_count, 5)
        self.assertTrue(all(c.args == (1,) for c in sleep.call_args_list))
        control.assert_not_called()
        statuses = [c.args[0] for c in r.event.call_args_list]
        self.assertEqual(statuses.count('waiting_detail'), 1)
        self.assertEqual(statuses.count('detail_ready'), 1)

    def test_wait_matches_normalized_name(self):
        first, second = detail('Flabébé'), detail('Flabe\u0301be\u0301')
        r = runner([first, second])
        with patch('rename.time.sleep'):
            self.assertIs(r.wait_for_open_detail(), second)

    def test_exclusion_survives_invalid_screens_and_suppresses_input_and_output(self):
        original, renamed, fresh = detail('Pikachu'), detail('Pikachu♂98'), detail('Other nickname')
        r = runner([original, original, invalid(), renamed, renamed, invalid(), original, original, fresh, fresh])
        with patch('rename.time.sleep') as sleep:
            self.assertIs(r.wait_for_open_detail(excluded=(fingerprint(original), fingerprint(renamed))), fresh)
        self.assertEqual(r.snapshot.call_count, 10)
        self.assertEqual(sleep.call_count, 9)

    def test_snapshot_failures_are_fatal_even_when_they_are_stop_errors(self):
        failures = [StopRun('STOP file detected'), ReadError('OCR unavailable'),
                    OSError('device missing'), subprocess.TimeoutExpired('adb', 15)]
        for failure in failures:
            with self.subTest(failure=failure):
                r = runner([failure])
                with patch('rename.time.sleep') as sleep, self.assertRaises(type(failure)):
                    r.wait_for_open_detail()
                r.snapshot.assert_called_once()
                sleep.assert_not_called()

    def test_idle_never_opens_control_and_stop_propagates(self):
        r = runner([invalid(), invalid(), StopRun('STOP file detected')])
        with patch('rename.time.sleep'), patch('rename.ScrcpyClipboard') as control:
            with self.assertRaisesRegex(StopRun, 'STOP file'):
                r.run()
        control.assert_not_called()
        self.assertEqual(r.counter['visited'], 0)

    def test_auto_swipe_then_wait_and_resume_with_cumulative_limit(self):
        first, second, third = detail('First custom'), detail('Second custom'), detail('Third custom')
        # Each batch requires two idle observations, then a fresh observation
        # after the control connection is established.
        r = runner([invalid(), first, first, first, invalid(), second, second, third, third, third], limit=3)
        r.advance = Mock(side_effect=[second, EndOfCollection('End')])
        controls = [MagicMock(), MagicMock()]
        observations = []
        frames = iter(r.snapshot.side_effect)

        def observe(*args):
            observations.append(r.clipboard)
            return next(frames)

        r.snapshot.side_effect = observe
        with patch('rename.time.sleep'), patch('rename.ScrcpyClipboard', side_effect=controls) as factory:
            r.run()
        self.assertEqual(r.counter['visited'], 3)
        self.assertEqual(r.counter['skipped'], 3)
        self.assertEqual(r.advance.call_count, 2)
        self.assertEqual(factory.call_count, 2)
        for control in controls:
            control.__enter__.assert_called_once()
            control.close.assert_called_once()
        self.assertIsNone(r.clipboard)
        self.assertEqual(observations, [None, None, None, controls[0], None, None, None, None, None, controls[1]])

    def test_finished_batch_excludes_both_original_and_verified_renamed_page(self):
        original, renamed, fresh = detail('Pikachu'), detail('Pikachu♂98'), detail('Fresh custom')
        r = runner([original, original, original, original, original, invalid(),
                    renamed, renamed, invalid(), fresh, fresh, fresh], limit=2)
        results = iter([renamed, fresh])

        def process(screen):
            r.counter['visited'] += 1
            return next(results)

        r.process_one = Mock(side_effect=process)
        r.advance = Mock(side_effect=EndOfCollection('End'))
        with patch('rename.time.sleep'), patch('rename.ScrcpyClipboard') as control:
            r.run()
        self.assertEqual(r.snapshot.call_count, 12)
        self.assertEqual(control.call_count, 2)
        self.assertEqual([c.args[0] for c in r.process_one.call_args_list], [original, fresh])
        r.advance.assert_called_once_with(renamed)

    def test_changed_detail_during_control_setup_stops_before_processing(self):
        before, after = detail(), detail('Different nickname')
        r = runner([before, before] + [after] * 4)
        r.process_one = Mock()
        r.advance = Mock()
        with patch('rename.time.sleep'), patch('rename.ScrcpyClipboard') as control:
            with self.assertRaisesRegex(StopRun, 'identity|expected'):
                r.run()
        r.process_one.assert_not_called()
        r.advance.assert_not_called()
        control.return_value.close.assert_called_once()

    def test_active_failure_is_fatal_and_does_not_resume_polling(self):
        ready = detail()
        r = runner([ready, ready, ready])
        r.process_one = Mock(side_effect=StopRun('Saved nickname verification failed'))
        r.advance = Mock()
        with patch('rename.time.sleep'), patch('rename.ScrcpyClipboard') as control:
            with self.assertRaisesRegex(StopRun, 'verification failed'):
                r.run()
        self.assertEqual(r.snapshot.call_count, 3)
        r.process_one.assert_called_once()
        r.advance.assert_not_called()
        control.return_value.close.assert_called_once()


if __name__ == '__main__':
    unittest.main()
