"""Content Security Policy on every response (spec: platform.md PLT-13, PLT-14)."""
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest
from fastapi import APIRouter, FastAPI, HTTPException, Response
from fastapi.testclient import TestClient

from app.api.security_headers import CONTENT_SECURITY_POLICY, SecurityHeadersMiddleware
from app.frontend import mount_frontend
from app.main import app as real_app

EXPECTED_POLICY = (
    "default-src 'self'; script-src 'self'; style-src 'self'; "
    "img-src 'self' data: https://*.wikimedia.org; font-src 'self'; connect-src 'self'; "
    "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)
INDEX_HTML = Path(__file__).resolve().parents[2] / "frontend" / "index.html"


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>APP</html>", encoding="utf-8")
    (dist / "assets" / "app-123.js").write_text("console.log(1)", encoding="utf-8")

    app = FastAPI()
    app.add_middleware(SecurityHeadersMiddleware)
    api = APIRouter()

    @api.get("/data")
    def data():
        return {"ok": True}

    @api.get("/fails")
    def fails():
        raise HTTPException(status_code=401, detail="no")

    @api.get("/own")
    def own(response: Response):
        response.headers["Content-Security-Policy"] = "default-src 'none'"
        return {}

    app.include_router(api, prefix="/api/v1")
    mount_frontend(app, dist)
    return TestClient(app)


def csp(resp) -> str:
    return resp.headers["content-security-policy"]


def test_policy_is_the_one_in_the_spec():
    """PLT-13: the policy text matches the spec exactly."""
    assert CONTENT_SECURITY_POLICY == EXPECTED_POLICY


def test_policy_allows_no_inline_or_eval_scripts():
    """PLT-13, PLT-14: no escape hatches that would let an injected script run."""
    for loophole in ("unsafe-inline", "unsafe-eval", "nonce-", "sha256-", "*;", " http:", " https: "):
        assert loophole not in CONTENT_SECURITY_POLICY


@pytest.mark.parametrize("path", ["/", "/history/42", "/assets/app-123.js", "/assets/missing.js"])
def test_pages_and_static_files_carry_the_policy(client, path):
    """PLT-13: the page, client-side routes and static files (found or not)."""
    assert csp(client.get(path)) == EXPECTED_POLICY


@pytest.mark.parametrize("path", ["/api/v1/data", "/api/v1/fails", "/api/v1/missing"])
def test_api_success_and_errors_carry_the_policy(client, path):
    """PLT-13: API responses, including errors and unknown API paths."""
    assert csp(client.get(path)) == EXPECTED_POLICY


def test_route_that_sets_its_own_policy_keeps_it(client):
    """PLT-13: an explicit per-route policy is not overwritten."""
    assert csp(client.get("/api/v1/own")) == "default-src 'none'"


def test_real_app_sends_the_policy():
    """PLT-13: the middleware is registered on the real app."""
    assert csp(TestClient(real_app).get("/api/v1/health")) == EXPECTED_POLICY


class _InlineCodeFinder(HTMLParser):
    def __init__(self):
        super().__init__()
        self.problems: list[str] = []
        self._in_inline_script = False

    def handle_starttag(self, tag, attrs):
        names = {name.lower() for name, _ in attrs}
        if tag == "script" and "src" not in names:
            self._in_inline_script = True
        if tag == "style":
            self.problems.append("<style> element")
        if "style" in names:
            self.problems.append(f'style="" on <{tag}>')
        self.problems += [f"{n}= on <{tag}>" for n in names if re.fullmatch(r"on\w+", n)]

    def handle_data(self, data):
        if self._in_inline_script and data.strip():
            self.problems.append("inline <script>")

    def handle_endtag(self, tag):
        if tag == "script":
            self._in_inline_script = False


def test_frontend_index_has_no_inline_code():
    """PLT-14: inline code would be blocked by PLT-13, so it must not exist."""
    finder = _InlineCodeFinder()
    finder.feed(INDEX_HTML.read_text(encoding="utf-8"))
    assert finder.problems == []


def test_inline_code_finder_catches_each_kind():
    """PLT-14: the check above would actually notice inline code."""
    finder = _InlineCodeFinder()
    finder.feed('<script>alert(1)</script><style>p{}</style><p style="x" onclick="y"></p>'
                '<script type="module" src="/a.js"></script>')
    assert sorted(finder.problems) == sorted(
        ["inline <script>", "<style> element", 'style="" on <p>', "onclick= on <p>"]
    )
