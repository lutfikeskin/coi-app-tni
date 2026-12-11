import io
import zipfile

import pandas as pd

from core.spreadsheet_safety import neutralize_spreadsheet_cell
from policyextract.ontology.display import format_coverage_limit

POLICY_COLUMNS = [
    "carrier_name",
    "naic_number",
    "policy_number",
    "effective_date",
    "expiration_date",
    "account_type",
    "policy_type",
    "status",
    "classification_confidence",
    "classification_signals",
    "insured_name",
    "business_name",
    "insured_address",
    "insured_city",
    "insured_state_code",
    "insured_zip",
    "premium",
    "state",
    "financial_responsibility_name",
    "liability_limit",
    "general_liability_limit",
    "cargo_limit",
    "cargo_deductible",
    "has_full_collision",
    "has_general_liability",
    "has_auto_liability",
]
VEHICLE_COLUMNS = [
    "year",
    "make",
    "model",
    "vin",
    "gvw",
    "type",
    "chassis",
    "body",
    "policy_number",
]
COVERAGE_COLUMNS = [
    "policy_number",
    "type",
    "coverage_code",
    "family",
    "per_person",
    "per_accident",
    "per_occurrence",
    "combined_single_limit",
    "aggregate",
    "deductible",
    "limit_display",
]
DRIVER_COLUMNS = ["full_name", "license_number", "is_excluded", "policy_number"]

EXPIRING_POLICY_COLUMNS = [
    "policy_number",
    "insured_name",
    "carrier_name",
    "effective_date",
    "expiration_date",
    "days_remaining",
]
CUSTOMER_DIRECTORY_COLUMNS = [
    "full_name",
    "business_entities",
    "total_policies",
    "active_policies",
    "expired_policies",
    "canceled_policies",
    "replaced_policies",
    "created_at",
]
CERTIFICATE_ISSUANCE_COLUMNS = [
    "issued_at",
    "policy_number",
    "insured_name",
    "holder_name",
    "holder_address",
    "interest_type",
    "delivery_channel",
    "issued_by",
]
ADDITIONAL_INTEREST_COLUMNS = [
    "policy_number",
    "insured_name",
    "interest_name",
    "interest_type",
    "interest_address",
    "effective_date",
    "expiration_date",
    "status",
]


def _split_policy_export_frames(policies_data):
    policies_list = []
    vehicles_list = []
    coverages_list = []
    drivers_list = []

    for entry in policies_data:
        policy = entry.get("policy", {})
        policy_num = policy.get("policy_number", "UNKNOWN")

        policies_list.append(policy)

        for vehicle in entry.get("vehicles", []):
            v_copy = vehicle.copy()
            v_copy["policy_number"] = policy_num
            vehicles_list.append(v_copy)

        for coverage in entry.get("coverages", []):
            c_copy = coverage.copy()
            c_copy["policy_number"] = policy_num
            if "limit_display" not in c_copy:
                c_copy["limit_display"] = format_coverage_limit(c_copy)
            coverages_list.append(c_copy)

        for driver in entry.get("drivers", []):
            d_copy = driver.copy()
            d_copy["policy_number"] = policy_num
            drivers_list.append(d_copy)

    df_policy = pd.DataFrame(policies_list).reindex(columns=POLICY_COLUMNS)
    df_vehicles = pd.DataFrame(vehicles_list).reindex(columns=VEHICLE_COLUMNS)
    df_coverages = pd.DataFrame(coverages_list).reindex(columns=COVERAGE_COLUMNS)
    df_drivers = pd.DataFrame(drivers_list).reindex(columns=DRIVER_COLUMNS)
    return df_policy, df_vehicles, df_coverages, df_drivers


def _neutralize_spreadsheet_formula(value):
    return neutralize_spreadsheet_cell(value)


def _spreadsheet_safe(df: pd.DataFrame) -> pd.DataFrame:
    safe = df.copy()
    for column in safe.columns:
        safe[column] = safe[column].map(_neutralize_spreadsheet_formula)
    return safe


def _dataframe_to_csv_bytes(df: pd.DataFrame) -> bytes:
    buffer = io.BytesIO()
    _spreadsheet_safe(df).to_csv(buffer, index=False)
    return buffer.getvalue()


def _zip_csv_files(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, payload in files.items():
            archive.writestr(name, payload)
    return buffer.getvalue()


def create_excel_report(policies_data):
    """
    Converts a list of policy dictionaries (including nested vehicles, coverages, drivers)
    into a multi-tab Excel file.

    Args:
        policies_data: List of policy dictionaries containing 'policy', 'vehicles', 'coverages', and 'drivers'.
    """
    df_policy, df_vehicles, df_coverages, df_drivers = _split_policy_export_frames(policies_data)

    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        _spreadsheet_safe(df_policy).to_excel(writer, sheet_name="Summary", index=False)
        _spreadsheet_safe(df_vehicles).to_excel(writer, sheet_name="Vehicles", index=False)
        _spreadsheet_safe(df_coverages).to_excel(writer, sheet_name="Coverages", index=False)
        _spreadsheet_safe(df_drivers).to_excel(writer, sheet_name="Drivers", index=False)

    return output.getvalue()


def create_policy_csv_bundle(policies_data) -> bytes:
    df_policy, df_vehicles, df_coverages, df_drivers = _split_policy_export_frames(policies_data)
    return _zip_csv_files(
        {
            "summary.csv": _dataframe_to_csv_bytes(df_policy),
            "vehicles.csv": _dataframe_to_csv_bytes(df_vehicles),
            "coverages.csv": _dataframe_to_csv_bytes(df_coverages),
            "drivers.csv": _dataframe_to_csv_bytes(df_drivers),
        }
    )


def create_portfolio_summary_excel(dashboard_data) -> bytes:
    overview, carriers, timeline = _portfolio_summary_frames(dashboard_data)

    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        _spreadsheet_safe(overview).to_excel(writer, sheet_name="Overview", index=False)
        _spreadsheet_safe(carriers).to_excel(writer, sheet_name="Carrier Distribution", index=False)
        _spreadsheet_safe(timeline).to_excel(writer, sheet_name="Expiration Timeline", index=False)
    return output.getvalue()


def create_portfolio_summary_csv(dashboard_data) -> bytes:
    overview, carriers, timeline = _portfolio_summary_frames(dashboard_data)
    return _zip_csv_files(
        {
            "overview.csv": _dataframe_to_csv_bytes(overview),
            "carrier_distribution.csv": _dataframe_to_csv_bytes(carriers),
            "expiration_timeline.csv": _dataframe_to_csv_bytes(timeline),
        }
    )


def _portfolio_summary_frames(dashboard_data):
    overview = pd.DataFrame(
        [
            {"metric": "total_policies", "value": dashboard_data.total_policies},
            {"metric": "total_vehicles", "value": dashboard_data.total_vehicles},
            {"metric": "total_premium", "value": dashboard_data.total_premium},
            {"metric": "daily_spend", "value": dashboard_data.daily_spend},
        ]
    )
    carriers = pd.DataFrame(
        [
            {"carrier_name": name, "policy_count": count}
            for name, count in dashboard_data.carrier_distribution.items()
        ]
    )
    timeline = pd.DataFrame(
        [
            {"month": month, "expiring_count": count}
            for month, count in dashboard_data.expiration_timeline.items()
        ]
    )
    return overview, carriers, timeline


def create_expiring_policies_excel(rows) -> bytes:
    df = pd.DataFrame(rows).reindex(columns=EXPIRING_POLICY_COLUMNS)
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        _spreadsheet_safe(df).to_excel(writer, sheet_name="Expiring Policies", index=False)
    return output.getvalue()


def create_expiring_policies_csv(rows) -> bytes:
    df = pd.DataFrame(rows).reindex(columns=EXPIRING_POLICY_COLUMNS)
    return _dataframe_to_csv_bytes(df)


def create_customer_directory_excel(rows) -> bytes:
    df = pd.DataFrame(rows).reindex(columns=CUSTOMER_DIRECTORY_COLUMNS)
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        _spreadsheet_safe(df).to_excel(writer, sheet_name="Customers", index=False)
    return output.getvalue()


def create_customer_directory_csv(rows) -> bytes:
    df = pd.DataFrame(rows).reindex(columns=CUSTOMER_DIRECTORY_COLUMNS)
    return _dataframe_to_csv_bytes(df)


def create_additional_interests_excel(rows) -> bytes:
    df = pd.DataFrame(rows).reindex(columns=ADDITIONAL_INTEREST_COLUMNS)
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        _spreadsheet_safe(df).to_excel(writer, sheet_name="Additional Interests", index=False)
    return output.getvalue()


def create_additional_interests_csv(rows) -> bytes:
    df = pd.DataFrame(rows).reindex(columns=ADDITIONAL_INTEREST_COLUMNS)
    return _dataframe_to_csv_bytes(df)


def create_certificate_issuances_excel(rows) -> bytes:
    df = pd.DataFrame(rows).reindex(columns=CERTIFICATE_ISSUANCE_COLUMNS)
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        _spreadsheet_safe(df).to_excel(writer, sheet_name="Certificates Issued", index=False)
    return output.getvalue()


def create_certificate_issuances_csv(rows) -> bytes:
    df = pd.DataFrame(rows).reindex(columns=CERTIFICATE_ISSUANCE_COLUMNS)
    return _dataframe_to_csv_bytes(df)
