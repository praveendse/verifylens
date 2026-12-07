from functools import lru_cache
from typing import Annotated

from fastapi import Depends

from app.config import Settings
from app.services.health_service import SystemHealthService
from app.services.mail_service import MailSender, SmtpMailSender
from app.infra.db.database import engine
from app.services.pipeline_service import PipelineService
from app.services.concurrency import VerificationSlots
from app.services.verdict_cache import VerdictCache


def get_settings() -> Settings:
    return Settings()


def get_mail_sender(settings: Annotated[Settings, Depends(get_settings)]) -> MailSender:
    return SmtpMailSender(settings)


def get_pipeline_service() -> PipelineService:
    settings = Settings()
    cache = VerdictCache(engine) if settings.verdict_cache_enabled else None
    return PipelineService(settings=settings, verdict_cache=cache)


# One semaphore for the whole process, built at import. Not lru_cache: on a
# cold cache, simultaneous first requests can each build their own (found by
# the Locust load test: 4 searches ran with a limit of 3).
_settings = Settings()
_VERIFICATION_SLOTS = VerificationSlots(
    _settings.max_concurrent_searches, _settings.search_slot_wait_seconds,
)


def get_verification_slots() -> VerificationSlots:
    return _VERIFICATION_SLOTS


@lru_cache(maxsize=1)
def get_health_service() -> SystemHealthService:
    # Single shared instance so the external-check cache is shared across requests.
    return SystemHealthService(settings=Settings())
