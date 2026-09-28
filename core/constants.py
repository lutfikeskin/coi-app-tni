import os

POLICY_TYPES = [
    "personal_auto",
    "commercial_auto",
    "general_liability",
    "bop",
    "commercial_package",
    "umbrella",
    "motor_truck_cargo",
    "unknown",
]

STATUS_OPTIONS = ["Active", "Pending", "Quote", "Expired", "Cancelled"]

CONFIDENCE_OPTIONS = ["high", "medium", "low"]

VEHICLE_TYPES = [
    "Trailer",
    "Tractor",
    "Straight Truck",
    "Cargo Van",
    "Box Truck",
    "Dump Truck",
    "Tow Truck",
    "Flatbed Truck",
    "Refrigerated Truck",
    "Pickup",
    "Private Passenger Auto",
    "Truck",
]

INTEREST_TYPES = [
    "Loss Payee",
    "Additional Insured",
    "Lienholder",
    "Certificate Holder",
    "Mortgagee",
    "Other",
]

VIN_REGEX = "^[A-HJ-NPR-Z0-9]{17}$"

DEFAULT_DAILY_BUDGET = float(os.getenv("EXTRACTION_DAILY_BUDGET", "2.5"))

# Ceiling on structured-generation output so one response cannot grow without
# bound; well above the largest extraction schema seen in evaluation.
GEMINI_MAX_OUTPUT_TOKENS = 32768

# Budget reserved per Gemini call before it is made, replaced by the real
# cost afterwards. Generous versus a typical call so concurrent workers
# cannot collectively overrun the daily budget.
GEMINI_RESERVED_COST_PER_CALL = 0.05

# Budget reserved per Gemini call before it is made, replaced by the real
# cost afterwards. Generous versus a typical call so concurrent workers
# cannot collectively overrun the daily budget.
GEMINI_RESERVED_COST_PER_CALL = 0.05

# Policy list/search (Database table, COI, Dashboard pickers)
POLICY_SEARCH_PAGE_LIMIT = 100
POLICY_DELETE_CANDIDATE_LIMIT = 500
DATABASE_REPORT_PAGE_SIZE = 100
DATABASE_REPORT_LARGE_WARNING_THRESHOLD = 500

# Product name (sidebar / page title should stay in sync in app.py)
APP_DISPLAY_NAME = "Insurance Doc Intelligence"
APP_DISPLAY_TAGLINE = "Policy Intelligence Hub"
