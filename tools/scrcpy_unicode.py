"""Paste Unicode and send finger gestures over the temporary scrcpy server.

No phone operations occur on import or construction. Enter the context only
after the caller has selected the correct device and foreground editor::

    with ScrcpyClipboard("DEVICE_SERIAL") as clipboard:
        # The caller focuses the nickname field and selects its current text.
        clipboard.paste("Pikachu♀98")
        # The caller verifies the visible text before saving in the game.

Only the clipboard's plain text can be restored, not its original MIME types,
label, or history. A missing/unreadable initial clipboard is left untouched on
exit. Clipboard contents are kept in memory and never written to logs.
"""

from __future__ import annotations

import hashlib
import math
import os
from pathlib import Path
import secrets
import shlex
import shutil
import socket
import struct
import subprocess
import tempfile
import time
import warnings


SERVER_VERSION = "4.0"
SERVER_SHA256 = "84924bd564a1eb6089c872c7521f968058977f91f5ff02514a8c74aff3210f3a"
SERVER_PATH = Path(__file__).resolve().parent.parent / "vendor" / "scrcpy" / "scrcpy-server-v4.0"
MAX_CLIPBOARD_BYTES = (1 << 18) - 14
TOUCH_PACKET = struct.Struct(">BBqiiHHHII")
GENERIC_FINGER_ID = -2


class ScrcpyClipboard:
    """A context-managed, single-device Unicode clipboard/paste connection.

    ``paste`` acknowledges server processing, not that the application accepted
    the text. Screen verification and selecting/replacing text are the caller's
    responsibility. Finger gestures have no protocol acknowledgement; callers
    must verify the resulting screen before proceeding to another UI action.
    """

    def __init__(
        self,
        serial: str,
        *,
        adb: str | None = None,
        restore_clipboard: bool = True,
        startup_timeout: float = 12.0,
    ) -> None:
        if not serial or serial.startswith("-"):
            raise ValueError("An explicit Android device serial is required")
        self._validate_timeout(startup_timeout, "startup_timeout")
        self.serial = serial
        self.adb = adb or shutil.which("adb") or str(
            Path.home() / "Library/Android/sdk/platform-tools/adb"
        )
        self.restore_clipboard = restore_clipboard
        self.startup_timeout = startup_timeout
        self._socket: socket.socket | None = None
        self._process: subprocess.Popen | None = None
        self._log = None
        self._port: int | None = None
        self._remote_path: str | None = None
        self._scid: str | None = None
        self._sequence = 0
        self._receive_buffer = bytearray()
        self._original_clipboard: str | None = None
        self._changed_clipboard = False
        self._entered = False
        self.cleanup_errors: list[str] = []

    @staticmethod
    def _validate_timeout(value: float, name: str) -> None:
        try:
            valid = (not isinstance(value, bool) and isinstance(value, (int, float))
                     and math.isfinite(value) and value > 0)
        except OverflowError:
            valid = False
        if not valid:
            raise ValueError(f"{name} must be finite and positive")

    def _adb(self, *args: str, timeout: float = 12.0, check: bool = True) -> subprocess.CompletedProcess:
        return subprocess.run(
            [self.adb, "-s", self.serial, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=check,
        )

    def __enter__(self) -> "ScrcpyClipboard":
        if self._entered:
            raise RuntimeError("ScrcpyClipboard contexts cannot be reused")
        self._entered = True
        if hashlib.sha256(SERVER_PATH.read_bytes()).hexdigest() != SERVER_SHA256:
            raise RuntimeError("Vendored scrcpy server checksum verification failed")
        self._scid = f"{secrets.randbits(31):08x}"
        self._remote_path = f"/data/local/tmp/pokemon-scrcpy-{self._scid}.jar"
        try:
            self._adb("push", str(SERVER_PATH), self._remote_path)
            forwarded = self._adb(
                "forward", "tcp:0", f"localabstract:scrcpy_{self._scid}"
            )
            self._port = int(forwarded.stdout.strip())
            options = [
                "app_process", "/", "com.genymobile.scrcpy.Server", SERVER_VERSION,
                f"scid={self._scid}", "tunnel_forward=true", "video=false",
                "audio=false", "control=true", "send_device_meta=false",
                "send_dummy_byte=true", "clipboard_autosync=false",
                "power_on=false", "cleanup=true", "log_level=warn",
            ]
            command = f"CLASSPATH={shlex.quote(self._remote_path)} {shlex.join(options)}"
            self._log = tempfile.TemporaryFile(mode="w+b")
            self._process = subprocess.Popen(
                [self.adb, "-s", self.serial, "shell", command],
                stdin=subprocess.DEVNULL,
                stdout=self._log,
                stderr=subprocess.STDOUT,
            )
            deadline = time.monotonic() + self.startup_timeout
            while time.monotonic() < deadline:
                if self._process.poll() is not None:
                    raise RuntimeError(f"scrcpy server exited during startup: {self._server_log()}")
                candidate = None
                try:
                    candidate = socket.create_connection(
                        ("127.0.0.1", self._port),
                        timeout=min(0.6, max(0.001, deadline - time.monotonic())))
                    candidate.settimeout(min(0.6, max(0.01, deadline - time.monotonic())))
                    if candidate.recv(1) != b"\x00":
                        raise ConnectionError("scrcpy startup handshake was missing")
                    candidate.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    self._socket = candidate
                    break
                except (OSError, ConnectionError):
                    if candidate is not None:
                        try:
                            candidate.close()
                        except OSError:
                            pass
                    time.sleep(min(0.08, max(0, deadline - time.monotonic())))
            if self._socket is None:
                raise TimeoutError(f"Timed out starting scrcpy clipboard server: {self._server_log()}")
            if self.restore_clipboard:
                # An absent/nontext clipboard produces no response. Do not
                # synthesize an empty clipboard if it cannot be snapshotted.
                self._socket.sendall(b"\x08\x00")
                try:
                    kind, value = self._read_message(time.monotonic() + 0.8)
                    if kind == 0:
                        self._original_clipboard = value
                except TimeoutError:
                    pass
            return self
        except BaseException:
            self.close()
            raise

    def _server_log(self) -> str:
        if self._log is None:
            return ""
        self._log.seek(0, os.SEEK_END)
        size = self._log.tell()
        self._log.seek(max(0, size - 4000))
        return self._log.read().decode("utf-8", errors="replace").strip()

    def _read_message(self, deadline: float) -> tuple[int, str | int]:
        if self._socket is None:
            raise RuntimeError("Clipboard context is not connected")
        # Retain incomplete frames across timeouts (including the optional
        # initial clipboard snapshot) so a delayed response cannot desync us.
        while True:
            frame = self._receive_buffer
            if frame:
                kind = frame[0]
                if kind == 0 and len(frame) >= 5:
                    size = struct.unpack(">I", frame[1:5])[0]
                    if size > MAX_CLIPBOARD_BYTES:
                        raise RuntimeError("scrcpy returned an oversized clipboard message")
                    if len(frame) >= size + 5:
                        value = bytes(frame[5:size + 5]).decode("utf-8")
                        del frame[:size + 5]
                        return kind, value
                elif kind == 1 and len(frame) >= 9:
                    value = struct.unpack(">Q", frame[1:9])[0]
                    del frame[:9]
                    return kind, value
                elif kind not in (0, 1):
                    raise RuntimeError(f"Unexpected scrcpy device message type {kind}")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Timed out waiting for scrcpy acknowledgement")
            self._socket.settimeout(remaining)
            chunk = self._socket.recv(65536)
            if not chunk:
                raise ConnectionError("scrcpy clipboard connection closed")
            self._receive_buffer.extend(chunk)

    def set_clipboard(self, text: str, *, paste: bool = False, timeout: float = 3.0) -> None:
        """Set plain Unicode text; optionally paste into the focused editor."""
        if self._socket is None:
            raise RuntimeError("Use ScrcpyClipboard inside a with block")
        if not isinstance(text, str):
            raise TypeError("Clipboard text must be a string")
        self._validate_timeout(timeout, "timeout")
        data = text.encode("utf-8")
        if len(data) > MAX_CLIPBOARD_BYTES:
            raise ValueError("Clipboard text exceeds scrcpy protocol limit")
        self._sequence += 1
        packet = struct.pack(">BQBI", 9, self._sequence, int(paste), len(data)) + data
        deadline = time.monotonic() + timeout
        self._socket.settimeout(timeout)
        # A failed send may still have delivered the complete update remotely.
        self._changed_clipboard = True
        self._socket.sendall(packet)
        while True:
            kind, value = self._read_message(deadline)
            if kind == 1 and value == self._sequence:
                return
            if kind == 0 and self._original_clipboard is None and self.restore_clipboard:
                # A delayed reply to the initial GET_CLIPBOARD is still a
                # snapshot from before this SET_CLIPBOARD (same ordered stream).
                self._original_clipboard = value

    def paste(self, text: str, *, timeout: float = 3.0) -> None:
        """Paste Unicode into the current selection without saving the dialog."""
        self.set_clipboard(text, paste=True, timeout=timeout)

    @staticmethod
    def _touch_point(x: float, y: float, width: int, height: int) -> tuple[int, int]:
        if (not isinstance(width, int) or not isinstance(height, int)
                or not 1 <= width <= 65535 or not 1 <= height <= 65535):
            raise ValueError("Touch dimensions must be positive 16-bit integers")
        if not math.isfinite(x) or not math.isfinite(y) or not (0 <= x < width and 0 <= y < height):
            raise ValueError("Touch coordinates must lie inside the supplied screen dimensions")
        return min(round(x), width - 1), min(round(y), height - 1)

    def _touch(self, action: int, x: int, y: int, width: int, height: int) -> None:
        if self._socket is None:
            raise RuntimeError("Use ScrcpyClipboard inside a with block")
        # v4.0 app/src/control_msg.{h,c}: 32-byte INJECT_TOUCH_EVENT,
        # SC_POINTER_ID_GENERIC_FINGER=-2, and no mouse button flags. Pressure
        # is unsigned 0.16 fixed point: 0xffff represents full pressure.
        # Controller.java maps this pointer to TOOL_TYPE_FINGER/TOUCHSCREEN.
        pressure = 0 if action == 1 else 0xFFFF
        packet = TOUCH_PACKET.pack(2, action, GENERIC_FINGER_ID, x, y, width, height, pressure, 0, 0)
        self._socket.settimeout(3.0)
        self._socket.sendall(packet)

    def tap(
        self,
        x: float,
        y: float,
        width: int = 1080,
        height: int = 2404,
        hold: float = 0.08,
    ) -> None:
        """Send one finger DOWN, hold in seconds, then UP at the same point.

        Events use screenshot pixel coordinates. This does not wait for UI
        rendering or retry taps; the caller must inspect the resulting screen.
        """
        point = self._touch_point(x, y, width, height)
        if not math.isfinite(hold) or not 0 < hold <= 10:
            raise ValueError("Tap hold must be positive and no longer than 10 seconds")
        self._touch(0, *point, width, height)
        try:
            time.sleep(hold)
        finally:
            self._touch(1, *point, width, height)

    def swipe(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        duration: float = 0.35,
        *,
        width: int = 1080,
        height: int = 2404,
    ) -> None:
        """Send a single continuous finger gesture with 60 Hz linear moves.

        ``duration`` is in seconds. The same pointer stays down through all
        moves and is released at the endpoint; partial gestures are released
        at their last transmitted position if interrupted.
        """
        start = self._touch_point(x1, y1, width, height)
        end = self._touch_point(x2, y2, width, height)
        if not math.isfinite(duration) or not 0 < duration <= 10:
            raise ValueError("Swipe duration must be positive and no longer than 10 seconds")
        steps = max(2, math.ceil(duration * 60))
        last = start
        self._touch(0, *start, width, height)
        began = time.monotonic()
        try:
            for step in range(1, steps + 1):
                delay = began + duration * step / steps - time.monotonic()
                if delay > 0:
                    time.sleep(delay)
                fraction = step / steps
                point = (
                    round(start[0] + (end[0] - start[0]) * fraction),
                    round(start[1] + (end[1] - start[1]) * fraction),
                )
                self._touch(2, *point, width, height)
                last = point
        finally:
            self._touch(1, *last, width, height)

    def _stop_exact_remote_server(self) -> None:
        """Fallback for an unresponsive server; never use killall/pkill."""
        if self._scid is None:
            return
        token = f"scid={self._scid}"
        processes = self._adb("shell", "ps", "-A", "-o", "PID,ARGS", timeout=4.0)
        for line in processes.stdout.splitlines():
            parts = line.strip().split(None, 1)
            if len(parts) != 2 or not parts[0].isdigit():
                continue
            pid, command = parts
            words = command.split()
            if "com.genymobile.scrcpy.Server" not in words or token not in words:
                continue
            # Revalidate immediately before signalling in case a PID was reused.
            current = self._adb("shell", "cat", f"/proc/{pid}/cmdline", timeout=4.0, check=False)
            argv = current.stdout.split("\x00")
            if "com.genymobile.scrcpy.Server" in argv and token in argv:
                self._adb("shell", "kill", "-TERM", pid, timeout=4.0, check=False)

    def close(self) -> None:
        """Restore captured text and clean only this context's phone resources."""
        errors: list[str] = []

        def attempt(label, action):
            try:
                action()
                return True
            except Exception as error:
                errors.append(f"{label}: {type(error).__name__}")
                return False

        if self._socket is not None:
            if self.restore_clipboard and self._changed_clipboard and self._original_clipboard is not None:
                attempt("Could not restore initial clipboard",
                        lambda: self.set_clipboard(self._original_clipboard, timeout=2.0))
            connection, self._socket = self._socket, None
            # An already disconnected socket need not support shutdown.
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            except Exception as error:
                errors.append(f"Could not shut down socket: {type(error).__name__}")
            attempt("Could not close socket", connection.close)
        self._original_clipboard = None
        self._receive_buffer.clear()
        if self._process is not None:
            process, self._process = self._process, None
            try:
                process.wait(timeout=2.0)
                stopped = True
            except subprocess.TimeoutExpired:
                stopped = False
            except Exception as error:
                errors.append(f"Could not wait for scrcpy process: {type(error).__name__}")
                stopped = False
            if not stopped:
                attempt("Could not stop remote scrcpy process", self._stop_exact_remote_server)
                attempt("Could not terminate scrcpy process", process.terminate)
                try:
                    process.wait(timeout=2.0)
                    stopped = True
                except subprocess.TimeoutExpired:
                    pass
                except Exception as error:
                    errors.append(f"Could not wait for scrcpy process: {type(error).__name__}")
                if not stopped:
                    attempt("Could not kill scrcpy process", process.kill)
                    attempt("Could not reap scrcpy process", lambda: process.wait(timeout=2.0))
        if self._port is not None:
            port, self._port = self._port, None
            attempt(f"Could not remove ADB forward tcp:{port}",
                    lambda: self._adb("forward", "--remove", f"tcp:{port}", timeout=4.0))
        if self._remote_path is not None:
            remote_path, self._remote_path = self._remote_path, None
            attempt(f"Could not remove {remote_path}",
                    lambda: self._adb("shell", "rm", "-f", remote_path, timeout=4.0))
        if self._log is not None:
            log, self._log = self._log, None
            attempt("Could not close scrcpy log", log.close)
        self.cleanup_errors.extend(errors)
        for error in errors:
            # Warning-as-error settings must not replace the original failure.
            try:
                warnings.warn(error, RuntimeWarning, stacklevel=2)
            except Warning:
                pass

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()
