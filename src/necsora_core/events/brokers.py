"""Message brokers behind one small interface, so components never depend on a vendor."""

import asyncio
import fnmatch
import logging
from collections.abc import Awaitable, Callable
from typing import Protocol

logger = logging.getLogger("necsora.events")

MessageHandler = Callable[[bytes], Awaitable[None]]


def subject_for(event_type: str) -> str:
    """com.necsora.identity.user.created -> necsora.identity.user.created"""
    return event_type.removeprefix("com.")


class Broker(Protocol):
    async def connect(self) -> None: ...

    async def close(self) -> None: ...

    async def publish(self, subject: str, payload: bytes, message_id: str) -> None:
        """Publish a message. ``message_id`` lets brokers drop duplicates."""
        ...

    async def subscribe(self, subject: str, durable: str, handler: MessageHandler) -> None:
        """Deliver messages to ``handler``; a message is acknowledged only if it returns
        without raising, otherwise it is redelivered."""
        ...


class InMemoryBroker:
    """In-process broker for tests and local development. Not durable, single process."""

    def __init__(self) -> None:
        self._subscriptions: list[tuple[str, MessageHandler]] = []
        self.published: list[tuple[str, bytes]] = []

    async def connect(self) -> None:
        return None

    async def close(self) -> None:
        self._subscriptions.clear()

    async def publish(self, subject: str, payload: bytes, message_id: str) -> None:
        self.published.append((subject, payload))
        for pattern, handler in list(self._subscriptions):
            if fnmatch.fnmatchcase(subject, pattern.replace(">", "*")):
                try:
                    await handler(payload)
                except Exception:  # noqa: BLE001 - a consumer failure must not affect the producer
                    logger.exception("In-memory event handler failed (no redelivery in memory)")

    async def subscribe(self, subject: str, durable: str, handler: MessageHandler) -> None:
        self._subscriptions.append((subject, handler))


class NatsBroker:
    """NATS JetStream broker. Requires the ``nats`` extra (nats-py).

    All Necsora events go to one stream (default ``NECSORA``) with subjects ``necsora.>``.
    JetStream drops duplicates published with the same message id within its window.
    """

    def __init__(self, url: str, stream: str = "NECSORA", max_deliver: int = 10) -> None:
        self.url = url
        self.stream = stream
        self.max_deliver = max_deliver
        self._nc = None
        self._js = None
        self._subscriptions: list = []

    async def connect(self) -> None:
        try:
            import nats
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError("Install necsora-core[nats] to use a nats:// BUS_URL") from exc
        from nats.js.api import StreamConfig

        self._nc = await nats.connect(self.url, name="necsora")
        self._js = self._nc.jetstream()
        try:
            await self._js.stream_info(self.stream)
        except Exception:  # noqa: BLE001 - stream does not exist yet
            await self._js.add_stream(StreamConfig(name=self.stream, subjects=["necsora.>"]))

    async def close(self) -> None:
        for subscription in self._subscriptions:
            await subscription.unsubscribe()
        self._subscriptions.clear()
        if self._nc is not None:
            await self._nc.drain()
            self._nc = None

    async def publish(self, subject: str, payload: bytes, message_id: str) -> None:
        assert self._js is not None, "connect() first"
        await self._js.publish(subject, payload, headers={"Nats-Msg-Id": message_id})

    async def subscribe(self, subject: str, durable: str, handler: MessageHandler) -> None:
        assert self._js is not None, "connect() first"
        from nats.js.api import ConsumerConfig

        async def on_message(msg) -> None:
            try:
                await handler(msg.data)
            except Exception:  # noqa: BLE001
                logger.exception("Event handler failed; message will be redelivered")
                await msg.nak(delay=2)
            else:
                await msg.ack()

        subscription = await self._js.subscribe(
            subject,
            durable=durable,
            cb=on_message,
            manual_ack=True,
            config=ConsumerConfig(max_deliver=self.max_deliver),
        )
        self._subscriptions.append(subscription)


def broker_from_url(url: str | None) -> Broker:
    """``None`` or ``memory://`` -> InMemoryBroker; ``nats://...`` -> NatsBroker."""
    if not url or url.startswith("memory://"):
        return InMemoryBroker()
    if url.startswith(("nats://", "tls://")):
        return NatsBroker(url)
    raise ValueError(f"Unsupported BUS_URL scheme: {url.split('://')[0]}")


async def wait_for(condition: Callable[[], bool], timeout: float = 5.0) -> bool:
    """Test helper: poll ``condition`` until true or timeout."""
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        if condition():
            return True
        await asyncio.sleep(0.05)
    return condition()
