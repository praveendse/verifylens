import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from security.secrets import validate_secrets
from app.infra.db.database import engine
from app.infra.db.migrations import upgrade_schema
from app.api.routes import router
from app.api.cache_headers import NoStoreApiMiddleware
from app.api.security_headers import SecurityHeadersMiddleware
from app.frontend import mount_frontend
from app.config import Settings
from app.api.search_routes import router as search_router
from app.api.history_routes import router as history_router
from app.api.auth_routes import router as auth_router
from app.api.user_routes import router as user_router
from app.api.admin_routes import router as admin_router
from app.api.password_reset_routes import router as password_reset_router
from app.services.password_reset_service import config_problem, purge_old_tokens
from app.services.refresh_token_service import purge_old as purge_old_refresh_tokens
from app.services.verdict_cache import purge_expired as purge_expired_verdicts
from app.services import gemini_usage
from app.services.gemini_pricing import PRICES


settings = Settings()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    validate_secrets()  # refuse to start with a missing/weak JWT secret
    upgrade_schema(engine)  # additive only: creates missing tables/columns
    purge_old_tokens(engine)  # PWR-16: drop reset tokens used/expired > 7 days ago
    purge_old_refresh_tokens(engine)  # AUTH-18
    purge_expired_verdicts(engine)  # verdict cache: drop entries older than 7 days
    gemini_usage.purge_old(engine)  # Gemini usage rows: keep 90 days
    gemini_usage.configure(engine)  # record every Gemini request from now on
    if settings.gemini_model not in PRICES:
        logger.warning("No price for Gemini model %s: the admin cost card leaves it out "
                       "(add it in gemini_pricing.py)", settings.gemini_model)
    problem = config_problem(Settings())
    if problem:
        logger.warning(problem)  # PWR-15: feature stays off until fixed
    yield
    gemini_usage.configure(None)


app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    lifespan=lifespan,
)
app.add_middleware(NoStoreApiMiddleware)  # per-user API data: never kept in browser caches
app.add_middleware(SecurityHeadersMiddleware)  # PLT-13: Content-Security-Policy on every response

for api_router in (
    router, search_router, history_router, auth_router, user_router, admin_router, password_reset_router,
):
    app.include_router(api_router, prefix="/api/v1")

# Keep last: its catch-all route must not shadow the API routes above.
mount_frontend(app, settings.frontend_dist)