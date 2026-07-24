from __future__ import annotations

import zipfile
from datetime import date, datetime, timedelta
from io import BytesIO

import pytest
from openpyxl import load_workbook

from core.application.database_reports import (
    AdditionalInterestReportFilters,
    DatabaseReportService,
)
from core.application.portfolio import PortfolioService
from core.audit import AuditActor, AuditEvent
from core.database import AdditionalInterest, Customer, CustomerEntity, Policy
from core.services import PolicyService
from utils.exporter import (
    create_additional_interests_csv,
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
            expiration_date=date.today() + timedelta(days=30),
        )
    )
    mock_db_session.add(
        Policy(
            policy_number="CUST-OLD",
            insured_name="Ada Lovelace",
            carrier_name="Carrier",
            customer_id=customer.id,
            policy_status="active",
            status="Active",
            expiration_date=date.today() - timedelta(days=1),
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
                "total_policies": 2,
                "active_policies": 1,
                "expired_policies": 1,
                "canceled_policies": 0,
                "replaced_policies": 0,
                "created_at": "",
            }
        ]
    ).decode("utf-8")
    assert "Ada Lovelace" in csv_text
    workbook = load_workbook(BytesIO(bundle.excel_bytes), read_only=True)
    assert workbook.sheetnames == ["Customers"]
    rows = list(workbook["Customers"].iter_rows(min_row=2, values_only=True))
    assert rows[0][2:7] == (2, 1, 1, 0, 0)


def test_build_additional_interests_report_filters_and_exports(mock_db_session):
    active = Policy(
        policy_number="AI-REPORT-1",
        insured_name="Alpha Logistics",
        carrier_name="Carrier",
        policy_status="active",
        effective_date=date.today() - timedelta(days=30),
        expiration_date=date.today() + timedelta(days=30),
    )
    expired = Policy(
        policy_number="AI-REPORT-2",
        insured_name="Beta Logistics",
        carrier_name="Carrier",
        policy_status="active",
        expiration_date=date.today() - timedelta(days=1),
    )
    active.additional_interests.extend(
        [
            AdditionalInterest(
                name="Delta Express INC",
                address="100 Main St",
                interest_type="Certificate Holder",
            ),
            AdditionalInterest(name="Other Bank", interest_type="Lienholder"),
        ]
    )
    expired.additional_interests.append(
        AdditionalInterest(
            name="Delta Express Leasing",
            interest_type="Lienholder",
        )
    )
    mock_db_session.add_all([active, expired])
    mock_db_session.commit()
    service = DatabaseReportService(mock_db_session)

    assert service.estimate_report_size("additional_interests") == 3
    assert service.estimate_report_size(
        "additional_interests",
        additional_interest_name="delta express",
    ) == 2
    assert service.estimate_report_size(
        "additional_interests",
        additional_interest_name="delta express",
        additional_interest_type="Lienholder",
    ) == 1

    bundle = service.build_report(
        "additional_interests",
        additional_interest_name="delta express",
    )
    assert bundle.scope == "additional_interests"
    assert bundle.additional_interest_count == 2
    assert bundle.csv_bytes == create_additional_interests_csv(
        [
            {
                "policy_number": "AI-REPORT-1",
                "insured_name": "Alpha Logistics",
                "interest_name": "Delta Express INC",
                "interest_type": "Certificate Holder",
                "interest_address": "100 Main St",
                "effective_date": str(active.effective_date),
                "expiration_date": str(active.expiration_date),
                "status": "active",
            },
            {
                "policy_number": "AI-REPORT-2",
                "insured_name": "Beta Logistics",
                "interest_name": "Delta Express Leasing",
                "interest_type": "Lienholder",
                "interest_address": None,
                "effective_date": "",
                "expiration_date": str(expired.expiration_date),
                "status": "expired",
            },
        ]
    )
    workbook = load_workbook(BytesIO(bundle.excel_bytes), read_only=True)
    assert workbook.sheetnames == ["Additional Interests"]
    rows = list(workbook["Additional Interests"].iter_rows(values_only=True))
    assert len(rows) == 3
    assert rows[0][:4] == (
        "policy_number",
        "insured_name",
        "interest_name",
        "interest_type",
    )


def test_additional_interest_report_normalizes_blank_filters(mock_db_session):
    policy = _add_policy(mock_db_session, number="AI-BLANK")
    policy.additional_interests.append(
        AdditionalInterest(name="Any Holder", interest_type="Certificate Holder")
    )
    mock_db_session.commit()
    service = DatabaseReportService(mock_db_session)

    assert service.count_additional_interests(
        AdditionalInterestReportFilters(name="  ", interest_type="  ")
    ) == 1


def test_policy_database_report_exports_resolved_status(mock_db_session):
    today = date.today()
    mock_db_session.add(
        Policy(
            policy_number="ACTIVE-REPORT",
            insured_name="Active Insured",
            carrier_name="Carrier",
            status="Active",
            policy_status="active",
            expiration_date=today + timedelta(days=30),
        )
    )
    mock_db_session.add(
        Policy(
            policy_number="EXPIRED-REPORT",
            insured_name="Expired Insured",
            carrier_name="Carrier",
            status="Active",
            policy_status="active",
            expiration_date=today - timedelta(days=1),
        )
    )
    mock_db_session.commit()

    bundle = DatabaseReportService(mock_db_session).build_policy_database_report()
    workbook = load_workbook(BytesIO(bundle.excel_bytes), read_only=True)
    rows = list(workbook["Summary"].iter_rows(values_only=True))
    header = rows[0]
    status_idx = header.index("status")
    number_idx = header.index("policy_number")
    status_by_number = {
        row[number_idx]: row[status_idx]
        for row in rows[1:]
    }

    assert status_by_number["ACTIVE-REPORT"] == "Active"
    assert status_by_number["EXPIRED-REPORT"] == "Expired"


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
        additional_interest_count=17,
        search_term=None,
    )
    mock_db_session.commit()
    event = mock_db_session.query(AuditEvent).one()
    assert event.action == "database.exported"
    assert event.object_id == "full_policy_database"
    assert event.metadata_json["format"] == "csv"
    assert event.metadata_json["policy_count"] == 42
    assert event.metadata_json["additional_interest_count"] == 17
