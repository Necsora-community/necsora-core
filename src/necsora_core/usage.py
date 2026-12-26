"""Usage metering and call log.

Every authenticated call to a versioned operation (``/v1/...``) is counted under the customer
(the ``tid`` claim) and, when the path has one, the application tenant, per hour
(``usage_hourly``). Every call to a versioned operation, authenticated or not, is also kept as
one row in ``usage_calls``: when, who (user and, for an agent, its token), which operation,
which path, the status and the duration. Never the body, the query string or the token.
Counters and rows are kept in memory and written every few seconds, so a request never waits
for the database. Several instances of a component can write the same tables. Call rows older
than ``retention_days`` (``USAGE_CALL_RETENTION_DAYS``, 90 by default) are deleted.

Wiring::

    usage_tables = UsageTables(Base.metadata)            # created by your migrations
    meter = UsageMeter(engine, usage_tables)
    app = create_app(..., usage=meter)                    # starts and stops the writer
    app.include_router(usage_router("notes"), prefix="/v1")   # GET /v1/usage and /v1/calls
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
    Connection,
    DateTime,
    Engine,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    and_,
    delete,
    func,
    insert,
    select,
)
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from necsora_core.auth import Principal, require_scopes
from necsora_core.ids import new_ulid
from necsora_core.tables import (
    current,
    current_index,
    history_columns,
    insert_version,
    primary_key,
    revise,
)

logger = logging.getLogger(__name__)

VERSIONED = re.compile(r"^/v\d+/")
NO_TENANT = ""  # the application tenant of calls that have none (account-level operations)
WRITE_ATTEMPTS = 5
WRITER = "system:usage"  # who writes what no caller wrote: counters, anonymous calls


class UsageTables:
    """The hourly usage table and the call log, declared on the component's own metadata."""

    def __init__(self, metadata: MetaData) -> None:
        self.hourly = Table(
            "usage_hourly",
            metadata,
            primary_key("usage_hourly"),
            Column("customer_id", String(64), nullable=False),
            Column("tenant_id", String(64), nullable=False),  # "" when there is none
            Column("hour", DateTime(timezone=True), nullable=False),
            Column("operation", String(200), nullable=False),  # "GET /v1/tenants/{tenantId}/x"
            Column("requests", Integer, nullable=False, default=0),
            Column("errors", Integer, nullable=False, default=0),  # status >= 400
            Column("duration_ms", Integer, nullable=False, default=0),  # sum, for the average
            *history_columns(),
            current_index("usage_hourly", "customer_id", "tenant_id", "hour", "operation"),
        )
        self.calls = Table(
            "usage_calls",
            metadata,
            primary_key("usage_calls"),
            Column("call_id", String(26), nullable=False),  # a ULID: ordering by it is by time
            Column("at", DateTime(timezone=True), nullable=False),
            Column("customer_id", String(64), nullable=False),  # "" when the caller is unknown
            Column("tenant_id", String(64), nullable=False),  # "" when there is none
            Column("subject", String(200), nullable=False),  # "" when the caller is unknown
            Column("actor", String(200), nullable=True),  # the agent token, when acting for a user
            Column("method", String(10), nullable=False),
            Column("operation", String(200), nullable=False),
            Column("path", String(400), nullable=False),  # no query string
            Column("status", Integer, nullable=False),
            Column("duration_ms", Integer, nullable=False),
            Column("correlation_id", String(128), nullable=True),
            *history_columns(),
            current_index("usage_calls", "call_id"),
            Index("ix_usage_calls_customer_id_call_id", "customer_id", "call_id"),
            Index("ix_usage_calls_at", "at"),
        )


def hour_of(moment: datetime) -> datetime:
    return moment.astimezone(UTC).replace(minute=0, second=0, microsecond=0)


@dataclass
class _Counter:
    requests: int = 0
    errors: int = 0
    duration_ms: int = 0


@dataclass(frozen=True)
class CallRow:
    id: str
    at: datetime
    tenant_id: str
    subject: str
    actor: str | None
    method: str
    operation: str
    path: str
    status: int
    duration_ms: int
    correlation_id: str | None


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
        retention_days: int | None = None,
        max_pending_calls: int = 50_000,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.engine = engine
        self.table = tables.hourly
        self.calls_table = tables.calls
        self.flush_interval = flush_interval
        self.retention_days = retention_days  # None: create_app sets it from the settings
        self.max_pending_calls = max_pending_calls
        self.clock = clock
        self._calls: list[dict[str, Any]] = []
        self._last_purge = 0.0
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

    def record_call(
        self,
        *,
        customer_id: str | None,
        tenant_id: str | None,
        subject: str | None,
        actor: str | None,
        method: str,
        operation: str,
        path: str,
        status: int,
        duration_ms: float,
        correlation_id: str | None,
    ) -> None:
        """Keep one call for the log. Past ``max_pending_calls`` unwritten rows (the database
        is down) the oldest are dropped, so memory stays bounded."""
        at, author = self.clock(), (subject or WRITER)[:200]
        row = {
            "call_id": new_ulid(),
            "at": at,
            "valid_from": at,
            "created_by": author,
            "updated_by": author,
            "customer_id": (customer_id or "")[:64],
            "tenant_id": (tenant_id or NO_TENANT)[:64],
            "subject": (subject or "")[:200],
            "actor": actor[:200] if actor else None,
            "method": method[:10],
            "operation": operation[:200],
            "path": path[:400],
            "status": status,
            "duration_ms": round(duration_ms),
            "correlation_id": correlation_id[:128] if correlation_id else None,
        }
        with self._lock:
            self._calls.append(row)
            if len(self._calls) > self.max_pending_calls:
                del self._calls[: len(self._calls) - self.max_pending_calls]

    def flush_calls(self) -> int:
        """Write the pending call rows. On failure they stay pending. Returns the rows written."""
        with self._lock:
            batch, self._calls = self._calls, []
        if not batch:
            return 0
        try:
            with self.engine.begin() as connection:
                connection.execute(insert(self.calls_table), batch)
        except Exception:
            logger.exception("Could not write the call log; keeping it for the next attempt")
            with self._lock:
                self._calls = (batch + self._calls)[-self.max_pending_calls :]
            return 0
        return len(batch)

    def purge(self) -> int:
        """Delete the call rows older than the retention. Returns how many."""
        if not self.retention_days:
            return 0
        limit = self.clock() - timedelta(days=self.retention_days)
        with self.engine.begin() as connection:
            return connection.execute(
                delete(self.calls_table).where(self.calls_table.c.at < limit)
            ).rowcount

    def calls(
        self,
        customer_id: str,
        *,
        tenant_id: str | None = None,
        operation: str | None = None,
        status: int | None = None,
        errors_only: bool = False,
        since: datetime | None = None,
        until: datetime | None = None,
        before: str | None = None,
        limit: int = 50,
    ) -> list[CallRow]:
        """One customer's calls, newest first. ``before`` is the id of the last row seen."""
        self.flush_calls()
        t = self.calls_table
        query = select(t).where(t.c.customer_id == customer_id, current(t))
        if not customer_id:
            return []  # the unknown callers' rows belong to nobody
        if tenant_id is not None:
            query = query.where(t.c.tenant_id == tenant_id)
        if operation is not None:
            query = query.where(t.c.operation == operation)
        if status is not None:
            query = query.where(t.c.status == status)
        if errors_only:
            query = query.where(t.c.status >= 400)
        if since is not None:
            query = query.where(t.c.at >= since)
        if until is not None:
            query = query.where(t.c.at < until)
        if before is not None:
            query = query.where(t.c.call_id < before)
        query = query.order_by(t.c.call_id.desc()).limit(limit)
        with self.engine.connect() as connection:
            return [
                CallRow(
                    id=row.call_id,
                    at=_utc(row.at),
                    tenant_id=row.tenant_id,
                    subject=row.subject,
                    actor=row.actor,
                    method=row.method,
                    operation=row.operation,
                    path=row.path,
                    status=row.status,
                    duration_ms=row.duration_ms,
                    correlation_id=row.correlation_id,
                )
                for row in connection.execute(query)
            ]

    def flush(self) -> int:
        """Write the pending counters and call rows. Returns how many counter rows were touched;
        on failure the counters stay pending for the next attempt."""
        with self._lock:
            batch, self._pending = self._pending, defaultdict(_Counter)
        done = 0
        self.flush_calls()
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

        def bump(row):
            return {
                "requests": row["requests"] + counter.requests,
                "errors": row["errors"] + counter.errors,
                "duration_ms": row["duration_ms"] + counter.duration_ms,
            }

        values = {
            "customer_id": customer,
            "tenant_id": tenant,
            "hour": hour,
            "operation": operation,
            "requests": counter.requests,
            "errors": counter.errors,
            "duration_ms": counter.duration_ms,
        }
        for attempt in range(1, WRITE_ATTEMPTS + 1):
            try:
                with self.engine.begin() as connection:
                    _lock(connection, "|".join((customer, tenant, hour.isoformat(), operation)))
                    at = self.clock()
                    if not revise(connection, t, where, bump, by=WRITER, at=at):
                        insert_version(connection, t, values, by=WRITER, at=at)
                return
            except IntegrityError:
                if attempt == WRITE_ATTEMPTS:  # another instance keeps winning: retry later
                    raise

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
        query = select(t).where(t.c.customer_id == customer_id, current(t))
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
            if time.monotonic() - self._last_purge >= 3600:
                self._last_purge = time.monotonic()
                try:
                    await run_in_threadpool(self.purge)
                except Exception:
                    logger.exception("Could not delete the old call log rows")


def _lock(connection: Connection, key: str) -> None:
    """Make the instances that write the same counter take turns until the transaction ends.
    Without it, on PostgreSQL the one that waited would not see the version the other has just
    inserted. SQLite already lets one writer in at a time."""
    if connection.dialect.name == "postgresql":
        connection.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0))))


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
    """Counts the authenticated calls to versioned operations that carry a customer tenant and
    keeps every call to a versioned operation in the call log."""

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
        operation = f"{scope['method']} {_template(scope)}"
        meter.record_call(
            customer_id=principal.customer_id if principal else None,
            tenant_id=state.get("tenant_id"),
            subject=principal.subject if principal else None,
            actor=principal.actor if principal else None,
            method=scope["method"],
            operation=operation,
            path=scope["path"],
            status=status,
            duration_ms=duration_ms,
            correlation_id=state.get("correlation_id"),
        )
        if principal is None or not principal.customer_id:
            return  # not authenticated, or no customer: nobody to count it for
        meter.record(principal.customer_id, state.get("tenant_id"), operation, status, duration_ms)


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

    @router.get(
        "/calls",
        operation_id="listCalls",
        summary="List the calls made to this component, newest first",
        openapi_extra={"x-necsora-account-level": True, "x-necsora-read-only": True},
    )
    def list_calls(
        principal: can_read,
        request: Request,
        tenant_id: Annotated[str | None, Query(alias="tenantId", max_length=64)] = None,
        operation: Annotated[str | None, Query(max_length=200)] = None,
        status: Annotated[int | None, Query(ge=100, le=599)] = None,
        errors_only: Annotated[bool, Query(alias="errorsOnly")] = False,
        since: Annotated[datetime | None, Query(alias="from")] = None,
        until: Annotated[datetime | None, Query(alias="to")] = None,
        cursor: Annotated[str | None, Query(max_length=26)] = None,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
    ) -> dict[str, Any]:
        """Requires scope `<component>:read`. Only the calls of the caller's customer tenant
        are visible: who made each one (the user and, for an agent, its token), when, which
        operation and path, the status and how long it took. Never the content. Pass the
        returned `nextCursor` as `cursor` for the next page."""
        meter: UsageMeter = request.app.state.usage
        since = since or (datetime.now(UTC) - timedelta(days=1))
        rows = meter.calls(
            principal.customer_id,
            tenant_id=tenant_id,
            operation=operation,
            status=status,
            errors_only=errors_only,
            since=since,
            until=until,
            before=cursor,
            limit=limit + 1,
        )
        page = rows[:limit]
        return {
            "items": [
                {
                    "id": row.id,
                    "at": row.at,
                    "tenantId": row.tenant_id or None,
                    "subject": row.subject,
                    "actor": row.actor,
                    "method": row.method,
                    "operation": row.operation,
                    "path": row.path,
                    "status": row.status,
                    "durationMs": row.duration_ms,
                    "correlationId": row.correlation_id,
                }
                for row in page
            ],
            "nextCursor": page[-1].id if len(rows) > limit else None,
        }

    return router
