"""Foreground recovery uses synthetic Android output and never contacts a phone."""
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import rename
from rename import PACKAGE, Runner, StopRun


ACTIVE = f'topResumedActivity=ActivityRecord{{abc u0 {PACKAGE}/.MainActivity t1}}'
OTHER = 'topResumedActivity=ActivityRecord{abc u0 com.android.launcher/.Launcher t2}'
DUMP = ('shell', 'dumpsys', 'activity', 'activities')
START = ('shell', 'am', 'start', '--user', 'current', '-a',
         'android.intent.action.MAIN', '-c', 'android.intent.category.LAUNCHER',
         '-f', '0x10000000', '--activity-single-top', PACKAGE)


class ForegroundTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        root_patch = patch('rename.ROOT', self.root)
        root_patch.start()
        self.addCleanup(root_patch.stop)
        self.now = 0
        clock = patch('rename.time.monotonic', side_effect=lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        sleep = patch('rename.time.sleep', side_effect=self.advance)
        sleep.start()
        self.addCleanup(sleep.stop)
        self.runner = object.__new__(Runner)
        self.runner.clipboard = None
        self.runner.event = Mock()
        self.runner.adb = Mock()

    def advance(self, seconds):
        self.now += seconds

    def launches(self):
        return [c for c in self.runner.adb.call_args_list if c.args[:3] == ('shell', 'am', 'start')]

    def test_foreground_detection_uses_exact_component_and_top_priority(self):
        cases = [
            (ACTIVE, True),
            (ACTIVE.replace('topResumedActivity', 'mResumedActivity'), True),
            (ACTIVE.replace(PACKAGE, PACKAGE + '.fake'), False),
            (ACTIVE.replace(PACKAGE, 'other.' + PACKAGE), False),
            (f'mResumedActivity={PACKAGE}/.MainActivity\n{OTHER}', False),
            (f'{ACTIVE}\nmResumedActivity=com.android.launcher/.Launcher', True),
            (f'topResumedActivity=null\nmResumedActivity={PACKAGE}/.MainActivity', False),
            (f'lastPausedActivity={PACKAGE}/.MainActivity', False),
            ('', False),
        ]
        for output, expected in cases:
            with self.subTest(output=output):
                self.assertEqual(rename.pokemon_foreground(output), expected)

    def test_already_foreground_is_noop(self):
        self.runner.adb.return_value = ACTIVE.encode()
        self.runner.foreground()
        self.runner.adb.assert_called_once_with(*DUMP)
        self.runner.event.assert_not_called()

    def test_cold_start_and_background_restore_launch_once_then_observe(self):
        for initial in ('', OTHER):
            with self.subTest(initial=initial):
                self.runner.adb.reset_mock()
                self.runner.event.reset_mock()
                self.runner.adb.side_effect = [initial.encode(), b'Starting: Intent', OTHER.encode(), ACTIVE.encode()]
                self.runner.foreground()
                self.assertEqual(len(self.launches()), 1)
                self.assertEqual(self.launches()[0].args, START)
                for call in self.runner.adb.call_args_list[1:]:
                    self.assertGreater(call.kwargs['timeout'], 0)
                    self.assertLessEqual(call.kwargs['timeout'], 15)
                self.assertEqual([c.args[0] for c in self.runner.event.call_args_list],
                                 ['restoring_app', 'app_restored'])

    def test_successful_launch_without_foreground_confirmation_times_out(self):
        def adb(*args, **kwargs):
            self.advance(2)
            return b'Starting: Intent' if args == START else OTHER.encode()
        self.runner.adb.side_effect = adb
        with self.assertRaises(StopRun):
            self.runner.foreground()
        self.assertEqual(len(self.launches()), 1)
        self.assertLessEqual(self.now, 24)
        self.assertNotIn('app_restored', [c.args[0] for c in self.runner.event.call_args_list])
        self.assertLess(self.runner.adb.call_args_list[-1].kwargs['timeout'], 15)

    def test_adb_failure_stops_without_relaunch(self):
        for error in (subprocess.CalledProcessError(1, ['adb']),
                      subprocess.TimeoutExpired(['adb'], 1)):
            for index in (1, 2):
                with self.subTest(error=type(error).__name__, index=index):
                    self.runner.adb.reset_mock()
                    self.runner.adb.side_effect = [OTHER.encode(), b'Starting: Intent'][:index] + [error]
                    with self.assertRaisesRegex(StopRun, 'Could not'):
                        self.runner.foreground()
                    self.assertLessEqual(len(self.launches()), 1)

    def test_initial_query_failure_preserves_error_without_launch(self):
        self.runner.adb.side_effect = subprocess.TimeoutExpired(['adb'], 15)
        with self.assertRaises(subprocess.TimeoutExpired):
            self.runner.foreground()
        self.assertEqual(self.launches(), [])
        self.runner.event.assert_not_called()

    def test_active_batch_restore_prevents_swipe(self):
        self.runner.clipboard = Mock()
        self.runner.adb.side_effect = [OTHER.encode(), b'Starting: Intent', ACTIVE.encode()]
        screen = Mock()
        screen.detail.return_value = ({'text': 'Pikachu'}, ('CP424', '78/78HP', ()))
        with self.assertRaisesRegex(StopRun, 'Pokémon GO was restored'):
            self.runner.advance(screen)
        self.runner.clipboard.swipe.assert_not_called()
        self.assertEqual(len(self.launches()), 1)

    def test_active_batch_restore_stops_snapshot_before_capture(self):
        self.runner.clipboard = Mock()
        self.runner.adb.side_effect = [OTHER.encode(), b'Starting: Intent', ACTIVE.encode()]
        with self.assertRaisesRegex(StopRun, 'Pokémon GO was restored'):
            self.runner.snapshot()
        self.assertEqual(self.runner.adb.call_count, 3)
        self.assertFalse(any(c.args[0] == 'exec-out' for c in self.runner.adb.call_args_list))
        self.assertEqual(len(self.launches()), 1)

    def test_stop_file_before_check_prevents_adb(self):
        (self.root / 'STOP').touch()
        with self.assertRaisesRegex(StopRun, 'STOP'):
            self.runner.foreground()
        self.runner.adb.assert_not_called()

    def test_stop_file_before_launch_prevents_launch(self):
        self.runner.adb.return_value = OTHER.encode()
        self.runner.event.side_effect = lambda *a, **kw: (self.root / 'STOP').touch()
        with self.assertRaisesRegex(StopRun, 'STOP'):
            self.runner.foreground()
        self.assertEqual(self.launches(), [])

    def test_stop_file_during_launch_prevents_poll(self):
        def adb(*args, **kwargs):
            if args == START:
                (self.root / 'STOP').touch()
                return b'Starting: Intent'
            return OTHER.encode()
        self.runner.adb.side_effect = adb
        with self.assertRaisesRegex(StopRun, 'STOP'):
            self.runner.foreground()
        self.assertEqual(self.runner.adb.call_count, 2)

    def test_active_batch_restores_but_does_not_send_stale_tap(self):
        self.runner.clipboard = Mock()
        self.runner.adb.side_effect = [OTHER.encode(), b'Starting: Intent', ACTIVE.encode()]
        with self.assertRaisesRegex(StopRun, 'Pokémon GO was restored'):
            self.runner.press(100, 200)
        self.runner.clipboard.tap.assert_not_called()
        self.runner.clipboard.swipe.assert_not_called()
        self.runner.clipboard.paste.assert_not_called()
        self.assertEqual(len(self.launches()), 1)

    def test_rename_checks_foreground_before_select_all(self):
        identity = ('CP424', '78/78HP', ())
        detail = Mock()
        detail.detail.return_value = ({'text': 'Pikachu'}, identity)
        self.runner.wait_detail = Mock(return_value=detail)
        self.runner.press = Mock()
        self.runner.press_entry = Mock()
        self.runner.editor = Mock(return_value=('Pikachu', Mock()))
        self.runner.foreground = Mock(side_effect=StopRun('lost foreground'))
        self.runner.clipboard = Mock()
        with self.assertRaisesRegex(StopRun, 'lost foreground'):
            self.runner.rename('Pikachu', 'Pikachu♀98', identity)
        self.runner.adb.assert_not_called()
        self.runner.clipboard.paste.assert_not_called()


if __name__ == '__main__':
    unittest.main()
