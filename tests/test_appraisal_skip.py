"""Unreadable appraisals may skip only after a verified dismissal."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from rename import (AppraisalUnavailable, ForegroundInterrupted, ReadError,
                    Runner, Screen, StopRun)


def entry(text, x=300, y=960, confidence=.99):
    return {'text': text, 'confidence': confidence,
            'bbox': {'x': x, 'y': y, 'width': 180, 'height': 50}}


def detail():
    return Screen(None, [entry('Numel'), entry('CP424', 400, 150),
                         entry('65/65 HP', 400, 1100),
                         entry('3.1kg', 150, 1250), entry('0.27m', 750, 1250),
                         entry('POWER UP', 400, 1700)])


def overlay():
    # Name and CP can be unreadable; only the already-open appraisal is proven.
    return Screen(None, [entry('Attack', 120, 1800), entry('Defense', 120, 1900)])


def runner(current=None):
    result = object.__new__(Runner)
    result.args = SimpleNamespace(apply=True)
    result.counter = dict(visited=0, renamed=0, skipped=0, previewed=0)
    result.current = current
    result.read_appraisal = Mock(side_effect=AppraisalUnavailable('Unreadable appraisal', current))
    result.press = Mock()
    result.wait_detail = Mock(return_value=detail())
    result.event = Mock()
    result.snapshot = Mock()
    result.clipboard = Mock()
    result.rename = Mock()
    return result


class AppraisalSkipTests(unittest.TestCase):
    def test_verified_appraisal_is_dismissed_then_same_detail_is_required(self):
        original = detail()
        r = runner(overlay())
        verified = r.process_one(original)
        name, identity = original.detail()
        self.assertIs(verified, r.wait_detail.return_value)
        r.read_appraisal.assert_called_once_with(name, identity)
        r.press.assert_called_once_with(350, 2250)
        r.wait_detail.assert_called_once_with(expected_name='Numel', expected_identity=identity)
        self.assertEqual(r.counter, dict(visited=1, renamed=0, skipped=1, previewed=0))
        self.assertEqual([call.args[0] for call in r.event.call_args_list], ['skipped_appraisal'])
        self.assertEqual(r.event.call_args.kwargs['name'], 'Numel')
        r.snapshot.assert_not_called()
        r.clipboard.paste.assert_not_called()
        r.rename.assert_not_called()

    def test_unknown_missing_or_menu_state_never_sends_dismissal_input(self):
        cases = [None, Screen(None, []), detail(),
                 Screen(None, overlay().entries + [entry('APPRAISE', y=1600)]),
                 Screen(None, overlay().entries + [entry('Set Nickname', y=1400)])]
        for current in cases:
            with self.subTest(current=current):
                r = runner(current)
                with self.assertRaises(StopRun):
                    r.process_one(detail())
                r.press.assert_not_called()
                r.wait_detail.assert_not_called()
                r.snapshot.assert_not_called()
                self.assertEqual(r.counter['skipped'], 0)

    def test_error_frame_authorizes_recovery_instead_of_stale_current(self):
        r = runner(Screen(None, []))
        r.read_appraisal.side_effect = AppraisalUnavailable('Unreadable appraisal', overlay())
        self.assertIs(r.process_one(detail()), r.wait_detail.return_value)
        r.press.assert_called_once_with(350, 2250)
        r = runner(overlay())
        r.read_appraisal.side_effect = AppraisalUnavailable('Unreadable appraisal', Screen(None, []))
        with self.assertRaises(StopRun):
            r.process_one(detail())
        r.press.assert_not_called()

    def test_both_confident_labels_must_be_in_lower_appraisal_region(self):
        cases = [Screen(None, [entry('Attack', y=1800)]),
                 Screen(None, [entry('Attack'), entry('Defense')]),
                 Screen(None, [entry('Attack', y=1800), entry('Defense', y=1699)]),
                 Screen(None, [entry('Attack', y=1800, confidence=.89), entry('Defense', y=1900)]),
                 Screen(None, [entry('Attack', y=1800), entry('Defense', y=1900, confidence=.89)])]
        for current in cases:
            with self.subTest(entries=current.entries):
                r = runner(current)
                with self.assertRaises(StopRun):
                    r.process_one(detail())
                r.press.assert_not_called()
                self.assertEqual(r.counter['skipped'], 0)

    def test_mismatched_detail_after_dismissal_is_fatal(self):
        r = runner(overlay())
        r.wait_detail.side_effect = StopRun('Pokémon identity changed after dismissal')
        with self.assertRaisesRegex(StopRun, 'identity changed'):
            r.process_one(detail())
        r.press.assert_called_once_with(350, 2250)
        self.assertEqual(r.counter['skipped'], 0)
        r.event.assert_not_called()
        r.clipboard.paste.assert_not_called()

    def test_only_appraisal_unavailable_is_recoverable(self):
        for error in (StopRun('STOP file detected'), ReadError('OCR failed'),
                      ForegroundInterrupted('app restored'), OSError('device disconnected')):
            with self.subTest(error=error):
                r = runner(overlay())
                r.read_appraisal.side_effect = error
                with self.assertRaises(type(error)) as raised:
                    r.process_one(detail())
                self.assertIs(raised.exception, error)
                r.press.assert_not_called()
                r.wait_detail.assert_not_called()
                self.assertEqual(r.counter['skipped'], 0)

    def test_dismissal_input_error_is_fatal_without_retry_or_count(self):
        r = runner(overlay())
        r.press.side_effect = OSError('device disconnected')
        with self.assertRaisesRegex(OSError, 'device disconnected'):
            r.process_one(detail())
        r.press.assert_called_once_with(350, 2250)
        r.wait_detail.assert_not_called()
        self.assertEqual(r.counter['skipped'], 0)
        r.event.assert_not_called()

    def test_foreground_interruption_during_dismissal_is_fatal(self):
        r = runner(overlay())
        r.press.side_effect = ForegroundInterrupted('app restored')
        with self.assertRaises(ForegroundInterrupted):
            r.process_one(detail())
        r.wait_detail.assert_not_called()
        self.assertEqual(r.counter['skipped'], 0)

    def test_successful_recovery_returns_verified_screen_for_normal_advance(self):
        r = runner(overlay())
        next_screen = detail()
        r.advance = Mock(return_value=next_screen)
        verified = r.process_one(detail())
        self.assertIs(r.advance(verified), next_screen)
        r.advance.assert_called_once_with(r.wait_detail.return_value)
        r.clipboard.swipe.assert_not_called()
        r.clipboard.paste.assert_not_called()


if __name__ == '__main__':
    unittest.main()
