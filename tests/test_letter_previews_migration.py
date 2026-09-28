"""The letter_previews migration creates exactly what the ORM declares, and reverses cleanly."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect

from core.database import Base, LetterPreview

MIGRATION_PATH = (
    Path(__file__).parents[1] / "alembic" / "versions" / "z1a2b3c4d5e6_add_letter_previews.py"
)


def _migration():
    spec = spec_from_file_location("letter_previews_migration", MIGRATION_PATH)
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


def test_letter_previews_migration_matches_the_orm_and_reverses(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'letters-migration.db'}")
    # Everything the migration depends on (policies, app_users), without the new table.
    Base.metadata.create_all(
        engine, tables=[t for t in Base.metadata.sorted_tables if t.name != "letter_previews"]
    )
    migration = _migration()

    _run(engine, migration, "upgrade")
    inspector = inspect(engine)
    assert "letter_previews" in inspector.get_table_names()
    orm_columns = {column.name for column in LetterPreview.__table__.columns}
    assert {c["name"] for c in inspector.get_columns("letter_previews")} == orm_columns
    assert {ix["name"] for ix in inspector.get_indexes("letter_previews")} >= {
        "ix_letter_previews_owner_kind",
        "ix_letter_previews_expiry",
    }
    unique = {tuple(u["column_names"]) for u in inspector.get_unique_constraints("letter_previews")}
    assert ("preview_uuid",) in unique and ("storage_key",) in unique
    foreign = {
        (fk["referred_table"], tuple(fk["constrained_columns"]))
        for fk in inspector.get_foreign_keys("letter_previews")
    }
    assert ("policies", ("policy_id",)) in foreign
    assert ("app_users", ("created_by_user_id",)) in foreign

    _run(engine, migration, "downgrade")
    assert "letter_previews" not in inspect(engine).get_table_names()

    _run(engine, migration, "upgrade")
    assert "letter_previews" in inspect(engine).get_table_names()
