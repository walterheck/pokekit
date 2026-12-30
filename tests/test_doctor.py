import contextlib
import io
import subprocess
import unittest
from unittest.mock import patch

import doctor


class DoctorTests(unittest.TestCase):
    def test_python_older_than_numpy_minimum_fails_before_install(self):
        with patch.object(doctor.sys, 'version_info', (3, 11)), self.assertRaisesRegex(RuntimeError, '3.12'):
            doctor.python_environment()

    def test_device_selection_rejects_unready_and_ambiguous_devices(self):
        cases = [
            ('', None, 'connect a phone'),
            ('phone unauthorized', 'phone', 'unauthorized'),
            ('phone offline', 'phone', 'offline'),
            ('phone device', 'missing', 'absent'),
            ('phone device\nother unauthorized', None, 'multiple devices'),
        ]
        for rows, serial, message in cases:
            with self.subTest(rows=rows, serial=serial), patch(
                    'doctor.command', return_value='List of devices attached\n' + rows):
                with self.assertRaisesRegex(RuntimeError, message):
                    doctor.selected_device(serial)

    def test_explicit_device_checks_only_selected_state(self):
        with patch('doctor.command', return_value=(
                'List of devices attached\nphone device\nother unauthorized')):
            self.assertEqual(doctor.selected_device('phone'), 'phone')

    def test_probes_have_timeouts_and_do_not_echo_device_output(self):
        with patch('doctor.subprocess.run', side_effect=subprocess.TimeoutExpired('adb', 20)):
            with self.assertRaisesRegex(RuntimeError, 'timed out'):
                doctor.command(['adb', 'devices'])
        with patch('doctor.subprocess.run', return_value=subprocess.CompletedProcess(
                ['adb'], 1, stdout='private output', stderr='private error')):
            with self.assertRaisesRegex(RuntimeError, '^adb failed \\(exit 1\\)'):
                doctor.command(['adb'])

    def test_failed_check_does_not_prevent_next_check(self):
        check = doctor.Doctor()
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertFalse(check.check('broken', lambda: doctor.require(False, 'fix it')))
            self.assertTrue(check.check('working', lambda: 'ready'))
        self.assertEqual(check.failures, 1)
        self.assertIn('[FAIL] broken: fix it', output.getvalue())
        self.assertIn('[PASS] working: ready', output.getvalue())

    def test_phone_probe_rejects_wrong_resolution_without_sending_ui_input(self):
        from PIL import Image
        png = io.BytesIO()
        Image.new('RGB', (100, 200)).save(png, format='PNG')
        responses = ['mResumedActivity: com.nianticlabs.pokemongo/.MainActivity', png.getvalue()]
        check = doctor.Doctor()
        with patch('doctor.command', side_effect=responses) as command, contextlib.redirect_stdout(io.StringIO()) as output:
            doctor.phone_checks(check, 'phone', False)
        self.assertEqual(check.failures, 1)
        self.assertIn('restore calibrated display settings', output.getvalue())
        self.assertEqual([call.args[0] for call in command.call_args_list], [
            ['adb', '-s', 'phone', 'shell', 'dumpsys', 'activity', 'activities'],
            ['adb', '-s', 'phone', 'exec-out', 'screencap', '-p'],
        ])

    def test_local_mode_never_probes_phone_and_returns_failure_status(self):
        with contextlib.ExitStack() as stack:
            for name in ('python_environment', 'dependencies', 'species_data',
                         'server_asset', 'writable_logs', 'ocr_probe'):
                stack.enter_context(patch('doctor.' + name, return_value='ready'))
            stack.enter_context(patch('doctor.require', side_effect=RuntimeError('STOP exists')))
            command = stack.enter_context(patch('doctor.command'))
            output = stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            self.assertEqual(doctor.main(['--local']), 1)
            command.assert_not_called()
            self.assertIn('connected-phone readiness was not tested', output.getvalue())

    def test_appraisal_overlay_is_not_a_ready_starting_screen(self):
        from PIL import Image
        from rename import Screen, StopRun
        entries = [dict(text=text, confidence=1, bbox=dict(x=300, y=y, height=45, width=200))
                   for text, y in [('CP424', 120), ('Mareep', 968),
                                   ('78 / 78 HP', 1093), ('Attack', 1700)]]
        # Doctor and runner now share the same plain-detail requirement.
        with self.assertRaises(StopRun):
            Screen(None, entries).detail()
        png = io.BytesIO()
        Image.new('RGB', (1080, 2404)).save(png, format='PNG')
        check = doctor.Doctor()
        with patch('doctor.command', side_effect=[
                'mResumedActivity: com.nianticlabs.pokemongo/.MainActivity', png.getvalue()]), patch(
                'screen_ocr.read_screen', return_value={'entries': entries}), contextlib.redirect_stdout(io.StringIO()) as output:
            doctor.phone_checks(check, 'phone', True)
        self.assertEqual(check.failures, 1)
        self.assertIn('no menu/dialog', output.getvalue())


if __name__ == '__main__':
    unittest.main()
