"""Events: CloudEvents envelope, transactional outbox, brokers and idempotent consumers.

Typical wiring inside a component::

    tables = EventTables(Base.metadata)  # outbox + processed_events, in the component schema
    bus = EventBus(component="notes", engine=engine, tables=tables, broker=broker_from_url(url))

    # producer: same transaction as the state change
    bus.publish(session, "com.necsora.notes.note.created", {"noteId": note.id}, subject=note.id)
    session.commit()

    # consumer: runs at most once per event id, in its own transaction
    @bus.handler("com.necsora.identity.user.created")
    def on_user_created(session, event): ...

    await bus.start()    # in the app lifespan
    await bus.stop()
"""

from necsora_core.events.brokers import Broker, InMemoryBroker, broker_from_url, subject_for
from necsora_core.events.bus import EventBus
from necsora_core.events.envelope import make_event
from necsora_core.events.tables import EventTables

__all__ = [
    "Broker",
    "EventBus",
    "EventTables",
    "InMemoryBroker",
    "broker_from_url",
    "make_event",
    "subject_for",
]
