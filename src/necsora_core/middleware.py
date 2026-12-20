"""Correlation id propagation (X-Correlation-Id)."""

import re

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from necsora_core import context
from necsora_core.ids import new_ulid

HEADER = "x-correlation-id"
_VALID = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


class CorrelationIdMiddleware:
    """Reads X-Correlation-Id (or generates one), exposes it to logs and errors,
    and returns it in the response headers."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        incoming = dict(scope["headers"]).get(HEADER.encode(), b"").decode("latin-1")
        cid = incoming if _VALID.match(incoming) else new_ulid()
        scope.setdefault("state", {})["correlation_id"] = cid
        context.correlation_id.set(cid)
        context.customer_id.set(None)
        context.tenant_id.set(None)

        async def send_with_header(message: Message) -> None:
            if message["type"] == "http.response.start":
                message.setdefault("headers", [])
                message["headers"].append((b"x-correlation-id", cid.encode()))
            await send(message)

        await self.app(scope, receive, send_with_header)
