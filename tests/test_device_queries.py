"""Use a host sh with fake commands. No ADB or installed Android tools."""
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import device_queries
from device_queries import DeviceQueries, editor_command
from rename import Runner, StopRun, pokemon_foreground


class QueryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.shell = DeviceQueries(['adb', '-s', 'test-serial'])
        real_popen = subprocess.Popen
        def local_shell(args, **kw):
            self.assertEqual(args, ['adb', '-s', 'test-serial', 'shell', '-T', 'sh'])
            return real_popen(['sh'], cwd=self.root, **kw)
        substitute = patch('device_queries.subprocess.Popen', side_effect=local_shell)
        self.open = substitute.start()
        self.addCleanup(substitute.stop)
        self.addCleanup(self.shell.close)

    def test_persistent_session_rechecks_foreground_and_uses_top_activity(self):
        path = self.root / 'resumed'
        fake = device_queries._ACTIVITY.replace('dumpsys activity activities', 'cat resumed')
        active = 'topResumedActivity=com.nianticlabs.pokemongo/.MainActivity'
        other = 'topResumedActivity=com.android.launcher/.Launcher'
        with patch.object(device_queries, '_ACTIVITY', fake):
            path.write_text('other activity data\n' + active)
            self.assertEqual(self.shell.activity(), (active + '\n').encode())
            path.write_text(active.replace('topResumedActivity', 'mResumedActivity') + '\n' + other)
            self.assertFalse(pokemon_foreground(self.shell.activity().decode()))
            path.unlink()
            with self.assertRaises(OSError):
                self.shell.activity()
        self.assertIsNone(self.shell.process)
        self.open.assert_called_once()

    def test_new_dump_each_time_and_cleanup_even_on_failure(self):
        for value in ('Pikachu', 'Pikachu♀98', None):
            cmd = editor_command().replace('/data/local/tmp/', './')
            fake = 'false' if value is None else 'true'
            cmd = cmd.replace('uiautomator dump --compressed ', 'fake ')
            cmd = f'fake() {{ echo "{value}" > "$1"; {fake}; }}; ' + cmd
            with patch('device_queries.editor_command', return_value=cmd):
                if value:
                    self.assertEqual(self.shell.editor().decode().strip(), value)
                else:
                    with self.assertRaises(OSError):
                        self.shell.editor()
                self.assertEqual(list(self.root.iterdir()), [])
        self.open.assert_called_once()

    def test_truncated_dump_with_foreground_line_cannot_authorize_input(self):
        incomplete = "printf 'topResumedActivity=com.nianticlabs.pokemongo/.Main\\n'"
        with patch.object(device_queries, '_ACTIVITY', incomplete):
            with self.assertRaisesRegex(OSError, 'Incomplete foreground'):
                self.shell.activity()
        self.assertIsNone(self.shell.process)

    def test_invalid_editor_bounds_never_press(self):
        r = object.__new__(Runner)
        r.press = Mock()
        for bounds in ('[0,0][1081,1]', '[-10,0][90,90]', '[1,1][1,12]', '0,0,10,10', ''):
            with self.subTest(bounds=bounds), self.assertRaises(StopRun):
                r.native_ok({'bounds': bounds})
        r.press.assert_not_called()

    def test_output_limits_and_timeout_never_replay(self):
        with patch('device_queries._MAX_REPLY', 64), self.assertRaises(ValueError):
            self.shell._query("printf '%0100d' 1")
        self.assertIsNone(self.shell.process)
        with self.assertRaises(TimeoutError):
            self.shell._query('sleep .25', timeout=.04)
        self.assertIsNone(self.shell.process)
        self.assertEqual(self.open.call_count, 2)

    def test_fresh_payloads_and_no_implicit_newline_or_command_evaluation(self):
        payload = 'Pikachu♂98 $(echo example)\n\n'
        self.assertEqual(self.shell._query("printf '%s' '" + payload + "'"), payload.encode())
        self.assertEqual(self.shell._query("printf 'no newline'"), b'no newline')
        proc = self.shell.process
        self.shell.close()
        self.shell.close()
        self.assertIsNotNone(proc.poll())
        self.open.assert_called_once()

    def test_malformed_xml_missing_text_and_other_apps_never_authorize_input(self):
        runner = object.__new__(Runner)
        runner.foreground = Mock()
        runner.queries = Mock()
        runner.adb = Mock()
        xml = ('<hierarchy><node class="android.widget.EditText" package="com.nianticlabs.pokemongo" '
               'focused="true" text="Pikachu"/><node class="android.widget.Button" '
               'text="OK" package="com.nianticlabs.pokemongo"/></hierarchy>')
        for value in (xml.replace('text="Pikachu"', ''), '<invalid',
                      xml.replace('com.nianticlabs.pokemongo', 'other')):
            runner.queries.editor.return_value = value.encode()
            with self.assertRaises(StopRun):
                runner.editor()
        runner.adb.assert_not_called()
        self.assertEqual(runner.foreground.call_count, 3)


if __name__ == '__main__':
    unittest.main()
