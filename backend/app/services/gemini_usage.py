"""Record each Gemini API request (tokens, estimated cost) for the admin cost card.

The app turns recording on at startup with configure(engine). Until then
(scripts, unit tests) record() does nothing. Recording must never break a
search: write errors are logged and swallowed.

search_service wraps each search in for_search(id), so every request is
linked to the search that made it (for the cost per search).
"""
import logging
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone

from sqlalchemy import Engine, delete
from sqlmodel import Session

from app.infra.db.models import GeminiCall
from app.services.gemini_pricing import cost_usd

logger = logging.getLogger(__name__)

RETENTION = timedelta(days=90)

_engine: Engine | None = None
_search_id: ContextVar[int | None] = ContextVar("gemini_usage_search_id", default=None)


def configure(engine: Engine | None) -> None:
    """Start (engine) or stop (None) recording."""
    global _engine
    _engine = engine


@contextmanager
def for_search(search_id: int | None):
    """Link the Gemini requests made inside this block to one search."""
    token = _search_id.set(search_id)
    try:
        yield
    finally:
        _search_id.reset(token)


def _count(usage, name: str) -> int:
    value = getattr(usage, name, None) if usage is not None else None
    return value if isinstance(value, int) and value > 0 else 0


def record(*, model: str, purpose: str, mode: str, response=None,
           ok: bool = True, accepted: bool = True) -> None:
    """Save one request.

    response: the SDK response, None when the request itself failed (ok=False).
    accepted: False when the answer came back but failed our checks and was
    retried or dropped; it is still billed.
    """
    if _engine is None:
        return
    usage = getattr(response, "usage_metadata", None)
    tokens = {
        "input_tokens": _count(usage, "prompt_token_count"),
        "output_tokens": _count(usage, "candidates_token_count"),
        "thinking_tokens": _count(usage, "thoughts_token_count"),
    }
    row = GeminiCall(
        model=model, purpose=purpose, mode=mode, ok=ok, accepted=ok and accepted,
        search_id=_search_id.get(), cost_usd=cost_usd(model, **tokens), **tokens,
    )
    try:
        with Session(_engine) as session:
            session.add(row)
            session.commit()
    except Exception:
        logger.warning("Gemini usage not recorded", exc_info=True)


def purge_old(engine: Engine, retention: timedelta = RETENTION) -> int:
    """Delete rows older than retention. Returns rows removed."""
    cutoff = datetime.now(timezone.utc) - retention
    with Session(engine) as session:
        result = session.execute(delete(GeminiCall).where(GeminiCall.created_at < cutoff))
        session.commit()
        return result.rowcount
