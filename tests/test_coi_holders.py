import json
from contextlib import contextmanager
from pathlib import Path

import pytest

from core.application.coi_query import CoiQueryService
from core.application.errors import ApplicationValidationError
from core.database import CoiHolder
from modules.coi.holders import (
    COIHolderError,
    append_coi_holder,
    build_full_address,
    load_coi_holders,
)


def test_build_full_address():
    assert build_full_address("1 Main St", "Austin", "TX", "78701") == (
        "1 Main St\nAustin, TX 78701"
    )
    assert build_full_address("1 Main St", "", "", "") == "1 Main St"


def test_load_coi_holders_empty_file(tmp_path):
    path = tmp_path / "holders.json"
    path.write_text("[]", encoding="utf-8")
    assert load_coi_holders(path) == {}


def test_load_coi_holders_parses_records(tmp_path):
    path = tmp_path / "holders.json"
    path.write_text(
        json.dumps(
            [
                {
                    "name": "Alpha LLC",
                    "address": "10 Road",
                    "city": "Dallas",
                    "state": "TX",
                    "zip": "75001",
                    "email": "certs@alpha.example",
                }
            ]
        ),
        encoding="utf-8",
    )
    loaded = load_coi_holders(path)
    assert loaded["Alpha LLC"]["city"] == "Dallas"
    assert loaded["Alpha LLC"]["zip"] == "75001"
    assert loaded["Alpha LLC"]["email"] == "certs@alpha.example"


def test_append_coi_holder_persists_record(tmp_path):
    path = tmp_path / "holders.json"
    path.write_text("[]", encoding="utf-8")

    saved = append_coi_holder(
        path,
        name="Beta Transport",
        address="20 Lane",
        city="Houston",
        state="TX",
        zip_code="77002",
        email="ops@beta.com",
    )

    assert saved["name"] == "Beta Transport"
    records = json.loads(path.read_text(encoding="utf-8"))
    assert len(records) == 1
    assert records[0]["email"] == "ops@beta.com"
    assert records[0]["full_address"] == "20 Lane\nHouston, TX 77002"

    loaded = load_coi_holders(path)
    assert "Beta Transport" in loaded
    assert loaded["Beta Transport"]["email"] == "ops@beta.com"


def test_append_rejects_empty_name(tmp_path):
    path = tmp_path / "holders.json"
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(COIHolderError, match="required"):
        append_coi_holder(path, name="   ")


def test_append_rejects_duplicate_name_case_insensitive(tmp_path):
    path = tmp_path / "holders.json"
    path.write_text(
        json.dumps([{"name": "Gamma Inc", "address": "", "city": "", "state": "", "zip": ""}]),
        encoding="utf-8",
    )
    append_coi_holder(path, name="Other", address="1 St")
    with pytest.raises(COIHolderError, match="already exists"):
        append_coi_holder(path, name="gamma inc", address="2 St")

    records = json.loads(path.read_text(encoding="utf-8"))
    assert len(records) == 2


def test_database_holders_are_unique_and_tenant_scoped(mock_db_session, tmp_path):
    path = tmp_path / "empty-library.json"
    first = CoiQueryService(mock_db_session, holders_path=path, tenant_id=1)
    first.add_holder(name="Shared Name", email="first@example.com")
    mock_db_session.commit()
    with pytest.raises(ApplicationValidationError):
        first.add_holder(name=" shared NAME ")
    second = CoiQueryService(mock_db_session, holders_path=path, tenant_id=2)
    assert second.search_holders().match_count == 0
    second.add_holder(name="Shared Name", email="second@example.com")
    mock_db_session.commit()
    assert (
        load_coi_holders(path, session=mock_db_session, tenant_id=1)["Shared Name"]["email"]
        == "first@example.com"
    )
    assert (
        load_coi_holders(path, session=mock_db_session, tenant_id=2)["Shared Name"]["email"]
        == "second@example.com"
    )
    assert mock_db_session.query(CoiHolder).count() == 2


@pytest.mark.parametrize("file_error", ["non_array", "unreadable"])
def test_bad_seed_file_keeps_database_holders_available(mock_db_session, tmp_path, file_error):
    path = tmp_path / "holders.json"
    query = CoiQueryService(mock_db_session, holders_path=path)
    query.add_holder(name="Saved Holder")
    mock_db_session.commit()
    if file_error == "non_array":
        path.write_text("{}", encoding="utf-8")
    else:
        path.mkdir()
    assert query.search_holders().match_count == 1


def test_import_script_is_idempotent_against_sqlite(tmp_path, capsys):
    from sqlalchemy import create_engine

    from core.database import Base
    from scripts.import_coi_holders import EXIT_COMPLETED, EXIT_ENVIRONMENT, main

    db_path = tmp_path / "holders.db"
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    with mock_session(engine) as session:
        session.add(
            CoiHolder(tenant_id=1, name_key="already there", name="Already There", email="a@x.test")
        )
        session.commit()
    engine.dispose()
    db_url = f"sqlite:///{db_path}"

    seed = tmp_path / "seed.json"
    seed.write_text(
        json.dumps(
            [
                {"name": "Alpha LLC", "address": "10 Road", "city": "Dallas", "state": "TX"},
                {"name": "alpha llc", "address": "11 Road", "city": "Dallas", "state": "TX"},
                {"name": "Beta Transport", "email": "certs@beta.example"},
                {"name": "ALREADY THERE", "email": "seed@x.test"},
                {"address": "no name"},
                "not a record",
            ]
        ),
        encoding="utf-8",
    )

    assert main([]) == EXIT_ENVIRONMENT
    assert main(["--path", str(seed)]) == EXIT_ENVIRONMENT

    assert main(["--db-url", db_url, "--path", str(seed), "--dry-run"]) == EXIT_COMPLETED
    out = capsys.readouterr().out
    assert out.startswith("DRY-RUN:")
    assert "imported=2" in out and "existing=1" in out
    assert "invalid=2" in out and "duplicate_in_file=1" in out and "records=6" in out
    with mock_session(create_engine(db_url)) as session:
        assert session.query(CoiHolder).count() == 1

    assert main(["--db-url", db_url, "--path", str(seed)]) == EXIT_COMPLETED
    out = capsys.readouterr().out
    assert out.startswith("APPLY:")
    assert "imported=2" in out and "existing=1" in out
    for value in ("Alpha", "Beta", "Dallas", "beta.example", "Already"):
        assert value not in out

    assert main(["--db-url", db_url, "--path", str(seed)]) == EXIT_COMPLETED
    out = capsys.readouterr().out
    assert "imported=0" in out and "existing=3" in out

    with mock_session(create_engine(db_url)) as session:
        rows = {row.name_key: row for row in session.query(CoiHolder).filter_by(tenant_id=1)}
        assert set(rows) == {"already there", "alpha llc", "beta transport"}
        # Later seed entries win, matching load_coi_holders(); existing rows are untouched.
        assert rows["alpha llc"].name == "alpha llc"
        assert rows["alpha llc"].address == "11 Road"
        assert rows["already there"].email == "a@x.test"
        assert rows["beta transport"].email == "certs@beta.example"
        assert session.query(CoiHolder).filter_by(tenant_id=2).count() == 0
        merged = load_coi_holders(tmp_path / "missing.json", session=session, tenant_id=1)
        assert len(merged) == 3


@contextmanager
def mock_session(engine):
    from core.database import get_session

    session = get_session(engine)
    try:
        yield session
    finally:
        session.close()


def test_seed_library_excludes_empire_national():
    path = Path(__file__).resolve().parents[1] / "data" / "coi_holders.json"
    records = json.loads(path.read_text(encoding="utf-8"))
    names = [str(row.get("name", "")) for row in records if isinstance(row, dict)]
    assert names
    assert all("empire national" not in name.casefold() for name in names)
