from io import BytesIO

from openpyxl import load_workbook

from utils.exporter import create_excel_report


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
