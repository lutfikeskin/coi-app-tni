from io import BytesIO
import zipfile

from openpyxl import load_workbook

from core.application.portfolio import PortfolioDashboardData
from utils.exporter import (
    create_customer_directory_csv,
    create_excel_report,
    create_policy_csv_bundle,
    create_portfolio_summary_csv,
    create_portfolio_summary_excel,
)


def test_excel_report_exports_normalized_naic_number():
    report = create_excel_report(
        [
            {
                "policy": {
                    "carrier_name": "United Financial Casualty Co",
                    "naic_number": "11770",
                    "policy_number": "P-1",
                    "insured_name": "Insured",
                },
                "vehicles": [],
                "coverages": [],
                "drivers": [],
            }
        ]
    )

    workbook = load_workbook(BytesIO(report), read_only=True)
    sheet = workbook["Summary"]
    headers = [cell.value for cell in sheet[1]]
    values = [cell.value for cell in sheet[2]]
    row = dict(zip(headers, values))

    assert row["naic_number"] == "11770"


def test_policy_csv_bundle_contains_four_files():
    payload = create_policy_csv_bundle(
        [
            {
                "policy": {
                    "carrier_name": "Carrier",
                    "policy_number": "P-1",
                    "insured_name": "Insured",
                },
                "vehicles": [],
                "coverages": [],
                "drivers": [],
            }
        ]
    )
    with zipfile.ZipFile(BytesIO(payload)) as archive:
        assert set(archive.namelist()) == {
            "summary.csv",
            "vehicles.csv",
            "coverages.csv",
            "drivers.csv",
        }


def test_portfolio_summary_exports():
    dashboard = PortfolioDashboardData(
        total_policies=3,
        total_vehicles=5,
        total_premium=1200.0,
        daily_spend=0.12,
        expiring_soon=[],
        expiring_later=[],
        carrier_distribution={"Carrier A": 2, "Carrier B": 1},
        expiration_timeline={"Jan 2026": 1},
        recent_policies=[],
    )
    workbook = load_workbook(BytesIO(create_portfolio_summary_excel(dashboard)), read_only=True)
    assert {"Overview", "Carrier Distribution", "Expiration Timeline"} <= set(workbook.sheetnames)
    with zipfile.ZipFile(BytesIO(create_portfolio_summary_csv(dashboard))) as archive:
        assert "overview.csv" in archive.namelist()


def test_customer_directory_csv_exports_rows():
    csv_text = create_customer_directory_csv(
        [
            {
                "full_name": "Ada",
                "business_entities": "Biz",
                "total_policies": 1,
                "active_policies": 1,
                "expired_policies": 0,
                "canceled_policies": 0,
                "replaced_policies": 0,
                "created_at": "2026-01-01",
            }
        ]
    ).decode("utf-8")
    assert "Ada" in csv_text
    assert "full_name" in csv_text
