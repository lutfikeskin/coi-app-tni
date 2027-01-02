"""The Bitrix bot migration creates what the ORM declares and reverses cleanly."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from core.bitrix_bot_models import (
    BitrixBotCard,
    BitrixBotConversation,
    BitrixBotInbox,
    BitrixBotLink,
    BitrixBotState,
)
from core.database import Base

MIGRATION_PATH = (
    Path(__file__).parents[1] / "alembic" / "versions" / "f7a8b9c0d1e2_add_bitrix_assistant_bot.py"
)
PROFILES_MIGRATION_PATH = (
    Path(__file__).parents[1]
    / "alembic"
    / "versions"
    / "a8b9c0d1e2f3_bitrix_bot_daily_summary_profiles.py"
)
CARDS_MIGRATION_PATH = (
    Path(__file__).parents[1] / "alembic" / "versions" / "b9c0d1e2f3a4_add_bitrix_bot_cards.py"
)
NEW_TABLES = {
    "bitrix_bot_links",
    "bitrix_bot_conversations",
    "bitrix_bot_inbox",
    "bitrix_bot_state",
}
# Tables and columns the ORM declares that later migrations add.
LATER_TABLES = {"bitrix_bot_cards"}
LATER_COLUMNS = {
    "bitrix_bot_links": {"summary_profile", "summary_posted_on"},
    "bitrix_bot_state": {"summary_post_enabled"},
}


def _load_migration(path: Path, name: str):
    spec = spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _migration():
    return _load_migration(MIGRATION_PATH, "bitrix_bot_migration")


def _run(engine, module, step: str) -> None:
    with engine.connect() as connection:
        context = MigrationContext.configure(connection)
        module.op = Operations(context)
        with context.begin_transaction(_per_migration=True):
            getattr(module, step)()


def _previous_head(engine) -> None:
    """Every table as of the previous revision: no bot tables, no agent_sessions.channel."""

    excluded = NEW_TABLES | LATER_TABLES
    Base.metadata.create_all(
        engine, tables=[t for t in Base.metadata.sorted_tables if t.name not in excluded]
    )
    with engine.connect() as connection:
        operations = Operations(MigrationContext.configure(connection))
        with operations.batch_alter_table("agent_sessions") as batch:
            batch.drop_constraint("ck_agent_sessions_channel", type_="check")
            batch.drop_column("channel")
        with operations.batch_alter_table("agent_actions") as batch:
            batch.drop_constraint("uq_agent_actions_tenant_id", type_="unique")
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


def test_init_db_repairs_legacy_action_fk_before_creating_cards(tmp_path):
    from core.database import init_db
    from scripts.stamp_alembic_head_if_current import schema_matches_head

    path = tmp_path / "legacy-actions.db"
    bootstrap = create_engine(f"sqlite:///{path}")
    _previous_head(bootstrap)
    bootstrap.dispose()
    engine = init_db(str(path))
    try:
        indexes = inspect(engine).get_indexes("agent_actions")
        assert any(
            index["name"] == "uq_agent_actions_tenant_id"
            and index["unique"]
            and index["column_names"] == ["tenant_id", "id"]
            for index in indexes
        )
        assert schema_matches_head(engine)
        with engine.begin() as connection:
            assert not connection.exec_driver_sql(
                "PRAGMA foreign_key_check(bitrix_bot_cards)"
            ).all()
            connection.exec_driver_sql("DROP INDEX uq_agent_actions_tenant_id")
        assert not schema_matches_head(engine)
    finally:
        engine.dispose()


def test_bitrix_bot_cards_migration_matches_orm_enforces_invariants_and_reverses(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'bitrix-bot-cards.db'}")
    _previous_head(engine)
    _run(engine, _migration(), "upgrade")
    _run(engine, _load_migration(PROFILES_MIGRATION_PATH, "bitrix_bot_profiles"), "upgrade")
    assert "bitrix_bot_cards" not in set(inspect(engine).get_table_names())

    cards_migration = _load_migration(CARDS_MIGRATION_PATH, "bitrix_bot_cards_migration")
    assert cards_migration.down_revision == "a8b9c0d1e2f3"
    action_uniques_before = {
        u["name"] for u in inspect(engine).get_unique_constraints("agent_actions")
    }
    assert "uq_agent_actions_tenant_id" not in action_uniques_before

    _run(engine, cards_migration, "upgrade")
    inspector = inspect(engine)
    assert "bitrix_bot_cards" in set(inspector.get_table_names())
    action_uniques = {
        (u["name"], tuple(u["column_names"]))
        for u in inspector.get_unique_constraints("agent_actions")
    }
    assert ("uq_agent_actions_tenant_id", ("tenant_id", "id")) in action_uniques
    declared = {column.name for column in BitrixBotCard.__table__.columns}
    assert _columns(engine, "bitrix_bot_cards") == declared
    assert {ix["name"] for ix in inspector.get_indexes("bitrix_bot_cards")} >= {
        "ix_bitrix_bot_cards_tenant_action",
        "ix_bitrix_bot_cards_created",
    }
    unique = {
        tuple(u["column_names"]) for u in inspector.get_unique_constraints("bitrix_bot_cards")
    }
    assert ("tenant_id", "action_id", "bitrix_message_id") in unique
    foreign = {
        (
            fk["referred_table"],
            tuple(fk["constrained_columns"]),
            tuple(fk["referred_columns"]),
            fk["options"].get("ondelete"),
        )
        for fk in inspector.get_foreign_keys("bitrix_bot_cards")
    }
    assert ("agent_actions", ("tenant_id", "action_id"), ("tenant_id", "id"), "CASCADE") in foreign

    # Tenant isolation, positivity, uniqueness and ON DELETE CASCADE invariants.
    with engine.begin() as connection:
        connection.execute(text("PRAGMA foreign_keys = ON"))
        connection.execute(
            text(
                "INSERT INTO app_users (id, email, role, status) "
                "VALUES (1, 'a@example.com', 'admin', 'approved')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO agent_sessions (id, tenant_id, user_id, version, status, model, "
                "codec, channel, created_at, updated_at) VALUES ('s1', 1, 1, 1, 'active', 'm', "
                "'c', 'bitrix', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO agent_actions (id, tenant_id, user_id, session_id, run_id, "
                "action_type, action_version, status, fingerprint, expires_at, created_at) "
                "VALUES ('a1', 1, 1, 's1', 'r1', 'coi.generate_single', 1, 'pending', 'f', "
                "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO bitrix_bot_cards (tenant_id, action_id, dialog_id, "
                "bitrix_message_id, created_at) VALUES (1, 'a1', '1295', 501, CURRENT_TIMESTAMP)"
            )
        )
    insert_card = (
        "INSERT INTO bitrix_bot_cards (tenant_id, action_id, dialog_id, bitrix_message_id, "
        "created_at) VALUES (:tenant_id, 'a1', '1295', :msg_id, CURRENT_TIMESTAMP)"
    )
    for bad in (
        {"tenant_id": 1, "msg_id": 501},  # duplicate (tenant_id, action_id, bitrix_message_id)
        {"tenant_id": 0, "msg_id": 502},  # tenant_id <= 0
        {"tenant_id": 1, "msg_id": 0},  # bitrix_message_id <= 0
        {"tenant_id": 2, "msg_id": 503},  # tenant_id differs from action's tenant_id
    ):
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(text("PRAGMA foreign_keys = ON"))
            connection.execute(text(insert_card), bad)

    with engine.begin() as connection:
        connection.execute(text("PRAGMA foreign_keys = ON"))
        connection.execute(text("DELETE FROM agent_actions WHERE id = 'a1'"))
        remaining = connection.execute(text("SELECT COUNT(*) FROM bitrix_bot_cards")).scalar()
        assert remaining == 0

    _run(engine, cards_migration, "downgrade")
    assert "bitrix_bot_cards" not in set(inspect(engine).get_table_names())
    action_uniques_after_down = {
        u["name"] for u in inspect(engine).get_unique_constraints("agent_actions")
    }
    assert "uq_agent_actions_tenant_id" not in action_uniques_after_down

    _run(engine, cards_migration, "upgrade")
    assert "bitrix_bot_cards" in set(inspect(engine).get_table_names())
    action_uniques_after_reup = {
        u["name"] for u in inspect(engine).get_unique_constraints("agent_actions")
    }
    assert "uq_agent_actions_tenant_id" in action_uniques_after_reup
