from modules.extraction.extraction_assembly import assemble_extraction_result
from modules.extraction.extraction_types import ExtractionContext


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
        "modules.extraction.extraction_assembly.refine_vehicle_type",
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
        "modules.extraction.extraction_assembly.refine_vehicle_type",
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
