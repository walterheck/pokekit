"""End-to-end decisions on synthetic Pixel observations, without a phone."""
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch

from PIL import Image, ImageDraw

from rename import (AppraisalIdentityMismatch, AppraisalUnavailable, ForegroundInterrupted,
                    ManualRecovery, Runner, Screen, ScreenTimeout, StopRun, appraisal_species)
from tests.test_appraisal_button import button


def word(text, x, y, confidence=1, height=50):
    return {'text': text, 'confidence': confidence,
            'bbox': dict(x=x, y=y, width=120, height=height)}


def card(name='Sudowoodo', cp='CP881'):
    return Screen(None, [word(name, 390, 962), word(cp, 400, 140), word('96/96HP', 475, 1095),
                         word('69.08kg', 155, 1255), word('1.47m', 770, 1255),
                         word('POWER UP', 500, 1750)])


def panel(y=1645, cp='CP881', *, values=(10, 10, 14)):
    image = Image.new('RGB', (1080, 2404), 'white')
    draw = ImageDraw.Draw(image)
    rows = card(cp=cp).entries[:3] + [word('This Sudowoodo was caught on', 75, y + 370)]
    for i, (label, value) in enumerate(zip(('Attack', 'Defense', 'HP'), values)):
        top = y + i * 100
        rows.append(word(label, 126, top, height=32))
        for j in range(3):
            x = 126 + j * 128
            draw.rectangle((x, top + 50, x + 122, top + 62), fill=(226, 226, 224))
            fill = round(123 * max(0, min(5, value - j * 5)) / 5)
            if fill:
                draw.rectangle((x, top + 50, x + fill - 1, top + 62), fill=(242, 166, 74))
    return Screen(image, rows)


def runner(frames):
    r = object.__new__(Runner)
    r.args = SimpleNamespace(continuous=True, apply=True, limit=2, serial='fake')
    r.counter = dict(visited=0, renamed=0, skipped=0, previewed=0)
    r.current, r.run_dir = card(), 'unused'
    r.snapshot = Mock(side_effect=frames)
    r.clipboard, r.event, r.press, r.press_entry = Mock(), Mock(), Mock(), Mock()
    r.read_gender = Mock(return_value='♂')
    r.rename = Mock()
    r.sleep = Mock()
    return r


MENU = Screen(None, [word('APPRAISE', 350, 1690)])
PARTIAL = Screen(None, [word('Defense', 126, 1745), word('HP', 126, 1845)])
UNKNOWN = Screen(None, [])


class AdaptiveTests(unittest.TestCase):
    def test_medal_waits_through_greeting_and_checks_both_panels(self):
        greeting = Screen(None, [word('Let us check out your Pokémon', 100, 2100)])
        r = runner([greeting, UNKNOWN, panel(), panel()])
        r.current.image = button()
        r.process_one(r.current)
        self.assertEqual([c.args for c in r.press.call_args_list], [(931, 2033), (540, 2250)])
        r.press_entry.assert_not_called()
        r.rename.assert_called_once()
        self.assertEqual(r.snapshot.call_count, 4)
        self.assertEqual(r.event.call_args.kwargs['appraisal_route'], 'medal')

    def test_ignored_medal_switches_to_menu_only_from_the_same_card(self):
        r = runner([card()] * 8 + [MENU, panel(), panel()])
        r.current.image = button()
        r.process_one(r.current)
        self.assertEqual([c.args for c in r.press.call_args_list], [(931, 2033), (930, 2260)])
        r.press_entry.assert_called_once_with(MENU.find('APPRAISE'))
        r.rename.assert_called_once()
        self.assertEqual(r.event.call_args.kwargs['appraisal_route'], 'menu_fallback')

    def test_failed_medal_never_sends_more_input_on_ambiguous_or_different_page(self):
        no_action = Screen(None, card().entries[:-1])
        for frame, error in [(UNKNOWN, ManualRecovery), (MENU, ManualRecovery),
                             (no_action, ManualRecovery), (card(cp='CP880'), StopRun),
                             (card('Pikachu'), StopRun)]:
            with self.subTest(frame=frame):
                r = runner([frame] * 8)
                r.current.image = button()
                with self.assertRaises(error) as failure:
                    r.process_one(r.current)
                self.assertIs(type(failure.exception), error)
                r.press.assert_called_once_with(931, 2033)
                r.press_entry.assert_not_called()
                r.rename.assert_not_called()

    def test_medal_foreground_failure_stops_immediately(self):
        r = runner([ForegroundInterrupted('interrupted')])
        r.current.image = button()
        with self.assertRaises(ForegroundInterrupted):
            r.process_one(r.current)
        r.press.assert_called_once_with(931, 2033)
        r.press_entry.assert_not_called()
        r.rename.assert_not_called()

    def test_medal_only_on_the_verified_card_used_for_gender(self):
        for variant in (card(cp='CP880'), card('Pikachu'),
                        Screen(None, card().entries + MENU.entries)):
            variant.image = button()
            r = runner([])
            r.current = variant
            del r.read_gender  # Exercise the real pre-input identity check.
            with self.subTest(frame=variant), self.assertRaises(StopRun):
                r.process_one(card())
            r.press.assert_not_called()
            r.press_entry.assert_not_called()
            r.rename.assert_not_called()

    def test_weak_name_is_only_a_post_save_target_on_a_fully_anchored_card(self):
        detail = card()
        name = detail.entries[0]
        name['confidence'] = .40
        name['bbox']['x'] = 480
        with self.assertRaises(StopRun):
            detail.detail()
        self.assertEqual(detail.detail(editor_target=True)[1], card().detail()[1])
        for rows in (detail.entries[:-1], detail.entries[:3] + detail.entries[4:],
                     detail.entries + [name], detail.entries + MENU.entries,
                     detail.entries[1:]):
            with self.subTest(rows=rows), self.assertRaises(StopRun):
                Screen(None, rows).detail(editor_target=True)
        name['bbox']['x'] = 190
        with self.assertRaises(StopRun):
            detail.detail(editor_target=True)

    def test_mobile_column_recovers_catch_above_old_cutoff_and_checks_two_frames(self):
        for y in (1550, 1645, 1703, 1760, 1820):
            with self.subTest(y=y):
                first, second = panel(y), panel(y + 1)
                self.assertTrue(first.panel().complete)
                self.assertEqual(appraisal_species(first), 'Sudowoodo')
                with self.assertRaises(StopRun):
                    first.detail()
                with self.assertRaises(StopRun):
                    first.navigation_detail()
                r = runner([MENU, first, second])
                r.process_one(r.current)
                r.rename.assert_called_once_with('Sudowoodo', 'Sudowoodo♂76', card().detail()[1])
                self.assertEqual(r.snapshot.call_count, 3)

    def test_partial_or_ambiguous_evidence_is_never_actionable(self):
        rows = panel().entries[4:]
        for labels in ([rows[0]], rows + rows[:1], rows + [word('OK', 300, 1600)],
                       rows + [word('APPRAISE', 300, 1600)],
                       [rows[0], word('Defense', 126, 1720), rows[2]],
                       [rows[0], word('Defense', 166, 1745), rows[2]],
                       [rows[0], rows[1], word('HP', 125, 1845, confidence=.89)],
                       [rows[0], word('Defense', 126, 1545)]):
            s = Screen(None, card().entries + labels)
            with self.subTest(labels=labels):
                self.assertFalse(s.panel().can_close)
                for read in (s.detail, s.navigation_detail, lambda: s.detail(appraisal=True)):
                    with self.assertRaises(StopRun):
                        read()

    def test_greeting_then_empty_transition_then_final_panel_never_reopens_menu(self):
        greeting = Screen(None, [word('Let us check out your Pokémon', 100, 2100)])
        r = runner([MENU, greeting, UNKNOWN, panel(), panel()])
        r.process_one(r.current)
        self.assertEqual([c.args for c in r.press.call_args_list], [(930, 2260), (540, 2250)])
        r.press_entry.assert_called_once()
        r.rename.assert_called_once()

    def test_incomplete_labels_switch_to_focused_reads_both_frames(self):
        r = runner([MENU, PARTIAL, panel(), panel()])
        r.process_one(r.current)
        self.assertTrue(all(c.kwargs.get('focused') for c in r.snapshot.call_args_list[-2:]))
        self.assertEqual(r.event.call_args_list[0].kwargs['labels'][0]['y'], 1745)
        r.rename.assert_called_once()

    def test_missing_all_anchors_triggers_crop_while_waiting_for_panel(self):
        r = runner([MENU, UNKNOWN, panel(), panel()])
        r.process_one(r.current)
        self.assertTrue(r.snapshot.call_args_list[2].kwargs.get('focused'))
        r.press.assert_called_once()
        r.press_entry.assert_called_once()
        r.rename.assert_called_once()

    def test_repeated_layout_failure_releases_no_input_on_unknown_panel(self):
        r = runner([MENU] + [PARTIAL] * 3)
        with self.assertRaises(ManualRecovery):
            r.process_one(r.current)
        self.assertEqual(r.snapshot.call_count, 4)
        self.assertEqual(r.event.call_count, 2)
        r.press.assert_called_once_with(930, 2260)
        r.rename.assert_not_called()
        r.clipboard.paste.assert_not_called()

    def test_identity_conflict_followed_by_missing_labels_must_stop(self):
        r = runner([MENU, panel(cp='CP880'), PARTIAL, PARTIAL, PARTIAL])
        with self.assertRaises(AppraisalIdentityMismatch):
            r.process_one(r.current)
        r.rename.assert_not_called()
        r.press.assert_called_once()

    def test_uncertain_cp_can_only_skip_after_verified_dismissal(self):
        bad = panel(cp='C 881')
        bad.entries[1]['confidence'] = .3
        r = runner([MENU, bad, bad, bad, card()])
        with patch('rename.APPRAISAL_MAX_READS', 3):
            result = r.process_one(r.current)
        self.assertEqual(result.detail(), card().detail())
        self.assertEqual(r.counter['skipped'], 1)
        self.assertEqual(r.press.call_args.args, (350, 2250))
        r.rename.assert_not_called()

    def test_identical_unreadable_counters_are_bounded_but_animations_can_recover(self):
        fixed = panel(cp='C 881')
        r = runner([MENU] + [fixed] * 8 + [card()])
        r.process_one(r.current)
        self.assertEqual(r.snapshot.call_count, 10)
        self.assertEqual(r.counter['skipped'], 1)
        r.rename.assert_not_called()
        changed = panel(cp='C 881')
        changed.image.putpixel((510, 135), (0, 0, 0))
        r = runner([MENU] + [fixed, changed] * 5 + [panel(), panel()])
        r.process_one(r.current)
        self.assertEqual(r.snapshot.call_count, 13)
        r.rename.assert_called_once()

    def test_unrecognized_swipe_target_pauses_without_repeating_swipe_or_visit(self):
        a, b = card('First custom'), card('Second custom', 'CP200')
        r = runner([a] * 3 + [UNKNOWN] * 3 + [a] * 2 + [b] * 3)
        r.foreground = Mock()
        first, second = MagicMock(), MagicMock()
        with patch('rename.ScrcpyClipboard', side_effect=[first, second]):
            r.run()
        self.assertEqual(r.counter, dict(visited=2, skipped=2, renamed=0, previewed=0))
        self.assertEqual([c.args[0] for c in r.event.call_args_list].count('paused'), 1)
        first.swipe.assert_called_once()
        first.close.assert_called_once()
        second.swipe.assert_not_called()
        second.close.assert_called_once()

    def test_recovery_rechecks_plain_action_after_control_opens(self):
        a, b = card(), card('First custom', 'CP200')
        no_action = Screen(None, b.entries[:-1])
        r = runner([a] * 3 + [b, b, no_action])
        r.read_appraisal = Mock(side_effect=AppraisalUnavailable('Unreadable', PARTIAL))
        with patch('rename.ScrcpyClipboard') as control, self.assertRaisesRegex(StopRun, 'plain detail'):
            r.run()
        self.assertEqual(r.counter['visited'], 1)
        self.assertEqual(control.return_value.close.call_count, 2)
        r.press.assert_not_called()

    def test_manual_recovery_closes_control_and_requires_fresh_distinct_plain_page(self):
        original, fresh = card(), card('Already named', 'CP200')
        weak = card('Different', 'bad')
        no_action = Screen(None, fresh.entries[:-1])
        sequence = [original] * 3 + [UNKNOWN, PARTIAL] + [original] * 2 + [weak] * 3
        sequence += [no_action] * 2 + [fresh, UNKNOWN, fresh, fresh, fresh]
        r = runner(sequence)
        first, second = MagicMock(), MagicMock()
        r.clipboard = None
        r.read_appraisal = Mock(side_effect=AppraisalUnavailable('Unreadable', PARTIAL))
        r.advance = Mock()
        observations = []
        def check(status, **fields):
            if status == 'paused':
                observations.append((r.clipboard, first.close.call_count))
        r.event.side_effect = check
        with patch('rename.ScrcpyClipboard', side_effect=[first, second]):
            r.run()
        self.assertEqual(observations, [(None, 1)])
        self.assertEqual(r.snapshot.call_count, len(sequence))
        self.assertEqual(r.counter, dict(visited=2, skipped=2, renamed=0, previewed=0))
        self.assertFalse(r.paused)
        for control in (first, second):
            control.tap.assert_not_called()
            control.swipe.assert_not_called()
            control.paste.assert_not_called()
            control.close.assert_called_once()
        r.rename.assert_not_called()
        r.advance.assert_not_called()

    def test_manual_recovery_limit_and_noncontinuous_mode(self):
        for continuous in (True, False):
            r = runner([card()] * 3)
            r.args.continuous, r.args.limit = continuous, 1
            r.read_appraisal = Mock(side_effect=ScreenTimeout('appraisal', UNKNOWN))
            with patch('rename.ScrcpyClipboard') as control:
                if continuous:
                    r.run()
                    self.assertEqual(r.counter['skipped'], 1)
                else:
                    with self.assertRaises(ManualRecovery):
                        r.run()
                control.return_value.close.assert_called_once()
                self.assertNotIn('paused', [c.args[0] for c in r.event.call_args_list])
            r.rename.assert_not_called()

    def test_no_recovery_when_editor_transition_times_out(self):
        r = runner([card()] * 3 + [MENU, panel(), panel()])
        r.rename.side_effect = ScreenTimeout('nickname confirmation', UNKNOWN)
        with patch('rename.ScrcpyClipboard') as control, self.assertRaises(ScreenTimeout):
            r.run()
        control.return_value.close.assert_called_once()
        self.assertFalse(r.paused)
        self.assertEqual(r.counter['skipped'], 0)
        r.rename.assert_called_once()

    def test_paused_focus_loss_never_launches_the_app(self):
        r = runner([])
        r.paused = True
        r.adb = Mock(return_value=b'topResumedActivity=other/.Top')
        with self.assertRaises(ForegroundInterrupted):
            r.foreground()
        r.adb.assert_called_once_with('shell', 'dumpsys', 'activity', 'activities')


if __name__ == '__main__':
    unittest.main()
