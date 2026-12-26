"""Outbox and processed-events tables, declared on the component's own metadata so they
live in the component schema and are created by the component's migrations."""

from sqlalchemy import (
    Column,
    DateTime,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
)

from necsora_core.tables import current_index, history_columns, primary_key


class EventTables:
    def __init__(self, metadata: MetaData) -> None:
        self.outbox = Table(
            "outbox",
            metadata,
            primary_key("outbox"),
            Column("event_id", String(26), nullable=False),  # the CloudEvents id, a ULID
            Column("type", String(200), nullable=False),
            Column("payload", Text, nullable=False),
            Column("created_at", DateTime(timezone=True), nullable=False),
            Column("published_at", DateTime(timezone=True), nullable=True),
            Column("attempts", Integer, nullable=False, default=0),
            Column("last_error", Text, nullable=True),
            *history_columns(),
            current_index("outbox", "event_id"),
            Index("ix_outbox_unpublished", "published_at", "event_id"),
        )
        self.processed = Table(
            "processed_events",
            metadata,
            primary_key("processed_events"),
            Column("event_id", String(64), nullable=False),
            Column("consumer", String(200), nullable=False),
            Column("processed_at", DateTime(timezone=True), nullable=False),
            *history_columns(),
            current_index("processed_events", "event_id", "consumer"),
        )
