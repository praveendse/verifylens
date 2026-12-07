"""Concurrency guards for the search pipeline (one server process).

- KeyedLocks: identical checks that arrive together run Gemini once. The
  first one holds the lock for its cache key; the others wait, then find its
  verdict in the cache (the second cache check in pipeline_service).
- VerificationSlots: at most N searches run Chromium and Gemini at once, so a
  burst can't exhaust the container's memory. A search waits up to
  `wait_seconds` for a slot, then fails with SearchBusyError (HTTP 503).

Both live in process memory, like the rate limits: correct only while the app
runs as one process (see the Dockerfile).
"""
import threading
from collections.abc import Iterator
from contextlib import contextmanager


class SearchBusyError(Exception):
    """Every verification slot stayed busy for the whole wait."""

    def __init__(self, retry_after: float):
        super().__init__("All verification slots are busy")
        self.retry_after = retry_after


class KeyedLocks:
    """One lock per key, created on first use and dropped when nobody holds or waits for it."""

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._locks: dict[str, tuple[threading.Lock, int]] = {}  # key -> (lock, users)

    @contextmanager
    def hold(self, key: str) -> Iterator[None]:
        with self._guard:
            lock, users = self._locks.get(key, (threading.Lock(), 0))
            self._locks[key] = (lock, users + 1)
        try:
            with lock:
                yield
        finally:
            with self._guard:
                lock, users = self._locks[key]
                if users == 1:
                    del self._locks[key]
                else:
                    self._locks[key] = (lock, users - 1)

    def __len__(self) -> int:
        with self._guard:
            return len(self._locks)


class VerificationSlots:
    """A bounded semaphore with a wait limit."""

    def __init__(self, limit: int, wait_seconds: float):
        self.limit = limit
        self.wait_seconds = wait_seconds
        self._semaphore = threading.BoundedSemaphore(limit)

    @contextmanager
    def acquire(self) -> Iterator[None]:
        if not self._semaphore.acquire(timeout=self.wait_seconds):
            raise SearchBusyError(retry_after=self.wait_seconds)
        try:
            yield
        finally:
            self._semaphore.release()
