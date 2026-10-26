"""The Bitrix bot migration creates what the ORM declares and reverses cleanly."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text

from core.bitrix_bot_models import (
    BitrixBotConversation,
    BitrixBotInbox,
    BitrixBotLink,
    BitrixBotState,
)
from core.database import Base

MIGRATION_PATH = (
    Path(__file__).parents[1] / "alembic" / "versions" / "f7a8b9c0d1e2_add_bitrix_assistant_bot.py"
)
NEW_TABLES = {
    "bitrix_bot_links",
    "bitrix_bot_conversations",
    "bitrix_bot_inbox",
    "bitrix_bot_state",
}
# Columns the ORM declares that later migrations add.
LATER_COLUMNS = {
    "bitrix_bot_links": {"summary_profile", "summary_posted_on"},
    "bitrix_bot_state": {"summary_post_enabled"},
}


def _migration():
    spec = spec_from_file_location("bitrix_bot_migration", MIGRATION_PATH)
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


def _previous_head(engine) -> None:
    """Every table as of the previous revision: no bot tables, no agent_sessions.channel."""

    Base.metadata.create_all(
        engine, tables=[t for t in Base.metadata.sorted_tables if t.name not in NEW_TABLES]
    )
    with engine.connect() as connection:
        operations = Operations(MigrationContext.configure(connection))
        with operations.batch_alter_table("agent_sessions") as batch:
            batch.drop_constraint("ck_agent_sessions_channel", type_="check")
            batch.drop_column("channel")
        connection.commit()


def _columns(engine, table: str) -> set[str]:
    return {column["name"] for column in inspect(engine).get_columns(table)}


def test_bitrix_bot_migration_matches_the_orm_and_reverses(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'bitrix-bot-migration.db'}")
    _previous_head(engine)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO app_users (id, email, role, status) "
                "VALUES (1, 'a@example.com', 'admin', 'approved')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO agent_sessions (id, tenant_id, user_id, version, status, model, "
                "codec, created_at, updated_at) VALUES ('s1', 1, 1, 1, 'active', 'm', 'c', "
                "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            )
        )
    assert "channel" not in _columns(engine, "agent_sessions")
    migration = _migration()

    _run(engine, migration, "upgrade")
    inspector = inspect(engine)
    assert NEW_TABLES <= set(inspector.get_table_names())
    for model in (BitrixBotLink, BitrixBotConversation, BitrixBotInbox, BitrixBotState):
        table = model.__table__
        declared = {column.name for column in table.columns}
        assert _columns(engine, table.name) == declared - LATER_COLUMNS.get(table.name, set())
    assert {ix["name"] for ix in inspector.get_indexes("bitrix_bot_links")} >= {
        "uq_bitrix_bot_links_bitrix_user",
        "uq_bitrix_bot_links_code",
    }
    assert {ix["name"] for ix in inspector.get_indexes("bitrix_bot_inbox")} >= {
        "ix_bitrix_bot_inbox_status_received",
        "ix_bitrix_bot_inbox_sender_received",
    }
    unique = {
        tuple(u["column_names"]) for u in inspector.get_unique_constraints("bitrix_bot_inbox")
    }
    assert ("tenant_id", "bitrix_event_id") in unique
    foreign = {
        (fk["referred_table"], tuple(fk["constrained_columns"]), fk["options"].get("ondelete"))
        for fk in inspector.get_foreign_keys("bitrix_bot_links")
    }
    assert ("app_users", ("user_id",), "CASCADE") in foreign
    conversations = {
        (fk["referred_table"], tuple(fk["constrained_columns"]), fk["options"].get("ondelete"))
        for fk in inspector.get_foreign_keys("bitrix_bot_conversations")
    }
    assert ("bitrix_bot_links", ("link_id",), "CASCADE") in conversations
    assert ("agent_sessions", ("agent_session_id",), "SET NULL") in conversations
    with engine.connect() as connection:
        # Existing conversations are web conversations.
        assert connection.execute(text("SELECT channel FROM agent_sessions")).scalar() == "web"

    _run(engine, migration, "downgrade")
    assert not NEW_TABLES & set(inspect(engine).get_table_names())
    assert "channel" not in _columns(engine, "agent_sessions")

    _run(engine, migration, "upgrade")
    assert NEW_TABLES <= set(inspect(engine).get_table_names())
