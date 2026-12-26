"""Conventions for database tables."""

from sqlalchemy import BigInteger, Column, Integer, Sequence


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
