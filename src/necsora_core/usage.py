"""Usage metering: requests per customer tenant, per application tenant and per hour.

Every authenticated call to a versioned operation (``/v1/...``) is counted under the customer
(the ``tid`` claim) and, when the path has one, the application tenant. Counters are kept in
memory and written to the ``usage_hourly`` table every few seconds, so a request never waits
for the database. Several instances of a component can write the same row: counts are added.

Wiring::

    usage_tables = UsageTables(Base.metadata)            # created by your migrations
    meter = UsageMeter(engine, usage_tables)
    app = create_app(..., usage=meter)                    # starts and stops the writer
    app.include_router(usage_router("notes"), prefix="/v1")   # GET /v1/usage: the caller's own
"""

import asyncio
import contextlib
import logging
import re
import threading
import time
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import (
    Column,
    DateTime,
    Engine,
    Integer,
    MetaData,
    String,
    Table,
    and_,
    insert,
    select,
    update,
)
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from necsora_core.auth import Principal, require_scopes

logger = logging.getLogger(__name__)

VERSIONED = re.compile(r"^/v\d+/")
NO_TENANT = ""  # the application tenant of calls that have none (account-level operations)


class UsageTables:
    """The hourly usage table, declared on the component's own metadata."""

    def __init__(self, metadata: MetaData) -> None:
        self.hourly = Table(
            "usage_hourly",
            metadata,
            Column("customer_id", String(64), primary_key=True),
            Column("tenant_id", String(64), primary_key=True),  # "" when there is none
            Column("hour", DateTime(timezone=True), primary_key=True),
            Column("operation", String(200), primary_key=True),  # "GET /v1/tenants/{tenantId}/x"
            Column("requests", Integer, nullable=False, default=0),
            Column("errors", Integer, nullable=False, default=0),  # status >= 400
            Column("duration_ms", Integer, nullable=False, default=0),  # sum, for the average
        )


def hour_of(moment: datetime) -> datetime:
    return moment.astimezone(UTC).replace(minute=0, second=0, microsecond=0)


@dataclass
class _Counter:
    requests: int = 0
    errors: int = 0
    duration_ms: int = 0


@dataclass(frozen=True)
class UsageRow:
    hour: datetime
    tenant_id: str
    operation: str
    requests: int
    errors: int
    duration_ms: int


class UsageMeter:
    def __init__(
        self,
        engine: Engine,
        tables: UsageTables,
        *,
        flush_interval: float = 15.0,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.engine = engine
        self.table = tables.hourly
        self.flush_interval = flush_interval
        self.clock = clock
        self._pending: dict[tuple[str, str, datetime, str], _Counter] = defaultdict(_Counter)
        self._lock = threading.Lock()
        self._task: asyncio.Task | None = None

    def record(
        self,
        customer_id: str,
        tenant_id: str | None,
        operation: str,
        status: int,
        duration_ms: float,
    ) -> None:
        key = (customer_id, tenant_id or NO_TENANT, hour_of(self.clock()), operation)
        with self._lock:
            counter = self._pending[key]
            counter.requests += 1
            counter.errors += 1 if status >= 400 else 0
            counter.duration_ms += round(duration_ms)

    def flush(self) -> int:
        """Write the pending counters. Returns how many rows were touched; on failure the
        counters stay pending for the next attempt."""
        with self._lock:
            batch, self._pending = self._pending, defaultdict(_Counter)
        done = 0
        try:
            for key, counter in list(batch.items()):
                self._add(key, counter)
                del batch[key]
                done += 1
        except Exception:
            logger.exception("Could not write usage counters; keeping them for the next attempt")
            with self._lock:
                for key, counter in batch.items():
                    pending = self._pending[key]
                    pending.requests += counter.requests
                    pending.errors += counter.errors
                    pending.duration_ms += counter.duration_ms
        return done

    def _add(self, key: tuple[str, str, datetime, str], counter: _Counter) -> None:
        t = self.table
        customer, tenant, hour, operation = key
        where = and_(
            t.c.customer_id == customer,
            t.c.tenant_id == tenant,
            t.c.hour == hour,
            t.c.operation == operation,
        )
        bump = {
            "requests": t.c.requests + counter.requests,
            "errors": t.c.errors + counter.errors,
            "duration_ms": t.c.duration_ms + counter.duration_ms,
        }
        with self.engine.begin() as connection:
            if connection.execute(update(t).where(where).values(**bump)).rowcount:
                return
            try:
                connection.execute(
                    insert(t).values(
                        customer_id=customer,
                        tenant_id=tenant,
                        hour=hour,
                        operation=operation,
                        requests=counter.requests,
                        errors=counter.errors,
                        duration_ms=counter.duration_ms,
                    )
                )
                return
            except IntegrityError:
                pass  # another instance created the row first: add to it
        with self.engine.begin() as connection:
            connection.execute(update(t).where(where).values(**bump))

    def usage(
        self,
        customer_id: str,
        *,
        tenant_id: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> list[UsageRow]:
        """The usage of one customer, hour by hour (what is still in memory included)."""
        self.flush()
        t = self.table
        query = select(t).where(t.c.customer_id == customer_id)
        if tenant_id is not None:
            query = query.where(t.c.tenant_id == tenant_id)
        if since is not None:
            query = query.where(t.c.hour >= hour_of(since))
        if until is not None:
            query = query.where(t.c.hour < until)
        query = query.order_by(t.c.hour, t.c.tenant_id, t.c.operation)
        with self.engine.connect() as connection:
            return [
                UsageRow(
                    hour=_utc(row.hour),
                    tenant_id=row.tenant_id,
                    operation=row.operation,
                    requests=row.requests,
                    errors=row.errors,
                    duration_ms=row.duration_ms,
                )
                for row in connection.execute(query)
            ]

    async def start(self) -> None:
        self._task = asyncio.create_task(self._loop(), name="usage-writer")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        await run_in_threadpool(self.flush)

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(self.flush_interval)
            await run_in_threadpool(self.flush)


def _utc(moment: datetime) -> datetime:
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def _template(scope: Scope) -> str:
    """The route's path with its parameters unresolved (``/v1/tenants/{tenantId}/members``),
    so identifiers never become part of the operation name. FastAPI reports the route without
    the prefix it was included under: the prefix is taken from the request path."""
    route_path = getattr(scope.get("route"), "path", None)
    if not route_path:
        return "(unmatched)"
    path_segments = scope["path"].strip("/").split("/")
    route_segments = route_path.strip("/").split("/")
    if len(route_segments) > len(path_segments):
        return "(unmatched)"
    prefix = path_segments[: len(path_segments) - len(route_segments)]
    return "/" + "/".join([*prefix, *route_segments])


class UsageMiddleware:
    """Counts the calls to versioned operations that carry a customer tenant."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        meter: UsageMeter | None = getattr(scope.get("app"), "state", None) and getattr(
            scope["app"].state, "usage", None
        )
        if scope["type"] != "http" or meter is None or not VERSIONED.match(scope["path"]):
            await self.app(scope, receive, send)
            return

        started, status = time.perf_counter(), 500

        async def capture(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, capture)
        finally:
            self._record(meter, scope, status, (time.perf_counter() - started) * 1000)

    @staticmethod
    def _record(meter: UsageMeter, scope: Scope, status: int, duration_ms: float) -> None:
        state: dict[str, Any] = scope.get("state", {})
        principal: Principal | None = state.get("principal")
        if principal is None or not principal.customer_id:
            return  # not authenticated, or no customer: nobody to attribute it to
        meter.record(
            principal.customer_id,
            state.get("tenant_id"),
            f"{scope['method']} {_template(scope)}",
            status,
            duration_ms,
        )


def usage_router(component: str) -> APIRouter:
    """``GET /usage``: the calling customer's own usage. It is an account-level operation
    (``x-necsora-account-level``), so it lives outside ``/tenants/{tenantId}``."""
    router = APIRouter(tags=["usage"])
    can_read = Annotated[Principal, Depends(require_scopes(f"{component}:read", customer=True))]

    @router.get(
        "/usage",
        operation_id="getUsage",
        summary="Get your usage, hour by hour",
        openapi_extra={"x-necsora-account-level": True, "x-necsora-read-only": True},
    )
    def get_usage(
        principal: can_read,
        request: Request,
        tenant_id: Annotated[str | None, Query(alias="tenantId", max_length=64)] = None,
        since: Annotated[datetime | None, Query(alias="from")] = None,
        until: Annotated[datetime | None, Query(alias="to")] = None,
    ) -> dict[str, Any]:
        """Requires scope `<component>:read`. Only the caller's customer tenant is visible."""
        meter: UsageMeter = request.app.state.usage
        since = since or (datetime.now(UTC) - timedelta(days=1))
        rows = meter.usage(principal.customer_id, tenant_id=tenant_id, since=since, until=until)
        return {
            "items": [
                {
                    "hour": row.hour,
                    "tenantId": row.tenant_id or None,
                    "operation": row.operation,
                    "requests": row.requests,
                    "errors": row.errors,
                    "durationMs": row.duration_ms,
                }
                for row in rows
            ]
        }

    return router
