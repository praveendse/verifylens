"""Verdict cache: reuse a Gemini verdict for an identical check for 7 days.

Browser, scraper, downloader and Gemini are fakes; the cache uses a real
throwaway SQLite database.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlmodel import Session, SQLModel, create_engine, select

from app.api import dependencies
from app.config import Settings
from app.infra.db.migrations import upgrade_schema
from app.infra.db.models import VerdictCache as VerdictRow
from app.services import pipeline_service
from app.services.pipeline_service import PipelineService
from app.services.verdict_cache import TTL, VerdictCache, purge_expired

ARTICLE = {
    "title": "Eiffel Tower", "paragraph": "The Eiffel Tower is a lattice tower in Paris.",
    "source_url": "https://en.wikipedia.org/wiki/Eiffel_Tower",
    "image_url": "https://upload.wikimedia.org/Tour_Eiffel.jpg", "fields": {},
    "image_caption": "Eiffel Tower from the Champ de Mars", "image_alt": None, "image_file": None,
}
NOW = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def no_browser(monkeypatch):
    @contextmanager
    def fake_playwright():
        browser = SimpleNamespace(new_page=lambda: object(), close=lambda: None)
        yield SimpleNamespace(chromium=SimpleNamespace(launch=lambda **_: browser))
    monkeypatch.setattr(pipeline_service, "sync_playwright", fake_playwright)


@pytest.fixture
def engine(tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path / 'cache.db'}")
    SQLModel.metadata.create_all(eng)
    return eng


class Clock:
    def __init__(self):
        self.now = NOW

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


class World:
    """Inputs the fakes return; tests change them between searches."""

    def __init__(self):
        self.article = dict(ARTICLE)
        self.image = b"jpg-bytes"
        self.calls = []
        self.fail = False


@pytest.fixture
def world():
    return World()


def make(world, cache, *, model="gemini-3.5-flash-lite"):
    def downloader(page, url, folder):
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "image.jpg"
        path.write_bytes(world.image)
        return path

    def describer(image_path, config):
        world.calls.append("describe")
        return "A wrought-iron lattice tower."

    def verifier(article, image_path, config, *, blind_description=None):
        world.calls.append("verify")
        if world.fail:
            raise RuntimeError("Gemini down")
        return {"description": blind_description or "A tall tower.", "matches": True, "reason": "It is the tower."}

    return PipelineService(
        Settings(gemini_api_key="test-key", gemini_model=model),
        scraper=lambda page, topic: dict(world.article),
        downloader=downloader, verifier=verifier, describer=describer,
        verdict_cache=cache,
    )


def run(world, cache, tmp_path, mode="standard", **kw):
    return make(world, cache, **kw).generate_with_details("Eiffel Tower", tmp_path / "work", mode=mode)


def rows(engine):
    with Session(engine) as s:
        return s.exec(select(VerdictRow)).all()


def test_identical_check_reuses_verdict(engine, clock, world, tmp_path):
    cache = VerdictCache(engine, now=clock)
    first = run(world, cache, tmp_path)
    assert world.calls == ["verify"]
    assert first.verdict_cached_at is None
    assert "Cached verdict" not in first.report_path.read_text()

    clock.now = NOW + timedelta(hours=3)
    second = run(world, cache, tmp_path)
    assert world.calls == ["verify"]  # Gemini not called again
    assert second.verification == first.verification
    assert second.verdict_cached_at == NOW
    assert "**Cached verdict:** reused from an identical check on 2026-12-02 12:00 UTC" in (
        second.report_path.read_text()
    )
    assert len(rows(engine)) == 1


@pytest.mark.parametrize("change", ["image", "article", "mode", "model"])
def test_any_input_change_is_a_miss(engine, clock, world, tmp_path, change):
    cache = VerdictCache(engine, now=clock)
    run(world, cache, tmp_path)
    world.calls.clear()

    kw, mode = {}, "standard"
    if change == "image":
        world.image = b"a-different-image"
    elif change == "article":
        world.article["paragraph"] = "Edited paragraph."
    elif change == "mode":
        mode = "thorough"
    else:
        kw["model"] = "gemini-3.8-flash"

    result = run(world, cache, tmp_path, mode=mode, **kw)
    assert "verify" in world.calls
    assert result.verdict_cached_at is None
    assert len(rows(engine)) == 2


def test_thorough_hit_skips_both_calls_but_still_checks_labels(engine, clock, world, tmp_path):
    cache = VerdictCache(engine, now=clock)
    first = run(world, cache, tmp_path, mode="thorough")
    assert world.calls == ["describe", "verify"]

    second = run(world, cache, tmp_path, mode="thorough")
    assert world.calls == ["describe", "verify"]
    assert second.verification.description == "A wrought-iron lattice tower."
    assert second.labels == first.labels and second.labels.status == "agrees"


def test_entry_expires_after_seven_days(engine, clock, world, tmp_path):
    cache = VerdictCache(engine, now=clock)
    run(world, cache, tmp_path)

    clock.now = NOW + TTL - timedelta(seconds=1)
    run(world, cache, tmp_path)
    assert world.calls == ["verify"]

    clock.now = NOW + TTL
    result = run(world, cache, tmp_path)
    assert world.calls == ["verify", "verify"]
    assert result.verdict_cached_at is None
    # The fresh verdict replaced the expired one.
    assert len(rows(engine)) == 1


def test_purge_removes_only_expired(engine, clock, world, tmp_path):
    cache = VerdictCache(engine, now=clock)
    run(world, cache, tmp_path)                      # made at NOW
    clock.now = NOW + timedelta(days=5)
    world.image = b"second"
    run(world, cache, tmp_path)                      # made at NOW + 5 days

    removed = purge_expired(engine, now=lambda: NOW + timedelta(days=8))
    assert removed == 1
    assert [_as_utc(r.created_at) for r in rows(engine)] == [NOW + timedelta(days=5)]


def _as_utc(value):
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def test_failed_gemini_call_is_not_cached(engine, clock, world, tmp_path):
    cache = VerdictCache(engine, now=clock)
    world.fail = True
    with pytest.raises(RuntimeError):
        run(world, cache, tmp_path)
    assert rows(engine) == []

    world.fail = False
    run(world, cache, tmp_path)
    assert world.calls == ["verify", "verify"]


def test_broken_cache_never_breaks_a_search(engine, clock, world, tmp_path, caplog):
    cache = VerdictCache(engine, now=clock)
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE verdictcache"))

    result = run(world, cache, tmp_path)
    assert world.calls == ["verify"]
    assert result.verification.matches is True
    assert "Verdict cache read failed" in caplog.text
    assert "Verdict cache write failed" in caplog.text


def test_no_cache_always_calls_gemini(world, tmp_path):
    run(world, None, tmp_path)
    run(world, None, tmp_path)
    assert world.calls == ["verify", "verify"]


def test_setting_turns_cache_off(monkeypatch):
    monkeypatch.setenv("VERDICT_CACHE_ENABLED", "false")
    assert dependencies.get_pipeline_service().verdict_cache is None
    monkeypatch.setenv("VERDICT_CACHE_ENABLED", "true")
    assert isinstance(dependencies.get_pipeline_service().verdict_cache, VerdictCache)


def test_schema_upgrade_adds_table_to_existing_database(tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE unrelated (id INTEGER PRIMARY KEY)"))
    upgrade_schema(eng)
    with eng.connect() as conn:
        names = {r[0] for r in conn.execute(text("SELECT name FROM sqlite_master WHERE type='table'"))}
    assert "verdictcache" in names
