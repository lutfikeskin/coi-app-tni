"""The product validators composed from the shared validation rules (Milestone 3d Phase 3).

Design note step 6: the product-neutral checks live in
``policyextract/validation/rules.py``; Commercial Auto and Personal Auto each pass a
``ProductRules`` that keeps their differences as parameters, and
``validate_coverage`` returns a reason code with its message, so the validators read
codes instead of matching message text.

The parity digests below were frozen on the pre-composition validators (0e296716),
from the synthetic matrix that ``_matrix`` builds. Synthetic data only.
"""

from __future__ import annotations

import ast
import copy
import dataclasses
import hashlib
import json
import pickle
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from policyextract.ontology import registry as ontology_registry
from policyextract.ontology.registry import (
    COVERAGE_REASON_DEDUCTIBLE_REQUIRED,
    COVERAGE_REASON_FAMILY_MISMATCH,
    COVERAGE_REASON_FORBIDDEN_LIMIT_KEYS,
    COVERAGE_REASON_MISSING_CODE,
    COVERAGE_REASON_NOT_ALLOWED_FOR_POLICY_TYPE,
    COVERAGE_REASON_STRUCTURE_MISMATCH,
    COVERAGE_REASON_UNKNOWN_CODE,
    COVERAGE_REGISTRY,
    COVERAGE_REJECTION_REASON_MARKERS,
    CoverageCheck,
    coverage_rejection_reason_code,
    validate_coverage,
)
from policyextract.products.commercial_auto import validators as commercial_auto_validators
from policyextract.products.commercial_auto.validators import validate_commercial_auto
from policyextract.products.personal_auto import validators as personal_auto_validators
from policyextract.products.personal_auto.validators import validate_personal_auto
from policyextract.validation import rules, serialize_findings
from tests.products.package_contract import discover_product_packages

LIBRARY_ROOT = Path(__file__).resolve().parents[2] / "policyextract"

VIN_A = "1HGCM82633A004352"
VIN_B = "2T1BURHE5JC000001"
SHORT_VIN = "AB12345"
LIMIT_KEYS = ("per_person", "per_accident", "per_occurrence", "combined_single_limit", "aggregate")

# Re-frozen after #194 #3: Commercial Auto required fields (effective_date,
# expiration_date, insured_name), %m/%d/%y + INVALID_DATE_FORMAT (WARNING),
# and shared document-type bypass fix + AMBIGUOUS_DOCUMENT_TYPE (WARNING)
# on unknown/application/quote across both Commercial Auto and Personal Auto.
FROZEN_MATRIX_DIGESTS = {
    "commercial_auto": "f8bd858de9d730626c1476ddbca8ecf828aa4503a6e2b81418a41a8e5fab37fe",
    "personal_auto": "38d0809e5d262810a93e62909cf90ea2153a8785b53917c24fefbc90e025fb50",
}


# --- the synthetic matrix -------------------------------------------------------------


def _base(document_type="declarations_page"):
    return {
        "classification": {"document_type": document_type, "policy_type": "commercial_auto"},
        "policy": {
            "policy_number": "SYN-0001",
            "effective_date": "2025-01-01",
            "expiration_date": "2026-01-01",
            "insured_name": "Synthetic Insured",
            "carrier_name": "Synthetic Carrier",
            "naic_number": "12345",
        },
        "vehicles": [{"vin": VIN_A, "year": 2015}],
        "coverages": [],
        "extraction_audit": {"rejected_coverages": []},
    }


def _policy_payloads():
    fields = (
        "policy_number",
        "parent_policy_number",
        "effective_date",
        "expiration_date",
        "insured_name",
        "carrier_name",
        "naic_number",
    )
    for document_type in (
        "declarations_page",
        "renewal_declarations",
        "certificate_of_insurance",
        "memorandum",
        "endorsement",
        "quote",
        None,
        "N/A",
    ):
        payload = _base(document_type)
        yield payload
        for field in fields:
            for null in (None, "", " n/a ", "-", " NULL "):
                changed = copy.deepcopy(payload)
                changed["policy"][field] = null
                yield changed
        with_endorsement = copy.deepcopy(payload)
        with_endorsement["endorsement"] = {"parent_policy_number": None, "effective_date": "x"}
        yield with_endorsement
    for source in (None, "coi_summary", "endorsement_summary"):
        for policy_document_type in (None, "endorsement", "certificate_of_insurance"):
            for has_policy in (True, False):
                payload = _base()
                del payload["classification"]
                if source:
                    payload["policy_data_source"] = source
                if has_policy:
                    payload["policy"]["policy_number"] = None
                    payload["policy"]["insured_name"] = None
                    payload["policy"]["effective_date"] = "13/45/2025"
                    if policy_document_type:
                        payload["policy"]["document_type"] = policy_document_type
                else:
                    payload["policy"] = None
                yield payload
                with_coi = copy.deepcopy(payload)
                with_coi["coi_summary"] = {
                    "policies": [
                        {"policy_number": None, "naic_number": "12", "insured_name": None},
                        "junk",
                        {"policy_number": "X", "effective_date": "01/02/25"},
                    ],
                    "insured": {"name": "Synthetic COI Insured"},
                }
                yield with_coi
                with_endorsement = copy.deepcopy(payload)
                with_endorsement["endorsement"] = {"parent_policy_number": ""}
                yield with_endorsement


def _date_payloads():
    values = (
        "2025-01-01",
        "01/01/2025",
        "01/01/25",
        "12/31/24",
        "2025-01-01T00:00:00",
        "2025-13-01",
        "",
        None,
        20250101,
        date(2025, 1, 1),
        datetime(2026, 1, 1, 12, 0),
    )
    for document_type in ("declarations_page", "endorsement", "certificate_of_insurance"):
        for effective in values:
            for expiration in values:
                payload = _base(document_type)
                payload["policy"]["effective_date"] = effective
                payload["policy"]["expiration_date"] = expiration
                payload["endorsement"] = {
                    "parent_policy_number": "P-1",
                    "effective_date": effective,
                }
                yield payload


def _naic_payloads():
    for value in ("12345", "1234", "abcde", 12345, " 12345 ", None, "N/A"):
        for document_type in ("declarations_page", "endorsement"):
            payload = _base(document_type)
            payload["policy"]["naic_number"] = value
            yield payload


def _vehicle_payloads():
    for vin in (VIN_A, VIN_A.lower(), SHORT_VIN, None, "N/A", 12345):
        for year in (1975, "1975", 1981, None, "abc"):
            for reference in (vin, VIN_A, SHORT_VIN, SHORT_VIN.lower(), VIN_B, None):
                payload = _base()
                payload["vehicles"] = [{"vin": vin, "year": year}, {"vin": VIN_A}, "junk"]
                payload["coverages"] = [
                    {
                        "coverage_code": "COLL",
                        "family": "physical_damage",
                        "limit_structure": "deductible_only",
                        "deductible": 500,
                        "vehicle_vin": reference,
                    }
                ]
                yield payload
    payload = _base()
    payload["vehicles"] = [
        {"vin": VIN_A},
        {"vin": VIN_A.lower()},
        {"vin": SHORT_VIN, "year": 1970},
        {"vin": SHORT_VIN, "year": 1970},
        None,
    ]
    yield payload


def _coverage_payloads():
    for code, registry in COVERAGE_REGISTRY.items():
        structures = [
            registry["limit_structure"],
            *(registry.get("allowed_limit_structures") or ()),
            "bogus",
            None,
        ]
        allowed = list(registry.get("allowed_limits") or ())
        limit_shapes = (
            None,
            {key: 100 for key in allowed},
            {key: 1 for key in LIMIT_KEYS},
            {"junk_key": 5},
            {key: -1 for key in allowed},
            "x",
        )
        for family in (registry["family"], "wrong_family", None):
            for structure in list(dict.fromkeys(structures)):
                for limits in limit_shapes:
                    for deductible in (None, 0, -1):
                        row = {
                            "coverage_code": code,
                            "family": family,
                            "limit_structure": structure,
                            "deductible": deductible,
                        }
                        if limits is not None:
                            row["limits"] = limits
                        payload = _base()
                        payload["coverages"] = [row]
                        yield payload
    for code in (None, "", "BOGUS", 7):
        payload = _base()
        payload["coverages"] = [
            {"coverage_code": code, "limits": {"per_person": -1, "junk": 1}, "deductible": "x"},
            "junk",
        ]
        yield payload
    payload = _base()
    hired = {
        "coverage_code": "HIRED_AUTO",
        "family": "auto_liability",
        "limit_structure": "csl",
        "limits": {"combined_single_limit": 1},
        "hnoa_attached_to": "AL",
    }
    collision = {
        "coverage_code": "COLL",
        "family": "physical_damage",
        "limit_structure": "deductible_only",
        "deductible": 1,
    }
    payload["coverages"] = [
        {**hired, "hnoa_basis": "if_any"},
        {**hired, "hnoa_basis": "symbol"},
        {**hired, "hnoa_basis": "if_any"},
        # Same basis, attached elsewhere: a different identity for Commercial Auto.
        {**hired, "hnoa_basis": "if_any", "hnoa_attached_to": "GL"},
        {**collision, "vehicle_vin": VIN_A},
        {**collision, "vehicle_vin": VIN_A.lower()},
        {**collision, "vehicle_vin": SHORT_VIN},
    ]
    payload["vehicles"] = [{"vin": VIN_A}, {"vin": SHORT_VIN, "year": 1960}]
    yield payload


_REJECTION_REASONS = (
    "not_allowed_for_policy_type:personal_auto",
    "missing_coverage_code",
    "malformed_coverage_row",
    "Unknown Code: BOGUS",
    "final_coverage_invalid:COLL: Family mismatch. Registry requires physical_damage",
    "UM_PD: Structure mismatch. Registry requires per_occurrence",
    "AUTO_LIAB_BI: Forbidden limit keys {'aggregate'}. Allowed: {'per_person'}",
    "COMP: Deductible is required for deductible_only",
    # Text from the document inside a reason: the legacy first-match reading.
    "Unknown Code: family mismatch",
    "AUTO_LIAB_BI: Forbidden limit keys {'family mismatch'}. Allowed: set()",
    "AUTO_LIAB_BI: Forbidden limit keys {'not_allowed_for_policy_type'}. Allowed: set()",
    "missing_limit",
    "",
    None,
    7,
)


def _rejected_payloads():
    for reason in _REJECTION_REASONS:
        for code in (None, "COLL", "BOGUS", 5):
            for resolved in (None, True, "true"):
                entry = {"coverage_code": code, "reason": reason}
                if resolved is not None:
                    entry["resolved_by_verification"] = resolved
                payload = _base()
                payload["extraction_audit"]["rejected_coverages"] = [entry, "junk"]
                yield payload
    payload = _base()
    payload["extraction_audit"] = "not a dict"
    yield payload


def _classification_payloads():
    for selected in (None, "commercial_auto", "personal_auto"):
        for model_policy_type in (None, "commercial_auto", "personal_auto"):
            for warnings in (None, ["w"], ["", None], "not a list"):
                payload = _base()
                payload["classification"]["model_policy_type"] = model_policy_type
                payload["extraction_audit"]["user_selected_policy_type"] = selected
                payload["extraction_audit"]["classification_warnings"] = warnings
                yield payload


_CONTEXTS = (
    None,
    SimpleNamespace(
        classification={"document_type": "endorsement", "policy_type": "personal_auto"},
        classification_warnings=["context warning"],
        user_selected_policy_type="commercial_auto",
    ),
    # A context warning with no policy-type disagreement anywhere.
    SimpleNamespace(
        classification={"document_type": "declarations_page", "policy_type": "commercial_auto"},
        classification_warnings=["context warning"],
        user_selected_policy_type=None,
    ),
)


def _matrix():
    for group in (
        _policy_payloads,
        _date_payloads,
        _naic_payloads,
        _vehicle_payloads,
        _coverage_payloads,
        _rejected_payloads,
        _classification_payloads,
    ):
        for payload in group():
            for context in _CONTEXTS:
                yield payload, context


def _matrix_digest(validator) -> str:
    digest = hashlib.sha256()
    for index, (payload, context) in enumerate(_matrix()):
        before = copy.deepcopy(payload)
        findings = serialize_findings(validator(payload, context).findings)
        assert payload == before, index
        digest.update(json.dumps([index, findings], sort_keys=True).encode())
    return digest.hexdigest()


def _validate_with(rules_object):
    return lambda payload, context: rules.validate_with_rules(payload, context, rules_object)


# --- parity with the validators before composition ------------------------------------


def test_commercial_auto_findings_match_the_frozen_matrix():
    assert _matrix_digest(validate_commercial_auto) == FROZEN_MATRIX_DIGESTS["commercial_auto"]


def test_personal_auto_findings_match_the_frozen_matrix():
    assert _matrix_digest(validate_personal_auto) == FROZEN_MATRIX_DIGESTS["personal_auto"]


def test_the_old_library_path_is_the_personal_auto_validator():
    from policyextract.validation import personal_auto

    assert personal_auto.validate_personal_auto is validate_personal_auto
    assert personal_auto.__all__ == ["validate_personal_auto"]


# Each difference between the products is one ProductRules parameter. Setting a
# product's parameter to the other product's value must change that product's
# findings on the matrix, so every parameter is live and the matrix reaches it.
_PRODUCT_RULES = {
    "commercial_auto": commercial_auto_validators._COMMERCIAL_AUTO_RULES,
    "personal_auto": personal_auto_validators._PERSONAL_AUTO_RULES,
}
_DIFFERENCES = (
    "disallowed_coverage_message",
    "policy_required_fields",
    "endorsement_required_fields",
    "policy_document_type_fallback",
    "date_format_code",
    "date_format_severity",
    "pre_standard_vins",
    "coverage_shape_checks_when_present",
    "coverage_identity_fields",
)


def test_the_products_differ_in_exactly_the_listed_parameters():
    commercial_auto = _PRODUCT_RULES["commercial_auto"]
    personal_auto = _PRODUCT_RULES["personal_auto"]
    different = {
        field.name
        for field in dataclasses.fields(rules.ProductRules)
        if getattr(commercial_auto, field.name) != getattr(personal_auto, field.name)
    }
    assert different == {*_DIFFERENCES, "policy_type"}


@pytest.mark.parametrize("product", sorted(_PRODUCT_RULES))
@pytest.mark.parametrize("parameter", _DIFFERENCES)
def test_each_product_difference_changes_that_products_findings(product, parameter):
    own = _PRODUCT_RULES[product]
    (other,) = (value for name, value in _PRODUCT_RULES.items() if name != product)
    swapped = dataclasses.replace(own, **{parameter: getattr(other, parameter)})
    assert _matrix_digest(_validate_with(swapped)) != FROZEN_MATRIX_DIGESTS[product]


@pytest.mark.parametrize("product", sorted(_PRODUCT_RULES))
def test_the_coverage_gate_uses_the_products_policy_type(product):
    own = _PRODUCT_RULES[product]
    (other,) = (value for name, value in _PRODUCT_RULES.items() if name != product)
    swapped = dataclasses.replace(own, policy_type=other.policy_type)
    assert _matrix_digest(_validate_with(swapped)) != FROZEN_MATRIX_DIGESTS[product]


# --- structured coverage reasons ------------------------------------------------------


def _invalid_rows():
    """Rows validate_coverage rejects, one or more per rule, for every registry code."""
    yield {"coverage_code": None}
    yield {"coverage_code": "BOGUS"}
    for code, registry in COVERAGE_REGISTRY.items():
        valid = {
            "coverage_code": code,
            "family": registry["family"],
            "limit_structure": registry["limit_structure"],
            "limits": {key: 1 for key in registry.get("allowed_limits") or ()},
            "deductible": 0,
        }
        yield {**valid, "family": "wrong_family"}
        yield {**valid, "limit_structure": "bogus"}
        for key in LIMIT_KEYS:
            if key not in (registry.get("allowed_limits") or ()):
                yield {**valid, "limits": {key: 1}}
        yield {**valid, "deductible": None}


def test_validate_coverage_returns_the_reason_code_its_message_reads_back_as():
    seen = set()
    for row in _invalid_rows():
        check = validate_coverage(row)
        if check.is_valid:
            continue
        assert check.reason_code is not None, row
        assert coverage_rejection_reason_code(check.message) == check.reason_code, row
        # Assembly stores a final-gate rejection with a prefix; it reads the same.
        prefixed = f"final_coverage_invalid:{check.message}"
        assert coverage_rejection_reason_code(prefixed) == check.reason_code, row
        seen.add(check.reason_code)
    assert seen == {
        COVERAGE_REASON_UNKNOWN_CODE,
        COVERAGE_REASON_FAMILY_MISMATCH,
        COVERAGE_REASON_STRUCTURE_MISMATCH,
        COVERAGE_REASON_FORBIDDEN_LIMIT_KEYS,
        COVERAGE_REASON_DEDUCTIBLE_REQUIRED,
    }


def test_the_assembly_gate_reasons_read_back_as_their_codes():
    from policyextract.pipeline.extraction_assembly import _validate_final_coverages

    final = {
        "coverages": [
            {"family": "physical_damage"},
            {"coverage_code": "GL_OCCURRENCE", "family": "general_liability"},
            {"coverage_code": "COLL", "family": "wrong_family"},
        ]
    }
    _validate_final_coverages(final, "personal_auto")
    codes = [
        coverage_rejection_reason_code(row["reason"])
        for row in final["extraction_audit"]["rejected_coverages"]
    ]
    assert codes == [
        COVERAGE_REASON_MISSING_CODE,
        COVERAGE_REASON_NOT_ALLOWED_FOR_POLICY_TYPE,
        COVERAGE_REASON_FAMILY_MISMATCH,
    ]


def test_a_valid_row_has_no_reason_code():
    registry = COVERAGE_REGISTRY["COLL"]
    check = validate_coverage(
        {
            "coverage_code": "COLL",
            "family": registry["family"],
            "limit_structure": registry["limit_structure"],
            "deductible": 500,
        }
    )
    assert check == (True, None)
    assert check.reason_code is None


def test_a_coverage_check_behaves_as_the_plain_pair():
    check = validate_coverage({"coverage_code": "BOGUS"})
    pair = (False, "Unknown Code: BOGUS")
    assert check == pair and pair == check
    assert isinstance(check, tuple) and len(check) == 2
    is_valid, message = check
    assert (is_valid, message) == pair
    assert type(message) is str
    assert repr(check) == repr(pair)
    assert hash(check) == hash(pair)
    assert json.dumps(check) == json.dumps(pair)
    restored = pickle.loads(pickle.dumps(check))
    assert restored == pair and restored.reason_code == COVERAGE_REASON_UNKNOWN_CODE
    assert copy.deepcopy(check).reason_code == COVERAGE_REASON_UNKNOWN_CODE
    assert CoverageCheck(True, None) == (True, None)


def test_unknown_reason_text_has_no_code():
    for reason in ("malformed_coverage_row", "missing_limit", "", None, 7, "ambiguous_policy_rows"):
        assert coverage_rejection_reason_code(reason) is None


def _string_constants(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    ]


_TEXT_SEARCH_METHODS = frozenset(
    {"find", "index", "count", "startswith", "endswith", "__contains__"}
)


def text_searches(source: str, markers: list[str]) -> list[str]:
    """Marker strings that ``source`` searches text for.

    ``"marker" in text`` (or ``not in``), and ``text.find("marker")`` and the
    other search methods, with any marker in the constant, case ignored.
    """
    found = []

    def has_marker(node: ast.AST) -> bool:
        return (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and any(marker in node.value.lower() for marker in markers)
        )

    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Compare) and any(
            isinstance(op, ast.In | ast.NotIn) for op in node.ops
        ):
            if has_marker(node.left):
                found.append(node.left.value)
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in _TEXT_SEARCH_METHODS
        ):
            found.extend(arg.value for arg in node.args if has_marker(arg))
    return found


_MARKERS = [marker for marker, _code in COVERAGE_REJECTION_REASON_MARKERS]


def reason_text_readers(library_root: Path = LIBRARY_ROOT) -> tuple[Path, ...]:
    """The shared rules and the ``validators.py`` of every product package.

    The packages are found from the directory (Milestone 3d Phase 4), so a new
    product's validators are held to the rule before it is enabled.
    """
    products = library_root / "products"
    return (
        library_root / "validation" / "rules.py",
        *(
            products / package / "validators.py"
            for package in discover_product_packages(products)
            if (products / package / "validators.py").is_file()
        ),
    )


def test_only_the_ontology_reads_rejection_reason_text():
    """The validators read reason codes; the marker text lives next to the messages."""
    readers = (
        LIBRARY_ROOT / "validation" / "rules.py",
        LIBRARY_ROOT / "products" / "commercial_auto" / "validators.py",
        LIBRARY_ROOT / "products" / "personal_auto" / "validators.py",
    )
    assert set(readers) <= set(reason_text_readers())
    readers = reason_text_readers()
    for path in readers:
        assert text_searches(path.read_text(encoding="utf-8"), _MARKERS) == [], path
    ontology = " ".join(_string_constants(Path(ontology_registry.__file__)))
    assert all(marker in ontology.lower() for marker in _MARKERS)


@pytest.mark.parametrize(
    "source",
    [
        'def f(reason):\n    return "family mismatch" in reason.lower()\n',
        'def f(reason):\n    return "Unknown Code" not in reason\n',
        'def f(reason):\n    return reason.lower().find("forbidden limit keys") >= 0\n',
        'def f(reason):\n    return reason.startswith("not_allowed_for_policy_type")\n',
    ],
)
def test_the_text_search_check_reports_each_spelling(source):
    assert text_searches(source, _MARKERS)


def test_a_new_product_validators_module_is_read(tmp_path):
    (tmp_path / "validation").mkdir()
    (tmp_path / "validation" / "rules.py").write_text("X = 1\n", encoding="utf-8")
    package = tmp_path / "products" / "reader_probe"
    package.mkdir(parents=True)
    (package / "validators.py").write_text(
        'def f(reason):\n    return "family mismatch" in reason.lower()\n', encoding="utf-8"
    )
    readers = reason_text_readers(tmp_path)
    assert package / "validators.py" in readers
    assert text_searches((package / "validators.py").read_text(encoding="utf-8"), _MARKERS)


def test_the_text_search_check_ignores_messages_and_codes():
    source = (
        'MESSAGE = "A deductible is required for this coverage."\n'
        'def f(code):\n    return code == "FAMILY_MISMATCH" or "x" in code\n'
    )
    assert text_searches(source, _MARKERS) == []


def test_the_shared_rules_are_in_the_shared_cache_identity():
    from policyextract.pipeline import cache_version

    rules_file = Path(rules.__file__).resolve()
    assert rules_file in {path.resolve() for path in cache_version._VERIFICATION_HASH_FILES}
    personal_auto = {path.resolve() for path in cache_version._product_hash_files("personal_auto")}
    assert Path(personal_auto_validators.__file__).resolve() in personal_auto
