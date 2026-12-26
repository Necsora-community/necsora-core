"""Conventions for database tables.

Every table has the primary key ``id_<table>`` and keeps its history: a row is one version of a
record, valid from ``valid_from`` until ``valid_to`` (empty for the current one). A change never
overwrites a row: :func:`revise` closes the current version and inserts the next one, and
:func:`close` ends a record. ``created_by`` is who inserted the record, ``updated_by`` who last
wrote the row, closing it included.

A foreign key references the primary key of the other table and has its name, ``id_<table>``.
"""

from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    Index,
    Integer,
    Sequence,
    String,
    Table,
    insert,
    text,
    update,
)

from necsora_core import context

Changes = Mapping[str, Any] | Callable[[Mapping[str, Any]], Mapping[str, Any]]
_CURRENT = text("valid_to IS NULL")


def primary_key(table: str) -> Column:
    """The primary key of ``table``: ``id_<table>``, filled by the sequence ``seq_<table>``.

    SQLite has no sequences: there the column is an ``INTEGER PRIMARY KEY``, numbered by
    SQLite itself."""
    return Column(
        f"id_{table}",
        BigInteger().with_variant(Integer, "sqlite"),
        Sequence(f"seq_{table}"),
        primary_key=True,
    )


def history_columns() -> tuple[Column, ...]:
    """The validity and authorship columns every table has."""
    return (
        Column("valid_from", DateTime(timezone=True), nullable=False),
        Column("valid_to", DateTime(timezone=True), nullable=True),  # empty: current version
        Column("created_by", String(200), nullable=False),
        Column("updated_by", String(200), nullable=False),
    )


def current_index(table: str, *columns: str) -> Index:
    """``columns`` are unique among the current versions of ``table``."""
    return Index(
        f"uq_{table}_current",
        *columns,
        unique=True,
        postgresql_where=_CURRENT,
        sqlite_where=_CURRENT,
    )


def current_user(default: str = "system") -> str:
    """Who is writing: the authenticated caller, otherwise ``default``."""
    return (context.user_id.get() or default)[:200]


def current(table: Table):
    """The condition that selects the current versions."""
    return table.c.valid_to.is_(None)


def insert_version(
    connection: Any,
    table: Table,
    values: Mapping[str, Any],
    *,
    by: str,
    at: datetime | None = None,
) -> None:
    """Insert a new record. ``connection`` is a SQLAlchemy connection or session."""
    connection.execute(
        insert(table).values(
            **values, valid_from=at or datetime.now(UTC), created_by=by, updated_by=by
        )
    )


def revise(
    connection: Any,
    table: Table,
    where: Any,
    changes: Changes,
    *,
    by: str,
    at: datetime | None = None,
) -> int:
    """Change the current versions that match ``where``. ``changes`` are the new values, or a
    function of the old row that returns them. Returns how many records changed: 0 also when
    another transaction has just changed them."""
    at = at or datetime.now(UTC)
    rows = _close(connection, table, where, by, at)
    (key,) = table.primary_key.columns
    for row in rows:
        values = {name: value for name, value in row.items() if name != key.name}
        values.update(changes(row) if callable(changes) else changes)
        values.update(valid_from=at, valid_to=None, updated_by=by)
        connection.execute(insert(table).values(**values))
    return len(rows)


def close(connection: Any, table: Table, where: Any, *, by: str, at: datetime | None = None) -> int:
    """End the current versions that match ``where``; their history stays."""
    return len(_close(connection, table, where, by, at or datetime.now(UTC)))


def _close(connection: Any, table: Table, where: Any, by: str, at: datetime) -> list[Any]:
    statement = (
        update(table)
        .where(where, current(table))
        .values(valid_to=at, updated_by=by)
        .returning(*table.c)
    )
    return list(connection.execute(statement).mappings())
