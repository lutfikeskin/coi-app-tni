"""The inbox triage migration creates exactly what the ORM declares, and reverses cleanly."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect

from core.database import Base
from core.inbox_triage_models import InboxMailboxCredential, InboxTriageMessage

MIGRATION_PATH = (
    Path(__file__).parents[1] / "alembic" / "versions" / "c4e8a1f2b3d9_add_inbox_triage.py"
)
NEW_TABLES = {"inbox_mailbox_credentials", "inbox_triage_messages"}


def _migration():
    spec = spec_from_file_location("inbox_triage_migration", MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(engine, module, step: str) -> None:
    with engine.connect() as connection:
        context = MigrationContext.configure(connection)
        module.op = Operations(context)
        with context.begin_transaction(_per_migration=True):
            getattr(module, step)()


def test_inbox_triage_migration_matches_the_orm_and_reverses(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'inbox-migration.db'}")
    Base.metadata.create_all(
        engine, tables=[t for t in Base.metadata.sorted_tables if t.name not in NEW_TABLES]
    )
    migration = _migration()
    assert migration.down_revision == "e6f7a8b9c0d1"

    _run(engine, migration, "upgrade")
    inspector = inspect(engine)
    for model in (InboxMailboxCredential, InboxTriageMessage):
        table = model.__table__
        assert {c["name"] for c in inspector.get_columns(table.name)} == {
            column.name for column in table.columns
        }
        orm_indexes = {index.name for index in table.indexes}
        assert {ix["name"] for ix in inspector.get_indexes(table.name)} >= orm_indexes

    unique = {
        tuple(u["column_names"]) for u in inspector.get_unique_constraints("inbox_triage_messages")
    }
    assert ("tenant_id", "mailbox_email", "gmail_message_id") in unique
    unique = {
        tuple(u["column_names"])
        for u in inspector.get_unique_constraints("inbox_mailbox_credentials")
    }
    assert ("tenant_id", "mailbox_email") in unique
    foreign = {
        (fk["referred_table"], tuple(fk["constrained_columns"]), fk["options"].get("ondelete"))
        for fk in inspector.get_foreign_keys("inbox_triage_messages")
    }
    assert ("policies", ("matched_policy_id",), "SET NULL") in foreign
    assert ("app_users", ("reviewed_by_user_id",), "SET NULL") in foreign

    _run(engine, migration, "downgrade")
    assert not NEW_TABLES & set(inspect(engine).get_table_names())
