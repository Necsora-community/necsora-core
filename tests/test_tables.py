from sqlalchemy import MetaData, Sequence
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from necsora_core.events import EventTables
from necsora_core.modules import ModuleTables, RegistryTables
from necsora_core.usage import UsageTables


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
