import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import rename
from run_lock import DeviceLock


class DeviceLockTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)

    def test_same_device_is_excluded_and_release_allows_next_runner(self):
        first = DeviceLock(self.directory, 'phone')
        with first:
            with self.assertRaisesRegex(RuntimeError, 'Another runner'):
                with DeviceLock(self.directory, 'phone'):
                    self.fail('Concurrent runner acquired the same device')
            with self.assertRaisesRegex(RuntimeError, 'already held'):
                first.__enter__()
        self.assertTrue(first.path.exists())
        with DeviceLock(self.directory, 'phone'):
            pass

    def test_different_devices_can_run_independently(self):
        with DeviceLock(self.directory, 'phone-a'), DeviceLock(self.directory, 'phone-b'):
            self.assertEqual(len(list(self.directory.glob('*.lock'))), 2)

    def test_exception_releases_lock(self):
        with self.assertRaisesRegex(ValueError, 'interrupted'):
            with DeviceLock(self.directory, 'phone'):
                raise ValueError('interrupted')
        with DeviceLock(self.directory, 'phone'):
            pass

    def test_other_process_is_excluded_and_process_exit_releases(self):
        program = ('from pathlib import Path; import sys; from run_lock import DeviceLock; '
                   'lock = DeviceLock(Path(sys.argv[1]), "phone"); lock.__enter__()')
        def child():
            return subprocess.run([sys.executable, '-c', program, str(self.directory)],
                                  cwd=Path(__file__).resolve().parents[1],
                                  capture_output=True, text=True, timeout=10)
        with DeviceLock(self.directory, 'phone'):
            result = child()
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('Another runner', result.stderr)
        self.assertEqual(child().returncode, 0)
        with DeviceLock(self.directory, 'phone'):
            pass

    def test_cli_rejects_second_runner_before_initialization(self):
        args = SimpleNamespace(serial='phone')
        with patch('rename.parse_args', return_value=(Mock(), args)), \
                patch('rename.select_device', return_value='phone'), \
                patch('rename.ROOT', self.directory), patch('rename.Runner') as runner, \
                patch('sys.stderr', new_callable=io.StringIO) as output, \
                DeviceLock(self.directory / 'runs' / '.locks', 'phone'):
            self.assertEqual(rename.main(), 1)
            runner.assert_not_called()
        self.assertIn('Another runner', output.getvalue())

    def test_cli_holds_lock_through_run_and_releases_after_failure(self):
        for failure, expected_code in [(None, 0), (RuntimeError('transport failed'), 1),
                                       (KeyboardInterrupt(), 130)]:
            with self.subTest(failure=failure):
                runner = Mock(counter={'visited': 0})
                locks = self.directory / 'runs' / '.locks'
                def run():
                    with self.assertRaisesRegex(RuntimeError, 'Another runner'):
                        with DeviceLock(locks, 'phone'):
                            self.fail('Main did not hold the device lock')
                    if failure is not None:
                        raise failure
                runner.run.side_effect = run
                with patch('rename.parse_args', return_value=(Mock(), SimpleNamespace(serial='phone'))), \
                        patch('rename.select_device', return_value='phone'), \
                        patch('rename.ROOT', self.directory), patch('rename.Runner', return_value=runner):
                    self.assertEqual(rename.main(), expected_code)
                runner.log.close.assert_called_once()
                with DeviceLock(locks, 'phone'):
                    pass


if __name__ == '__main__':
    unittest.main()
