from datetime import UTC, datetime

from sqlalchemy import MetaData, Sequence, create_engine, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from necsora_core import context
from necsora_core.events import EventTables
from necsora_core.modules import ModuleTables, RegistryTables
from necsora_core.usage import UsageTables

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def test_every_table_has_a_sequence_primary_key():
    metadata = MetaData()
    for tables in (EventTables, ModuleTables, RegistryTables, UsageTables):
        tables(metadata)
    assert len(metadata.tables) == 6
    for name, table in metadata.tables.items():
        (column,) = table.primary_key.columns
        assert column.name == f"id_{name}"
        assert isinstance(column.default, Sequence)
        assert column.default.name == f"seq_{name}"
        ddl = str(CreateTable(table).compile(dialect=postgresql.dialect()))
        assert f"id_{name} BIGINT NOT NULL" in ddl
        assert {"created_by", "updated_by"} <= set(table.columns.keys())
        for key in table.foreign_keys:
            assert key.parent.name == key.column.name == f"id_{key.column.table.name}"


def test_rows_record_who_inserted_and_who_last_changed_them():
    engine = create_engine("sqlite://")
    metadata = MetaData()
    table = RegistryTables(metadata).modules
    metadata.create_all(engine)
    values = {"customer_id": "c", "tenant_id": "t", "name": "m", "version": "1"}
    values |= {"requires": {}, "installed_at": NOW, "updated_at": NOW}
    with engine.begin() as connection:
        for user, statement in (
            ("anna", table.insert().values(**values)),
            ("bruno", table.update().values(version="2")),
        ):
            token = context.user_id.set(user)
            try:
                connection.execute(statement)
            finally:
                context.user_id.reset(token)
        row = connection.execute(select(table)).one()
    assert (row.created_by, row.updated_by) == ("anna", "bruno")
