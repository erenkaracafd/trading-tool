"""Cross-platform process and thread-level advisory file locking.

Neutral module providing concurrency-safe file locking independent of execution or decision domains.
"""

from __future__ import annotations

import os
import sys
import threading
import time
from typing import Optional


_process_locks: dict[str, threading.Lock] = {}
_process_locks_guard = threading.Lock()


def _get_process_lock(path: str) -> threading.Lock:
    norm = os.path.abspath(path)
    with _process_locks_guard:
        if norm not in _process_locks:
            _process_locks[norm] = threading.Lock()
        return _process_locks[norm]


class FileLock:
    """Cross-platform advisory file lock using msvcrt (Windows) and fcntl (POSIX)."""

    def __init__(self, lock_path: str, timeout: float = 10.0, poll_interval: float = 0.02):
        self.lock_path = lock_path
        self.timeout = timeout
        self.poll_interval = poll_interval
        self._thread_lock = _get_process_lock(lock_path)
        self._fd: Optional[int] = None

    def __enter__(self):
        acquired = self._thread_lock.acquire(timeout=self.timeout)
        if not acquired:
            raise TimeoutError(f"could not acquire thread lock on '{self.lock_path}' within {self.timeout}s")

        try:
            start_time = time.time()
            parent_dir = os.path.dirname(self.lock_path)
            if parent_dir and not os.path.exists(parent_dir):
                try:
                    os.makedirs(parent_dir, exist_ok=True)
                except OSError:
                    pass

            self._fd = os.open(self.lock_path, os.O_CREAT | os.O_RDWR)

            while True:
                try:
                    if sys.platform == "win32":
                        import msvcrt
                        msvcrt.locking(self._fd, msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return self
                except (OSError, IOError):
                    if time.time() - start_time >= self.timeout:
                        raise TimeoutError(f"could not acquire file lock on '{self.lock_path}' within {self.timeout}s")
                    time.sleep(self.poll_interval)
        except BaseException:
            if self._fd is not None:
                try:
                    os.close(self._fd)
                except OSError:
                    pass
                self._fd = None
            self._thread_lock.release()
            raise


    def __exit__(self, exc_type, exc_val, exc_tb):
        if self._fd is not None:
            try:
                if sys.platform == "win32":
                    import msvcrt
                    try:
                        msvcrt.locking(self._fd, msvcrt.LK_UNLCK, 1)
                    except (OSError, IOError):
                        pass
                else:
                    import fcntl
                    try:
                        fcntl.flock(self._fd, fcntl.LOCK_UN)
                    except (OSError, IOError):
                        pass
            finally:
                try:
                    os.close(self._fd)
                except OSError:
                    pass
                self._fd = None
        self._thread_lock.release()
