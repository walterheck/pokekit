"""Offline protocol and resource lifecycle checks; never invoke ADB."""
import struct
import subprocess
import time
import unittest
import warnings
from unittest.mock import Mock, patch

from tools.scrcpy_unicode import MAX_CLIPBOARD_BYTES, ScrcpyClipboard


def ack(sequence):
    return b'\x01' + struct.pack('>Q', sequence)


class ClipboardTests(unittest.TestCase):
    def connected(self):
        client = ScrcpyClipboard('offline-device')
        client._socket = Mock()
        return client

    def test_timeout_validation(self):
        for value in (True, False, 0, -1, float('nan'), float('inf'), 10 ** 400, '3', None):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    ScrcpyClipboard('offline-device', startup_timeout=value)
                with self.assertRaises(ValueError):
                    self.connected().paste('text', timeout=value)

    def test_fragmented_clipboard_and_ack_in_single_stream(self):
        client = self.connected()
        data = 'Pikachu♀'.encode()
        frame = b'\x00' + struct.pack('>I', len(data)) + data + ack(7)
        client._socket.recv.side_effect = [bytes([byte]) for byte in frame]
        deadline = time.monotonic() + 1
        self.assertEqual(client._read_message(deadline), (0, 'Pikachu♀'))
        self.assertEqual(client._read_message(deadline), (1, 7))

    def test_incomplete_frame_survives_timeout(self):
        client = self.connected()
        client._socket.recv.side_effect = [ack(2)[:4], TimeoutError(), ack(2)[4:]]
        with self.assertRaises(TimeoutError):
            client._read_message(time.monotonic() + 1)
        self.assertEqual(client._read_message(time.monotonic() + 1), (1, 2))

    def test_rejects_oversized_unknown_and_closed_streams(self):
        for data, error in ((b'\x00' + struct.pack('>I', MAX_CLIPBOARD_BYTES + 1), RuntimeError),
                            (b'\x03', RuntimeError), (b'', ConnectionError)):
            client = self.connected()
            client._socket.recv.return_value = data
            with self.subTest(data=data), self.assertRaises(error):
                client._read_message(time.monotonic() + 1)
        client = self.connected()
        with self.assertRaises(ValueError):
            client.paste('a' * (MAX_CLIPBOARD_BYTES + 1))
        client._socket.sendall.assert_not_called()

    def test_paste_waits_for_matching_ack_and_captures_late_snapshot(self):
        client = self.connected()
        client._socket.recv.return_value = b'\x00\x00\x00\x00\x03old' + ack(99) + ack(1)
        client.paste('♀')
        self.assertEqual(client._original_clipboard, 'old')
        self.assertEqual(client._socket.sendall.call_args.args[0],
                         struct.pack('>BQBI', 9, 1, 1, 3) + '♀'.encode())

    def test_send_time_consumes_ack_deadline(self):
        client = self.connected()
        with patch('tools.scrcpy_unicode.time.monotonic', side_effect=[10, 13.1]):
            with self.assertRaises(TimeoutError):
                client.paste('text', timeout=3)
        client._socket.recv.assert_not_called()
        self.assertTrue(client._changed_clipboard)

    def test_cleanup_attempts_every_resource_and_preserves_original_exception(self):
        client = self.connected()
        connection = client._socket
        connection.close.side_effect = OSError('close')
        process = client._process = Mock()
        process.wait.side_effect = subprocess.TimeoutExpired('adb', 2)
        process.terminate.side_effect = OSError('terminate')
        process.kill.side_effect = OSError('kill')
        client._port = 123
        client._remote_path = '/temporary.jar'
        log = client._log = Mock()
        log.close.side_effect = OSError('log')
        client._adb = Mock(side_effect=OSError('adb'))
        client._stop_exact_remote_server = Mock(side_effect=OSError('remote'))
        with warnings.catch_warnings():
            warnings.simplefilter('error')
            with self.assertRaisesRegex(RuntimeError, 'original'):
                try:
                    raise RuntimeError('original')
                finally:
                    client.close()
        process.terminate.assert_called_once()
        process.kill.assert_called_once()
        log.close.assert_called_once()
        self.assertEqual(client._adb.call_count, 2)
        self.assertGreaterEqual(len(client.cleanup_errors), 7)
        client.close()  # No duplicate operations after releasing owned handles.
        self.assertEqual(client._adb.call_count, 2)

    def test_startup_failure_removes_partial_resources(self):
        client = ScrcpyClipboard('offline-device')
        client._adb = Mock(side_effect=[subprocess.CompletedProcess([], 0, '', ''),
                                       RuntimeError('forward failed'),
                                       subprocess.CompletedProcess([], 0, '', '')])
        with self.assertRaisesRegex(RuntimeError, 'forward failed'):
            client.__enter__()
        self.assertEqual(client._adb.call_args.args[:3], ('shell', 'rm', '-f'))
        self.assertIsNone(client._remote_path)

    def test_restore_failure_still_closes_resources(self):
        client = self.connected()
        connection = client._socket
        client._original_clipboard = 'private original'
        client._changed_clipboard = True
        connection.sendall.side_effect = OSError('send')
        with warnings.catch_warnings(record=True):
            warnings.simplefilter('always')
            client.close()
        connection.close.assert_called_once()
        self.assertIsNone(client._original_clipboard)
        self.assertEqual(client.cleanup_errors, ['Could not restore initial clipboard: OSError'])

    def test_failed_handshake_closes_candidate_before_retry(self):
        client = ScrcpyClipboard('offline-device', restore_clipboard=False)
        client._adb = Mock(return_value=subprocess.CompletedProcess([], 0, '123', ''))
        rejected, accepted = Mock(), Mock()
        rejected.recv.return_value = b''
        accepted.recv.return_value = b'\x00'
        process = Mock()
        process.poll.return_value = None
        with patch('tools.scrcpy_unicode.socket.create_connection', side_effect=[rejected, accepted]), \
                patch('tools.scrcpy_unicode.subprocess.Popen', return_value=process), \
                patch('tools.scrcpy_unicode.time.sleep'):
            with client:
                self.assertIs(client._socket, accepted)
        rejected.close.assert_called_once()
        accepted.close.assert_called_once()

    def test_startup_handshake_and_cleanup_are_offline(self):
        client = ScrcpyClipboard('offline-device', restore_clipboard=False)
        client._adb = Mock(return_value=subprocess.CompletedProcess([], 0, '123', ''))
        connection = Mock()
        connection.recv.return_value = b'\x00'
        process = Mock()
        process.poll.return_value = None
        with patch('tools.scrcpy_unicode.socket.create_connection', return_value=connection), \
                patch('tools.scrcpy_unicode.subprocess.Popen', return_value=process):
            with client:
                self.assertIs(client._socket, connection)
        connection.close.assert_called_once()
        process.wait.assert_called_once()


if __name__ == '__main__':
    unittest.main()
