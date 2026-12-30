import pytest
from fixtures.memo_cgl_collapsed_text import MEMO_CGL_COLLAPSED_PAGE

from policyextract.pipeline.extraction_assembly import assemble_extraction_result
from policyextract.pipeline.extraction_types import ExtractionContext
from policyextract.pipeline.legacy_repairs import apply_legacy_repairs


class StubPdfProcessor:
    def __init__(self, pages):
        self.pages = pages

    def get_dimensions(self):
        return [{"width": 612.0, "height": 792.0} for _ in self.pages]

    def get_page_count(self):
        return len(self.pages)

    def extract_text(self, page_indices):
        return "\n".join(
            self.pages[index] for index in page_indices if 0 <= index < len(self.pages)
        )


@pytest.mark.parametrize("code", ["UM_BI", "UIM_BI"])
def test_explicit_csl_amount_selects_motorist_csl_code(code):
    ctx = ExtractionContext(file_bytes=b"%PDF", file_hash="hash")
    ctx.classification = {"document_type": "declarations_page", "policy_type": "commercial_auto"}
    ctx.extracted_data = {
        "policy": {},
        "vehicles": [],
        "drivers": [],
        "coverages": [
            {
                "coverage_code": code,
                "limit_structure": "csl",
                "limits": {"combined_single_limit": 50000},
            }
        ],
    }
    result = assemble_extraction_result(ctx, StubPdfProcessor([""]))
    assert result["coverages"][0]["coverage_code"] == code.replace("_BI", "_CSL")
    assert result["coverages"][0]["limits"] == {"combined_single_limit": 50000}
    assert result["extraction_audit"]["ontology_notes"]


def _assemble_one_coverage(row):
    ctx = ExtractionContext(file_bytes=b"%PDF", file_hash="hash")
    ctx.classification = {"document_type": "declarations_page", "policy_type": "commercial_auto"}
    ctx.extracted_data = {"policy": {}, "vehicles": [], "drivers": [], "coverages": [row]}
    return assemble_extraction_result(ctx, StubPdfProcessor([""]))


@pytest.mark.parametrize("code", ["UM_CSL", "UIM_CSL"])
@pytest.mark.parametrize("limits", [{}, {"combined_single_limit": None}])
@pytest.mark.parametrize(
    "descriptor",
    ["As per the Statutory State Minimum Limit", "State Minimum Limits", "Minimum limits apply"],
)
def test_statutory_motorist_row_without_amount_is_not_a_csl(code, limits, descriptor):
    result = _assemble_one_coverage(
        {
            "coverage_code": code,
            "limit_structure": "csl",
            "limits": limits,
            "limit_descriptor": descriptor,
        }
    )

    row = result["coverages"][0]
    assert row["coverage_code"] == code.replace("_CSL", "_BI")
    assert row["limits"] == {}
    assert row["limit_descriptor"] == descriptor
    assert row["limit_structure"] == "split"
    assert any(
        "statutory limit wording" in note for note in result["extraction_audit"]["ontology_notes"]
    )


@pytest.mark.parametrize(
    ("limits", "descriptor"),
    [
        ({"combined_single_limit": 100000}, "Statutory"),
        ({}, None),
        ({}, "Included"),
        ({"combined_single_limit": None}, "Statutory $1,000,000"),
        ({"combined_single_limit": None}, "Non-statutory - see endorsement"),
        ({}, "Non statutory"),
        ({}, "Rejected - state minimum not purchased"),
        ({}, "Statutory limits waived"),
    ],
)
def test_motorist_csl_with_amount_or_without_statutory_wording_keeps_its_code(limits, descriptor):
    result = _assemble_one_coverage(
        {
            "coverage_code": "UM_CSL",
            "limit_structure": "csl",
            "limits": limits,
            "limit_descriptor": descriptor,
        }
    )

    codes = [row["coverage_code"] for row in result["coverages"]]
    rejected = [row["coverage_code"] for row in result["extraction_audit"]["rejected_coverages"]]
    assert "UM_BI" not in codes
    assert "UM_CSL" in codes + rejected


def test_assembly_repairs_progressive_candidates(monkeypatch):
    def fake_refine_vehicle_type(**kwargs):
        return {
            "final_type": kwargs.get("extracted_type") or "Cargo Van",
            "make": kwargs.get("make"),
            "model": kwargs.get("model"),
            "vin": kwargs.get("vin"),
            "chassis": kwargs.get("extracted_chassis"),
            "body": kwargs.get("extracted_body"),
            "gvw": kwargs.get("gvw"),
        }

    monkeypatch.setattr(
        "policyextract.pipeline.extraction_assembly.refine_vehicle_type",
        fake_refine_vehicle_type,
    )
    ctx = ExtractionContext(file_bytes=b"%PDF", file_hash="hash")
    ctx.classification = {
        "document_type": "declarations_page",
        "policy_type": "commercial_auto",
        "confidence": "high",
    }
    ctx.extracted_data = {
        "policy": {"liability_limit": "$1,000,000 CSL"},
        "vehicles": [
            {
                "year": "2022",
                "make": "MERCEDES-BENZ",
                "model": "SPRINTER",
                "vin": "W1Y40BHY3NT108525",
                "type": "Cargo Van",
            }
        ],
        "coverages": [
            {
                "coverage_code": "AUTO_LIAB_CSL",
                "family": "auto_liability",
                "limit_structure": "csl",
                "limits": {"combined_single_limit": 1000000},
            },
            {
                "coverage_code": "RENTAL",
                "family": "physical_damage",
                "limit_structure": "per_occurrence",
                "limits": {"per_occurrence": 1200},
            },
        ],
        "drivers": [],
    }
    processor = StubPdfProcessor(
        [
            "",
            "\n".join(
                [
                    "Uninsured Motorist Bodily Injury $100,000 combined single limit 24",
                    "Underinsured Motorist Bodily Injury $100,000 combined single limit 42",
                    "Physical Damage",
                    "Comp/Glass",
                    "Deductible",
                    "$1,000/$0",
                    "Coll Waiver",
                    "Deductible",
                    "$1,000",
                    "Other Coverages",
                    "Rental",
                    "Limit",
                    "$40 per day",
                    "Max $1,200",
                ]
            ),
        ]
    )

    result = assemble_extraction_result(ctx, processor)

    by_code = {row["coverage_code"]: row for row in result["coverages"]}
    assert by_code["UM_CSL"]["limits"] == {"combined_single_limit": 100000}
    assert by_code["UIM_CSL"]["limits"] == {"combined_single_limit": 100000}
    assert by_code["COMP"]["deductible"] == 1000
    assert by_code["COLL"]["deductible"] == 1000
    assert by_code["COMP"]["vehicle_vin"] == "W1Y40BHY3NT108525"
    assert by_code["COLL"]["vehicle_vin"] == "W1Y40BHY3NT108525"
    assert by_code["RENTAL"]["limits"] == {"per_occurrence": 40}
    audit = result["extraction_audit"]["coverage_text_candidates"]
    assert {row["coverage_code"] for row in audit} >= {
        "UM_CSL",
        "UIM_CSL",
        "COMP",
        "COLL",
        "RENTAL",
    }
    assert all(row["status"] == "applied" for row in audit)


def test_assembly_clears_poison_gvw_when_refine_returns_none(monkeypatch):
    def fake_refine_vehicle_type(**kwargs):
        return {
            "final_type": "Cargo Van",
            "make": kwargs.get("make"),
            "model": kwargs.get("model"),
            "vin": kwargs.get("vin"),
            "chassis": None,
            "body": None,
            "gvw": None,
        }

    monkeypatch.setattr(
        "policyextract.pipeline.extraction_assembly.refine_vehicle_type",
        fake_refine_vehicle_type,
    )
    ctx = ExtractionContext(file_bytes=b"%PDF", file_hash="hash")
    ctx.classification = {
        "document_type": "memorandum",
        "policy_type": "commercial_auto",
        "confidence": "high",
    }
    ctx.usage_metadata["policy_data_source"] = "coi_summary"
    ctx.extracted_data = {
        "policy": {},
        "vehicles": [
            {
                "year": 2020,
                "make": "RAM",
                "model": "PROMASTER 3500",
                "vin": "3C6URVJG1LE140982",
                "type": "Straight Truck",
                "gvw": 290011000040824536,
            }
        ],
        "coverages": [],
        "drivers": [],
    }
    processor = StubPdfProcessor([""])

    result = assemble_extraction_result(ctx, processor)

    assert result["vehicles"][0]["gvw"] is None


def test_coi_summary_memo_gets_gl_flat_repairs_without_coverage_rows():
    ctx = ExtractionContext(file_bytes=b"%PDF", file_hash="hash")
    ctx.classification = {
        "document_type": "memorandum",
        "policy_type": "commercial_auto",
        "confidence": "high",
    }
    ctx.usage_metadata["policy_data_source"] = "coi_summary"
    ctx.extracted_data = {
        "policy": {"policy_number": "9300217157"},
        "vehicles": [],
        "coverages": [],
        "drivers": [],
        "coi_summary": {
            "policies": [
                {
                    "policy_number": "9300217157",
                    "policy_type": "commercial_auto",
                    "limits": {},
                }
            ]
        },
    }
    processor = StubPdfProcessor([MEMO_CGL_COLLAPSED_PAGE])

    result = assemble_extraction_result(ctx, processor)

    assert result["policy"]["gl_occurrence_limit"] == "$1,000,000"
    assert result["policy"]["gl_general_aggregate"] == "$2,000,000"
    assert result["policy"]["gl_products_completed_operations_aggregate"] == "$2,000,000"
    # Bundled GL under the same policy is retained as editable coverage rows.
    codes = {c.get("coverage_code") for c in result["coverages"]}
    assert {"GL_OCCURRENCE", "GL_AGGREGATE", "GL_PRODUCTS_COMP_OPS"} <= codes
    assert all(row.get("display_name") for row in result["coverages"]), result["coverages"]
    limits = result["coi_summary"]["policies"][0]["limits"]
    assert limits["gl_occurrence_limit"] == "$1,000,000"
    assert limits["gl_general_aggregate"] == "$2,000,000"
    assert limits["gl_products_completed_operations_aggregate"] == "$2,000,000"
    audit_fields = [
        row["field"] for row in result["extraction_audit"]["general_liability_text_limits"]
    ]
    assert audit_fields == [
        "gl_occurrence_limit",
        "gl_general_aggregate",
        "gl_products_completed_operations_aggregate",
        "gl_personal_adv_limit",
        "gl_fire_damage_limit",
        "gl_med_exp_limit",
    ]


def test_coi_summary_single_policy_enriches_memo_comp_coll_and_synthesizes_flats():
    from fixtures.memo_cgl_collapsed_text import KIMPHO_MEMO_CGL_COLLAPSED_PAGE
    from test_memo_coverage_repairs import KIMPHO_VEHICLE_PAGE

    ctx = ExtractionContext(file_bytes=b"%PDF", file_hash="hash")
    ctx.classification = {
        "document_type": "memorandum",
        "policy_type": "commercial_auto",
        "confidence": "high",
    }
    ctx.usage_metadata["policy_data_source"] = "coi_summary"
    ctx.extracted_data = {
        "policy": {
            "policy_number": "9300100869",
            "liability_limit": "$1,000,000",
            "cargo_limit": "$100,000",
            "cargo_deductible": "$1,000",
            "reefer_limit": "$100,000",
            "reefer_deductible": "$2,500",
            "med_pay_limit": "Included",
        },
        "vehicles": [
            {"vin": "1FDBF6P86NKA63293"},
            {"vin": "3ALACWDT7FDGT3539"},
        ],
        "coverages": [],
        "drivers": [],
        "coi_summary": {
            "policies": [
                {
                    "policy_number": "9300100869",
                    "policy_type": "commercial_auto",
                    "limits": {},
                }
            ]
        },
    }
    processor = StubPdfProcessor([KIMPHO_MEMO_CGL_COLLAPSED_PAGE, KIMPHO_VEHICLE_PAGE])

    result = assemble_extraction_result(ctx, processor)

    codes = {c.get("coverage_code") for c in result["coverages"]}
    assert "COMP" in codes and "COLL" in codes
    assert "CARGO_LEGAL_LIAB" in codes
    assert "CARGO_REEFER" in codes
    assert "AUTO_LIAB_CSL" in codes
    assert "MED_PAY" in codes
    physical = [r for r in result["coverages"] if r["coverage_code"] in {"COMP", "COLL"}]
    assert all(r.get("display_name") for r in physical)
    assert {r.get("vehicle_vin") for r in physical} == {
        None,
        ctx.extracted_data["vehicles"][1]["vin"],
    }


def test_coi_summary_multi_policy_skips_shared_synthesize():
    ctx = ExtractionContext(file_bytes=b"%PDF", file_hash="hash")
    ctx.classification = {
        "document_type": "certificate_of_insurance",
        "policy_type": "commercial_auto",
        "confidence": "high",
    }
    ctx.usage_metadata["policy_data_source"] = "coi_summary"
    ctx.extracted_data = {
        "policy": {
            "policy_number": "9300217157",
            "liability_limit": "$1,000,000",
            "cargo_limit": "$100,000",
        },
        "vehicles": [],
        "coverages": [],
        "drivers": [],
        "coi_summary": {
            "policies": [
                {
                    "policy_number": "1111111111",
                    "policy_type": "general_liability",
                    "limits": {},
                },
                {
                    "policy_number": "9300217157",
                    "policy_type": "commercial_auto",
                    "limits": {},
                },
            ]
        },
    }
    processor = StubPdfProcessor([MEMO_CGL_COLLAPSED_PAGE])

    result = assemble_extraction_result(ctx, processor)

    # GL flats still repair onto matched policy row; shared coverages[] not synthesized.
    assert result["coverages"] == []
    assert not result["extraction_audit"].get("backfilled_coverages")
    matched_limits = result["coi_summary"]["policies"][1]["limits"]
    assert matched_limits["gl_occurrence_limit"] == "$1,000,000"


@pytest.mark.parametrize("policy_type", ["commercial_auto", "commercial_package"])
def test_memo_repairs_fail_closed_for_ambiguous_coi_attribution(policy_type):
    final = {
        "policy": {"policy_number": "UNKNOWN-999"},
        "coverages": [],
        "vehicles": [],
        "coi_summary": {
            "policies": [
                {"policy_number": "111", "limits": {}},
                {"policy_number": "222", "limits": {}},
            ]
        },
        "extraction_audit": {},
    }

    apply_legacy_repairs(
        final,
        StubPdfProcessor([MEMO_CGL_COLLAPSED_PAGE]),
        policy_type=policy_type,
        document_type="memorandum",
        policy_data_source="coi_summary",
    )

    assert "cargo_limit" not in final["policy"]
    assert "comp_deductible" not in final["policy"]
    assert final["coverages"] == []
    assert any(
        row.get("reason") == "ambiguous_policy_rows"
        for row in final["extraction_audit"]["memo_cargo_reefer"]
    )
    assert any(
        row.get("reason") == "ambiguous_policy_rows"
        for row in final["extraction_audit"]["memo_physical_damage"]
    )


@pytest.mark.parametrize("policy_type", ["commercial_auto", "commercial_package"])
def test_memo_recovers_vehicle_deductibles_and_reefer(policy_type):
    vehicles = [{"vin": f"1HGCM82633A{index:06d}"} for index in range(10)]
    cargo = "CARGO COVERAGE\nMotor Truck Cargo Coverage\nWith Refrigeration\n$100k/$1000 deductible\n$100k/$2,500"
    schedule = "\n".join(
        f"{vehicle['vin']} Comprehensive deductible $500 Collision deductible $1,000"
        for vehicle in vehicles
    )
    ctx = ExtractionContext(file_bytes=b"%PDF", file_hash="test")
    ctx.classification = {"policy_type": policy_type, "document_type": "memorandum"}
    ctx.usage_metadata["policy_data_source"] = "coi_summary"
    ctx.extracted_data = {
        "policy": {"policy_number": "TEST-MEMO"},
        "vehicles": vehicles,
        "coverages": [],
        "coi_summary": {"policies": [{"policy_number": "TEST-MEMO", "limits": {}}]},
    }

    result = assemble_extraction_result(ctx, StubPdfProcessor([cargo, schedule]))

    physical = [row for row in result["coverages"] if row["coverage_code"] in {"COMP", "COLL"}]
    assert len(physical) == 20
    assert {(row["coverage_code"], row["vehicle_vin"], row["deductible"]) for row in physical} == {
        (code, vehicle["vin"], deductible)
        for vehicle in vehicles
        for code, deductible in (("COMP", 500), ("COLL", 1000))
    }
    reefer = next(row for row in result["coverages"] if row["coverage_code"] == "CARGO_REEFER")
    assert reefer["limits"]["per_occurrence"] == 100000
    assert reefer["deductible"] == 2500
    assert result["classification"]["policy_type"] == policy_type


@pytest.mark.parametrize(
    "limits, accepted",
    [
        ({"per_person": 8000}, True),
        ({"aggregate": 8000}, False),
        ({"per_person": -1}, True),
    ],
)
def test_assembly_corrects_pip_structure_only_for_permitted_limits(limits, accepted):
    from policyextract.products.commercial_auto.validators import validate_commercial_auto

    ctx = ExtractionContext(file_bytes=b"%PDF", file_hash="test")
    ctx.classification = {"policy_type": "commercial_auto", "document_type": "declarations_page"}
    ctx.extracted_data = {
        "coverages": [
            {
                "coverage_code": "PIP",
                "limit_structure": "split",
                "limits": limits,
                "deductible": 0,
            }
        ]
    }

    result = assemble_extraction_result(ctx, StubPdfProcessor([]))

    assert bool(result["coverages"]) is accepted
    if accepted:
        row = result["coverages"][0]
        assert row["coverage_code"] == "PIP"
        assert row["limit_structure"] == "csl"
        assert row["limits"] == limits
        assert row["deductible"] == 0
        assert result["extraction_audit"]["ontology_notes"]
        invalid_limits = [
            finding
            for finding in validate_commercial_auto(result)
            if finding.code == "INVALID_LIMIT"
        ]
        assert bool(invalid_limits) is (limits["per_person"] < 0)
    else:
        assert result["extraction_audit"]["rejected_coverages"]


def test_memo_repairs_are_route_gated():
    final = {
        "policy": {},
        "coverages": [],
        "vehicles": [],
        "coi_summary": {"policies": [{"policy_number": "1", "limits": {}}]},
        "extraction_audit": {},
    }

    apply_legacy_repairs(
        final,
        StubPdfProcessor([MEMO_CGL_COLLAPSED_PAGE]),
        policy_type="personal_auto",
        document_type="memorandum",
        policy_data_source="coi_summary",
    )
    assert "cargo_limit" not in final["policy"]
    assert final["coverages"] == []
    assert "memo_cargo_reefer" not in final["extraction_audit"]


def test_memo_repairs_skip_wrong_document_type():
    final = {
        "policy": {},
        "coverages": [],
        "vehicles": [],
        "coi_summary": {"policies": [{"policy_number": "1", "limits": {}}]},
        "extraction_audit": {},
    }

    apply_legacy_repairs(
        final,
        StubPdfProcessor([MEMO_CGL_COLLAPSED_PAGE]),
        policy_type="commercial_auto",
        document_type="certificate_of_insurance",
        policy_data_source="coi_summary",
    )

    assert "cargo_limit" not in final["policy"]
    assert "comp_deductible" not in final["policy"]
    assert final["coverages"] == []
    assert "memo_cargo_reefer" not in final["extraction_audit"]
    assert "memo_physical_damage" not in final["extraction_audit"]


def test_memo_repairs_skip_wrong_policy_data_source():
    final = {
        "policy": {},
        "coverages": [],
        "vehicles": [],
        "coi_summary": {"policies": [{"policy_number": "1", "limits": {}}]},
        "extraction_audit": {},
    }

    apply_legacy_repairs(
        final,
        StubPdfProcessor([MEMO_CGL_COLLAPSED_PAGE]),
        policy_type="commercial_auto",
        document_type="memorandum",
        policy_data_source="full_policy",
    )

    assert "cargo_limit" not in final["policy"]
    assert "comp_deductible" not in final["policy"]
    assert final["coverages"] == []
    assert "memo_cargo_reefer" not in final["extraction_audit"]
    assert "memo_physical_damage" not in final["extraction_audit"]


def test_assembly_passes_no_network_vehicle_refinement_flag(monkeypatch):
    seen = {}

    def fake_refine_vehicle_type(**kwargs):
        seen.update(kwargs)
        return {
            "final_type": "Cargo Van",
            "make": kwargs.get("make"),
            "model": kwargs.get("model"),
            "vin": kwargs.get("vin"),
            "chassis": kwargs.get("extracted_chassis"),
            "body": kwargs.get("extracted_body"),
            "gvw": kwargs.get("gvw"),
        }

    monkeypatch.setattr(
        "policyextract.pipeline.extraction_assembly.refine_vehicle_type",
        fake_refine_vehicle_type,
    )
    ctx = ExtractionContext(file_bytes=b"%PDF", file_hash="hash")
    ctx.classification = {
        "document_type": "declarations_page",
        "policy_type": "commercial_auto",
    }
    ctx.extracted_data = {
        "policy": {},
        "vehicles": [{"vin": "W1Y40BHY3NT108525"}],
        "coverages": [],
        "drivers": [],
    }

    assemble_extraction_result(ctx, StubPdfProcessor([""]))

    assert seen["skip_nhtsa"] is True


def test_coi_summary_gl_repairs_match_policy_number_row_only():
    ctx = ExtractionContext(file_bytes=b"%PDF", file_hash="hash")
    ctx.classification = {
        "document_type": "memorandum",
        "policy_type": "commercial_auto",
        "confidence": "high",
    }
    ctx.usage_metadata["policy_data_source"] = "coi_summary"
    ctx.extracted_data = {
        "policy": {"policy_number": "9300217157"},
        "vehicles": [],
        "coverages": [],
        "drivers": [],
        "coi_summary": {
            "policies": [
                {
                    "policy_number": "1111111111",
                    "policy_type": "general_liability",
                    "limits": {},
                },
                {
                    "policy_number": "9300217157",
                    "policy_type": "commercial_auto",
                    "limits": {},
                },
            ]
        },
    }
    processor = StubPdfProcessor([MEMO_CGL_COLLAPSED_PAGE])

    result = assemble_extraction_result(ctx, processor)

    matched_limits = result["coi_summary"]["policies"][1]["limits"]
    other_limits = result["coi_summary"]["policies"][0]["limits"]
    assert matched_limits["gl_occurrence_limit"] == "$1,000,000"
    assert "gl_occurrence_limit" not in other_limits
    assert result["policy"]["has_general_liability"] is True


def test_live_rental_descriptor_normalizes_daily_amount_without_overwriting_conflicts():
    from policyextract.ontology.normalization import normalize_extracted_coverages

    for original, expected in ((None, 50), (1500, 50), (50, 50), (75, 75)):
        row = {
            "coverage_code": "RENTAL",
            "limits": {"per_occurrence": original},
            "limit_descriptor": "$50 per day Max $1500",
        }
        result = normalize_extracted_coverages([row])[0]
        assert result["limits"]["per_occurrence"] == expected
        assert result["limit_descriptor"] == "$50 per day Max $1500"
        assert row["limits"]["per_occurrence"] == original


def test_coi_non_truck_label_retains_selected_amount_without_empty_acord_heading():
    from policyextract.ontology.normalization import apply_alias_resolution
    from policyextract.pipeline.extraction_response import normalize_coi_result

    raw = {
        "coverages": [
            {"coverage_code": None, "display_name": "AUTOMOBILE LIABILITY", "limits": {}},
            {
                "coverage_code": None,
                "display_name": "NON-TRUCK LIABILITY",
                "limits": {"per_occurrence": 500000},
            },
        ]
    }
    normalized = normalize_coi_result(raw, {})
    rows = apply_alias_resolution(normalized["coverages"])
    assert len(rows) == 1
    assert rows[0]["coverage_code"] == "NTL"
    assert rows[0]["limits"] == {"per_occurrence": 500000}
    assert len(raw["coverages"]) == 2


def test_live_coverage_slots_preserve_waived_amount_and_property_damage_limit():
    from policyextract.ontology.normalization import normalize_extracted_coverages

    rows = [
        {"coverage_code": "COLL_WAIVER", "limits": {}, "deductible": 500},
        {"coverage_code": "UM_PD", "limits": {"per_accident": 3500}, "deductible": 100},
    ]
    waiver, property_damage = normalize_extracted_coverages(rows)
    assert waiver["limits"] == {"per_occurrence": 500}
    assert waiver["deductible"] is None
    assert property_damage["limits"] == {"per_occurrence": 3500}
    assert property_damage["deductible"] == 100
    assert rows[0]["deductible"] == 500


@pytest.mark.parametrize("separator", [" ", "\n"])
def test_memo_reefer_amounts_support_split_lines_without_crossing_sections(separator):
    from policyextract.pipeline.memo_cargo_reefer import extract_memo_cargo_reefer_limits

    lines = [
        "CARGO COVERAGE",
        "Motor Truck Cargo Coverage",
        "- With Refrigeration",
        "$100k/$1000 deductible",
        "$100k/$2,500",
    ]
    result = extract_memo_cargo_reefer_limits(StubPdfProcessor([separator.join(lines)]))
    assert result["reefer_limit"] == "$100,000"
    assert result["reefer_deductible"] == "$2,500"
    unrelated = "CARGO COVERAGE\nOther coverage\nWith Refrigeration\n$100k/$2,500"
    assert "reefer_limit" not in extract_memo_cargo_reefer_limits(StubPdfProcessor([unrelated]))


def test_exception_outcome_keeps_exception_text_out_of_the_event(mock_db_session):
    from core.database import AppEvent
    from modules.extraction.host_hooks import DatabaseRunObserver
    from policyextract.pipeline.extraction_outcomes import exception_outcome

    ctx = ExtractionContext(file_bytes=b"%PDF", file_hash="hash")
    outcome = exception_outcome(
        DatabaseRunObserver(mock_db_session),
        ctx,
        0.0,
        RuntimeError("Insured Ada Lovelace, policy CA-12345678, refused by the provider"),
    )
    mock_db_session.commit()

    event = mock_db_session.query(AppEvent).filter_by(event_name="extraction_failed").one()
    assert event.message == "RuntimeError"
    assert outcome.error == "Extraction Error: RuntimeError"


def test_coverage_vehicle_vin_is_stored_in_the_same_form_as_the_vehicle_vin():
    # Synthetic VINs. The model may return a VIN in lower case; the vehicle row
    # is upper-cased, so the coverage row that points at it must be too, or the
    # review editor and stored extras carry a VIN no vehicle has.
    ctx = ExtractionContext(file_bytes=b"%PDF", file_hash="hash")
    ctx.classification = {"document_type": "declarations_page", "policy_type": "commercial_auto"}
    ctx.extracted_data = {
        "policy": {},
        "vehicles": [{"year": 2020, "make": "Synthetic", "vin": " 1abcd23efgh456789 "}],
        "drivers": [],
        "coverages": [
            {
                "coverage_code": "COMP",
                "vehicle_vin": " 1abcd23efgh456789 ",
                "deductible": 1000,
                "limits": {},
            },
            {
                "coverage_code": "COLL",
                "vehicle_vin": "bad-vin",
                "deductible": 1000,
                "limits": {},
            },
            {"coverage_code": "AUTO_LIAB_CSL", "vehicle_vin": "N/A", "limits": {}},
        ],
    }

    result = assemble_extraction_result(ctx, StubPdfProcessor([""]))

    assert result["vehicles"][0]["vin"] == "1ABCD23EFGH456789"
    by_code = {row["coverage_code"]: row for row in result["coverages"]}
    assert by_code["COMP"]["vehicle_vin"] == result["vehicles"][0]["vin"]
    # An invalid VIN stays visible (upper-cased) so validation still flags it.
    assert by_code["COLL"]["vehicle_vin"] == "BAD-VIN"
    # A placeholder means no vehicle, as it does for vehicle rows.
    assert by_code["AUTO_LIAB_CSL"]["vehicle_vin"] is None


def test_postprocess_and_assembly_record_observe_only_schema_quality_flags():
    from policyextract.pipeline.extraction_postprocess import apply_parsed_extraction

    ctx = ExtractionContext(file_bytes=b"%PDF", file_hash="hash")
    raw = {
        "classification": {"document_type": "declarations_page", "policy_type": "commercial_auto"},
        "policy": {"policy_number": "CA-9001"},
        "coverages": [],
        "secondary_policy": {"policy_number": "CA-9002"},
    }
    assert apply_parsed_extraction(raw, ctx, "full_policy") is None
    result = assemble_extraction_result(ctx, StubPdfProcessor([""]))

    flags = result["extraction_audit"]["quality_flags"]
    assert "missing_section:vehicles" in flags
    assert "missing_section:drivers" in flags
    assert "multiple_policies" in flags
    assert "missing_carrier" in flags
    assert "empty_coverages" in flags
    assert "CA-9001" not in str(flags)
    assert "CA-9002" not in str(flags)


def test_assembly_clean_payload_has_no_schema_quality_flags():
    from policyextract.pipeline.extraction_postprocess import apply_parsed_extraction

    ctx = ExtractionContext(file_bytes=b"%PDF", file_hash="hash")
    raw = {
        "classification": {"document_type": "declarations_page", "policy_type": "commercial_auto"},
        "policy": {
            "carrier_name": "Example Mutual",
            "policy_number": "CA-CLEAN-1",
            "effective_date": "2026-01-01",
            "expiration_date": "2027-01-01",
            "insured_name": "Example Trucking LLC",
        },
        "coverages": [
            {
                "coverage_code": "AUTO_LIAB_CSL",
                "family": "auto_liability",
                "limit_structure": "csl",
                "limits": {"combined_single_limit": 1000000},
            }
        ],
        "vehicles": [
            {"year": 2022, "make": "Honda", "model": "Accord", "vin": "1HGCM82633A004352"}
        ],
        "drivers": [{"full_name": "Pat Example"}],
    }
    assert apply_parsed_extraction(raw, ctx, "full_policy") is None
    result = assemble_extraction_result(ctx, StubPdfProcessor([""]))

    assert "quality_flags" not in result["extraction_audit"]
    assert "malformed_rows" not in result["extraction_audit"]
    assert "product_data" not in result


def test_assembly_isolates_malformed_rows_without_crashing_and_triggers_review():
    from policyextract.products.commercial_auto.validators import validate_commercial_auto
    from policyextract.validation import derive_system_review_disposition

    ctx = ExtractionContext(file_bytes=b"%PDF", file_hash="hash")
    ctx.classification = {"document_type": "declarations_page", "policy_type": "commercial_auto"}
    ctx.extracted_data = {
        "policy": {
            "carrier_name": "Example Mutual",
            "policy_number": "CA-RECOVER-1",
            "effective_date": "2026-01-01",
            "expiration_date": "2027-01-01",
            "insured_name": "Example Trucking LLC",
        },
        "vehicles": [
            "NOT_A_VEHICLE_OBJECT_SECRET_VIN",
            {"year": 2022, "make": "Honda", "model": "Accord", "vin": "1HGCM82633A004352"},
            {"year": 2021, "vin": ["BAD_LIST_VIN"]},
        ],
        "coverages": [
            "NOT_A_COVERAGE_ROW",
            {
                "coverage_code": "AUTO_LIAB_CSL",
                "family": "auto_liability",
                "limit_structure": "csl",
                "limits": {"combined_single_limit": 1000000},
            },
            {"coverage_code": "COMP", "limits": ["NOT_A_DICT"], "deductible": 500},
        ],
        "drivers": [
            12345,
            {"full_name": "Pat Example"},
            {"full_name": {"nested": "bad"}},
        ],
    }

    result = assemble_extraction_result(ctx, StubPdfProcessor([""]))

    # Valid rows survive intact.
    assert [v["vin"] for v in result["vehicles"]] == ["1HGCM82633A004352"]
    assert [c["coverage_code"] for c in result["coverages"]] == ["AUTO_LIAB_CSL"]
    assert [d["full_name"] for d in result["drivers"]] == ["Pat Example"]

    # Malformed rows are isolated in audit metadata without raw PII.
    malformed = result["extraction_audit"]["malformed_rows"]
    assert len(malformed) == 6
    assert {(row["section"], row["index"]) for row in malformed} == {
        ("vehicles", 0),
        ("vehicles", 2),
        ("coverages", 0),
        ("coverages", 2),
        ("drivers", 0),
        ("drivers", 2),
    }
    assert "SECRET_VIN" not in str(malformed)
    assert "malformed_extraction_row" in result["extraction_audit"]["quality_flags"]

    validation = validate_commercial_auto(result)
    assert all(f.code == "MALFORMED_EXTRACTION_ROW" and f.severity == "WARNING" for f in validation)
    assert len(validation) == 6
    assert derive_system_review_disposition(True, validation).disposition == "REVIEW"


def test_assembly_records_observe_only_vin_quality_without_blocking():
    from policyextract.products.commercial_auto.validators import validate_commercial_auto
    from policyextract.validation import derive_system_review_disposition

    ctx = ExtractionContext(file_bytes=b"%PDF", file_hash="hash")
    ctx.classification = {"document_type": "declarations_page", "policy_type": "commercial_auto"}
    ctx.extracted_data = {
        "policy": {
            "carrier_name": "Example Mutual",
            "policy_number": "CA-VIN-OBS",
            "effective_date": "2026-01-01",
            "expiration_date": "2027-01-01",
            "insured_name": "Example Trucking LLC",
        },
        "vehicles": [
            {"year": 2022, "make": "Ford", "model": "Transit", "vin": "11111111111111111"},
            {"year": 2022, "make": "Honda", "model": "Accord", "vin": "1HGCM82693A004352"},
        ],
        "coverages": [
            {
                "coverage_code": "AUTO_LIAB_CSL",
                "family": "auto_liability",
                "limit_structure": "csl",
                "limits": {"combined_single_limit": 1000000},
            }
        ],
        "drivers": [],
    }
    result = assemble_extraction_result(ctx, StubPdfProcessor([""]))

    assert "vin_synthetic_repeating" in result["extraction_audit"]["quality_flags"]
    assert "vin_check_digit_mismatch" in result["extraction_audit"]["quality_flags"]
    assert result["extraction_audit"]["vin_quality"] == {
        "checked_count": 2,
        "check_digit_mismatch_count": 1,
        "check_digit_mismatch_entities": ["vehicle[1]"],
        "synthetic_repeating_count": 1,
        "synthetic_repeating_entities": ["vehicle[0]"],
    }
    assert "11111111111111111" not in str(result["extraction_audit"]["vin_quality"])
    assert "1HGCM82693A004352" not in str(result["extraction_audit"]["vin_quality"])

    validation = validate_commercial_auto(result)
    assert {(f.code, f.severity) for f in validation} == {
        ("SYNTHETIC_VIN", "WARNING"),
        ("VIN_CHECK_DIGIT_MISMATCH", "WARNING"),
    }
    assert derive_system_review_disposition(True, validation).disposition == "REVIEW"


def test_custom_product_profile_preserves_product_data_through_postprocess_and_assembly():
    from policyextract.pipeline.extraction_postprocess import apply_parsed_extraction

    class KeyedCargoProfile:
        policy_type = "motor_truck_cargo"
        product_data_keys = ("cargo_commodities", "terminals")

    class CustomExtractorProfile:
        policy_type = "motor_truck_cargo"

        def extract_product_data(self, raw_payload):
            schedule = raw_payload.get("cargo_schedule")
            return {"schedule": schedule} if schedule else None

    raw = {
        "classification": {
            "document_type": "declarations_page",
            "policy_type": "motor_truck_cargo",
        },
        "policy": {"carrier_name": "Example Mutual", "policy_number": "MTC-1"},
        "coverages": [],
        "vehicles": [],
        "drivers": [],
        "cargo_commodities": ["general_freight", "refrigerated"],
        "terminals": [{"city": "Chicago", "limit": 250000}],
        "cargo_schedule": {"refrigeration_breakdown": True},
        "ignored_extra_section": {"drop": True},
    }

    ctx_keys = ExtractionContext(file_bytes=b"%PDF", file_hash="hash")
    assert (
        apply_parsed_extraction(raw, ctx_keys, "full_policy", profile=KeyedCargoProfile()) is None
    )
    assembled_keys = assemble_extraction_result(ctx_keys, StubPdfProcessor([""]))
    assert assembled_keys["product_data"] == {
        "cargo_commodities": ["general_freight", "refrigerated"],
        "terminals": [{"city": "Chicago", "limit": 250000}],
    }
    assert "ignored_extra_section" not in assembled_keys

    ctx_fn = ExtractionContext(file_bytes=b"%PDF", file_hash="hash")
    assert (
        apply_parsed_extraction(raw, ctx_fn, "full_policy", profile=CustomExtractorProfile())
        is None
    )
    assembled_fn = assemble_extraction_result(ctx_fn, StubPdfProcessor([""]))
    assert assembled_fn["product_data"] == {"schedule": {"refrigeration_breakdown": True}}

    # Commercial Auto and Personal Auto default to empty/None so existing payloads stay unchanged.
    ctx_ca = ExtractionContext(file_bytes=b"%PDF", file_hash="hash")
    raw_ca = {
        **raw,
        "classification": {"document_type": "declarations_page", "policy_type": "commercial_auto"},
    }
    assert apply_parsed_extraction(raw_ca, ctx_ca, "full_policy") is None
    assembled_ca = assemble_extraction_result(ctx_ca, StubPdfProcessor([""]))
    assert "product_data" not in assembled_ca
