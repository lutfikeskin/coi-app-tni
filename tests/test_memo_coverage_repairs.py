"""Unit tests for memorandum cargo/reefer and physical-damage text repairs."""

from fixtures.memo_cgl_collapsed_text import KIMPHO_MEMO_CGL_COLLAPSED_PAGE

from policyextract.pipeline.memo_cargo_reefer import extract_memo_cargo_reefer_limits
from policyextract.pipeline.memo_physical_damage import extract_memo_physical_damage_schedule


class StubPdfProcessor:
    def __init__(self, pages):
        self.pages = pages

    def get_page_count(self):
        return len(self.pages)

    def extract_text(self, page_indices):
        return "\n".join(
            self.pages[index] for index in page_indices if 0 <= index < len(self.pages)
        )


KIMPHO_VEHICLE_PAGE = (
    "ACTIVE VEHICLESYR/MAKE/MODEL VIN PHYSICAL DAMAGE COVERAGE (STATEDAMOUNT)"
    "(Stated Amount Limit/Deductible)"
    "2022 FORD TRANSIT1FDBF6P86NKA63293"
    "2022 FORD TRANSIT1FDBR5ZG0NKA85487"
    "2016 FORD TRANSIT1FDDF9PM5GKA87935"
    "COMPREHENSIVE DEDUCTIBLE$1000 COLLISION DEDUCTIBLE$1000 "
    "FIRE, THEFT AND SPECIFIC CAUSES OF LOSSDEDUCTIBLE N/A"
    "2019 GMC SAVANA7GZ07SFG2KN000117"
    "2022 DODGE RAM 35003C7WRVLG6NE138164"
    "2025 FREIGHTLINER M23ALACWFC1SDWD0538"
    "COMPREHENSIVE DEDUCTIBLE$1000 COLLISION DEDUCTIBLE$1000 "
    "FIRE, THEFT AND SPECIFIC CAUSES OF LOSSDEDUCTIBLE N/A"
    "2021 DODGE RAM 35003C7WRVMG3ME552130"
    "2017 FORD TRANSIT1FDBF9ZM6HKB18843"
    "2021 DODGE RAM 25003C6UR5CL6MG659378"
    "COMPREHENSIVE DEDUCTIBLE$1000 COLLISION DEDUCTIBLE$1000 "
    "FIRE, THEFT AND SPECIFIC CAUSES OF LOSSDEDUCTIBLE N/A"
    "2015 FREIGHTLINER M23ALACWDT7FDGT3539 "
    "COMPREHENSIVE DEDUCTIBLE$2500 COLLISION DEDUCTIBLE$2500 "
    "FIRE, THEFT AND SPECIFIC CAUSES OF LOSSDEDUCTIBLE N/A"
    "ACTIVE DRIVERSArkadiy Kim"
)


def test_kimpho_cargo_and_reefer_slash_pairs():
    processor = StubPdfProcessor([KIMPHO_MEMO_CGL_COLLAPSED_PAGE])
    limits = extract_memo_cargo_reefer_limits(processor)
    assert limits["cargo_limit"] == "$100,000"
    assert limits["cargo_deductible"] == "$1,000"
    assert limits["reefer_limit"] == "$100,000"
    assert limits["reefer_deductible"] == "$2,500"


def test_kimpho_physical_damage_schedule_vin_deductibles():
    vehicles = [
        {"vin": "1FDBF6P86NKA63293"},
        {"vin": "1FDBR5ZG0NKA85487"},
        {"vin": "1FDDF9PM5GKA87935"},
        {"vin": "7GZ07SFG2KN000117"},
        {"vin": "3C7WRVLG6NE138164"},
        {"vin": "3ALACWFC1SDWD0538"},
        {"vin": "3C7WRVMG3ME552130"},
        {"vin": "1FDBF9ZM6HKB18843"},
        {"vin": "3C6UR5CL6MG659378"},
        {"vin": "3ALACWDT7FDGT3539"},
    ]
    processor = StubPdfProcessor([KIMPHO_VEHICLE_PAGE])
    result = extract_memo_physical_damage_schedule(processor, vehicles)

    # The first three groups list several VINs before a single amount.
    # Only the final vehicle has its own row. Never flatten mixed amounts.
    assert result["comp_deductible"] is None
    assert result["coll_deductible"] is None

    by_vin = {}
    for row in result["coverages"]:
        by_vin.setdefault(row["vehicle_vin"], {})[row["coverage_code"]] = row["deductible"]

    assert by_vin[None] == {"COMP": 1000, "COLL": 1000}
    assert by_vin["3ALACWDT7FDGT3539"]["COMP"] == 2500
    assert by_vin["3ALACWDT7FDGT3539"]["COLL"] == 2500
    assert len(by_vin) == 2
