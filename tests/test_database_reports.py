from __future__ import annotations

import zipfile
from datetime import date, datetime, timedelta
from io import BytesIO

import pytest
from openpyxl import load_workbook

from core.application.database_reports import DatabaseReportService
from core.application.portfolio import PortfolioService
from core.audit import AuditActor, AuditEvent
from core.database import Customer, CustomerEntity, Policy
from core.services import PolicyService
from utils.exporter import (
    create_customer_directory_csv,
    create_expiring_policies_csv,
    create_policy_csv_bundle,
    create_portfolio_summary_csv,
)


def _add_policy(session, *, number: str, insured: str = "Insured", updated_at: datetime | None = None):
    policy = Policy(
        policy_number=number,
        insured_name=insured,
        carrier_name="Carrier",
        updated_at=updated_at or datetime(2026, 1, 1),
    )
    session.add(policy)
    session.commit()
    return policy


def test_build_full_policy_database_report(mock_db_session):
    base_time = datetime(2026, 2, 1)
    for idx in range(7):
        _add_policy(
            mock_db_session,
            number=f"FULL-{idx}",
            updated_at=base_time + timedelta(seconds=idx),
        )

    service = DatabaseReportService(mock_db_session)
    bundle = service.build_policy_database_report(term=None)

    assert bundle.scope == "full_policy_database"
    assert bundle.policy_count == 7
    workbook = load_workbook(BytesIO(bundle.excel_bytes), read_only=True)
    assert workbook["Summary"].max_row == 8

    with zipfile.ZipFile(BytesIO(bundle.csv_bytes)) as archive:
        assert set(archive.namelist()) == {
            "summary.csv",
            "vehicles.csv",
            "coverages.csv",
            "drivers.csv",
        }


def test_build_search_results_report_uses_term(mock_db_session):
    _add_policy(mock_db_session, number="ALPHA-1", insured="Alpha Trucking")
    _add_policy(mock_db_session, number="BETA-1", insured="Beta Logistics")

    service = DatabaseReportService(mock_db_session)
    bundle = service.build_policy_database_report(term="Alpha")

    assert bundle.scope == "search_results_all"
    assert bundle.policy_count == 1
    assert bundle.search_term == "Alpha"
    workbook = load_workbook(BytesIO(bundle.excel_bytes), read_only=True)
    rows = list(workbook["Summary"].iter_rows(min_row=2, values_only=True))
    assert len(rows) == 1
    assert rows[0][2] == "ALPHA-1"


def test_build_portfolio_summary_report(mock_db_session):
    _add_policy(mock_db_session, number="P-1", insured="One")
    _add_policy(mock_db_session, number="P-2", insured="Two")

    service = DatabaseReportService(mock_db_session)
    bundle = service.build_portfolio_summary_report()

    assert bundle.scope == "portfolio_summary"
    assert bundle.policy_count == 2
    workbook = load_workbook(BytesIO(bundle.excel_bytes), read_only=True)
    assert {"Overview", "Carrier Distribution", "Expiration Timeline"} <= set(workbook.sheetnames)

    with zipfile.ZipFile(BytesIO(bundle.csv_bytes)) as archive:
        assert "overview.csv" in archive.namelist()


def test_build_expiring_policies_report(mock_db_session):
    today = date.today()
    mock_db_session.add(
        Policy(
            policy_number="EXP-1",
            insured_name="Soon",
            carrier_name="Carrier",
            expiration_date=today + timedelta(days=10),
        )
    )
    mock_db_session.add(
        Policy(
            policy_number="LATER-1",
            insured_name="Later",
            carrier_name="Carrier",
            expiration_date=today + timedelta(days=80),
        )
    )
    mock_db_session.commit()

    service = DatabaseReportService(mock_db_session)
    bundle = service.build_expiring_policies_report(days=30)

    assert bundle.scope == "expiring_30d"
    assert bundle.policy_count == 1
    csv_text = create_expiring_policies_csv(
        [
            {
                "policy_number": "EXP-1",
                "insured_name": "Soon",
                "carrier_name": "Carrier",
                "effective_date": "",
                "expiration_date": str(today + timedelta(days=10)),
                "days_remaining": 10,
            }
        ]
    ).decode("utf-8")
    assert "EXP-1" in csv_text


def test_build_customer_directory_report(mock_db_session):
    customer = Customer(full_name="Ada Lovelace")
    mock_db_session.add(customer)
    mock_db_session.flush()
    mock_db_session.add(
        CustomerEntity(customer_id=customer.id, entity_name="Analytical Engines LLC", entity_type="business")
    )
    mock_db_session.add(
        Policy(
            policy_number="CUST-1",
            insured_name="Ada Lovelace",
            carrier_name="Carrier",
            customer_id=customer.id,
            policy_status="active",
        )
    )
    mock_db_session.commit()

    service = DatabaseReportService(mock_db_session)
    bundle = service.build_customer_directory_report()

    assert bundle.scope == "customer_directory"
    assert bundle.customer_count == 1
    csv_text = create_customer_directory_csv(
        [
            {
                "full_name": "Ada Lovelace",
                "business_entities": "Analytical Engines LLC",
                "total_policies": 1,
                "active_policies": 1,
                "expired_policies": 0,
                "canceled_policies": 0,
                "replaced_policies": 0,
                "created_at": "",
            }
        ]
    ).decode("utf-8")
    assert "Ada Lovelace" in csv_text
    workbook = load_workbook(BytesIO(bundle.excel_bytes), read_only=True)
    assert workbook.sheetnames == ["Customers"]


def test_build_report_dispatches_by_key(mock_db_session):
    _add_policy(mock_db_session, number="DISPATCH-1")
    service = DatabaseReportService(mock_db_session)

    bundle = service.build_report("full_policy_database")
    assert bundle.scope == "full_policy_database"

    with pytest.raises(ValueError, match="Unknown report key"):
        service.build_report("not_a_report")


def test_record_database_export_enriched_metadata(mock_db_session):
    actor = AuditActor(user_id=1, email="admin@example.com", role="admin")
    portfolio = PortfolioService(mock_db_session, actor=actor)
    portfolio.record_database_export(
        scope="full_policy_database",
        report_format="csv",
        policy_count=42,
        customer_count=0,
        search_term=None,
    )
    mock_db_session.commit()
    event = mock_db_session.query(AuditEvent).one()
    assert event.action == "database.exported"
    assert event.object_id == "full_policy_database"
    assert event.metadata_json["format"] == "csv"
    assert event.metadata_json["policy_count"] == 42
