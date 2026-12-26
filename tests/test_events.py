import asyncio
import json
import shutil
import socket
import subprocess
import time

import pytest
from sqlalchemy import Column, MetaData, String, Table, create_engine, func, select
from sqlalchemy.orm import Session

from necsora_core.context import correlation_id, customer_id, tenant_id
from necsora_core.events import EventBus, EventTables, InMemoryBroker, make_event
from necsora_core.events.brokers import NatsBroker, broker_from_url, wait_for


@pytest.fixture
def db(tmp_path):
    # A file database gives each thread its own connection, as in production
    # (an in-memory StaticPool would share one transaction across threads).
    engine = create_engine(
        f"sqlite:///{tmp_path / 'events.db'}", connect_args={"check_same_thread": False}
    )
    metadata = MetaData()
    tables = EventTables(metadata)
    notes = Table("notes", metadata, Column("id", String, primary_key=True))
    seen = Table("seen", metadata, Column("event_id", String, primary_key=True))
    metadata.create_all(engine)
    return engine, tables, notes, seen


def outbox_rows(engine, tables):
    with engine.connect() as connection:
        query = select(tables.outbox).where(tables.outbox.c.valid_to.is_(None))
        return connection.execute(query).mappings().all()


# --- envelope --------------------------------------------------------------


def test_envelope_uses_request_context():
    cid, cust, tid = (
        correlation_id.set("corr-9"),
        customer_id.set("c-1"),
        tenant_id.set("t-9"),
    )
    try:
        event = make_event("notes", "com.necsora.notes.note.created", {"a": 1}, subject="n1")
    finally:
        correlation_id.reset(cid)
        customer_id.reset(cust)
        tenant_id.reset(tid)
    assert event["specversion"] == "1.0"
    assert event["source"] == "/notes"
    assert event["correlationid"] == "corr-9"
    assert event["customerid"] == "c-1"
    assert event["tenantid"] == "t-9"
    assert event["subject"] == "n1"
    assert event["time"].endswith("Z") and len(event["id"]) == 26


def test_single_tenant_events_have_no_tenant():
    cust, token = customer_id.set("c-from-token"), tenant_id.set("t-from-path")
    try:
        event = make_event("notes", "com.necsora.notes.note.created", {}, include_tenant=False)
    finally:
        customer_id.reset(cust)
        tenant_id.reset(token)
    assert "customerid" not in event and "tenantid" not in event


def test_account_level_events_carry_only_the_customer():
    cust = customer_id.set("c-1")
    try:
        event = make_event("notes", "com.necsora.notes.note.created", {})
    finally:
        customer_id.reset(cust)
    assert event["customerid"] == "c-1" and "tenantid" not in event


@pytest.mark.parametrize(
    "event_type",
    ["com.necsora.other.note.created", "notes.created", "com.necsora.notes.Note.created"],
)
def test_envelope_rejects_bad_types(event_type):
    with pytest.raises(ValueError):
        make_event("notes", event_type, {})


def test_broker_from_url():
    assert isinstance(broker_from_url(None), InMemoryBroker)
    assert isinstance(broker_from_url("memory://"), InMemoryBroker)
    assert isinstance(broker_from_url("nats://localhost:4222"), NatsBroker)
    with pytest.raises(ValueError):
        broker_from_url("kafka://x")


# --- outbox ----------------------------------------------------------------


def test_event_is_stored_only_if_the_transaction_commits(db):
    engine, tables, notes, _ = db
    bus = EventBus(component="notes", engine=engine, tables=tables)

    with Session(engine) as session:
        session.execute(notes.insert().values(id="n1"))
        bus.publish(session, "com.necsora.notes.note.created", {"noteId": "n1"})
        session.rollback()
    assert outbox_rows(engine, tables) == []

    with Session(engine) as session:
        session.execute(notes.insert().values(id="n2"))
        bus.publish(session, "com.necsora.notes.note.created", {"noteId": "n2"})
        session.commit()
    rows = outbox_rows(engine, tables)
    assert len(rows) == 1 and rows[0]["published_at"] is None


def test_relay_publishes_in_order_and_marks_rows(db):
    engine, tables, _, _ = db
    broker = InMemoryBroker()
    bus = EventBus(component="notes", engine=engine, tables=tables, broker=broker)
    with Session(engine) as session:
        for i in range(3):
            bus.publish(session, "com.necsora.notes.note.created", {"n": i})
        session.commit()

    assert asyncio.run(bus.relay_once()) == 3
    assert [json.loads(p)["data"]["n"] for _, p in broker.published] == [0, 1, 2]
    assert broker.published[0][0] == "necsora.notes.note.created"
    assert all(row["published_at"] is not None for row in outbox_rows(engine, tables))
    assert asyncio.run(bus.relay_once()) == 0


def test_relay_failure_keeps_event_pending(db):
    engine, tables, _, _ = db

    class FlakyBroker(InMemoryBroker):
        fail = True

        async def publish(self, subject, payload, message_id):
            if self.fail:
                raise ConnectionError("broker down")
            await super().publish(subject, payload, message_id)

    broker = FlakyBroker()
    bus = EventBus(component="notes", engine=engine, tables=tables, broker=broker)
    with Session(engine) as session:
        bus.publish(session, "com.necsora.notes.note.created", {})
        session.commit()

    assert asyncio.run(bus.relay_once()) == 0
    row = outbox_rows(engine, tables)[0]
    assert row["published_at"] is None and row["attempts"] == 1
    assert "broker down" in row["last_error"]

    broker.fail = False
    assert asyncio.run(bus.relay_once()) == 1


# --- consumers -------------------------------------------------------------


def test_consumer_is_idempotent(db):
    engine, tables, _, seen = db
    bus = EventBus(component="notes", engine=engine, tables=tables)
    calls = []

    @bus.handler("com.necsora.identity.user.created")
    def on_user(session, event):
        calls.append(event["id"])
        session.execute(seen.insert().values(event_id=event["id"]))

    event = make_event("identity", "com.necsora.identity.user.created", {"userId": "u1"})
    payload = json.dumps(event).encode()
    assert asyncio.run(bus.dispatch(on_user, payload)) is True
    assert asyncio.run(bus.dispatch(on_user, payload)) is False  # redelivery
    assert calls == [event["id"]]
    with engine.connect() as connection:
        assert connection.execute(select(func.count()).select_from(seen)).scalar() == 1


def test_failed_handler_commits_nothing_and_can_retry(db):
    engine, tables, _, seen = db
    bus = EventBus(component="notes", engine=engine, tables=tables)
    attempts = []

    @bus.handler("com.necsora.identity.user.created")
    def on_user(session, event):
        attempts.append(1)
        session.execute(seen.insert().values(event_id=event["id"]))
        if len(attempts) == 1:
            raise RuntimeError("transient failure")

    payload = json.dumps(make_event("identity", "com.necsora.identity.user.created", {})).encode()
    with pytest.raises(RuntimeError):
        asyncio.run(bus.dispatch(on_user, payload))
    with engine.connect() as connection:
        assert connection.execute(select(func.count()).select_from(seen)).scalar() == 0
    assert asyncio.run(bus.dispatch(on_user, payload)) is True
    assert len(attempts) == 2


def test_handler_sees_event_context(db):
    engine, tables, _, _ = db
    bus = EventBus(component="notes", engine=engine, tables=tables)
    seen_context = {}

    @bus.handler("com.necsora.identity.user.created")
    def on_user(session, event):
        seen_context.update(
            cid=correlation_id.get(), customer=customer_id.get(), tid=tenant_id.get()
        )

    event = make_event(
        "identity",
        "com.necsora.identity.user.created",
        {},
        customer_id="cust-1",
        tenant_id="t1",
        correlation_id="c1",
    )
    asyncio.run(bus.dispatch(on_user, json.dumps(event).encode()))
    assert seen_context == {"cid": "c1", "customer": "cust-1", "tid": "t1"}


def test_end_to_end_in_memory(db):
    engine, tables, notes, seen = db

    async def scenario():
        bus = EventBus(component="notes", engine=engine, tables=tables, relay_interval=0.05)
        received = []

        @bus.handler("com.necsora.notes.note.created")
        def on_note(session, event):
            received.append(event["data"]["noteId"])

        await bus.start()
        try:

            def write():
                with Session(engine) as session:
                    session.execute(notes.insert().values(id="n1"))
                    bus.publish(session, "com.necsora.notes.note.created", {"noteId": "n1"})
                    session.commit()

            await asyncio.to_thread(write)
            assert await wait_for(lambda: received == ["n1"])
        finally:
            await bus.stop()

    asyncio.run(scenario())


# --- NATS JetStream (runs only when nats-server is installed) ----------------


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def nats_url(tmp_path):
    if shutil.which("nats-server") is None:
        pytest.skip("nats-server not installed")
    pytest.importorskip("nats")
    port = _free_port()
    process = subprocess.Popen(
        ["nats-server", "-js", "-p", str(port), "-sd", str(tmp_path)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.time() + 5
    while time.time() < deadline:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.05)
    yield f"nats://127.0.0.1:{port}"
    process.terminate()
    process.wait(5)


def test_end_to_end_nats_with_redelivery_and_dedup(db, nats_url):
    engine, tables, _, seen = db

    async def scenario():
        producer = EventBus(
            component="notes", engine=engine, tables=tables, broker=NatsBroker(nats_url)
        )
        consumer = EventBus(
            component="search", engine=engine, tables=tables, broker=NatsBroker(nats_url)
        )
        failures = []
        received = []

        @consumer.handler("com.necsora.notes.note.created")
        def index_note(session, event):
            if not failures:  # first delivery fails: NATS must redeliver it
                failures.append(event["id"])
                raise RuntimeError("index unavailable")
            received.append(event["id"])
            session.execute(seen.insert().values(event_id=event["id"]))

        await consumer.start(relay=False)
        await producer.start()
        try:

            def write():
                with Session(engine) as session:
                    event = producer.publish(session, "com.necsora.notes.note.created", {"n": 1})
                    session.commit()
                    return event

            event = await asyncio.to_thread(write)
            assert await wait_for(lambda: received == [event["id"]], timeout=10)

            # Publishing the same event again (e.g. relay crash) is dropped by JetStream dedup
            # or, if delivered, skipped by the consumer.
            await producer.broker.publish(
                "necsora.notes.note.created",
                json.dumps(event).encode(),
                event["id"],
            )
            await asyncio.sleep(0.5)
            assert received == [event["id"]]
        finally:
            await producer.stop()
            await consumer.stop()

    asyncio.run(scenario())
