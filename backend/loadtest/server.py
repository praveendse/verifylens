"""VerifyLens with a fake pipeline, for Locust load tests. Never deploy this.

The real app runs (auth, rate limits, semaphore, per-key locks, verdict cache,
SQLite in WAL mode); only Chromium, Wikipedia and Gemini are replaced by fakes
that sleep for realistic times. Nothing leaves the machine and nothing costs money.

    cd backend && python loadtest/server.py           # http://127.0.0.1:8100
    GET /loadtest/stats                                # what the fakes saw

Uses a throwaway database and its own users loadtest0..N (password below).
"""
import os
import sys
import tempfile
import threading
import time
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from types import SimpleNamespace

# Settings are read at import time, so set the environment first.
_DB_DIR = tempfile.mkdtemp(prefix="verifylens-loadtest-")
os.environ.update({
    "DATABASE_PATH": str(Path(_DB_DIR) / "loadtest.db"),
    "JWT_SECRET_KEY": "loadtest-only-secret-not-for-production-0123456789",
    "GEMINI_API_KEY": "fake-key-loadtest",        # the fakes never use it
    "REFRESH_COOKIE_SECURE": "false",
    "PASSWORD_RESET_ENABLED": "false",
    # Locust users all sign in from 127.0.0.1: lift the login and per-user limits
    # so the test reaches the parts under test.
    "LOGIN_ATTEMPTS_PER_IP_PER_MINUTE": "100000",
    "LOGIN_ATTEMPTS_PER_USERNAME_PER_MINUTE": "1000",
    "SEARCHES_PER_USER_PER_MINUTE": "1000",
    # Under test; override from the shell.
    "SEARCHES_GLOBAL_PER_MINUTE": os.environ.get("SEARCHES_GLOBAL_PER_MINUTE", "40"),
    "MAX_CONCURRENT_SEARCHES": os.environ.get("MAX_CONCURRENT_SEARCHES", "3"),
    "SEARCH_SLOT_WAIT_SECONDS": os.environ.get("SEARCH_SLOT_WAIT_SECONDS", "5"),
})
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import uvicorn  # noqa: E402
from sqlmodel import Session, SQLModel  # noqa: E402

from app.api.dependencies import get_pipeline_service  # noqa: E402
from app.config import Settings  # noqa: E402
from app.infra.db.database import engine  # noqa: E402
from app.infra.db.models import User  # noqa: E402
from app.main import app  # noqa: E402
from app.services import pipeline_service  # noqa: E402
from app.services.pipeline_service import PipelineService  # noqa: E402
from app.services.verdict_cache import VerdictCache  # noqa: E402
from security.passwords import hash_password  # noqa: E402

USERS = int(os.environ.get("LOADTEST_USERS", "50"))
PASSWORD = "loadtest-password-123"
SCRAPE_SECONDS = float(os.environ.get("FAKE_SCRAPE_SECONDS", "1.0"))
GEMINI_SECONDS = float(os.environ.get("FAKE_GEMINI_SECONDS", "2.0"))


class Stats:
    def __init__(self):
        self._lock = threading.Lock()
        self.pipelines = self.inside = self.peak_inside = 0
        self.gemini_calls: dict[str, int] = {}

    @contextmanager
    def pipeline(self):
        with self._lock:
            self.pipelines += 1
            self.inside += 1
            self.peak_inside = max(self.peak_inside, self.inside)
        try:
            yield
        finally:
            with self._lock:
                self.inside -= 1

    def gemini(self, title: str):
        with self._lock:
            self.gemini_calls[title] = self.gemini_calls.get(title, 0) + 1


stats = Stats()


@contextmanager
def fake_playwright():
    """Stands in for Chromium; the time it would take is in the fake scraper."""
    with stats.pipeline():
        browser = SimpleNamespace(new_page=lambda: object(), close=lambda: None)
        yield SimpleNamespace(chromium=SimpleNamespace(launch=lambda **_: browser))


pipeline_service.sync_playwright = fake_playwright


def fake_scraper(page, topic):
    time.sleep(SCRAPE_SECONDS)
    slug = topic.replace(" ", "_")
    return {
        "title": topic, "paragraph": f"{topic} is a test article.",
        "source_url": f"https://en.wikipedia.org/wiki/{slug}",
        "image_url": f"https://upload.wikimedia.org/{slug}.jpg", "fields": {},
    }


def fake_downloader(page, url, folder):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "image.jpg"
    path.write_bytes(url.encode())  # same topic -> same bytes -> same cache key
    return path


def fake_verifier(article, image_path, config, *, blind_description=None):
    stats.gemini(article.title)
    time.sleep(GEMINI_SECONDS)
    return {"description": "A test image.", "matches": True, "reason": "Fake verdict."}


def fake_describer(image_path, config):
    time.sleep(GEMINI_SECONDS / 2)
    return "A test image."


def fake_pipeline() -> PipelineService:
    settings = Settings()
    return PipelineService(
        settings=settings, scraper=fake_scraper, downloader=fake_downloader,
        verifier=fake_verifier, describer=fake_describer,
        verdict_cache=VerdictCache(engine) if settings.verdict_cache_enabled else None,
    )


app.dependency_overrides[get_pipeline_service] = fake_pipeline


def loadtest_stats():
    s = Settings()
    return {
        "max_concurrent_searches": s.max_concurrent_searches,
        "searches_global_per_minute": s.searches_global_per_minute,
        "pipelines_started": stats.pipelines,
        "peak_concurrent_pipelines": stats.peak_inside,
        "gemini_calls_total": sum(stats.gemini_calls.values()),
        "gemini_calls_by_topic": stats.gemini_calls,
    }


_app_lifespan = app.router.lifespan_context


@asynccontextmanager
async def _lifespan(a):
    # Optional: size of the threadpool that runs sync routes (Starlette default 40).
    tokens = os.environ.get("THREADPOOL_TOKENS")
    if tokens:
        import anyio.to_thread
        anyio.to_thread.current_default_thread_limiter().total_tokens = int(tokens)
    async with _app_lifespan(a) as state:
        yield state


app.router.lifespan_context = _lifespan


app.add_api_route("/loadtest/stats", loadtest_stats, methods=["GET"])
app.router.routes.insert(0, app.router.routes.pop())  # ahead of the SPA catch-all


def create_users():
    SQLModel.metadata.create_all(engine)
    hashed = hash_password(PASSWORD)  # one Argon2 hash for all: setup stays fast
    with Session(engine) as s:
        for i in range(USERS):
            s.add(User(username=f"loadtest{i}", hashed_password=hashed, role="user"))
        s.commit()


if __name__ == "__main__":
    create_users()
    print(f"Load-test database: {os.environ['DATABASE_PATH']}")
    # One process, like production (see the Dockerfile).
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PORT", "8100")), log_level="warning")
