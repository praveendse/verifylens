"""Gemini usage recording: one row per request, tokens and estimated cost."""
from types import SimpleNamespace

import pytest
from sqlmodel import Session, SQLModel, create_engine, select

from app.infra.db.models import GeminiCall
from app.services import gemini_usage
from test_gemini_service import (  # noqa: F401  (fixtures)
    ARTICLE, GOOD, api_error, cfg, fake_gemini, image, make_response,
)
from app.services.gemini_service import describe_image, verify_image
from google.genai import errors as genai_errors


@pytest.fixture
def recording(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'usage.db'}")
    SQLModel.metadata.create_all(engine)
    gemini_usage.configure(engine)
    yield engine
    gemini_usage.configure(None)


def rows(engine):
    with Session(engine) as session:
        return session.exec(select(GeminiCall).order_by(GeminiCall.id)).all()


def with_usage(response, prompt, output, thinking=None):
    response.usage_metadata = SimpleNamespace(
        prompt_token_count=prompt, candidates_token_count=output, thoughts_token_count=thinking,
    )
    return response


def test_successful_request_records_tokens(fake_gemini, image, recording):
    fake_gemini(with_usage(make_response(GOOD), 1200, 80, 300))
    verify_image(ARTICLE, image, cfg("gemini-test"))

    [row] = rows(recording)
    assert (row.model, row.purpose, row.mode, row.ok, row.accepted) == ("gemini-test", "verify", "standard", True, True)
    assert (row.input_tokens, row.output_tokens, row.thinking_tokens) == (1200, 80, 300)
    assert row.cost_usd is None  # gemini-test has no price
    assert row.search_id is None  # not inside a search


def test_priced_model_cost_and_search_link(fake_gemini, image, recording):
    # 1M input at $0.30 + (0.2M output + 0.2M thinking) at $2.50 = $1.30
    fake_gemini(with_usage(make_response(GOOD), 1_000_000, 200_000, 200_000))
    with gemini_usage.for_search(42):
        verify_image(ARTICLE, image, cfg("gemini-3.5-flash-lite"), blind_description="A logo.")

    [row] = rows(recording)
    assert row.cost_usd == pytest.approx(1.30)
    assert (row.search_id, row.mode) == (42, "thorough")


def test_failed_attempts_and_missing_metadata_are_recorded(fake_gemini, image, recording):
    busy = api_error(genai_errors.ServerError, 503, "UNAVAILABLE")
    fake_gemini(busy, make_response({"description": "A logo."}))  # no usage_metadata
    describe_image(image, cfg("gemini-test"))

    failed, ok = rows(recording)
    assert (failed.ok, failed.accepted, failed.purpose, failed.mode) == (False, False, "describe", "thorough")
    assert (ok.ok, ok.input_tokens, ok.output_tokens, ok.thinking_tokens) == (True, 0, 0, 0)


def test_rejected_answers_still_count(fake_gemini, image, recording):
    # Bad output is billed too: both attempts are recorded.
    fake_gemini(with_usage(make_response(text="not json"), 900, 10),
                with_usage(make_response(GOOD), 900, 70))
    verify_image(ARTICLE, image, cfg("gemini-test"))

    assert [(r.output_tokens, r.accepted) for r in rows(recording)] == [(10, False), (70, True)]


def test_not_configured_records_nothing(fake_gemini, image):
    fake_gemini(make_response(GOOD))
    verify_image(ARTICLE, image, cfg("gemini-test"))  # must not raise


def test_write_failure_never_breaks_the_search(fake_gemini, image, recording):
    gemini_usage.configure(create_engine("sqlite:///:memory:"))  # no table
    fake_gemini(make_response(GOOD))
    assert verify_image(ARTICLE, image, cfg("gemini-test")).model_dump() == GOOD
