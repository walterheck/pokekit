import unittest
from unittest.mock import Mock, patch

from rename import Runner, ScreenTimeout, StopRun


class SpeedTests(unittest.TestCase):
    def runner(self, frames):
        runner = object.__new__(Runner)
        runner.snapshot = Mock(side_effect=frames)
        runner.clipboard = Mock()
        return runner

    def test_screen_wait_returns_on_first_ready_frame(self):
        ready = Mock()
        runner = self.runner([ready])
        self.assertIs(runner.wait_screen(lambda screen: screen is ready, 'menu'), ready)
        runner.snapshot.assert_called_once_with(.15)
        runner.clipboard.tap.assert_not_called()

    def test_screen_wait_polls_slow_transition_without_repeating_input(self):
        loading, ready = Mock(), Mock()
        runner = self.runner([loading, loading, ready])
        self.assertIs(runner.wait_screen(lambda screen: screen is ready, 'menu'), ready)
        self.assertEqual(runner.snapshot.call_count, 3)
        runner.clipboard.tap.assert_not_called()
        runner.clipboard.paste.assert_not_called()

    def test_missing_screen_times_out_and_retains_last_observation(self):
        loading = Mock()
        runner = self.runner([loading] * 8)
        with patch('rename.time.monotonic', return_value=0), self.assertRaises(ScreenTimeout) as error:
            runner.wait_screen(lambda screen: False, 'menu')
        self.assertIs(error.exception.screen, loading)
        self.assertEqual(runner.snapshot.call_count, 8)

    def test_foreground_or_stop_failures_propagate_immediately(self):
        runner = self.runner([StopRun('STOP file detected')])
        with self.assertRaisesRegex(StopRun, 'STOP file'):
            runner.wait_screen(lambda screen: True, 'menu')
        runner.snapshot.assert_called_once()

    def test_editor_reads_fresh_dump_in_one_round_trip_and_validates_focus(self):
        xml = b'''<hierarchy><node class="android.widget.EditText"
            package="com.nianticlabs.pokemongo" focused="true" text="Pikachu"/>
            <node class="android.widget.Button" package="com.nianticlabs.pokemongo"
            text="OK" bounds="[0,0][100,100]"/></hierarchy>'''
        runner = object.__new__(Runner)
        runner.foreground = Mock()
        runner.adb = Mock(return_value=xml)
        text, button = runner.editor()
        self.assertEqual(text, 'Pikachu')
        self.assertEqual(button.get('text'), 'OK')
        runner.adb.assert_called_once()
        shell = runner.adb.call_args.args[1]
        self.assertIn('dump --compressed', shell)
        self.assertIn('&& cat ', shell)
        runner.adb.return_value = xml.replace(b'focused="true"', b'focused="false"')
        with self.assertRaisesRegex(StopRun, 'focused'):
            runner.editor()

    def test_faster_rename_still_verifies_stored_unicode_without_repeating_paste(self):
        for stored, succeeds in [('Pikachu♀98', True), ('Pikachu98', False)]:
            with self.subTest(stored=stored):
                runner = object.__new__(Runner)
                identity = ('CP424', '78/78HP', ())
                detail = Mock()
                detail.detail.return_value = ({'text': 'Pikachu'}, identity)
                runner.wait_detail = Mock(return_value=detail)
                runner.wait_screen = Mock(return_value=Mock())
                runner.press = Mock()
                runner.press_entry = Mock()
                runner.native_ok = Mock()
                runner.foreground = Mock()
                runner.adb = Mock()
                runner.clipboard = Mock()
                runner.event = Mock()
                runner.counter = {'renamed': 0}
                runner.editor = Mock(side_effect=[('Pikachu', Mock()),
                    ('Pikachu♀98', Mock()), (stored, Mock())])
                with patch('rename.time.sleep'):
                    if succeeds:
                        runner.rename('Pikachu', 'Pikachu♀98', identity)
                    else:
                        with self.assertRaisesRegex(StopRun, 'Saved nickname verification failed'):
                            runner.rename('Pikachu', 'Pikachu♀98', identity)
                runner.clipboard.paste.assert_called_once_with('Pikachu♀98')
                self.assertEqual(runner.editor.call_count, 3)
                self.assertEqual(runner.counter['renamed'], int(succeeds))
                self.assertEqual('renamed' in [call.args[0] for call in runner.event.call_args_list], succeeds)


if __name__ == '__main__':
    unittest.main()
