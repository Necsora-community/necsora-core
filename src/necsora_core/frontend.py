"""Serves the built frontend of a component, when its image carries it.

Only `/`, `/config.js` and `/assets/*`, so that no API route is shadowed. What depends on the
installation is given to the pages at run time in `/config.js`: the same image works everywhere.
The addresses in the pages are relative, so that they also work under a gateway path."""

import base64
import binascii
import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .settings import ConfigurationError


def clerk_host(key: str) -> str:
    """The host of the Clerk instance, written in its publishable key: pk_test_<base64(host$)>."""
    match = re.fullmatch(r"pk_(?:test|live)_([A-Za-z0-9+/=_-]+)", key)
    host = ""
    if match:
        encoded = match[1] + "=" * (-len(match[1]) % 4)
        try:
            host = base64.urlsafe_b64decode(encoded).decode()
        except (binascii.Error, UnicodeDecodeError):
            host = ""
    if not re.fullmatch(r"[a-z0-9.-]+\$", host):
        raise ConfigurationError("The publishable key of Clerk is not valid")
    return host[:-1]


def security_headers(clerk_key: str = "") -> dict[str, str]:
    """The headers of the pages; Clerk is allowed only when it is used."""
    script = style = img = connect = extra = ""
    if clerk_key:
        host = f"https://{clerk_host(clerk_key)}"
        script = f" {host} https://challenges.cloudflare.com https://*.protect.clerk.com"
        style = " 'unsafe-inline'"
        img = " https://img.clerk.com"
        connect = f" {host} https://*.protect.clerk.com:*"
        extra = (
            "; frame-src https://challenges.cloudflare.com https://*.protect.clerk.com"
            "; worker-src 'self' blob:"
        )
    policy = (
        f"default-src 'self'; script-src 'self'{script}; style-src 'self'{style}; "
        f"img-src 'self' data:{img}; font-src 'self'; connect-src 'self'{connect}; "
        "frame-ancestors 'none'; base-uri 'self'; form-action 'self'; "
        f"object-src 'none'{extra}"
    )
    return {
        "Content-Security-Policy": policy,
        "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "strict-origin-when-cross-origin",
        "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
        "Cross-Origin-Opener-Policy": "same-origin",
    }


class _Assets(StaticFiles):
    """Built files: their names carry a hash, so they never change."""

    def __init__(self, directory: Path, headers: dict[str, str]) -> None:
        super().__init__(directory=directory)
        self.headers = {**headers, "Cache-Control": "public, max-age=31536000, immutable"}

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers.update(self.headers)
        return response


def serve_frontend(
    app: FastAPI, directory: str, config: Mapping[str, Any], *, clerk_key: str = ""
) -> None:
    """Serve the frontend built in ``directory`` (nothing when empty). ``config`` becomes
    ``window.necsoraConfig``: the pages read it, so it must hold nothing secret."""
    if not directory:
        return
    root = Path(directory)
    if not (root / "index.html").is_file():
        raise ConfigurationError(f"No frontend in {root}")
    headers = security_headers(clerk_key)
    values = {"apiUrl": "./", "clerkPublishableKey": clerk_key, **config}
    script = f"window.necsoraConfig = {json.dumps(values)}\n"
    fresh = {**headers, "Cache-Control": "no-cache"}

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(root / "index.html", headers=fresh)

    @app.get("/config.js", include_in_schema=False)
    def runtime_config() -> Response:
        return Response(script, media_type="text/javascript", headers=fresh)

    app.mount("/assets", _Assets(root / "assets", headers), name="assets")
