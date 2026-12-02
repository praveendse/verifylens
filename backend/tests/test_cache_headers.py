"""Cache-Control: no-store on API responses (NoStoreApiMiddleware)."""
from fastapi import APIRouter, FastAPI, HTTPException, Response
from fastapi.testclient import TestClient

from app.api.cache_headers import NoStoreApiMiddleware
from app.main import app as real_app


def make_app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(NoStoreApiMiddleware)
    api = APIRouter()

    @api.get("/data")
    def data():
        return {"secret": "per-user"}

    @api.get("/fails")
    def fails():
        raise HTTPException(status_code=401, detail="no")

    @api.get("/own")
    def own(response: Response):
        response.headers["Cache-Control"] = "max-age=60"
        return {}

    app.include_router(api, prefix="/api/v1")

    @app.get("/page")
    def page():
        return {}

    return app


def test_api_success_and_errors_are_no_store():
    client = TestClient(make_app())
    assert client.get("/api/v1/data").headers["cache-control"] == "no-store"
    assert client.get("/api/v1/fails").headers["cache-control"] == "no-store"
    assert client.get("/api/v1/missing").headers["cache-control"] == "no-store"


def test_route_own_header_is_kept_and_non_api_untouched():
    client = TestClient(make_app())
    assert client.get("/api/v1/own").headers["cache-control"] == "max-age=60"
    assert "cache-control" not in client.get("/page").headers


def test_real_app_registers_it(monkeypatch):
    # App startup validates secrets; don't depend on a developer's local .env.
    monkeypatch.setenv("JWT_SECRET_KEY", "test-key-only-do-not-use-in-production-very-long-secret-123")
    with TestClient(real_app) as client:
        assert client.get("/api/v1/health").headers["cache-control"] == "no-store"
