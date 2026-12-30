"""One ADB shell for fresh, read-only foreground and native editor queries.

All taps, pastes, launches and saves stay outside this transport. No cached
responses, no command retries, and no interpolated device or nickname text.
"""
from __future__ import annotations

import secrets
import socket
import subprocess
import time


# Stream the potentially large dump through grep. A successful grep alone
# would not detect a truncated/failed dumpsys, so require its trailer too.
_DONE = 'ACTIVITY_DUMP_COMPLETE'
_ACTIVITY = (
    f"{{ dumpsys activity activities && printf '\\n{_DONE}\\n'; }} | "
    f"grep -E 'topResumedActivity|mResumedActivity|^{_DONE}$'"
)
_MAX_REPLY = 4 * 1024 * 1024


def editor_command():
    # A failed dump must never reuse a previous editor's XML or leave its
    # contents on the device. Isolate the exit trap to this subshell.
    path = '/data/local/tmp/pokemon-window-' + secrets.token_hex(12) + '.xml'
    return (f"(umask 077; trap 'rm -f {path}' 0; "
            f'uiautomator dump --compressed {path} >/dev/null && cat {path})')


class DeviceQueries:
    def __init__(self, base):
        self.base = base
        self.process = None
        self.connection = None

    def activity(self):
        trailer = (_DONE + '\n').encode()
        data = self._query(_ACTIVITY)
        if not data.endswith(trailer):
            self.close()
            raise OSError('Incomplete foreground activity dump')
        return data[:-len(trailer)]

    def editor(self):
        return self._query(editor_command())

    def _query(self, command, timeout=15):
        deadline = time.monotonic() + timeout
        token = secrets.token_hex(16)
        # A non-PTY shell preserves XML bytes. Frame the stdout and exit
        # status with a new delimiter per request, including empty responses.
        marker = ('\n' + token + '=').encode()
        query = f"( {command} ) </dev/null; printf '\\n{token}=%d\\n' \"$?\"\n"
        try:
            if self.connection is None:
                self.connection, child = socket.socketpair()
                with child:
                    self.process = subprocess.Popen(
                        [*self.base, 'shell', '-T', 'sh'], stdin=child, stdout=child,
                        stderr=subprocess.DEVNULL)
            self.connection.settimeout(max(.001, deadline - time.monotonic()))
            self.connection.sendall(query.encode())
            data = bytearray()
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError('ADB query timed out')
                self.connection.settimeout(remaining)
                chunk = self.connection.recv(65536)
                if not chunk:
                    raise ConnectionError('ADB query shell closed unexpectedly')
                data.extend(chunk)
                if len(data) > _MAX_REPLY:
                    raise ValueError('ADB query response exceeded its limit')
                if data.endswith(b'\n') and marker in data:
                    response, status = data.split(marker, 1)
                    if status != b'0\n':
                        raise OSError('ADB observation failed')
                    return bytes(response)
        except BaseException:
            self.close()
            raise

    def close(self):
        connection, self.connection = self.connection, None
        process, self.process = self.process, None
        try:
            if connection is not None:
                connection.close()
            if process is not None:
                process.wait(timeout=.5)
        except subprocess.TimeoutExpired:
            pass
        finally:
            if process is not None and process.poll() is None:
                process.kill()
                process.wait()
