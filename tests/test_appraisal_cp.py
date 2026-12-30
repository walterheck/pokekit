"""Synthetic coverage for CP temporarily hidden by appraisal animation."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from rename import (AppraisalUnavailable, ForegroundInterrupted, ReadError,
                    Runner, Screen, StopRun)


IDENTITY = ('CP699', '75/75HP', ('1.93kg', '0.27m'))


def entry(text, x, y, confidence=1, height=60):
    return {'text': text, 'confidence': confidence,
            'bbox': {'x': x, 'y': y, 'width': 150, 'height': height}}


def frame(cp=None, *, name='Glimmet', hp='75/75HP', extra=()):
    rows = [entry(name, 400, 960), entry(hp, 400, 1095),
            entry('Attack', 100, 1760), entry('Defense', 100, 1860),
            entry('This Glimmet was caught on', 75, 2170)]
    if cp is not None:
        rows.append(entry(cp, 468, 133, height=70))
    return Screen(None, rows + list(extra))


def runner_for(frames):
    runner = object.__new__(Runner)
    runner.current = Screen(None, [entry('CP699', 468, 133),
                                  entry('Glimmet', 400, 960),
                                  entry('75/75HP', 400, 1095),
                                  entry('1.93kg', 150, 1250),
                                  entry('0.27m', 750, 1250)])
    runner.press = Mock()
    runner.press_entry = Mock()
    runner.event = Mock()
    runner.clipboard = Mock()
    menu = Screen(None, [entry('APPRAISE', 100, 1500)])
    runner.snapshot = Mock(side_effect=[menu, *frames])
    return runner


def measure(runner, readings=None):
    with patch('rename.detect_gender', return_value=None), patch(
            'rename.parse_appraisal', side_effect=readings,
            return_value=SimpleNamespace(ivs=(12, 14, 12))):
        return runner.read_appraisal({'text': 'Glimmet', 'bbox': {}}, IDENTITY)


class AppraisalCPTests(unittest.TestCase):
    def test_exhausted_recognition_carries_last_frame_for_safe_dismissal(self):
        bad = frame('CP699')
        bad.entries[0]['confidence'] = .3
        runner = runner_for([bad] * 16)
        with self.assertRaises(AppraisalUnavailable) as raised:
            measure(runner)
        self.assertIs(raised.exception.screen, bad)
        runner.clipboard.paste.assert_not_called()

    def test_observed_wrong_identity_cannot_become_a_skippable_timeout(self):
        runner = runner_for([frame('CP698')] + [frame()] * 15)
        with self.assertRaises(StopRun) as raised:
            measure(runner)
        self.assertNotIsInstance(raised.exception, AppraisalUnavailable)

    def test_numeric_wrong_cp_cannot_become_a_skippable_timeout(self):
        runner = runner_for([frame('698')] * 16)
        with self.assertRaises(StopRun) as raised:
            measure(runner)
        self.assertNotIsInstance(raised.exception, AppraisalUnavailable)
        runner.clipboard.paste.assert_not_called()

    def test_missing_or_uncertain_cp_is_never_accepted_as_identity(self):
        candidates = [[], [entry('CP699', 468, 133, confidence=.5)],
                      [entry('CP699', 468, 133), entry('CP699', 470, 140)],
                      [entry('699', 468, 133, confidence=.5)],
                      [entry('698', 468, 133)],
                      [entry('699', 468, 133), entry('698', 470, 140)]]
        for rows in candidates:
            with self.subTest(rows=rows), self.assertRaises(StopRun):
                frame(extra=rows).detail(appraisal=True, expected_cp='CP699')
        screen = frame()
        with self.assertRaises(StopRun):
            screen.detail(appraisal=True)
        plain = Screen(None, [e for e in screen.entries if e['bbox']['y'] < 1700])
        with self.assertRaises(StopRun):
            plain.detail(expected_cp='CP699')

    def test_animation_recovers_after_more_than_four_failed_observations(self):
        runner = runner_for([frame()] * 6 + [frame('CP699'), frame('CP699')])
        reading, gender, species = measure(runner)
        self.assertEqual(reading.ivs, (12, 14, 12))
        self.assertEqual(species, 'Glimmet')
        self.assertIsNone(gender)
        self.assertEqual(runner.snapshot.call_count, 9)
        retry_delays = [c.args[0] for c in runner.snapshot.call_args_list[2:-1]]
        self.assertGreater(len(set(retry_delays)), 1)
        self.assertEqual(runner.event.call_count, 6)
        runner.press.assert_called_once()
        runner.press_entry.assert_called_once()
        runner.clipboard.paste.assert_not_called()

    def test_name_hp_or_observed_cp_mismatch_remains_bounded_and_never_saves(self):
        from rename import APPRAISAL_MAX_READS
        for bad in (frame(name='Pikachu', cp='CP699'), frame(hp='7/75HP', cp='CP699'),
                    frame('CP698'), frame()):
            runner = runner_for([bad] * APPRAISAL_MAX_READS)
            with self.subTest(bad=bad), self.assertRaises(StopRun):
                measure(runner)
            self.assertEqual(runner.snapshot.call_count, APPRAISAL_MAX_READS + 1)
            runner.clipboard.paste.assert_not_called()
            runner.press.assert_called_once()
            runner.press_entry.assert_called_once()

    def test_two_new_agreeing_frames_are_required_after_failed_pair(self):
        # First pair disagrees; recovery must parse a new pair instead of
        # combining one old reading with a subsequent matching observation.
        runner = runner_for([frame('CP699')] * 4)
        readings = [SimpleNamespace(ivs=ivs) for ivs in
                    [(11, 14, 12), (12, 14, 12), (12, 14, 12), (12, 14, 12)]]
        reading, _, _ = measure(runner, readings)
        self.assertEqual(reading.ivs, (12, 14, 12))
        self.assertEqual(runner.snapshot.call_count, 5)
        runner.press.assert_called_once()
        runner.press_entry.assert_called_once()
        runner.clipboard.paste.assert_not_called()

    def test_expired_observation_window_does_not_capture_another_frame(self):
        runner = runner_for([])
        runner.wait_screen = Mock(side_effect=[
            Screen(None, [entry('APPRAISE', 100, 1500)]), frame()])
        with patch('rename.time.monotonic', side_effect=[0, 31, 31]), self.assertRaises(StopRun):
            measure(runner)
        runner.snapshot.assert_not_called()
        runner.clipboard.paste.assert_not_called()

    def test_expiry_during_observation_cannot_return_a_late_success(self):
        runner = runner_for([])
        runner.wait_screen = Mock(side_effect=[
            Screen(None, [entry('APPRAISE', 100, 1500)]), frame('CP699')])
        runner.snapshot = Mock(return_value=frame('CP699'))
        with patch('rename.time.monotonic', side_effect=[0, 0, 31, 31]), self.assertRaises(StopRun):
            measure(runner)
        runner.snapshot.assert_called_once_with(.35)
        runner.clipboard.paste.assert_not_called()

    def test_read_stop_and_foreground_errors_do_not_retry_the_appraisal(self):
        for error in (StopRun('STOP file detected'), ForegroundInterrupted('restored'),
                      ReadError('capture failed')):
            runner = runner_for([frame('CP699'), error])
            with self.subTest(error=error), self.assertRaises(type(error)):
                measure(runner)
            self.assertEqual(runner.snapshot.call_count, 3)
            runner.event.assert_not_called()
            runner.press.assert_called_once()
            runner.press_entry.assert_called_once()
            runner.clipboard.paste.assert_not_called()

    def test_recovered_appraisal_cannot_bypass_full_identity_check_before_paste(self):
        runner = runner_for([frame()] * 5 + [frame('CP699'), frame('CP699')])
        measure(runner)
        changed = Screen(None, [entry('CP700', 468, 133), entry('Glimmet', 400, 960),
                                entry('75/75HP', 400, 1095), entry('1.93kg', 100, 1250),
                                entry('0.27m', 700, 1250)])
        runner.snapshot = Mock(return_value=changed)
        runner.press.reset_mock()
        runner.press_entry.reset_mock()
        runner.editor = Mock()
        with self.assertRaisesRegex(StopRun, 'did not settle'):
            runner.rename('Glimmet', 'Glimmet84', IDENTITY)
        runner.press.assert_called_once_with(350, 2250)
        runner.press_entry.assert_not_called()
        runner.editor.assert_not_called()
        runner.clipboard.paste.assert_not_called()
        self.assertEqual(runner.snapshot.call_count, 3)


if __name__ == '__main__':
    unittest.main()
