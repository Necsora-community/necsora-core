"""Conventions for database tables.

Every table has the primary key ``id_<table>`` and records who inserted each row
(``created_by``) and who last changed it (``updated_by``). A foreign key references the primary
key of the other table and has its name, ``id_<table>``.
"""

from sqlalchemy import BigInteger, Column, Integer, Sequence, String

from necsora_core import context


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


def current_user(default: str = "system") -> str:
    """Who is writing: the authenticated caller, otherwise ``default``."""
    return (context.user_id.get() or default)[:200]


def authorship_columns() -> tuple[Column, Column]:
    """``created_by`` and ``updated_by``, filled with :func:`current_user` on insert and on
    update. Pass a value to name another writer."""
    return (
        Column("created_by", String(200), nullable=False, default=current_user),
        Column(
            "updated_by",
            String(200),
            nullable=False,
            default=current_user,
            onupdate=current_user,
        ),
    )
