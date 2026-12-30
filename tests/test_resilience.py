from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from rename import APPRAISAL_MAX_READS, ForegroundInterrupted, ReadError, Runner, Screen, StopRun


IDENTITY = ('CP376', '77/77HP', ('1.53kg', '0.28m'))
NAME = {'text': 'Tandemaus', 'bbox': {}}


def appraisal(identity=IDENTITY, name='Tandemaus'):
    screen = Mock()
    screen.entries = [{'text': 'This Tandemaus was caught on', 'confidence': 1, 'bbox': {'y': 2173, 'x': 73}}]
    screen.detail.return_value = ({'text': name, 'bbox': {}}, identity)
    screen.has.side_effect = lambda text: text == 'Attack'
    return screen


def runner_for_appraisal(frames):
    runner = object.__new__(Runner)
    runner.current = appraisal()
    runner.press = Mock()
    runner.press_entry = Mock()
    runner.event = Mock()
    runner.clipboard = Mock()
    menu = Mock()
    menu.has.return_value = True
    runner.snapshot = Mock(side_effect=[menu, *frames])
    return runner


class ResilienceTests(unittest.TestCase):
    def test_two_appraisal_frames_accept_trainer_obscured_dimensions(self):
        def entry(text, x, y):
            return {'text': text, 'confidence': 1,
                    'bbox': {'x': x, 'y': y, 'width': 150, 'height': 50}}
        screen = Screen(None, [entry('CP376', 400, 140), entry('Tandemaus', 350, 970),
                               entry('77/77HP', 450, 1095), entry('1.53kg', 150, 1250),
                               entry('0 28m', 780, 1250), entry('Attack', 125, 1760),
                               entry('Defense', 125, 1860),
                               entry('This Tandemaus was caught on', 75, 2170)])
        runner = runner_for_appraisal([screen, screen])
        with patch('rename.detect_gender', return_value=None), patch('rename.parse_appraisal',
                return_value=SimpleNamespace(ivs=(12, 14, 12))) as parse:
            reading, gender, species = runner.read_appraisal(NAME, IDENTITY)
        self.assertEqual(reading.ivs, (12, 14, 12))
        self.assertEqual(species, 'Tandemaus')
        self.assertIsNone(gender)
        self.assertEqual(parse.call_count, 2)
        runner.event.assert_not_called()
        runner.clipboard.paste.assert_not_called()

    def test_greeting_split_across_ocr_lines_reaches_appraisal(self):
        greeting = Mock()
        greeting.has.return_value = False
        greeting.entries = [{'text': text, 'bbox': {'x': 73, 'y': y}}
                            for text, y in [('Let us check', 2100), ('out your Pokémon', 2150)]]
        good = appraisal()
        runner = runner_for_appraisal([greeting, good, good])
        with patch('rename.detect_gender'), patch('rename.parse_appraisal',
                return_value=SimpleNamespace(ivs=(15, 14, 12))):
            reading, _, species = runner.read_appraisal(NAME, IDENTITY)
        self.assertEqual(species, 'Tandemaus')
        self.assertEqual(reading.ivs, (15, 14, 12))
        self.assertEqual(runner.press.call_args_list[-1].args, (540, 2250))
        self.assertEqual(runner.press.call_count, 2)

    def test_dropped_hp_digit_retries_observations_without_reopening_appraisal(self):
        wrong = appraisal(('CP376', '7/77HP', ()))
        good = appraisal()
        runner = runner_for_appraisal([wrong, good, good])
        with patch('rename.detect_gender', return_value=None), patch(
                'rename.parse_appraisal', return_value=SimpleNamespace(ivs=(15, 14, 12))):
            result, gender, species = runner.read_appraisal(NAME, IDENTITY)
        self.assertEqual(result.ivs, (15, 14, 12))
        self.assertEqual(species, 'Tandemaus')
        self.assertIsNone(gender)
        runner.press.assert_called_once()
        runner.press_entry.assert_called_once()
        runner.clipboard.paste.assert_not_called()
        self.assertEqual(runner.event.call_args.args, ('retry_read',))

    def test_persistent_changed_name_cp_or_hp_stops_without_saving(self):
        for screen in [appraisal(name='Pikachu'), appraisal(('CP377', '77/77HP', ())),
                       appraisal(('CP376', '7/77HP', ()))]:
            runner = runner_for_appraisal([screen] * APPRAISAL_MAX_READS)
            with self.subTest(screen=screen), patch('rename.detect_gender'), patch(
                    'rename.parse_appraisal') as parse, self.assertRaises(StopRun):
                runner.read_appraisal(NAME, IDENTITY)
            parse.assert_not_called()
            runner.clipboard.paste.assert_not_called()
            self.assertEqual(runner.snapshot.call_count, APPRAISAL_MAX_READS + 1)

    def test_second_frame_identity_is_checked_before_accepting_ivs(self):
        good = appraisal()
        wrong = appraisal(('CP377', '77/77HP', ()))
        runner = runner_for_appraisal([good, wrong] * APPRAISAL_MAX_READS)
        with patch('rename.detect_gender'), patch('rename.parse_appraisal',
                return_value=SimpleNamespace(ivs=(15, 14, 12))), self.assertRaisesRegex(
                    StopRun, 'second appraisal frame'):
            runner.read_appraisal(NAME, IDENTITY)
        runner.clipboard.paste.assert_not_called()

    def test_animated_bars_need_two_new_agreeing_frames(self):
        runner = runner_for_appraisal([appraisal()] * 4)
        readings = [SimpleNamespace(ivs=ivs) for ivs in
                    [(14, 14, 12), (15, 14, 12), (15, 14, 12), (15, 14, 12)]]
        with patch('rename.detect_gender'), patch('rename.parse_appraisal', side_effect=readings):
            reading, _, _ = runner.read_appraisal(NAME, IDENTITY)
        self.assertEqual(reading.ivs, (15, 14, 12))
        runner.press.assert_called_once()

    def test_wait_detail_recovers_but_never_accepts_wrong_identity(self):
        runner = object.__new__(Runner)
        runner.event = Mock()
        bad = appraisal(('CP377', '77/77HP', ()))
        good = appraisal()
        runner.snapshot = Mock(return_value=good)
        self.assertIs(runner.wait_detail(screen=bad, expected_identity=IDENTITY), good)
        runner.snapshot = Mock(return_value=bad)
        with self.assertRaisesRegex(StopRun, 'did not settle'):
            runner.wait_detail(expected_identity=IDENTITY)
        self.assertEqual(runner.snapshot.call_count, 3)

    def test_snapshot_retries_read_errors_but_stop_requests_remain_immediate(self):
        runner = object.__new__(Runner)
        runner.event = Mock()
        good = Mock()
        runner._snapshot_once = Mock(side_effect=[ReadError('OCR timeout'), good])
        with patch('rename.time.sleep'):
            self.assertIs(runner.snapshot(), good)
        runner._snapshot_once = Mock(side_effect=StopRun('STOP file detected'))
        with self.assertRaisesRegex(StopRun, 'STOP file'):
            runner.snapshot()
        runner._snapshot_once.assert_called_once()

    def test_appraisal_never_retries_after_foreground_recovery(self):
        runner = runner_for_appraisal([appraisal(), ForegroundInterrupted('app restored')])
        with patch('rename.detect_gender'), patch('rename.parse_appraisal',
                return_value=SimpleNamespace(ivs=(15, 14, 12))), self.assertRaises(ForegroundInterrupted):
            runner.read_appraisal(NAME, IDENTITY)
        self.assertEqual(runner.snapshot.call_count, 3)
        runner.event.assert_not_called()
        runner.clipboard.paste.assert_not_called()


if __name__ == '__main__':
    unittest.main()
