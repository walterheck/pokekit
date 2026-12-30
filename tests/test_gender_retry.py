"""Gender observations retry only while the original plain detail is proven."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from gender import GenderError
from rename import (ForegroundInterrupted, GenderUnavailable, ReadError,
                    Runner, Screen, StopRun)
from terminal_log import format_event


def entry(text, x=300, y=960):
    return {'text': text, 'confidence': .99,
            'bbox': {'x': x, 'y': y, 'width': 180, 'height': 50}}


def detail(name='Numel', cp='CP424', hp='65/65 HP'):
    return Screen(object(), [entry(name), entry(cp, 400, 150),
                            entry(hp, 400, 1100), entry('3.1kg', 150, 1250),
                            entry('0.27m', 750, 1250), entry('POWER UP', 400, 1700)])


def runner(current):
    result = object.__new__(Runner)
    result.current = current
    result.args = SimpleNamespace(apply=True)
    result.counter = dict(visited=0, renamed=0, skipped=0, previewed=0)
    result.snapshot = Mock(side_effect=[detail(), detail()])
    result.event = Mock()
    result.press = Mock()
    result.press_entry = Mock()
    result.wait_screen = Mock()
    result.clipboard = Mock()
    result.rename = Mock()
    return result


class GenderRetryTests(unittest.TestCase):
    def test_initial_success_requires_no_extra_capture_or_input(self):
        original = detail()
        r = runner(original)
        with patch('rename.detect_gender', return_value='♂') as detect:
            self.assertEqual(r.read_gender(*original.detail()), '♂')
        detect.assert_called_once_with(original.image, original.detail()[0]['bbox'])
        r.snapshot.assert_not_called()
        r.press.assert_not_called()

    def test_second_or_third_observation_can_recover(self):
        for failures in (1, 2):
            with self.subTest(failures=failures):
                original = detail()
                r = runner(original)
                with patch('rename.detect_gender', side_effect=[GenderError('animated')] * failures + ['♀']) as detect:
                    self.assertEqual(r.read_gender(*original.detail()), '♀')
                self.assertEqual(detect.call_count, failures + 1)
                self.assertEqual(r.snapshot.call_args_list, [((.5,),)] * failures)
                self.assertEqual(r.event.call_count, failures)
                r.press.assert_not_called()
                r.wait_screen.assert_not_called()

    def test_three_failures_skip_once_without_opening_appraisal_or_saving(self):
        original = detail()
        r = runner(original)
        last = detail()
        r.snapshot.side_effect = [detail(), last]
        with patch('rename.detect_gender', side_effect=GenderError('outside position')) as detect:
            self.assertIs(r.process_one(original), last)
        self.assertEqual(detect.call_count, 3)
        self.assertEqual(r.snapshot.call_count, 2)
        self.assertEqual(r.counter, dict(visited=1, renamed=0, skipped=1, previewed=0))
        self.assertEqual([c.args[0] for c in r.event.call_args_list],
                         ['retry_read', 'retry_read', 'skipped_gender'])
        r.press.assert_not_called()
        r.press_entry.assert_not_called()
        r.wait_screen.assert_not_called()
        r.clipboard.paste.assert_not_called()
        r.rename.assert_not_called()

    def test_wrong_name_cp_or_hp_is_fatal_before_next_detection(self):
        for changed in (detail(name='Numel2'), detail(cp='CP425'), detail(hp='64/65 HP')):
            with self.subTest(changed=changed.entries):
                original = detail()
                r = runner(original)
                r.snapshot.side_effect = [changed]
                with patch('rename.detect_gender', side_effect=GenderError('animated')) as detect:
                    with self.assertRaisesRegex(StopRun, 'identity changed'):
                        r.process_one(original)
                self.assertEqual(detect.call_count, 1)
                self.assertEqual(r.counter['skipped'], 0)
                r.press.assert_not_called()

    def test_unreadable_fresh_detail_is_fatal(self):
        original = detail()
        r = runner(original)
        r.snapshot.side_effect = [Screen(None, [])]
        with patch('rename.detect_gender', side_effect=GenderError('animated')) as detect:
            with self.assertRaises(StopRun):
                r.process_one(original)
        self.assertEqual(detect.call_count, 1)
        self.assertEqual(r.counter['skipped'], 0)
        r.press.assert_not_called()

    def test_capture_and_nonrecognition_errors_remain_fatal(self):
        for error in (StopRun('STOP file detected'), ReadError('OCR failed'),
                      ForegroundInterrupted('restored'), OSError('disconnected')):
            with self.subTest(error=error):
                original = detail()
                r = runner(original)
                r.snapshot.side_effect = error
                with patch('rename.detect_gender', side_effect=GenderError('animated')):
                    with self.assertRaises(type(error)) as raised:
                        r.process_one(original)
                self.assertIs(raised.exception, error)
                self.assertEqual(r.counter['skipped'], 0)
                r.press.assert_not_called()
        original = detail()
        r = runner(original)
        with patch('rename.detect_gender', side_effect=ValueError('programming error')):
            with self.assertRaisesRegex(ValueError, 'programming error'):
                r.process_one(original)
        r.snapshot.assert_not_called()
        self.assertEqual(r.counter['skipped'], 0)

    def test_skip_boundary_revalidates_final_identity(self):
        original = detail()
        r = runner(original)
        r.read_appraisal = Mock(side_effect=GenderUnavailable('unreadable', detail(cp='CP425')))
        with self.assertRaisesRegex(StopRun, 'identity changed'):
            r.process_one(original)
        self.assertEqual(r.counter['skipped'], 0)
        r.press.assert_not_called()

    def test_gender_skip_terminal_event(self):
        text = format_event(dict(status='skipped_gender', name='Numel', clock='11:17:33'))
        self.assertIn('SKIP', text)
        self.assertIn('Numel · gender unreadable after 3 reads · skipped', text)


if __name__ == '__main__':
    unittest.main()
