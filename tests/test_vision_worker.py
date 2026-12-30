"""Offline tests using a synthetic peer instead of Swift or Vision."""
import sys
import unittest
from unittest.mock import Mock, patch

from vision_worker import VisionWorker, _receive


_PEER = """
import json, struct, sys, time
source, output = sys.stdin.buffer, sys.stdout.buffer

def send(data):
    output.write(data)
    output.flush()

def request():
    header = source.read(8)
    if not header:
        sys.exit(0)
    ident, count = struct.unpack('!II', header)
    return ident, source.read(count)

def reply(ident, body):
    send(struct.pack('!II', ident, len(body)))
    send(body)
"""
_READY = "send(b'OCRv1 OK')\n"
_ECHO = _READY + """
while True:
    ident, data = request()
    payload = json.dumps(dict(ident=ident, size=len(data))).encode()
    reply(ident, payload)
"""


def peer(script):
    return patch('vision_worker._COMMAND', (sys.executable, '-c', _PEER + script))


class VisionWorkerTests(unittest.TestCase):
    def setUp(self):
        self.worker = VisionWorker(startup_timeout=3, timeout=3)
        self.addCleanup(self.worker.close)

    def test_fragmented_data_multiple_requests_and_close(self):
        with peer("""
send(b'OCR')
send(b'v1 OK')
while True:
    ident, data = request()
    payload = json.dumps(dict(ident=ident, size=len(data))).encode()
    header = struct.pack('!II', ident, len(payload))
    for chunk in (header[:1], header[1:], payload[:1], payload[1:]):
        send(chunk)
"""):
            self.worker.start()
            process = self.worker._process
            self.worker.start()
            self.assertEqual(self.worker.recognize(b'first'), {'ident': 1, 'size': 5})
            self.assertEqual(self.worker.recognize(bytes(1048576)), {'ident': 2, 'size': 1048576})
            self.assertIs(self.worker._process, process)
            self.worker.close()
            self.worker.close()
            self.assertEqual(process.returncode, 0)

    def test_startup_is_bounded_and_requires_handshake(self):
        for script in ("send(b'wrong OK')", "send(b'OCR')", "source.read()"):
            with self.subTest(script=script), peer(script):
                self.worker.startup_timeout = .1 if script == 'source.read()' else 3
                with self.assertRaisesRegex(ValueError, 'warmup timed out|failed to start'):
                    self.worker.start()
                self.assertIsNone(self.worker._connection)
                self.assertIsNone(self.worker._process)

    def test_missing_binary_is_recoverable(self):
        with patch('vision_worker._COMMAND', ('/definitely/missing/ocr',)):
            with self.assertRaisesRegex(ValueError, 'make build-ocr'):
                self.worker.start()
        self.assertIsNone(self.worker._connection)

    def test_broken_reply_is_rejected_and_worker_reaped(self):
        for script in ("send(b'x')", "reply(i+1, b'{}')", "reply(i, b'')",
                       "send(struct.pack('!II', i, 2**31))",
                       "send(struct.pack('!II', i, 20) + b'{}')",
                       "reply(i, b'not-json')", "reply(i, b'[]')"):
            with self.subTest(script=script), peer(_READY + 'i, data = request()\n' + script):
                self.worker.start()
                process = self.worker._process
                with self.assertRaisesRegex(ValueError, 'response'):
                    self.worker.recognize(b'sample')
                self.assertIsNotNone(process.returncode)
                self.assertIsNone(self.worker._connection)

    def test_stale_reply_cannot_be_used_for_a_different_frame(self):
        with peer(_READY + """
i, data = request()
reply(i, b'{"value":1}')
reply(i, b'{"value":1}')
request()
"""):
            self.assertEqual(self.worker.recognize(b'one'), {'value': 1})
            with self.assertRaisesRegex(ValueError, 'response'):
                self.worker.recognize(b'two')

    def test_timeout_does_not_retry_until_next_fresh_request(self):
        with peer(_READY + 'request()\nsource.read()'):
            self.worker.start()
            process = self.worker._process
            self.worker.timeout = .05
            with self.assertRaisesRegex(ValueError, 'recognition timed out'):
                self.worker.recognize(b'first')
            self.assertIsNotNone(process.returncode)
        with peer(_ECHO):
            self.worker.timeout = 3
            self.assertEqual(self.worker.recognize(b'next'), {'ident': 2, 'size': 4})

    def test_worker_exit_between_full_image_and_crop_rejects_that_frame(self):
        with peer(_READY + 'i, data = request()\nreply(i, b"{}")'):
            self.worker.start()
            self.assertEqual(self.worker.recognize(b'full image'), {})
            self.worker._process.wait(timeout=3)
            with patch('vision_worker.subprocess.Popen') as popen:
                with self.assertRaisesRegex(ValueError, 'response'):
                    self.worker.recognize(b'crop')
                popen.assert_not_called()
        with peer(_ECHO):
            self.worker.start()
            self.assertEqual(self.worker.recognize(b'fresh')['size'], 5)

    def test_timeout_also_bounds_sending_to_a_stalled_peer(self):
        with peer(_READY + 'time.sleep(10)'):
            self.worker.start()
            process = self.worker._process
            self.worker.timeout = .05
            with self.assertRaisesRegex(ValueError, 'recognition timed out'):
                self.worker.recognize(bytes(8 * 1024 * 1024))
            self.assertIsNotNone(process.returncode)

    def test_fragmented_reply_cannot_extend_the_deadline(self):
        connection = Mock()
        connection.recv.side_effect = [b'abc', b'd']
        with patch('vision_worker.time.monotonic', side_effect=[0, .8, 1.1]):
            with self.assertRaises(TimeoutError):
                _receive(connection, 4, 1)
        self.assertAlmostEqual(connection.settimeout.call_args.args[0], .2)

    def test_interrupt_invalidates_stream_and_propagates(self):
        with peer(_ECHO):
            self.worker.start()
            process = self.worker._process
            with patch('vision_worker._receive', side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    self.worker.recognize(b'sample')
            self.assertIsNone(self.worker._connection)
            self.assertIsNotNone(process.returncode)

    def test_interrupt_during_close_still_reaps_the_process(self):
        process = self.worker._process = Mock()
        process.wait.side_effect = [KeyboardInterrupt, 0]
        process.poll.return_value = None
        with self.assertRaises(KeyboardInterrupt):
            self.worker.close()
        process.kill.assert_called_once_with()
        self.assertEqual(process.wait.call_count, 2)
        self.assertIsNone(self.worker._process)

    def test_empty_or_oversized_input_rejected_before_start(self):
        with patch('vision_worker.subprocess.Popen') as popen:
            for data in (None, '', b'', bytes(16 * 1024 * 1024 + 1)):
                with self.assertRaises(ValueError):
                    self.worker.recognize(data)
            popen.assert_not_called()


if __name__ == '__main__':
    unittest.main()
