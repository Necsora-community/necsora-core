"""Outbox and processed-events tables, declared on the component's own metadata so they
live in the component schema and are created by the component's migrations."""

from sqlalchemy import Column, DateTime, Index, Integer, MetaData, String, Table, Text


class EventTables:
    def __init__(self, metadata: MetaData) -> None:
        self.outbox = Table(
            "outbox",
            metadata,
            Column("id", String(26), primary_key=True),
            Column("type", String(200), nullable=False),
            Column("payload", Text, nullable=False),
            Column("created_at", DateTime(timezone=True), nullable=False),
            Column("published_at", DateTime(timezone=True), nullable=True),
            Column("attempts", Integer, nullable=False, default=0),
            Column("last_error", Text, nullable=True),
            Index("ix_outbox_unpublished", "published_at", "id"),
        )
        self.processed = Table(
            "processed_events",
            metadata,
            Column("event_id", String(64), primary_key=True),
            Column("consumer", String(200), primary_key=True),
            Column("processed_at", DateTime(timezone=True), nullable=False),
        )
