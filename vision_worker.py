"""One synchronous Vision helper per runner. No screenshot paths or UI control."""
from __future__ import annotations

import json
from pathlib import Path
import socket
import struct
import subprocess
import time

_COMMAND = (str(Path(__file__).resolve().parent / 'tools' / 'ocr'), '--worker')
_READY = b'OCRv1 OK'
_HEADER = struct.Struct('!II')  # request ID and payload byte length in both directions
_MAX_PNG = 16 * 1024 * 1024
_MAX_REPLY = 1024 * 1024


def _remaining(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError
    return remaining


def _receive(connection: socket.socket, count: int, deadline: float) -> bytearray:
    data = bytearray()
    while len(data) < count:
        connection.settimeout(_remaining(deadline))
        chunk = connection.recv(count - len(data))
        if not chunk:
            raise ConnectionError
        data.extend(chunk)
    _remaining(deadline)
    return data


class VisionWorker:
    """Restart only on a subsequent request. Never re-send or reuse a frame."""

    def __init__(self, *, startup_timeout: float = 45, timeout: float = 15):
        self.startup_timeout = startup_timeout
        self.timeout = timeout
        self._process: subprocess.Popen | None = None
        self._connection: socket.socket | None = None
        self._sequence = 0

    def start(self) -> None:
        if self._process is not None:
            if self._process.poll() is None:
                return
            self.close()
        deadline = time.monotonic() + self.startup_timeout
        try:
            self._connection, child = socket.socketpair()
            with child:
                self._process = subprocess.Popen(
                    _COMMAND, stdin=child, stdout=child, stderr=subprocess.DEVNULL)
            if _receive(self._connection, len(_READY), deadline) != _READY:
                raise ConnectionError
        except BaseException as exc:
            self.close()
            if isinstance(exc, TimeoutError):
                raise ValueError('Vision worker warmup timed out') from None
            if isinstance(exc, OSError):
                raise ValueError('Vision worker failed to start. Run make build-ocr') from None
            raise

    def recognize(self, png: bytes) -> dict:
        if not isinstance(png, bytes) or not 0 < len(png) <= _MAX_PNG:
            raise ValueError('Invalid Vision worker image size')
        # start() may relaunch an exited worker. A worker that died after
        # capture must instead fail this exchange (including a later crop).
        # Only the next observation may warm a replacement before capture.
        if self._process is None:
            self.start()
        connection = self._connection
        assert connection is not None
        self._sequence = self._sequence % 0xffffffff + 1
        deadline = time.monotonic() + self.timeout
        try:
            connection.settimeout(_remaining(deadline))
            connection.sendall(_HEADER.pack(self._sequence, len(png)))
            connection.settimeout(_remaining(deadline))
            connection.sendall(png)
            sequence, count = _HEADER.unpack(_receive(connection, _HEADER.size, deadline))
            if sequence != self._sequence or not 0 < count <= _MAX_REPLY:
                raise ConnectionError
            result = json.loads(_receive(connection, count, deadline))
            if not isinstance(result, dict):
                raise ValueError
            return result
        except BaseException as exc:
            # Partial sends, late responses and interrupts invalidate this stream.
            self.close()
            if isinstance(exc, TimeoutError):
                raise ValueError('Vision worker recognition timed out') from None
            if isinstance(exc, (OSError, ValueError, RecursionError)):
                raise ValueError('Invalid or incomplete Vision worker response') from None
            raise

    def close(self) -> None:
        connection, self._connection = self._connection, None
        process, self._process = self._process, None
        try:
            if connection is not None:
                connection.close()
            if process is not None:
                process.wait(timeout=.5)
        except subprocess.TimeoutExpired:
            pass
        finally:
            # Reap even if interrupted while waiting for an orderly EOF exit.
            if process is not None and process.poll() is None:
                process.kill()
                process.wait()
