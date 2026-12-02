from functools import lru_cache
from typing import Annotated

from fastapi import Depends

from app.config import Settings
from app.services.health_service import SystemHealthService
from app.services.mail_service import MailSender, SmtpMailSender
from app.infra.db.database import engine
from app.services.pipeline_service import PipelineService
from app.services.verdict_cache import VerdictCache


def get_settings() -> Settings:
    return Settings()


def get_mail_sender(settings: Annotated[Settings, Depends(get_settings)]) -> MailSender:
    return SmtpMailSender(settings)


def get_pipeline_service() -> PipelineService:
    settings = Settings()
    cache = VerdictCache(engine) if settings.verdict_cache_enabled else None
    return PipelineService(settings=settings, verdict_cache=cache)


@lru_cache(maxsize=1)
def get_health_service() -> SystemHealthService:
    # Single shared instance so the external-check cache is shared across requests.
    return SystemHealthService(settings=Settings())
