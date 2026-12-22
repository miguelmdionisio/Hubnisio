"""Cross-site request forgery: a request that changes data must come from the hub's own page.

Browsers send `Origin` with every such request and a page can't fake it. In development a request
without a session cookie (the development user, or a script) is let through, since the dev
server, the phone's build and the docs page each have their own origin.
"""

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from hubnisio.core.sessions import COOKIE
from hubnisio.core.settings import get_settings

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


class OriginCheck:
    """ASGI middleware: refuses cross-origin writes, and tells browsers not to keep replies."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_uncached(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                if not any(name.lower() == b"cache-control" for name, _ in headers):
                    headers.append((b"cache-control", b"no-store"))
                message["headers"] = headers
            await send(message)

        if scope["method"] not in SAFE_METHODS:
            headers = Headers(scope=scope)
            settings = get_settings()
            has_session = f"{COOKIE}=" in headers.get("cookie", "")
            needed = settings.environment != "development" or has_session
            if needed and headers.get("origin") != settings.public_origin:
                refused = JSONResponse(
                    {"detail": "This request didn't come from the hub's own page."}, 403
                )
                await refused(scope, receive, send_uncached)
                return
        await self.app(scope, receive, send_uncached)
