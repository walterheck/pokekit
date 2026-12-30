"""Navigation skips recognition failures without weakening rename verification."""
from types import SimpleNamespace
import subprocess
import unittest
from unittest.mock import Mock, patch

from rename import (BatchLimitReached, DetailUnavailable, EndOfCollection,
                    ForegroundInterrupted, ReadError, Runner, Screen, StopRun)


def entry(text, x, y, height=50):
    return {'text': text, 'confidence': .99,
            'bbox': dict(x=x, y=y, width=180, height=height)}


def card(name='Custom name', cp='CP424', extra=()):
    rows = [entry(name, 350, 960), entry('65/65 HP', 400, 1100),
            entry('0.27m', 750, 1250), entry('3.1kg', 150, 1250),
            entry('POWER UP', 500, 1700)]
    if cp:
        rows.append(entry(cp, 400, 150))
    return Screen(None, rows + list(extra))


def runner(frames=(), *, continuous=False, limit=None):
    result = object.__new__(Runner)
    result.args = SimpleNamespace(continuous=continuous, apply=True, limit=limit, serial='test')
    result.run_dir = 'test-run'
    result.counter = dict(visited=0, renamed=0, skipped=0, previewed=0)
    result.event = Mock()
    result.snapshot = Mock(side_effect=frames)
    result.foreground = Mock()
    result.clipboard = Mock()
    result.current = None
    return result


class UnreadableSkipTests(unittest.TestCase):
    def test_three_observations_then_dedicated_failure(self):
        bad = card(cp=None)
        r = runner([bad] * 3)
        with self.assertRaises(DetailUnavailable) as raised:
            r.wait_detail()
        self.assertIs(raised.exception.screen, bad)
        self.assertEqual(r.snapshot.call_count, 3)
        self.assertEqual(len(r.event.call_args_list), 2)

    def test_expected_identity_failure_never_becomes_skippable(self):
        r = runner([card(cp=None)] * 3)
        with self.assertRaises(StopRun) as raised:
            r.wait_detail(expected_identity=('CP424', '65/65HP', ()))
        self.assertNotIsInstance(raised.exception, DetailUnavailable)
        r.clipboard.swipe.assert_not_called()

    def test_navigation_only_card_never_becomes_rename_eligible(self):
        bad = card(cp=None)
        self.assertEqual(bad.navigation_detail()[0]['text'], 'Custom name')
        with self.assertRaises(StopRun):
            bad.detail()

    def test_custom_attack_or_defense_name_is_not_an_overlay(self):
        for name in ('Attack', 'Defense'):
            with self.subTest(name=name):
                self.assertEqual(card(name, cp=None).navigation_detail()[0]['text'], name)

    def test_map_dialog_appraisal_and_low_confidence_are_not_swipable(self):
        cases = [Screen(None, []), card(cp=None, extra=[entry('APPRAISE', 200, 1600)]),
                 card(cp=None, extra=[entry('Set Nickname', 200, 1500)]),
                 card(cp=None, extra=[entry('Attack', 200, 1800)]),
                 card(cp=None, extra=[entry('check out your Pokémon', 100, 2100)])]
        uncertain = card(cp=None)
        uncertain.entries[0]['confidence'] = .5
        cases.append(uncertain)
        for bad in cases:
            with self.subTest(entries=bad.entries):
                r = runner([bad] * 3)
                with patch('rename.ScrcpyClipboard') as control, self.assertRaises(StopRun):
                    r.run()
                control.assert_not_called()
                self.assertEqual(r.counter['visited'], 0)

    def test_next_unreadable_is_skipped_and_next_readable_returned(self):
        first, bad, good = card('First custom'), card('Unreadable custom', cp=None), card('Next custom')
        r = runner([bad, bad, bad, good])
        self.assertIs(r.advance(first), good)
        self.assertEqual(r.snapshot.call_count, 4)
        self.assertEqual(r.counter['visited'], 1)
        self.assertEqual(r.counter['skipped'], 1)
        self.assertEqual(r.clipboard.swipe.call_count, 2)
        self.assertEqual([c.args[0] for c in r.event.call_args_list].count('skipped_unreadable'), 1)

    def test_already_processed_card_becomes_unreadable_without_double_counting(self):
        first, bad = card('Same custom'), card('Same custom', cp=None)
        r = runner([bad] * 6)
        with self.assertRaises(EndOfCollection):
            r.advance(first)
        self.assertEqual(r.counter['visited'], 0)
        r.clipboard.swipe.assert_called_once()

    def test_ignored_swipe_after_skip_settles_then_finishes(self):
        first, bad = card('First custom'), card('Bad custom', cp=None)
        r = runner([bad] * 9)
        with self.assertRaises(EndOfCollection):
            r.advance(first)
        self.assertEqual(r.counter['visited'], 1)
        self.assertEqual(r.clipboard.swipe.call_count, 2)

    def test_skip_at_limit_does_not_send_extra_swipe(self):
        first, bad = card('First custom'), card('Bad custom', cp=None)
        r = runner([bad] * 3, limit=2)
        r.counter['visited'] = 1
        with self.assertRaises(BatchLimitReached):
            r.advance(first)
        self.assertEqual(r.counter['visited'], 2)
        self.assertEqual(r.counter['skipped'], 1)
        r.clipboard.swipe.assert_called_once()

    def test_default_and_continuous_startup_skip_then_process_next_with_limit(self):
        for continuous in (False, True):
            bad, good = card('Bad custom', cp=None), card('Next custom')
            # Three recognition observations, one control-setup revalidation,
            # then one successful observation following the skip swipe.
            r = runner([bad] * 4 + [good], continuous=continuous, limit=2)
            with self.subTest(continuous=continuous), patch('rename.time.sleep'), patch('rename.ScrcpyClipboard') as control:
                r.run()
            self.assertEqual(r.counter['visited'], 2)
            self.assertEqual(r.counter['skipped'], 2)
            control.return_value.swipe.assert_called_once()
            control.return_value.close.assert_called_once()
            self.assertIsNone(r.clipboard)

    def test_active_default_and_continuous_skip_then_process_next(self):
        for continuous in (False, True):
            first, bad, good = card('First custom'), card('Bad custom', cp=None), card('Next custom')
            start = [first] * (3 if continuous else 1)
            r = runner(start + [bad] * 3 + [good], continuous=continuous, limit=3)
            with self.subTest(continuous=continuous), patch('rename.time.sleep'), patch('rename.ScrcpyClipboard') as control:
                r.run()
            self.assertEqual(r.counter['visited'], 3)
            self.assertEqual(r.counter['skipped'], 3)
            self.assertEqual(control.return_value.swipe.call_count, 2)
            self.assertEqual([c.args[0] for c in r.event.call_args_list].count('skipped_unreadable'), 1)

    def test_continuous_ignored_unreadable_card_returns_to_idle_without_recount(self):
        bad = card(cp=None)
        r = runner([bad] * 13 + [StopRun('STOP file detected')], continuous=True)
        with patch('rename.time.sleep'), patch('rename.ScrcpyClipboard') as control:
            with self.assertRaisesRegex(StopRun, 'STOP'):
                r.run()
        self.assertEqual(r.counter['visited'], 1)
        self.assertEqual(r.counter['skipped'], 1)
        control.assert_called_once()
        control.return_value.swipe.assert_called_once()
        self.assertIsNone(r.clipboard)

    def test_continuous_idle_unsafe_screens_never_open_control(self):
        r = runner([Screen(None, []), card(cp=None, extra=[entry('Attack', 200, 1800)]),
                    StopRun('STOP file detected')], continuous=True)
        with patch('rename.time.sleep'), patch('rename.ScrcpyClipboard') as control:
            with self.assertRaisesRegex(StopRun, 'STOP'):
                r.run()
        control.assert_not_called()

    def test_snapshot_and_foreground_errors_remain_fatal(self):
        failures = [StopRun('STOP file detected'), ReadError('OCR failed'),
                    ForegroundInterrupted('app restored'), OSError('device disconnected'),
                    subprocess.TimeoutExpired('adb', 15)]
        for error in failures:
            r = runner([error])
            with self.subTest(error=error), self.assertRaises(type(error)):
                r.advance(card())
            self.assertEqual(r.counter['visited'], 0)
            r.clipboard.swipe.assert_called_once()

    def test_startup_change_during_control_setup_stops_before_swiping(self):
        bad, different = card('Bad custom', cp=None), card('Different custom', cp=None)
        r = runner([bad] * 3 + [different])
        with patch('rename.ScrcpyClipboard') as control:
            with self.assertRaisesRegex(StopRun, 'changed'):
                r.run()
        control.return_value.swipe.assert_not_called()
        self.assertEqual(r.counter['visited'], 0)


if __name__ == '__main__':
    unittest.main()
