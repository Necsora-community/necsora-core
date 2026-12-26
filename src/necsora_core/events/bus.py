"""EventBus: outbox publishing, relay to the broker, idempotent consumers."""

import asyncio
import contextlib
import json
import logging
import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from necsora_core import context
from necsora_core.events.brokers import Broker, InMemoryBroker, subject_for
from necsora_core.events.envelope import make_event
from necsora_core.events.tables import EventTables
from necsora_core.tables import current, current_user, insert_version, revise

logger = logging.getLogger("necsora.events")
RELAY = "system:outbox-relay"

EventHandler = Callable[[Session, dict[str, Any]], None]


def _durable_name(component: str, handler: EventHandler) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", f"{component}__{handler.__name__}")


class EventBus:
    def __init__(
        self,
        *,
        component: str,
        engine: Engine,
        tables: EventTables,
        broker: Broker | None = None,
        relay_interval: float = 1.0,
        relay_batch: int = 100,
        multi_tenant: bool = True,
    ) -> None:
        self.component = component
        self.multi_tenant = multi_tenant
        self.engine = engine
        self.tables = tables
        self.broker: Broker = broker or InMemoryBroker()
        self.relay_interval = relay_interval
        self.relay_batch = relay_batch
        self._handlers: dict[str, list[EventHandler]] = {}
        self._relay_task: asyncio.Task | None = None
        self._wake = asyncio.Event()
        self._loop: asyncio.AbstractEventLoop | None = None

    # --- producing ----------------------------------------------------------

    def publish(
        self,
        session: Session,
        event_type: str,
        data: dict[str, Any],
        *,
        subject: str | None = None,
        customer_id: str | None = None,
        tenant_id: str | None = None,
    ) -> dict[str, Any]:
        """Store the event in the outbox, inside the caller's transaction.

        It reaches the broker only after the caller commits; if the transaction rolls
        back, the event is discarded together with the state change."""
        event = make_event(
            self.component,
            event_type,
            data,
            subject=subject,
            customer_id=customer_id,
            tenant_id=tenant_id,
            include_tenant=self.multi_tenant,
        )
        now = datetime.now(UTC)
        insert_version(
            session,
            self.tables.outbox,
            {
                "event_id": event["id"],
                "type": event_type,
                "payload": json.dumps(event, separators=(",", ":"), ensure_ascii=False),
                "created_at": now,
                "attempts": 0,
            },
            by=current_user(f"system:{self.component}"),
            at=now,
        )
        if self._loop is not None:  # wake the relay now instead of waiting for the next round
            self._loop.call_soon_threadsafe(self._wake.set)
        return event

    def _pending(self) -> list[tuple[str, str]]:
        outbox = self.tables.outbox
        query = (
            select(outbox.c.event_id, outbox.c.payload)
            .where(outbox.c.published_at.is_(None), current(outbox))
            .order_by(outbox.c.event_id)
            .limit(self.relay_batch)
        )
        with self.engine.connect() as connection:
            return [(row.event_id, row.payload) for row in connection.execute(query)]

    def _mark(self, published: list[str], failed: dict[str, str]) -> None:
        outbox = self.tables.outbox
        with self.engine.begin() as connection:
            if published:
                now = datetime.now(UTC)
                revise(
                    connection,
                    outbox,
                    outbox.c.event_id.in_(published),
                    lambda row: {"published_at": now, "attempts": row["attempts"] + 1},
                    by=RELAY,
                    at=now,
                )
            for event_id, error in failed.items():
                revise(
                    connection,
                    outbox,
                    outbox.c.event_id == event_id,
                    lambda row, error=error: {
                        "attempts": row["attempts"] + 1,
                        "last_error": error[:1000],
                    },
                    by=RELAY,
                )

    async def relay_once(self) -> int:
        """Publish pending outbox events in order. Returns how many were published.

        Delivery is at-least-once: if the process dies between publishing and marking,
        the event is published again; brokers and consumers deduplicate by event id."""
        pending = await run_in_threadpool(self._pending)
        published: list[str] = []
        failed: dict[str, str] = {}
        for event_id, payload in pending:
            event_type = json.loads(payload)["type"]
            try:
                await self.broker.publish(subject_for(event_type), payload.encode(), event_id)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Event publish failed", extra={"eventId": event_id})
                failed[event_id] = f"{type(exc).__name__}: {exc}"
                break  # keep ordering: retry from this event on the next round
            published.append(event_id)
        if published or failed:
            await run_in_threadpool(self._mark, published, failed)
        return len(published)

    async def _relay_loop(self) -> None:
        while True:
            try:
                await self.relay_once()
            except Exception:  # noqa: BLE001
                logger.exception("Outbox relay round failed")
            self._wake.clear()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), timeout=self.relay_interval)

    # --- consuming ----------------------------------------------------------

    def handler(self, event_type: str) -> Callable[[EventHandler], EventHandler]:
        """Register ``fn(session, event)``. It runs at most once per event id, in a
        transaction that also records the event as processed."""

        def register(fn: EventHandler) -> EventHandler:
            self._handlers.setdefault(event_type, []).append(fn)
            return fn

        return register

    def _process(self, handler: EventHandler, event: dict[str, Any]) -> bool:
        consumer = _durable_name(self.component, handler)
        with Session(self.engine) as session:
            try:
                # First statement of the transaction: a duplicate fails here, before any effect.
                now = datetime.now(UTC)
                insert_version(
                    session,
                    self.tables.processed,
                    {"event_id": event["id"], "consumer": consumer, "processed_at": now},
                    by=current_user(),
                    at=now,
                )
            except IntegrityError:
                session.rollback()
                logger.info("Duplicate event skipped", extra={"eventId": event["id"]})
                return False
            handler(session, event)  # if it raises, nothing is committed and the event is retried
            session.commit()
        return True

    async def dispatch(self, handler: EventHandler, payload: bytes) -> bool:
        """Run one handler for one message. Returns False when the event was a duplicate."""
        event = json.loads(payload)
        cid_token = context.correlation_id.set(event.get("correlationid"))
        customer_token = context.customer_id.set(event.get("customerid"))
        tid_token = context.tenant_id.set(event.get("tenantid"))
        user_token = context.user_id.set(f"system:{_durable_name(self.component, handler)}")
        try:
            return await run_in_threadpool(self._process, handler, event)
        finally:
            context.user_id.reset(user_token)
            context.correlation_id.reset(cid_token)
            context.tenant_id.reset(tid_token)
            context.customer_id.reset(customer_token)

    # --- lifecycle ----------------------------------------------------------

    async def start(self, *, relay: bool = True) -> None:
        self._loop = asyncio.get_running_loop()
        await self.broker.connect()
        for event_type, handlers in self._handlers.items():
            for fn in handlers:

                async def on_message(payload: bytes, fn: EventHandler = fn) -> None:
                    await self.dispatch(fn, payload)

                await self.broker.subscribe(
                    subject_for(event_type), _durable_name(self.component, fn), on_message
                )
        if relay:
            self._relay_task = asyncio.create_task(self._relay_loop(), name="outbox-relay")

    async def stop(self) -> None:
        if self._relay_task is not None:
            self._relay_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._relay_task
            self._relay_task = None
        await self.broker.close()
