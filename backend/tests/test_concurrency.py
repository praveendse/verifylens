"""Concurrency guards: per-key locks, the verification semaphore, and
identical checks arriving together calling Gemini once (real threads, fakes
for the browser and Gemini, a real throwaway SQLite cache)."""
import threading
import time
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from sqlmodel import SQLModel, create_engine

from app.config import Settings
from app.services import pipeline_service
from app.services.concurrency import KeyedLocks, SearchBusyError, VerificationSlots
from app.services.pipeline_service import PipelineService
from app.services.verdict_cache import VerdictCache

ARTICLE = {
    "title": "Eiffel Tower", "paragraph": "A lattice tower in Paris.",
    "source_url": "https://en.wikipedia.org/wiki/Eiffel_Tower",
    "image_url": "https://upload.wikimedia.org/Tour_Eiffel.jpg", "fields": {},
}


def run_together(n, fn):
    """Start n threads at the same moment; re-raise the first error."""
    start, errors = threading.Barrier(n), []

    def worker(i):
        start.wait()
        try:
            fn(i)
        except Exception as exc:  # pragma: no cover - reported below
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    if errors:
        raise errors[0]


class Peak:
    """Counts how many callers are inside at once."""

    def __init__(self):
        self.now = self.max = 0
        self._lock = threading.Lock()

    @contextmanager
    def inside(self):
        with self._lock:
            self.now += 1
            self.max = max(self.max, self.now)
        try:
            yield
        finally:
            with self._lock:
                self.now -= 1


# ---- KeyedLocks --------------------------------------------------------------

def test_same_key_runs_one_at_a_time_and_is_cleaned_up():
    locks, peak = KeyedLocks(), Peak()

    def work(_):
        with locks.hold("k"), peak.inside():
            time.sleep(0.02)

    run_together(5, work)
    assert peak.max == 1
    assert len(locks) == 0  # no lock left behind


def test_different_keys_run_in_parallel():
    locks, peak = KeyedLocks(), Peak()

    def work(i):
        with locks.hold(f"k{i}"), peak.inside():
            time.sleep(0.1)

    run_together(4, work)
    assert peak.max == 4


def test_lock_released_when_body_raises():
    locks = KeyedLocks()
    with pytest.raises(RuntimeError):
        with locks.hold("k"):
            raise RuntimeError("Gemini down")
    assert len(locks) == 0
    with locks.hold("k"):  # not stuck
        pass


# ---- VerificationSlots -------------------------------------------------------

def test_slots_cap_concurrency():
    slots, peak = VerificationSlots(limit=2, wait_seconds=5), Peak()

    def work(_):
        with slots.acquire(), peak.inside():
            time.sleep(0.05)

    run_together(6, work)
    assert peak.max == 2


def test_full_slots_raise_busy_after_wait():
    slots = VerificationSlots(limit=1, wait_seconds=0.05)
    with slots.acquire():
        started = time.monotonic()
        with pytest.raises(SearchBusyError) as exc:
            with slots.acquire():
                pass
        assert time.monotonic() - started >= 0.05
    assert exc.value.retry_after == 0.05
    with slots.acquire():  # released after the error
        pass


def test_slot_released_when_body_raises():
    slots = VerificationSlots(limit=1, wait_seconds=0)
    with pytest.raises(ValueError):
        with slots.acquire():
            raise ValueError
    with slots.acquire():
        pass


# ---- Pipeline: identical checks together ------------------------------------

@pytest.fixture(autouse=True)
def no_browser(monkeypatch):
    @contextmanager
    def fake_playwright():
        browser = SimpleNamespace(new_page=lambda: object(), close=lambda: None)
        yield SimpleNamespace(chromium=SimpleNamespace(launch=lambda **_: browser))
    monkeypatch.setattr(pipeline_service, "sync_playwright", fake_playwright)


@pytest.fixture
def cache(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'c.db'}", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)
    yield VerdictCache(engine)
    engine.dispose()


def pipeline(cache, gemini_calls, *, fail=False, image=b"jpg"):
    def downloader(page, url, folder):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "i.jpg").write_bytes(image)
        return folder / "i.jpg"

    def verifier(article, image_path, config, *, blind_description=None):
        gemini_calls.append(1)
        time.sleep(0.1)  # slow, like the real call: the others arrive meanwhile
        if fail:
            raise RuntimeError("Gemini down")
        return {"description": "A tower.", "matches": True, "reason": "It is the tower."}

    return PipelineService(
        Settings(gemini_api_key="k"), scraper=lambda page, topic: dict(ARTICLE),
        downloader=downloader, verifier=verifier, verdict_cache=cache,
        verdict_locks=KeyedLocks(),
    )


def test_identical_checks_together_call_gemini_once(cache, tmp_path):
    calls, results = [], {}
    service = pipeline(cache, calls)

    def search(i):
        results[i] = service.generate_with_details("Eiffel Tower", tmp_path / f"w{i}")

    run_together(5, search)
    assert len(calls) == 1
    cached = [r for r in results.values() if r.verdict_cached_at is not None]
    assert len(cached) == 4  # the waiters got the first one's verdict
    assert len(service.verdict_locks) == 0


def test_different_images_are_not_serialised(cache, tmp_path):
    calls, locks = [], KeyedLocks()
    services = [pipeline(cache, calls, image=f"img{i}".encode()) for i in range(3)]
    for s in services:
        s.verdict_locks = locks
    started = time.monotonic()
    run_together(3, lambda i: services[i].generate_with_details("T", tmp_path / f"w{i}"))
    assert len(calls) == 3
    assert time.monotonic() - started < 0.25  # in parallel, not 3 x 0.1 s


def test_after_a_gemini_failure_the_next_waiter_tries_again(cache, tmp_path):
    calls = []
    failing = pipeline(cache, calls, fail=True)
    with pytest.raises(RuntimeError):
        failing.generate_with_details("T", tmp_path / "a")
    ok = pipeline(cache, calls)
    ok.verdict_locks = failing.verdict_locks
    assert ok.generate_with_details("T", tmp_path / "b").verdict_cached_at is None
    assert len(calls) == 2


def test_no_cache_means_no_lock(tmp_path):
    calls = []
    service = pipeline(None, calls)
    run_together(3, lambda i: service.generate_with_details("T", tmp_path / f"w{i}"))
    assert len(calls) == 3


# ---- Search service: no pooled connection held while waiting -----------------

def test_search_waiting_for_a_slot_holds_no_db_connection(tmp_path):
    """Regression (Locust): ~25 waiting searches held the 15-connection pool,
    so history pages queued for seconds."""
    from sqlmodel import Session, select

    from app.dto.models import SearchRequest
    from app.infra.db.models import User
    from app.services import search_service

    engine = create_engine(f"sqlite:///{tmp_path / 's.db'}")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(User(username="u", hashed_password="x", role="user"))
        session.commit()
        user = session.exec(select(User)).one()  # like get_current_user: a read transaction
        assert session.in_transaction()

        class CheckingSlots:
            @contextmanager
            def acquire(self):
                assert not session.in_transaction()  # connection back in the pool
                raise SearchBusyError(retry_after=1)
                yield  # pragma: no cover

        with pytest.raises(SearchBusyError):
            search_service.run_search(session, None, user, SearchRequest(topic="T"), CheckingSlots())
    engine.dispose()
