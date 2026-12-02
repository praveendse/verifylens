"""Cache-Control: no-store on every API response.

API responses hold per-user data behind a login (history, reports, users).
no-store tells browsers and any proxy not to keep a copy, so nothing is left
on disk for the next person using the same computer after logout.
A route that sets its own Cache-Control keeps it.
"""
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

API_PREFIX = "/api/"


class NoStoreApiMiddleware:
    """Plain ASGI middleware (not BaseHTTPMiddleware): it only edits headers,
    so streaming and background tasks are unaffected."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith(API_PREFIX):
            await self.app(scope, receive, send)
            return

        async def send_with_header(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.setdefault("Cache-Control", "no-store")
            await send(message)

        await self.app(scope, receive, send_with_header)
