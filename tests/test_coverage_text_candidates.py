import pytest

from policyextract.pipeline.coverage_text_candidates import (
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

    candidates = extract_coverage_text_candidates(processor, "commercial_auto", VALID_VEHICLE)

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

    candidates = extract_coverage_text_candidates(processor, "commercial_auto", VALID_VEHICLE)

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

    candidates = extract_coverage_text_candidates(processor, "commercial_auto", VALID_VEHICLE)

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

    candidates = extract_coverage_text_candidates(processor, "commercial_auto", vehicles)

    comp = _candidate_by_code(candidates, "COMP")
    assert comp["vehicle_vin"] is None
    assert comp["action"] == "suggest_only"


def test_trailer_premium_does_not_become_a_vehicle_deductible():
    processor = StubPdfProcessor(
        ['Comprehensive\nCollision\n$2,152.50\n"Included"\n$2,152.50\n$75,000.00']
    )
    assert extract_coverage_text_candidates(processor, "commercial_auto", VALID_VEHICLE) == []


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


def test_apply_candidates_deduplicates_physical_damage_by_semantic_identity():
    candidates = extract_coverage_text_candidates(
        StubPdfProcessor(
            [
                "Comp/Glass\nDeductible\n$1,000/$0\nComp/Glass\nPremium\n$235\n"
                "Coll Waiver\nDeductible\n$1,000\nColl Waiver\nPremium\n$1327"
            ]
        ),
        "commercial_auto",
        VALID_VEHICLE,
    )
    final = {"coverages": [], "extraction_audit": {}}

    # Discovery order must not turn premium amounts into fallback mutations.
    apply_coverage_text_candidates(final, list(reversed(candidates)), "commercial_auto")

    rows = {(row["coverage_code"], row.get("vehicle_vin")): row for row in final["coverages"]}
    assert rows[("COMP", "W1Y40BHY3NT108525")]["deductible"] == 1000
    assert rows[("COLL", "W1Y40BHY3NT108525")]["deductible"] == 1000
    assert len(candidates) == 2  # Premium rows are no longer repair candidates.


def test_sole_vehicle_candidate_does_not_duplicate_a_vinless_row():
    # The model's row has no VIN yet; assembly binds it to the sole vehicle later.
    candidates = extract_coverage_text_candidates(
        StubPdfProcessor(["Comp/Glass\nDeductible\n$1,000/$0\nColl Waiver\nDeductible\n$1,000"]),
        "commercial_auto",
        VALID_VEHICLE,
    )
    final = {
        "vehicles": VALID_VEHICLE,
        "coverages": [
            {"coverage_code": "COMP", "limits": {}, "deductible": 1000, "vehicle_vin": None},
            {"coverage_code": "COLL", "limits": {}, "deductible": 1000, "vehicle_vin": None},
        ],
        "extraction_audit": {},
    }

    apply_coverage_text_candidates(final, candidates, "commercial_auto")

    assert [row["coverage_code"] for row in final["coverages"]] == ["COMP", "COLL"]
    audit = final["extraction_audit"]["coverage_text_candidates"]
    assert {row["reason"] for row in audit} == {"coverage_already_present"}


@pytest.mark.parametrize("current_amount", [500, "invalid"])
def test_rental_conflict_is_suggestion_only(current_amount):
    final = {
        "coverages": [
            {
                "coverage_code": "RENTAL",
                "family": "physical_damage",
                "limit_structure": "per_occurrence",
                "limits": {"per_occurrence": current_amount},
            }
        ],
        "extraction_audit": {},
    }
    candidate = {
        "coverage_code": "RENTAL",
        "limits": {"per_occurrence": 40},
        "deductible": None,
        "vehicle_vin": None,
        "confidence": "high",
        "page_index": 1,
        "matched_text": "Rental Limit $40 per day Max $1,200",
        "source": "pdf_text_candidate",
        "action": "replace_limit",
        "metadata": {"max_amount": 1200},
    }

    apply_coverage_text_candidates(final, [candidate], "commercial_auto")

    assert final["coverages"][0]["limits"] == {"per_occurrence": current_amount}
    audit = final["extraction_audit"]["coverage_text_candidates"][0]
    assert audit["status"] == "suggested"
    assert audit["reason"] == "rental_limit_conflict"


@pytest.mark.parametrize("current_amount", [None, 40, 1200])
def test_rental_replacement_matches_vehicle_scoped_row_without_duplicate(current_amount):
    final = {
        "coverages": [
            {
                "coverage_code": "RENTAL",
                "family": "physical_damage",
                "limit_structure": "per_occurrence",
                "limits": {"per_occurrence": current_amount},
                "vehicle_vin": "W1Y40BHY3NT108525",
            }
        ],
        "extraction_audit": {},
    }
    candidate = {
        "coverage_code": "RENTAL",
        "limits": {"per_occurrence": 40},
        "deductible": None,
        "vehicle_vin": None,
        "confidence": "high",
        "page_index": 1,
        "matched_text": "Rental Limit $40 per day Max $1,200",
        "source": "pdf_text_candidate",
        "action": "replace_limit",
        "metadata": {"max_amount": 1200},
    }

    apply_coverage_text_candidates(final, [candidate], "commercial_auto")

    assert len(final["coverages"]) == 1
    assert final["coverages"][0]["vehicle_vin"] == "W1Y40BHY3NT108525"
    assert final["coverages"][0]["limits"] == {"per_occurrence": 40}
    assert final["coverages"][0]["limit_descriptor"] == "$40 per day; maximum $1,200"
    assert final["extraction_audit"]["coverage_text_candidates"][0]["reason"] == ("replaced_limit")


def test_rental_replacement_skips_ambiguous_existing_rows():
    final = {
        "coverages": [
            {
                "coverage_code": "RENTAL",
                "family": "physical_damage",
                "limit_structure": "per_occurrence",
                "limits": {"per_occurrence": 1200},
                "vehicle_vin": "W1Y40BHY3NT108525",
            },
            {
                "coverage_code": "RENTAL",
                "family": "physical_damage",
                "limit_structure": "per_occurrence",
                "limits": {"per_occurrence": 1200},
                "vehicle_vin": "1FTFW1E50LFA00001",
            },
        ],
        "extraction_audit": {},
    }
    candidate = {
        "coverage_code": "RENTAL",
        "limits": {"per_occurrence": 40},
        "deductible": None,
        "vehicle_vin": None,
        "confidence": "high",
        "page_index": 1,
        "matched_text": "Rental Limit $40 per day Max $1,200",
        "source": "pdf_text_candidate",
        "action": "replace_limit",
        "metadata": {"max_amount": 1200},
    }

    apply_coverage_text_candidates(final, [candidate], "commercial_auto")

    assert [row["limits"] for row in final["coverages"]] == [
        {"per_occurrence": 1200},
        {"per_occurrence": 1200},
    ]
    audit = final["extraction_audit"]["coverage_text_candidates"][0]
    assert audit["status"] == "suggested"
    assert audit["reason"] == "rental_ambiguous_existing"


def test_rental_text_fills_descriptor_only_row_with_daily_and_cap():
    processor = StubPdfProcessor(["Rental Limit $40 per day Max $1,200"])
    candidates = extract_coverage_text_candidates(processor, "commercial_auto", VALID_VEHICLE)
    rental = _candidate_by_code(candidates, "RENTAL")
    final = {
        "coverages": [{"coverage_code": "RENTAL", "limits": {}, "limit_descriptor": "$40 per day"}]
    }

    apply_coverage_text_candidates(final, [rental], "commercial_auto")

    assert final["coverages"][0]["limits"] == {"per_occurrence": 40}
    assert final["coverages"][0]["limit_descriptor"] == "$40 per day; maximum $1,200"


@pytest.mark.parametrize(
    "vehicles", [VALID_VEHICLE, VALID_VEHICLE + [{"vin": "1FTFW1E50LFA00001"}]]
)
def test_rental_cap_is_not_taken_from_next_vehicle_schedule(vehicles):
    processor = StubPdfProcessor(
        ["Rental Limit $40 per day\nVIN: 1FTFW1E50LFA00001\nRental Max $3,000"]
    )
    candidates = extract_coverage_text_candidates(processor, "commercial_auto", vehicles)
    rental = _candidate_by_code(candidates, "RENTAL")
    assert rental["limits"] == {"per_occurrence": 40}
    assert not rental.get("metadata", {}).get("max_amount")
    if len(vehicles) > 1:
        assert rental["action"] == "suggest_only"


def test_vinless_row_is_not_the_sole_vin_vehicle_row_when_there_are_more_vehicles():
    # A tractor with a VIN and a trailer without one: assembly binds nothing, so the
    # VIN-less row is not the VIN vehicle's coverage.
    candidates = extract_coverage_text_candidates(
        StubPdfProcessor(["Comp/Glass\nDeductible\n$1,000/$0"]),
        "commercial_auto",
        [*VALID_VEHICLE, {"vin": None, "vehicle_type": "trailer"}],
    )
    final = {
        "vehicles": [*VALID_VEHICLE, {"vin": None, "vehicle_type": "trailer"}],
        "coverages": [
            {"coverage_code": "COMP", "limits": {}, "deductible": 500, "vehicle_vin": None}
        ],
        "extraction_audit": {},
    }

    apply_coverage_text_candidates(final, candidates, "commercial_auto")

    comp_vins = [
        row.get("vehicle_vin") for row in final["coverages"] if row["coverage_code"] == "COMP"
    ]
    assert comp_vins == [None, "W1Y40BHY3NT108525"]


@pytest.mark.parametrize(("code", "candidate_code"), [("UM_BI", "UM_CSL"), ("UIM_BI", "UIM_CSL")])
def test_statutory_motorist_row_blocks_a_csl_text_candidate(code, candidate_code):
    final = {
        "coverages": [
            {
                "coverage_code": code,
                "limits": {},
                "limit_descriptor": "Statutory",
                "vehicle_vin": None,
            }
        ],
        "extraction_audit": {},
    }
    candidate = {
        "coverage_code": candidate_code,
        "limits": {"combined_single_limit": 87},
        "deductible": None,
        "vehicle_vin": None,
        "confidence": "high",
        "page_index": 1,
        "matched_text": "Uninsured Motorists Combined Single Limit Statutory $87",
        "source": "pdf_text_candidate",
        "action": "add_missing",
    }

    apply_coverage_text_candidates(final, [candidate], "commercial_auto")

    assert [row["coverage_code"] for row in final["coverages"]] == [code]
    assert (
        final["extraction_audit"]["coverage_text_candidates"][0]["reason"]
        == "coverage_already_present"
    )


def test_motorist_bi_row_with_amounts_does_not_block_a_csl_text_candidate():
    final = {
        "coverages": [
            {"coverage_code": "UM_BI", "limits": {"per_person": 25000, "per_accident": 50000}}
        ],
        "extraction_audit": {},
    }
    candidate = {
        "coverage_code": "UM_CSL",
        "limits": {"combined_single_limit": 100000},
        "deductible": None,
        "vehicle_vin": None,
        "confidence": "high",
        "page_index": 1,
        "matched_text": "Uninsured Motorist Bodily Injury $100,000 combined single limit",
        "source": "pdf_text_candidate",
        "action": "add_missing",
    }

    apply_coverage_text_candidates(final, [candidate], "commercial_auto")

    assert [row["coverage_code"] for row in final["coverages"]] == ["UM_BI", "UM_CSL"]
