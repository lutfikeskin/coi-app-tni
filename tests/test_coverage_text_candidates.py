from modules.extraction.coverage_text_candidates import (
    apply_coverage_text_candidates,
    extract_coverage_text_candidates,
)


class StubPdfProcessor:
    def __init__(self, pages):
        self.pages = pages

    def get_page_count(self):
        return len(self.pages)

    def extract_text(self, page_indices):
        return "\n".join(
            self.pages[index] for index in page_indices if 0 <= index < len(self.pages)
        )


VALID_VEHICLE = [{"vin": "W1Y40BHY3NT108525"}]


def _candidate_by_code(candidates, code):
    return next(candidate for candidate in candidates if candidate["coverage_code"] == code)


def test_progressive_um_uim_lines_yield_csl_candidates():
    processor = StubPdfProcessor(
        [
            "\n".join(
                [
                    "Uninsured Motorist Bodily Injury $100,000 combined single limit 24",
                    "Underinsured Motorist Bodily Injury $100,000 combined single limit 42",
                ]
            )
        ]
    )

    candidates = extract_coverage_text_candidates(
        processor, "commercial_auto", VALID_VEHICLE
    )

    um = _candidate_by_code(candidates, "UM_CSL")
    uim = _candidate_by_code(candidates, "UIM_CSL")
    assert um["limits"] == {"combined_single_limit": 100000}
    assert uim["limits"] == {"combined_single_limit": 100000}
    assert um["action"] == "add_missing"
    assert uim["action"] == "add_missing"


def test_progressive_rental_per_day_beats_max_amount():
    processor = StubPdfProcessor(
        [
            "\n".join(
                [
                    "Other Coverages",
                    "Rental",
                    "Limit",
                    "$40 per day",
                    "Rental",
                    "Premium",
                    "$64",
                    "Max $1,200",
                ]
            )
        ]
    )

    candidates = extract_coverage_text_candidates(
        processor, "commercial_auto", VALID_VEHICLE
    )

    rental = _candidate_by_code(candidates, "RENTAL")
    assert rental["limits"] == {"per_occurrence": 40}
    assert rental["metadata"]["max_amount"] == 1200
    assert rental["action"] == "replace_limit"


def test_sole_vehicle_schedule_yields_comp_coll_deductible_candidates():
    processor = StubPdfProcessor(
        [
            "\n".join(
                [
                    "Physical Damage",
                    "Comp/Glass",
                    "Deductible",
                    "$1,000/$0",
                    "Coll Waiver",
                    "Deductible",
                    "$1,000",
                ]
            )
        ]
    )

    candidates = extract_coverage_text_candidates(
        processor, "commercial_auto", VALID_VEHICLE
    )

    comp = _candidate_by_code(candidates, "COMP")
    coll = _candidate_by_code(candidates, "COLL")
    assert comp["deductible"] == 1000
    assert coll["deductible"] == 1000
    assert comp["vehicle_vin"] == "W1Y40BHY3NT108525"
    assert coll["vehicle_vin"] == "W1Y40BHY3NT108525"
    assert comp["action"] == "add_missing"
    assert coll["action"] == "add_missing"


def test_multiple_vehicle_physical_damage_candidates_are_suggestions():
    processor = StubPdfProcessor(["Comp/Glass\nDeductible\n$1,000/$0"])
    vehicles = [{"vin": "W1Y40BHY3NT108525"}, {"vin": "1FTFW1E50LFA00001"}]

    candidates = extract_coverage_text_candidates(
        processor, "commercial_auto", vehicles
    )

    comp = _candidate_by_code(candidates, "COMP")
    assert comp["vehicle_vin"] is None
    assert comp["action"] == "suggest_only"


def test_apply_candidates_adds_missing_and_replaces_rental_limit():
    final = {
        "coverages": [
            {
                "coverage_code": "RENTAL",
                "family": "physical_damage",
                "limit_structure": "per_occurrence",
                "limits": {"per_occurrence": 1200},
            }
        ],
        "extraction_audit": {},
    }
    candidates = [
        {
            "coverage_code": "UM_CSL",
            "limits": {"combined_single_limit": 100000},
            "deductible": None,
            "vehicle_vin": None,
            "confidence": "high",
            "page_index": 1,
            "matched_text": "Uninsured Motorist Bodily Injury $100,000 combined single limit",
            "source": "pdf_text_candidate",
            "action": "add_missing",
        },
        {
            "coverage_code": "RENTAL",
            "limits": {"per_occurrence": 40},
            "deductible": None,
            "vehicle_vin": None,
            "confidence": "high",
            "page_index": 2,
            "matched_text": "Rental Limit $40 per day Max $1,200",
            "source": "pdf_text_candidate",
            "action": "replace_limit",
            "metadata": {"max_amount": 1200},
        },
    ]

    apply_coverage_text_candidates(final, candidates, "commercial_auto")

    by_code = {row["coverage_code"]: row for row in final["coverages"]}
    assert by_code["UM_CSL"]["limits"] == {"combined_single_limit": 100000}
    assert by_code["RENTAL"]["limits"] == {"per_occurrence": 40}
    audit = final["extraction_audit"]["coverage_text_candidates"]
    assert [row["status"] for row in audit] == ["applied", "applied"]
    assert [row["reason"] for row in audit] == ["added_missing", "replaced_limit"]


def test_apply_candidates_records_suggestion_without_mutating_coverages():
    final = {"coverages": [], "extraction_audit": {}}
    candidate = {
        "coverage_code": "COMP",
        "limits": {},
        "deductible": 1000,
        "vehicle_vin": None,
        "confidence": "high",
        "page_index": 1,
        "matched_text": "Comp/Glass Deductible $1,000",
        "source": "pdf_text_candidate",
        "action": "suggest_only",
    }

    apply_coverage_text_candidates(final, [candidate], "commercial_auto")

    assert final["coverages"] == []
    assert final["extraction_audit"]["coverage_text_candidates"][0]["status"] == "suggested"
