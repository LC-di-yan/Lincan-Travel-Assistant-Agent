"""Serve compiled assets without applying compression to streaming APIs."""
from pathlib import Path

from fastapi.staticfiles import StaticFiles
from starlette.datastructures import MutableHeaders
from starlette.middleware.gzip import GZipMiddleware


class _VaryAcceptEncoding:
    """Mark every asset response as varying by compression negotiation.

    ``GZipMiddleware`` only attaches ``Vary: Accept-Encoding`` on the path it
    actually compresses; a plain (identity) or small response falls through
    without it. A shared cache then cannot tell the two encodings apart and may
    hand a cached variant to the wrong client, so the marker is added here on
    responses that do not already carry it.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        async def send_with_vary(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(raw=message["headers"])
                if "accept-encoding" not in (headers.get("vary") or "").lower():
                    headers.add_vary_header("Accept-Encoding")
            await send(message)

        await self.app(scope, receive, send_with_vary)


def frontend_assets(directory: Path) -> GZipMiddleware:
    return _VaryAcceptEncoding(
        GZipMiddleware(StaticFiles(directory=directory), minimum_size=1024, compresslevel=5)
    )
