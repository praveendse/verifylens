"""Reuse a Gemini verdict for an identical check, for up to 7 days.

The key is a sha256 of everything the verdict depends on:
  - the downloaded image bytes and the scraped article,
  - the mode, the Gemini model and thinking level,
  - the source of gemini_service.py and app/prompts (code and prompt files),
    so any prompt or validation change starts a fresh cache without anyone
    having to remember a version number.
A change to any input gives a new key, so an entry is never stale; it only
expires. Expired rows are ignored on read and deleted at startup.

The cache must never break a search: read and write errors are logged and the
search continues as if there were no cache.
"""
import hashlib
import inspect
import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import Engine, delete
from sqlmodel import Session

from app.dto.models import ArticleDTO, GeminiConfig, VerificationDTO, VerificationMode
from app.infra.db.models import VerdictCache as VerdictRow
from app import prompts
from app.services import gemini_service

logger = logging.getLogger(__name__)

TTL = timedelta(days=7)
KEY_FORMAT = 1  # bump if the key's own layout changes


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _source_hash(prompt_dir: Path = prompts.PROMPT_DIR) -> str | None:
    """Hash of the code and the prompt files a verdict depends on."""
    try:
        digest = hashlib.sha256()
        for module in (gemini_service, prompts):
            digest.update(inspect.getsource(module).encode())
        digest.update(prompts.fingerprint(prompt_dir).encode())
        return digest.hexdigest()
    except (OSError, TypeError):  # no .py source (e.g. bytecode-only install) or a missing file
        return None


_GEMINI_CODE = _source_hash()
if _GEMINI_CODE is None:
    logger.warning("gemini_service or prompt sources not readable: verdict cache disabled")


def cache_key(
    article: ArticleDTO, image_path: Path, mode: VerificationMode, config: GeminiConfig,
) -> str | None:
    """None when a safe key can't be built (then nothing is cached)."""
    if _GEMINI_CODE is None:
        return None
    parts = {
        "format": KEY_FORMAT,
        "gemini_code": _GEMINI_CODE,
        "model": config.model,
        "thinking_level": config.thinking_level,
        "mode": mode,
        "image_sha256": hashlib.sha256(image_path.read_bytes()).hexdigest(),
        "article": article.model_dump(mode="json"),
    }
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def _as_utc(value: datetime) -> datetime:
    # SQLite returns naive datetimes; they were stored as UTC.
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


class VerdictCache:
    def __init__(self, engine: Engine, ttl: timedelta = TTL, now=_utcnow):
        self.engine = engine
        self.ttl = ttl
        self.now = now

    def get(self, key: str) -> tuple[VerificationDTO, datetime] | None:
        """The cached verdict and when it was made, or None (miss, expired or error)."""
        try:
            with Session(self.engine) as session:
                row = session.get(VerdictRow, key)
                if row is None:
                    return None
                created = _as_utc(row.created_at)
                if self.now() - created >= self.ttl:
                    return None
                return VerificationDTO.model_validate_json(row.verification_json), created
        except Exception:
            logger.warning("Verdict cache read failed; calling Gemini", exc_info=True)
            return None

    def put(self, key: str, verification: VerificationDTO) -> None:
        try:
            with Session(self.engine) as session:
                # merge = insert or replace: two identical searches at once both succeed.
                session.merge(VerdictRow(
                    key=key,
                    verification_json=verification.model_dump_json(),
                    created_at=self.now(),
                ))
                session.commit()
        except Exception:
            logger.warning("Verdict cache write failed; result not cached", exc_info=True)


def purge_expired(engine: Engine, ttl: timedelta = TTL, now=_utcnow) -> int:
    """Delete entries older than ttl. Returns rows removed."""
    with Session(engine) as session:
        result = session.execute(delete(VerdictRow).where(VerdictRow.created_at < now() - ttl))
        session.commit()
        return result.rowcount
