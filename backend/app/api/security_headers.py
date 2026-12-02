"""Content-Security-Policy on every response (spec: platform.md PLT-13).

The browser enforces it: only script files from this origin run (an injected
<script> or onerror= is blocked), images load only from here, data: URLs and
Wikimedia, and no other site may frame the app. The React build has no inline
code (PLT-14), so no 'unsafe-inline', nonce or hash is needed.
A response that sets its own Content-Security-Policy keeps it.
"""
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

CONTENT_SECURITY_POLICY = "; ".join([
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self'",
    "img-src 'self' data: https://*.wikimedia.org",  # report images: thumb./upload.wikimedia.org
    "font-src 'self'",
    "connect-src 'self'",
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'self'",
    "frame-ancestors 'none'",  # no clickjacking
])


class SecurityHeadersMiddleware:
    """Plain ASGI middleware (like NoStoreApiMiddleware): only edits headers."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_header(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
            await send(message)

        await self.app(scope, receive, send_with_header)
