from datetime import UTC, datetime

from sqlalchemy import MetaData, Sequence, create_engine, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from necsora_core import context
from necsora_core.events import EventTables
from necsora_core.modules import ModuleTables, RegistryTables
from necsora_core.tables import close, current_user, insert_version, revise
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
        history = {"valid_from", "valid_to", "created_by", "updated_by"}
        assert history <= set(table.columns.keys())
        for key in table.foreign_keys:
            assert key.parent.name == key.column.name == f"id_{key.column.table.name}"


def test_a_change_keeps_the_previous_version_and_who_made_it():
    engine = create_engine("sqlite://")
    metadata = MetaData()
    table = RegistryTables(metadata).modules
    metadata.create_all(engine)
    where = table.c.customer_id == "c1"
    with engine.begin() as connection:
        for customer in ("c1", "c2"):
            values = {"customer_id": customer, "tenant_id": "t", "name": "m", "version": "1"}
            values |= {"requires": {}, "installed_at": NOW, "updated_at": NOW}
            insert_version(connection, table, values, by="anna", at=NOW)
        assert revise(connection, table, where, {"version": "2"}, by="bruno") == 1
        assert close(connection, table, where, by="carla") == 1
        assert revise(connection, table, where, {"version": "3"}, by="dario") == 0
        rows = connection.execute(select(table).order_by(table.c.id_installed_modules)).all()
    mine = [r for r in rows if r.customer_id == "c1"]
    assert [(r.version, r.created_by, r.updated_by) for r in mine] == [
        ("1", "anna", "bruno"),
        ("2", "anna", "carla"),
    ]
    assert mine[0].valid_to == mine[1].valid_from and mine[1].valid_to is not None
    (other,) = [r for r in rows if r.customer_id == "c2"]  # another customer is untouched
    assert (other.version, other.valid_to, other.updated_by) == ("1", None, "anna")


def test_the_writer_is_the_authenticated_user():
    assert current_user("system:x") == "system:x"
    token = context.user_id.set("user:7")
    try:
        assert current_user("system:x") == "user:7"
    finally:
        context.user_id.reset(token)
