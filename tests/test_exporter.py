import zipfile
from io import BytesIO

from openpyxl import load_workbook

from core.application.portfolio import PortfolioDashboardData
from core.spreadsheet_safety import neutralize_spreadsheet_cell, spreadsheet_safe_row
from utils.exporter import (
    create_additional_interests_excel,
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


def test_neutralize_spreadsheet_cell_prefixes_formula_leaders():
    assert neutralize_spreadsheet_cell("=HYPERLINK(1)") == "'=HYPERLINK(1)"
    assert neutralize_spreadsheet_cell("  +1+1") == "'  +1+1"
    assert neutralize_spreadsheet_cell("-cmd") == "'-cmd"
    assert neutralize_spreadsheet_cell("@SUM(1)") == "'@SUM(1)"
    assert neutralize_spreadsheet_cell("\t=1") == "'\t=1"
    assert neutralize_spreadsheet_cell("\n=1") == "'\n=1"
    assert neutralize_spreadsheet_cell("\r=1") == "'\r=1"
    assert neutralize_spreadsheet_cell("Plain") == "Plain"
    assert neutralize_spreadsheet_cell("") == ""
    assert neutralize_spreadsheet_cell(12) == 12
    assert neutralize_spreadsheet_cell(None) is None
    assert spreadsheet_safe_row({"a": "=1", "b": 2}) == {"a": "'=1", "b": 2}


def test_additional_interests_excel_neutralizes_formulas():
    payload = create_additional_interests_excel(
        [
            {
                "policy_number": "P-1",
                "insured_name": "Insured",
                "interest_name": '=HYPERLINK("http://evil.example","click")',
                "interest_type": "Certificate Holder",
                "interest_address": "1 Main St",
                "effective_date": "2026-01-01",
                "expiration_date": "2027-01-01",
                "status": "Active",
            }
        ]
    )
    workbook = load_workbook(BytesIO(payload), read_only=True)
    sheet = workbook["Additional Interests"]
    headers = [cell.value for cell in sheet[1]]
    row = dict(zip(headers, [cell.value for cell in sheet[2]]))
    assert row["interest_name"].startswith("'=")
