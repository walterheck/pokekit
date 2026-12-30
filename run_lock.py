"""Hold an OS-managed lock so two runners cannot control one phone at once."""
from __future__ import annotations

import fcntl
import hashlib
import os
from pathlib import Path


class DeviceLock:
    """Exclude other runners for this serial in the same project directory.

    The lock is released when the descriptor closes, including on process exit.
    Keep the lock file in place: unlinking it would let another process lock a
    different inode while an existing runner still holds the original lock.
    """

    def __init__(self, directory: Path, serial: str):
        key = hashlib.sha256(serial.encode('utf-8')).hexdigest()
        self.path = directory / (key + '.lock')
        self._stream = None

    def __enter__(self):
        if self._stream is not None:
            raise RuntimeError('Device lock is already held by this context')
        self.path.parent.mkdir(parents=True, exist_ok=True)
        stream = self.path.open('a+', encoding='utf-8')
        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            stream.seek(0)
            stream.truncate()
            stream.write(f'{os.getpid()}\n')
            stream.flush()
        except BlockingIOError:
            stream.close()
            raise RuntimeError('Another runner is already using this device in this project; stop it before starting again') from None
        except BaseException:
            stream.close()
            raise
        self._stream = stream
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        if self._stream is not None:
            self._stream.close()
            self._stream = None
