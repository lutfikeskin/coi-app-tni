"""Identifier protection: detection, redaction, provider guard and pipeline seam.

All identifier values here are synthetic.  Tests never send anything to a
provider; the pipeline tests use mocked transports.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pymupdf
import pytest

from core.application.extraction_review import build_extraction_review_read
from core.platform.production import validate_production_environment
from modules.extraction import identifier_protection as ip
from modules.extraction.document_routing import RoutingDecision
from modules.extraction.identifier_detection import (
    KIND_DL,
    KIND_DOB,
    KIND_EIN,
    KIND_EMAIL,
    KIND_ID,
    KIND_PHONE,
    KIND_POL,
    KIND_SSN,
    KIND_VIN,
    TextRow,
    compact,
    detect_identifiers,
    value_pattern,
    vin_check_digit_valid,
)
from modules.extraction.identifier_ocr import ocr_available, ocr_rows
from modules.extraction.pipeline import ExtractionPipeline
from modules.extraction.products.commercial_auto.profile import COMMERCIAL_AUTO_PROFILE
from modules.extraction.provider import (
    OpaqueDocumentReference,
    StructuredGenerationRequest,
    StructuredGenerationResult,
)
from modules.extraction.validation import derive_system_review_from_payload

POLICY = "CA 1234567-01"
VIN_A = "1FTRW08L2XKB12345"
VIN_B = "3AKJHHDR5MSMN1234"
DL_A = "12345678"
DL_B = "B1234567"
SSN = "123-45-6789"
PRIOR_POLICY = "BAP 7654321"
ALL_VALUES = (POLICY, VIN_A, VIN_B, DL_A, DL_B, SSN, PRIOR_POLICY)


# --------------------------------------------------------------------------- #
# Row helpers (pure detection tests)
# --------------------------------------------------------------------------- #


def _row(
    text: str, *, y: float = 0.0, page: int = 0, char_width: float = 5.0, source: str = "native"
) -> TextRow:
    boxes = tuple((i * char_width, y, (i + 1) * char_width, y + 10.0) for i in range(len(text)))
    return TextRow(page, text, boxes, source)


def _rows(*lines: str) -> list[TextRow]:
    return [_row(line, y=index * 14.0) for index, line in enumerate(lines)]


def _kinds(rows):
    return {(d.kind, d.value) for d in detect_identifiers(rows)}


def test_policy_number_label_variants_same_row():
    for label in ("Policy Number:", "Policy No.", "POLICY #", "Pol. Nbr", "Policy:"):
        found = _kinds(_rows(f"{label} {POLICY}   Effective 01/01/2025"))
        assert (KIND_POL, POLICY) in found, label


def test_policy_number_column_below_header_and_date_money_excluded():
    found = _kinds(
        _rows("Prior Policy Number        Premium", f"{PRIOR_POLICY}                $1,234.00")
    )
    assert found == {(KIND_POL, PRIOR_POLICY)}


def test_policy_value_never_absorbs_trailing_words():
    found = _kinds(_rows("Policy Number: 12345 TX Renewal"))
    assert found == {(KIND_POL, "12345")}


def test_license_column_excludes_state_code_and_dates():
    rows = _rows(
        "SCHEDULE OF DRIVERS",
        "Name          DOB         State  License Number  Yrs Exp",
        f"JOHN DOE      01/02/1980  TX     {DL_A}        15",
        f"JANE ROE      03/04/1975  CA     {DL_B}        20",
    )
    found = _kinds(rows)
    assert (KIND_DL, DL_A) in found and (KIND_DL, DL_B) in found
    # The DOB column under its header is detected as dates of birth.
    assert (KIND_DOB, "01/02/1980") in found and (KIND_DOB, "03/04/1975") in found
    assert all(value not in ("TX", "CA", "1980") for _, value in found)


def test_licensed_word_is_not_a_license_label():
    assert _kinds(_rows("Licensed agent 12345678")) == set()


def test_vin_and_ssn_patterns():
    found = _kinds(_rows(f"Unit 1 {VIN_A} 2019 FORD", f"SSN {SSN}"))
    assert (KIND_VIN, VIN_A) in found
    assert (KIND_SSN, SSN) in found


def test_tax_id_is_ein_not_ssn():
    # "Tax ID" is an EIN label; it must not claim the value as an SSN.
    found = _kinds(_rows("Tax ID 123456789"))
    assert (KIND_EIN, "123456789") in found
    assert all(kind != KIND_SSN for kind, _ in found)


def test_ein_label_variants_and_unlabelled_form():
    for label in ("FEIN:", "EIN", "Federal Tax ID", "Tax ID"):
        found = _kinds(_rows(f"{label} 12-3456789"))
        assert (KIND_EIN, "12-3456789") in found, label
    found = _kinds(_rows("EIN 123456789"))
    assert (KIND_EIN, "123456789") in found
    found = _kinds(_rows("Account 12-3456789 quarterly"))
    assert (KIND_EIN, "12-3456789") in found


def test_dob_numeric_textual_and_column():
    found = _kinds(_rows("DOB: 01/02/1980"))
    assert (KIND_DOB, "01/02/1980") in found
    found = _kinds(_rows("Date of Birth: Jan 5, 1980"))
    assert (KIND_DOB, "Jan 5, 1980") in found
    found = _kinds(_rows("born 5 Jan 1980"))
    assert (KIND_DOB, "5 Jan 1980") in found
    rows = _rows(
        "Driver         DOB",
        "JOHN DOE       01/02/1980",
        "JANE ROE       03/04/1975",
    )
    found = _kinds(rows)
    assert (KIND_DOB, "01/02/1980") in found and (KIND_DOB, "03/04/1975") in found


def test_email_and_phone_detection():
    found = _kinds(_rows("Contact agent@example.com today"))
    assert (KIND_EMAIL, "agent@example.com") in found
    found = _kinds(_rows("Call (555) 123-4567 or 555.123.4567"))
    assert (KIND_PHONE, "(555) 123-4567") in found
    assert (KIND_PHONE, "555.123.4567") in found
    found = _kinds(_rows("Phone: 5551234567"))
    assert (KIND_PHONE, "5551234567") in found
    # An unlabelled ten-digit number is not a phone number.
    found = _kinds(_rows("Ref 5551234567 end"))
    assert all(kind != KIND_PHONE for kind, _ in found)


def test_bare_nine_digit_number_is_low_confidence_id():
    found = detect_identifiers(_rows("Control 123456789 reference"))
    assert (KIND_ID, "123456789") in {(d.kind, d.value) for d in found}
    assert all(d.confidence == "low" for d in found if d.value == "123456789")


def test_driver_page_heuristic_protects_unlabelled_codes_but_not_dates_or_money():
    rows = _rows(
        "Schedule of Drivers - Date of Birth", "JOHN DOE  01/02/1980  X7Y8Z9Q1  $1,000  2019"
    )
    found = _kinds(rows)
    assert (KIND_DL, "X7Y8Z9Q1") in found
    assert {value for _, value in found} == {"X7Y8Z9Q1"}


def test_glued_ocr_word_is_split_from_value():
    found = _kinds([_row("Policy No. CA 1234567-01Page 2", source="ocr")])
    assert (KIND_POL, POLICY) in found


def test_value_pattern_matches_alternate_spellings_only_at_boundaries():
    pattern = value_pattern(POLICY)
    assert pattern.search("Policy CA1234567 01 - Page 1")
    assert pattern.search("ca-1234567-01")
    assert not pattern.search("XCA123456701Y")


def test_vin_check_digit():
    assert vin_check_digit_valid("1HGCM82633A004352")
    assert not vin_check_digit_valid(VIN_A)


# --------------------------------------------------------------------------- #
# Vault / tokens
# --------------------------------------------------------------------------- #


def test_tokens_are_kind_prefixed_with_check_letter_and_stable_per_value():
    vault = ip.IdentifierVault()
    first = vault.token_for(KIND_POL, POLICY)
    again = vault.token_for(KIND_POL, "CA1234567 01")
    assert first == again == "POL-01H"
    assert vault.token_for(KIND_VIN, VIN_A) == "VIN-01H"
    assert vault.token_for(KIND_VIN, VIN_B) == "VIN-02Q"
    assert vault.token_count == 3


def test_restore_text_replaces_tokens_and_nulls_unresolvable_ones():
    vault = ip.IdentifierVault()
    vault.token_for(KIND_POL, POLICY)
    vault.token_for(KIND_VIN, VIN_A)
    response = '{"policy_number": "POL-01H", "vins": ["VIN-01H", "VIN-07Z"], "note": "see VIN-01H"}'
    restored = vault.restore_text(response)
    assert (
        restored
        == f'{{"policy_number": "{POLICY}", "vins": ["{VIN_A}", null], "note": "see {VIN_A}"}}'
    )
    assert vault.unresolved_tokens == 1
    # A mangled check letter never resolves to a different value.
    assert vault.restore_text('"POL-01X"') == "null"


def test_restore_is_noop_without_issued_tokens():
    vault = ip.IdentifierVault()
    assert vault.restore_text('"ID-01H"') == '"ID-01H"'
    assert vault.unresolved_tokens == 0


def test_protect_text_tokenizes_known_values_and_fresh_patterns():
    vault = ip.IdentifierVault()
    vault.token_for(KIND_VIN, VIN_A)
    prompt = f'current_value "{VIN_A}" also {VIN_B} and ssn {SSN}'
    protected = vault.protect_text(prompt)
    for value in (VIN_A, VIN_B, SSN):
        assert value not in protected
    assert "VIN-01H" in protected and "VIN-02Q" in protected and "SSN-01H" in protected
    assert vault.prompt_detections == 2


def test_protect_text_uses_combined_pattern_for_alternate_spellings():
    vault = ip.IdentifierVault()
    token = vault.token_for(KIND_POL, POLICY)
    protected = vault.protect_text("renewal of CA1234567 01 filed")
    assert token in protected and "CA1234567 01" not in protected
    assert vault.prompt_detections == 0


def test_restore_tolerates_token_drift_and_rejects_bad_check_letters():
    vault = ip.IdentifierVault()
    vault.token_for(KIND_POL, POLICY)
    for drift in ('"POL01H"', '"pol-1h"', '"POL - 01 H"'):
        assert vault.restore_text(drift) == f'"{POLICY}"', drift
    assert vault.restore_text('"POL-01X"') == "null"
    assert vault.unresolved_tokens == 1


def json_escape(value: str) -> str:
    import json

    return json.dumps(value)[1:-1]


def test_typed_identity_keeps_distinct_values_and_kinds_separate():
    vault = ip.IdentifierVault()
    first = vault.token_for(KIND_EMAIL, "a.b@example.test")
    second = vault.token_for(KIND_EMAIL, "ab@example.test")
    assert first != second
    assert vault.restore_text(f'"{second}"') == '"ab@example.test"'
    pol = vault.token_for(KIND_POL, "123456789")
    ssn = vault.token_for(KIND_SSN, "123456789")
    assert pol != ssn
    assert vault.lookup_token("123456789", KIND_POL) == pol
    assert vault.lookup_token("123456789", KIND_SSN) == ssn
    before = vault.token_count
    assert vault.lookup_token("a.b@example.test") == first
    assert vault.lookup_token("nobody@else.test") is None
    assert vault.token_count == before
    assert vault.lookup_token("a.b@example.TEST", KIND_EMAIL) == first
    assert vault.lookup_token("a.b@EXAMPLE.test") == first
    assert vault.lookup_token("A.B@example.test", KIND_EMAIL) is None


def test_notice_example_tokens_never_restore_to_a_real_value():
    import json

    from modules.extraction.identifier_detection import KINDS
    from modules.extraction.identifier_vault import TOKEN_RE

    vault = ip.IdentifierVault()
    for kind in KINDS:
        for number in range(1, 21):
            vault.token_for(kind, f"{kind}X{number:04d}")
    examples = [
        f"{kind}-{number}{check}"
        for kind, number, check in TOKEN_RE.findall(ip.PROTECTED_TOKEN_NOTICE)
    ]
    assert sorted(example.split("-")[0] for example in examples) == sorted(KINDS)
    for example in examples:
        assert json.loads(vault.restore_text(json.dumps({"value": example}))) == {"value": None}
    assert vault.unresolved_tokens == len(examples)


def test_restoration_self_check_counts_without_touching_run_counters():
    vault = ip.IdentifierVault()
    vault.token_for(KIND_POL, POLICY)
    vault.token_for(KIND_EMAIL, "a.b@example.test")
    vault.token_for(KIND_VIN, 'AB"C\\D123')
    vault.restore_text('"POL-99A"')
    before = (vault.unresolved_tokens, vault.unvaulted_values, dict(vault.unvaulted_kinds))

    assert vault.restoration_self_check() == (3, 0)
    assert (vault.unresolved_tokens, vault.unvaulted_values, dict(vault.unvaulted_kinds)) == before


def test_highest_issuable_token_number_still_restores():
    from modules.extraction import identifier_vault

    vault = ip.IdentifierVault()
    vault._counters[KIND_POL] = identifier_vault._MAX_TOKENS_PER_KIND - 1
    last = vault.token_for(KIND_POL, POLICY)
    assert vault.restore_text(f'"{last}"') == f'"{POLICY}"'
    with pytest.raises(ValueError):
        vault.token_for(KIND_POL, PRIOR_POLICY)


def test_email_matching_is_case_sensitive_in_local_part_only():
    vault = ip.IdentifierVault()
    lower = vault.token_for(KIND_EMAIL, "a.b@example.test")
    upper = vault.token_for(KIND_EMAIL, "A.B@example.test")
    assert lower != upper
    protected = vault.protect_text("known a.b@example.test and A.B@example.test here")
    assert protected == f"known {lower} and {upper} here"
    restored = vault.restore_text(f'["{lower}","{upper}"]')
    assert restored == '["a.b@example.test","A.B@example.test"]'
    protected = vault.protect_text("reply a.b@EXAMPLE.test now")
    assert protected == f"reply {lower} now"
    protected = vault.protect_text("see prefix.a.b@example.test or a.b@example.test.extra")
    third = vault.lookup_token("prefix.a.b@example.test", KIND_EMAIL)
    fourth = vault.lookup_token("a.b@example.test.extra", KIND_EMAIL)
    assert third is not None and fourth is not None
    assert third != lower and fourth != lower
    assert protected == f"see {third} or {fourth}"


def test_value_pattern_matches_its_own_original_spelling():
    for kind, value in (
        (KIND_EMAIL, "Agent.One@Mail-Example.Test"),
        (KIND_DOB, "01/02/1980"),
        (KIND_DOB, "1980-01-02"),
        (KIND_POL, "ABC/1234567"),
        (KIND_PHONE, "+1 (212) 555-0148"),
    ):
        pattern = value_pattern(value, kind)
        assert pattern is not None and pattern.search(value), (kind, value)
    assert value_pattern("a.b@example.test").search("a.b@example.test")
    pattern = value_pattern(POLICY)
    assert pattern.search("Policy CA1234567 01 - Page 1")
    assert not pattern.search("XCA123456701Y")


def test_token_like_original_value_restores_without_cascade():
    vault = ip.IdentifierVault()
    pol_token = vault.token_for(KIND_POL, "VIN-01H")
    vin_token = vault.token_for(KIND_VIN, VIN_A)
    restored = vault.restore_text(f'["{pol_token}", "{vin_token}"]')
    assert restored == f'["VIN-01H", "{VIN_A}"]'
    assert vault.unresolved_tokens == 0
    odd = 'Q\\"B-77'
    odd_token = vault.token_for(KIND_ID, odd)
    assert vault.restore_text(f'"{odd_token}"') == f'"{json_escape(odd)}"'
    assert vault.restore_text("ID-99H") == ""
    assert vault.restore_text('"ID-99H"') == "null"


def test_vault_issues_beyond_three_digits_and_restores_last_exactly():
    vault = ip.IdentifierVault()
    values = [f"SYN{index:07d}" for index in range(1000)]
    for value in values:
        vault.token_for(KIND_ID, value)
    token = vault.lookup_token(values[-1])
    assert token is not None and len(token.split("-")[1]) > 3
    assert vault.restore_text(f'"{token}"') == f'"{values[-1]}"'


def test_token_issuance_fails_closed_at_kind_capacity():
    vault = ip.IdentifierVault()
    vault._counters[KIND_ID] = 999999
    with pytest.raises(ValueError, match="token issuance limit"):
        vault.token_for(KIND_ID, "SYN-CAP")
    assert vault.lookup_token("SYN-CAP") is None


def test_unvaulted_identifier_in_response_is_counted_and_flagged():
    vault = ip.IdentifierVault()
    vault.token_for(KIND_VIN, VIN_A)
    result = ip.ProtectionResult(status=ip.STATUS_PROTECTED, protected_bytes=None, vault=vault)
    vault.restore_text('{"vin": "VIN-01H", "note": "owner ssn 987-65-4321"}')
    assert vault.unvaulted_values == 1
    assert vault.unvaulted_kinds[KIND_SSN] == 1
    assert [finding.code for finding in result.findings()] == [ip.CODE_UNPROTECTED_VALUE]
    # A response containing only vault values does not trip the check.
    vault2 = ip.IdentifierVault()
    vault2.token_for(KIND_SSN, "987-65-4321")
    vault2.restore_text('{"ssn": "SSN-01H"}')
    assert vault2.unvaulted_values == 0


def test_protect_text_tokenizes_labelled_dot_ssn():
    vault = ip.IdentifierVault()
    protected = vault.protect_text("driver SSN: 123.45.6789 on file")
    assert "123.45.6789" not in protected
    assert "SSN-01H" in protected
    assert vault.restore_text('"SSN-01H"') == '"123.45.6789"'


def test_protected_provider_guards_prompt_and_restores_response():
    vault = ip.IdentifierVault()
    vault.token_for(KIND_VIN, VIN_A)
    inner = MagicMock()
    inner.generate_structured.return_value = StructuredGenerationResult(text='{"vin": "VIN-01H"}')
    guard = ip.ProtectedProvider(inner, vault)
    request = StructuredGenerationRequest(model="m", prompt=f"verify {VIN_A}", response_schema={})
    result = guard.generate_structured(request)
    sent = inner.generate_structured.call_args.args[0]
    assert VIN_A not in sent.prompt
    assert "VIN-01H" in sent.prompt
    assert ip.PROTECTED_TOKEN_NOTICE.strip() in sent.prompt
    assert result.text == f'{{"vin": "{VIN_A}"}}'


def test_protected_provider_strips_declared_values_before_the_adapter():
    vault = ip.IdentifierVault()
    inner = MagicMock()
    inner.generate_structured.return_value = StructuredGenerationResult(text='{"vin": "VIN-01H"}')
    guard = ip.ProtectedProvider(inner, vault)
    malformed = "1HGCM82633AO04352"
    request = StructuredGenerationRequest(
        model="m",
        prompt=f'current_value "{malformed}" and note "bad-naic"',
        response_schema={},
        identifier_values=((KIND_VIN, malformed),),
    )
    result = guard.generate_structured(request)
    sent = inner.generate_structured.call_args.args[0]
    assert malformed not in sent.prompt
    assert "VIN-01H" in sent.prompt
    assert sent.identifier_values == ()
    assert "bad-naic" in sent.prompt
    assert result.text == f'{{"vin": "{malformed}"}}'


def test_protected_provider_fails_closed_for_unprotectable_declared_value():
    vault = ip.IdentifierVault()
    inner = MagicMock()
    guard = ip.ProtectedProvider(inner, vault)
    request = StructuredGenerationRequest(
        model="m",
        prompt='current_value "AB"',
        response_schema={},
        identifier_values=((KIND_VIN, "AB"),),
    )
    with pytest.raises(ValueError):
        guard.generate_structured(request)
    inner.generate_structured.assert_not_called()


# --------------------------------------------------------------------------- #
# PDF-level protection
# --------------------------------------------------------------------------- #


def _native_document() -> pymupdf.Document:
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text((50, 70), "COMMERCIAL AUTO DECLARATIONS", fontsize=10, fontname="hebo")
    page.insert_text((350, 70), f"Policy Number: {POLICY}", fontsize=10, fontname="helv")
    page.insert_text(
        (50, 90),
        "Named Insured: ACME TRUCKING LLC   Policy Period: 01/01/2025 to 01/01/2026",
        fontsize=9,
    )
    page.insert_text(
        (50, 130),
        "No.  Year  Make          Model     VIN                  GVW",
        fontsize=8,
        fontname="cour",
    )
    page.insert_text(
        (50, 145),
        f"1    2019  FORD          F-150     {VIN_A}    7000",
        fontsize=8,
        fontname="cour",
    )
    page.insert_text(
        (50, 160),
        f"2    2021  FREIGHTLINER  CASCADIA  {VIN_B}    80000",
        fontsize=8,
        fontname="cour",
    )
    page.insert_text((50, 200), "SCHEDULE OF DRIVERS", fontsize=10, fontname="hebo")
    page.insert_text(
        (50, 220),
        "Name              DOB         State  License Number   Yrs Exp",
        fontsize=8,
        fontname="cour",
    )
    page.insert_text(
        (50, 235),
        f"JOHN DOE          01/02/1980  TX     {DL_A}         15",
        fontsize=8,
        fontname="cour",
    )
    page.insert_text(
        (50, 250),
        f"JANE ROE          03/04/1975  CA     {DL_B}         20",
        fontsize=8,
        fontname="cour",
    )
    page.insert_text((50, 290), f"SSN: {SSN}", fontsize=8, fontname="cour")
    page.insert_text((50, 320), "Prior Policy Number", fontsize=8)
    page.insert_text((50, 332), PRIOR_POLICY, fontsize=8)
    page.insert_text(
        (50, 770),
        "Policy CA1234567 01 - Page 1 of 2   Limit $1,000,000  Form CA 20 48 10 13",
        fontsize=7,
    )
    page2 = doc.new_page(width=612, height=792)
    page2.insert_text((50, 70), f"Policy No. {POLICY}   Page 2", fontsize=9)
    page2.insert_text((50, 115), f"Comprehensive  ACV  $1,000  {VIN_A}", fontsize=9)
    doc.set_metadata({"title": f"Policy {POLICY}", "author": "carrier"})
    return doc


def _scanned_copy(doc: pymupdf.Document, pages=None) -> pymupdf.Document:
    scan = pymupdf.open()
    for index, page in enumerate(doc):
        if pages is not None and index not in pages:
            scan.insert_pdf(doc, from_page=index, to_page=index)
            continue
        pixmap = page.get_pixmap(dpi=150)
        target = scan.new_page(width=page.rect.width, height=page.rect.height)
        target.insert_image(target.rect, stream=pixmap.tobytes("png"))
    return scan


def _all_text(data: bytes) -> str:
    doc = pymupdf.open(stream=data, filetype="pdf")
    return "\n".join(page.get_text("text") for page in doc)


def _assert_no_original_values(data: bytes):
    text = _all_text(data)
    for value in ALL_VALUES:
        assert value_pattern(value).search(text) is None, f"{value[:3]}... still readable"
    assert compact(POLICY) not in compact(data.decode("latin-1"))


def test_native_document_is_redacted_labels_kept_and_tokens_restore_exactly():
    doc = _native_document()
    result = ip.protect_document(doc.tobytes())
    assert result.status == ip.STATUS_PROTECTED
    assert result.vault.kind_counts() == {
        "SSN": 1,
        "VIN": 2,
        "DL": 2,
        "POL": 2,
        "EIN": 0,
        "DOB": 2,
        "PHONE": 0,
        "EMAIL": 0,
        "ID": 0,
    }
    _assert_no_original_values(result.protected_bytes)
    text = _all_text(result.protected_bytes)
    assert (
        "Policy Number:" in text
        and "License Number" in text
        and "Named Insured: ACME TRUCKING LLC" in text
    )
    assert "POL-01H" in text and "VIN-02Q" in text and "DL-02Q" in text and "SSN-01H" in text
    protected = pymupdf.open(stream=result.protected_bytes, filetype="pdf")
    assert not protected.metadata.get("title")
    restored = result.vault.restore_text(
        '{"policy": {"policy_number": "POL-01H"}, "vehicles": [{"vin": "VIN-01H"}, {"vin": "VIN-02Q"}],'
        ' "drivers": [{"license_number": "DL-01H"}, {"license_number": "DL-02Q"}], "prior": "POL-02Q"}'
    )
    assert restored == (
        f'{{"policy": {{"policy_number": "{POLICY}"}}, "vehicles": [{{"vin": "{VIN_A}"}}, {{"vin": "{VIN_B}"}}],'
        f' "drivers": [{{"license_number": "{DL_A}"}}, {{"license_number": "{DL_B}"}}], "prior": "{PRIOR_POLICY}"}}'
    )
    assert result.findings() == ()
    assert result.notes()[0].startswith(
        "Identifier protection replaced 2 policy numbers, 2 VINs, 2 driver license numbers, 1 SSN"
    )


def test_same_bytes_yield_identical_tokens():
    data = _native_document().tobytes()
    first = ip.protect_document(data)
    second = ip.protect_document(data)
    assert first.vault.restore_text('"POL-01H VIN-02Q DL-01H"') == second.vault.restore_text(
        '"POL-01H VIN-02Q DL-01H"'
    )
    assert first.protected_bytes is not None and second.protected_bytes is not None


def test_labelled_dot_ssn_and_iso_dob_are_detected_and_redacted():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 80), "Driver record", fontsize=10)
    page.insert_text((50, 110), "SSN: 123.45.6789", fontsize=10)
    page.insert_text((50, 140), "DOB: 1980-01-02", fontsize=10)
    result = ip.protect_document(doc.tobytes())
    assert result.status == ip.STATUS_PROTECTED
    text = _all_text(result.protected_bytes)
    assert "123.45.6789" not in text and "1980-01-02" not in text
    assert result.vault.restore_text('"SSN-01H"') == '"123.45.6789"'
    assert result.vault.restore_text('"DOB-01H"') == '"1980-01-02"'


def test_form_field_values_are_flattened_and_redacted():
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text((50, 70), "Policy Number:", fontsize=10)
    widget = pymupdf.Widget()
    widget.field_name = "policy"
    widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
    widget.rect = pymupdf.Rect(140, 58, 300, 76)
    widget.field_value = POLICY
    page.add_widget(widget)
    result = ip.protect_document(doc.tobytes())
    assert result.status == ip.STATUS_PROTECTED
    assert result.vault.kind_counts()["POL"] == 1
    assert value_pattern(POLICY).search(_all_text(result.protected_bytes)) is None


def test_rotated_text_is_its_own_row_and_horizontal_values_still_detected():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 100), f"Policy Number: {POLICY}", fontsize=10)
    page.insert_text((50, 130), "VIN 1HGCM82633A004352", fontsize=10)
    page.insert_text(
        (580, 700),
        "SPECIMEN COPY - NOT AN ORIGINAL DOCUMENT - FOR REVIEW ONLY",
        fontsize=12,
        rotate=90,
    )
    rows = ip.native_rows(page, 0)
    vertical = [row for row in rows if "SPECIMEN COPY" in row.text]
    assert len(vertical) == 1
    assert vertical[0].text.strip().startswith("SPECIMEN COPY")
    horizontal = [row for row in rows if "SPECIMEN COPY" not in row.text]
    found = detect_identifiers(horizontal)
    assert (KIND_POL, POLICY) in {(d.kind, d.value) for d in found}
    result = ip.protect_document(doc.tobytes(), scanned=ip.SCANNED_WITHHOLD)
    assert result.status == ip.STATUS_PROTECTED
    assert value_pattern(POLICY).search(_all_text(result.protected_bytes)) is None


def test_letter_spaced_value_is_detected():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 100), "Policy Number:", fontsize=10)
    x = 130.0
    for char in POLICY:
        page.insert_text((x, 100), char, fontsize=10)
        x += 9
    rows = ip.native_rows(page, 0)
    found = detect_identifiers(rows)
    assert any(d.kind == KIND_POL and compact(d.value) == compact(POLICY) for d in found)


def _image_strip_document() -> pymupdf.Document:
    """A native-text page carrying a small image strip that contains text."""
    src = pymupdf.open()
    strip = src.new_page(width=400, height=20)
    strip.insert_text((5, 14), f"Policy Number: {POLICY}", fontsize=10)
    pixmap = strip.get_pixmap(dpi=200)
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text(
        (50, 60),
        "COMMERCIAL AUTO POLICY DECLARATIONS  Named Insured: ACME LLC  Effective 01/01/2025",
        fontsize=9,
    )
    page.insert_image(pymupdf.Rect(50, 100, 450, 120), stream=pixmap.tobytes("png"))
    return doc


def test_text_image_strip_is_blanked_when_ocr_is_off():
    result = ip.protect_document(_image_strip_document().tobytes(), scanned=ip.SCANNED_WITHHOLD)
    assert result.status == ip.STATUS_PROTECTED
    assert result.images_blanked >= 1
    protected = pymupdf.open(stream=result.protected_bytes, filetype="pdf")
    pixmap = protected[0].get_pixmap(clip=pymupdf.Rect(240, 105, 260, 115))
    centre = pixmap.pixel(pixmap.width // 2, pixmap.height // 2)
    assert centre == (255, 255, 255)


@pytest.mark.skipif(not ocr_available(), reason="rapidocr_onnxruntime not installed")
def test_text_image_strip_is_ocrd_and_redacted():
    result = ip.protect_document(_image_strip_document().tobytes(), scanned=ip.SCANNED_OCR)
    assert result.status == ip.STATUS_PROTECTED
    assert result.vault.lookup_token(POLICY) is not None
    protected = pymupdf.open(stream=result.protected_bytes, filetype="pdf")
    visible = "\n".join(row.text for row in ocr_rows(protected[0], protected[0].rect, 0))
    assert value_pattern(POLICY).search(visible) is None


def test_widget_values_are_removed_when_bake_fails():
    doc = pymupdf.open()
    page = doc.new_page()
    widget = pymupdf.Widget()
    widget.field_name = "pol"
    widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
    widget.rect = pymupdf.Rect(100, 90, 300, 110)
    widget.field_value = POLICY
    page.add_widget(widget)
    with patch.object(pymupdf.Document, "bake", side_effect=RuntimeError("no bake")):
        result = ip.protect_document(doc.tobytes(), scanned=ip.SCANNED_WITHHOLD)
    assert result.status == ip.STATUS_PROTECTED
    raw = result.protected_bytes
    assert POLICY.encode() not in raw and compact(POLICY).encode() not in raw
    reopened = pymupdf.open(stream=raw, filetype="pdf")
    assert not reopened.is_form_pdf
    assert sum(1 for page in reopened for _ in page.widgets()) == 0


def test_document_side_channels_cannot_carry_values():
    doc = _native_document()
    page = doc[0]
    page.insert_link(
        {
            "kind": pymupdf.LINK_URI,
            "from": pymupdf.Rect(50, 400, 200, 415),
            "uri": f"https://x/{POLICY}",
        }
    )
    doc.embfile_add(f"policy-{POLICY}.txt", f"ref {POLICY}".encode())
    doc.set_toc([[1, f"Policy {POLICY}", 1]])
    contents = page.get_contents()
    stream = doc.xref_stream(contents[0])
    doc.update_stream(
        contents[0],
        f"/Span << /ActualText ({POLICY}) >> BDC\n".encode() + stream + b"\nEMC\n",
    )
    result = ip.protect_document(doc.tobytes(), scanned=ip.SCANNED_WITHHOLD)
    assert result.status == ip.STATUS_PROTECTED
    protected = pymupdf.open(stream=result.protected_bytes, filetype="pdf")
    needle = compact(POLICY)
    for xref in range(1, protected.xref_length()):
        try:
            obj = protected.xref_object(xref, compressed=True)
        except Exception:  # noqa: S112
            continue
        assert needle not in compact(obj or ""), f"xref {xref} object"
        try:
            stream = protected.xref_stream(xref)
        except Exception:
            stream = None
        if stream:
            assert needle not in compact(stream.decode("latin-1")), f"xref {xref} stream"


def test_document_level_value_outside_pages_blocks_the_document():
    doc = _native_document()
    doc.xref_set_key(doc.pdf_catalog(), "Foo", f"({POLICY})")
    result = ip.protect_document(doc.tobytes(), scanned=ip.SCANNED_WITHHOLD)
    assert result.blocked and result.reason_code == ip.REASON_VERIFY_FAILED
    assert result.protected_bytes is None


@pytest.mark.skipif(not ocr_available(), reason="rapidocr_onnxruntime not installed")
def test_unverifiable_page_is_withheld_and_majority_rule_still_blocks():
    doc = _image_strip_document()
    second = doc.new_page()
    second.insert_text((50, 60), "Second page of ordinary declarations text.", fontsize=9)
    leaking_rows = [
        TextRow(
            0, f"saw {POLICY} again", ((0.0, 0.0, 1.0, 1.0),) * len(f"saw {POLICY} again"), "ocr"
        )
    ]

    # The clip re-OCR of page 1's OCR-sourced redaction still finds the value.
    def fake_recognize(jobs):
        return [leaking_rows if job.page_index == 0 else [] for job in jobs]

    with patch(
        "modules.extraction.identifier_redaction.recognize_many", side_effect=fake_recognize
    ):
        result = ip.protect_document(doc.tobytes(), scanned=ip.SCANNED_OCR)
    assert result.status == ip.STATUS_PROTECTED
    assert result.pages_withheld == (1,)
    assert result.withheld_reasons == {1: "unverified"}
    protected = pymupdf.open(stream=result.protected_bytes, filetype="pdf")
    assert ip.UNVERIFIED_PAGE_NOTICE in protected[0].get_text("text")
    assert not protected[0].get_images()
    assert {finding.code for finding in result.findings()} == {
        ip.CODE_PAGES_WITHHELD,
        ip.CODE_OCR_USED,
    }

    with patch(
        "modules.extraction.identifier_redaction.recognize_many", side_effect=fake_recognize
    ):
        blocked = ip.protect_document(_image_strip_document().tobytes(), scanned=ip.SCANNED_OCR)
    assert blocked.blocked and blocked.reason_code == ip.REASON_MOSTLY_WITHHELD


def test_untrusted_text_layer_is_ocrd_first_or_withheld_without_ocr():
    """An untrusted text layer gets a first-pass OCR, or is withheld when OCR is off."""
    doc = _image_strip_document()
    doc.new_page().insert_text((50, 60), "Second page of ordinary declarations text.", fontsize=9)

    def fake_risk(page, unmapped, cdrawings):
        return {"unmapped_glyphs"} if page.number == 0 else set()

    with patch(
        "modules.extraction.identifier_redaction._text_layer_risk_reasons", side_effect=fake_risk
    ):
        result = ip.protect_document(doc.tobytes(), scanned=ip.SCANNED_WITHHOLD)
    assert result.status == ip.STATUS_PROTECTED
    assert result.pages_withheld == (1,)
    assert result.withheld_reasons == {1: "untrusted_text"}
    protected = pymupdf.open(stream=result.protected_bytes, filetype="pdf")
    assert "text layer could not be trusted" in protected[0].get_text("text")


@pytest.mark.skipif(not ocr_available(), reason="rapidocr_onnxruntime not installed")
def test_untrusted_text_layer_gets_first_pass_ocr_when_available():
    doc = _image_strip_document()
    doc.new_page().insert_text((50, 60), "Second page of ordinary declarations text.", fontsize=9)

    def fake_risk(page, unmapped, cdrawings):
        return {"unmapped_glyphs"} if page.number == 0 else set()

    with patch(
        "modules.extraction.identifier_redaction._text_layer_risk_reasons", side_effect=fake_risk
    ):
        result = ip.protect_document(doc.tobytes(), scanned=ip.SCANNED_OCR)
    assert result.status == ip.STATUS_PROTECTED
    assert result.pages_withheld == ()
    assert result.vault.lookup_token(POLICY) is not None


def test_ocr_vin_confusable_chars_are_repaired():
    # VINs never contain I, O or Q; an OCR "O" for a "0" is normalised back.
    misread = "1HGCM82633AO04352"  # valid VIN 1HGCM82633A004352 with 0 read as O
    found = detect_identifiers([_row(f"VIN {misread}", source="ocr")])
    vins = [d for d in found if d.kind == KIND_VIN]
    assert len(vins) == 1
    assert vins[0].value == "1HGCM82633A004352"
    assert vins[0].confidence == "high"

    # The same token in a native row is not a VIN (no confusable repair).
    assert not any(d.kind == KIND_VIN for d in detect_identifiers(_rows(f"VIN {misread}")))


def test_isolated_unmappable_glyphs_do_not_mark_the_page_untrusted():
    from modules.extraction.identifier_redaction import _rows_from_raw, _text_layer_risk_reasons

    def raw_for(text):
        return {
            "blocks": [
                {
                    "type": 0,
                    "lines": [
                        {
                            "dir": (1.0, 0.0),
                            "spans": [
                                {"chars": [{"c": c, "bbox": (0.0, 0.0, 1.0, 1.0)} for c in text]}
                            ],
                        }
                    ],
                }
            ]
        }

    # Symbol-font bullets/checkboxes legitimately map to U+FFFD singly or in
    # space-separated pairs; only a run of three marks the layer untrusted.
    _rows, run = _rows_from_raw(raw_for("item \ufffd one \ufffd \ufffd two \ufffd\ufffd"), 0)
    assert run == 2
    _rows, run = _rows_from_raw(raw_for("broken \ufffd\ufffd \ufffd here"), 0)
    assert run == 3
    assert "unmapped_glyphs" in _text_layer_risk_reasons(pymupdf.open().new_page(), 3, [])
    assert "unmapped_glyphs" not in _text_layer_risk_reasons(pymupdf.open().new_page(), 2, [])


@pytest.mark.skipif(not ocr_available(), reason="rapidocr_onnxruntime not installed")
def test_repeated_image_ocr_runs_once_per_run():
    """The same image placed on two pages is recognised once and translated."""
    strip = pymupdf.open()
    sp = strip.new_page(width=400, height=20)
    sp.insert_text((5, 14), f"Policy Number: {POLICY}", fontsize=10)
    pixmap = sp.get_pixmap(dpi=200)
    png = pixmap.tobytes("png")
    doc = pymupdf.open()
    for _ in range(2):
        page = doc.new_page()
        page.insert_text(
            (50, 60), "COMMERCIAL AUTO POLICY DECLARATIONS  Named Insured: ACME LLC", fontsize=9
        )
        page.insert_image(pymupdf.Rect(50, 100, 450, 120), stream=png)

    job_counts = []
    text = f"Policy Number: {POLICY}"
    ink = pymupdf.Rect(55, 100, 200, 120)
    boxes = tuple(
        (
            ink.x0 + i * (ink.width / len(text)),
            ink.y0,
            ink.x0 + (i + 1) * (ink.width / len(text)),
            ink.y1,
        )
        for i in range(len(text))
    )
    fake_rows = [TextRow(0, text, boxes, "ocr")]

    def fake_recognize(jobs):
        job_counts.append(len(jobs))
        return [list(fake_rows) for _job in jobs]

    with (
        patch(
            "modules.extraction.identifier_protection.recognize_many", side_effect=fake_recognize
        ),
        patch("modules.extraction.identifier_redaction.recognize_many", return_value=[]),
    ):
        result = ip.protect_document(doc.tobytes(), scanned=ip.SCANNED_OCR)
    assert result.status == ip.STATUS_PROTECTED
    assert sum(job_counts) == 1
    assert result.vault.lookup_token(POLICY) is not None
    protected = pymupdf.open(stream=result.protected_bytes, filetype="pdf")
    for page in protected:
        visible = "\n".join(row.text for row in ocr_rows(page, pymupdf.Rect(50, 100, 450, 120), 0))
        assert value_pattern(POLICY).search(visible) is None


def test_visual_leak_check_ignores_tokens():
    pattern = None
    text = "SSN-01H VIN-02Q EIN-03X POL-01H ID-05H"
    from modules.extraction.identifier_redaction import visual_text_leak

    assert not visual_text_leak(text, pattern)


def test_recognize_many_preserves_order_with_fake_engine():
    import numpy as np

    from modules.extraction import identifier_ocr as ocr
    from modules.extraction.identifier_ocr import OcrJob

    jobs = [
        OcrJob(
            image=np.full((2, 2, 3), index, dtype=np.uint8),
            clip=pymupdf.Rect(0, 0, 100, 20),
            page_index=index,
        )
        for index in range(4)
    ]

    class FakeEngine:
        def __call__(self, image):
            marker = int(image[0, 0, 0])
            quad = [[0, 0], [10, 0], [10, 10], [0, 10]]
            return [[quad, f"job{marker}", 0.9]], 0

    with (
        patch.object(ocr, "_thread_engine", return_value=FakeEngine()),
        patch.object(ocr, "ocr_workers", return_value=1),
    ):
        one = ocr.recognize_many(jobs)
    with (
        patch.object(ocr, "_thread_engine", return_value=FakeEngine()),
        patch.object(ocr, "ocr_workers", return_value=3),
    ):
        three = ocr.recognize_many(jobs)
    for result in (one, three):
        assert [rows[0].text if rows else None for rows in result] == [
            "job0",
            "job1",
            "job2",
            "job3",
        ]


def test_unreadable_and_encrypted_documents_are_blocked_before_upload():
    unreadable = ip.protect_document(b"%PDF-not-really")
    assert unreadable.blocked and unreadable.reason_code == ip.REASON_UNREADABLE
    assert unreadable.protected_bytes is None
    doc = _native_document()
    encrypted = doc.tobytes(
        encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="secret", owner_pw="owner"
    )
    result = ip.protect_document(encrypted)
    assert result.blocked and result.reason_code == ip.REASON_UNREADABLE


def test_scanned_document_without_ocr_is_blocked_and_mixed_document_withholds_page():
    doc = _native_document()
    scanned = _scanned_copy(doc)
    blocked = ip.protect_document(scanned.tobytes(), scanned=ip.SCANNED_WITHHOLD)
    assert blocked.blocked and blocked.reason_code == ip.REASON_NO_TEXT_LAYER
    assert "2 of 2 pages" in blocked.message

    mixed = _scanned_copy(doc, pages={1})
    result = ip.protect_document(mixed.tobytes(), scanned=ip.SCANNED_WITHHOLD)
    assert result.status == ip.STATUS_PROTECTED
    assert result.pages_withheld == (2,)
    _assert_no_original_values(result.protected_bytes)
    protected = pymupdf.open(stream=result.protected_bytes, filetype="pdf")
    assert protected.page_count == 2
    assert not protected[1].get_images()
    assert ip.WITHHELD_PAGE_NOTICE in protected[1].get_text("text")
    codes = [finding.code for finding in result.findings()]
    assert codes == [ip.CODE_PAGES_WITHHELD]


@pytest.mark.skipif(not ocr_available(), reason="rapidocr_onnxruntime not installed")
def test_scanned_document_with_ocr_is_redacted_and_flagged_for_review():
    scanned = _scanned_copy(_native_document())
    result = ip.protect_document(scanned.tobytes(), scanned=ip.SCANNED_OCR)
    assert result.status == ip.STATUS_PROTECTED
    assert result.ocr_pages == (1, 2)
    counts = result.vault.kind_counts()
    # The OCR confusable pass can add extra low-confidence VINs (safe direction).
    assert counts["POL"] >= 2 and counts["VIN"] >= 2 and counts["DL"] == 2 and counts["SSN"] == 1
    for value in ALL_VALUES:
        assert result.vault.lookup_token(value) is not None
    _assert_no_original_values(result.protected_bytes)
    assert [finding.code for finding in result.findings()] == [ip.CODE_OCR_USED]
    assert result.vault.restore_text('"VIN-01H"') == f'"{VIN_A}"'


def test_off_mode_passes_bytes_through_and_says_so():
    data = _native_document().tobytes()
    result = ip.protect_document(data, mode=ip.MODE_OFF)
    assert result.status == ip.STATUS_DISABLED
    assert result.protected_bytes is data
    assert "disabled" in result.notes()[0]


def test_protection_mode_env_and_production_guard():
    assert ip.protection_mode({}) == ip.MODE_ENFORCE
    assert ip.protection_mode({"IDENTIFIER_PROTECTION": "OFF"}) == ip.MODE_OFF
    assert ip.scanned_policy({"IDENTIFIER_PROTECTION_SCANNED": "withhold"}) == ip.SCANNED_WITHHOLD
    env = {
        "APP_ENV": "production",
        "SERVICE_ROLE": "worker",
        "DATABASE_URL": "postgresql+psycopg2://app:secret@database/app?sslmode=require",
        "REDIS_URL": "rediss://redis:6379/0",
        "WEB_S3_BUCKET": "private-artifacts",
        "WEB_S3_ENDPOINT_URL": "https://storage.example.test",
        "TELEMETRY_HASH_SALT": "unit-test-salt-0123456789abcdef0123456789",
        "MALWARE_SCANNER_URL": "tcp://clamd.internal:3310",
        "IDENTIFIER_PROTECTION": "enforce",
    }
    validate_production_environment(env, role="worker")
    env["IDENTIFIER_PROTECTION"] = "off"
    with pytest.raises(ValueError, match="IDENTIFIER_PROTECTION"):
        validate_production_environment(env, role="worker")


# --------------------------------------------------------------------------- #
# Pipeline seam
# --------------------------------------------------------------------------- #


def _processor():
    processor = MagicMock()
    processor.get_hash.return_value = "protection-pipeline-hash"
    processor.get_page_count.return_value = 1
    processor.early_page_text_lower.return_value = "carrier declarations page"
    processor.early_page_text.return_value = "carrier declarations page"
    return processor


def _decision():
    return RoutingDecision(
        classification={
            "document_type": "declarations_page",
            "policy_type": "commercial_auto",
            "confidence": "high",
        },
        scoped_policy_type="commercial_auto",
        extraction_goal="full_policy",
        extractable=True,
        skip_reason="text_hints",
    )


def _transport(response_text: str):
    transport = MagicMock()
    transport.upload_document.return_value = OpaqueDocumentReference("document-ref")
    transport.last_call_retries.return_value = 0
    transport.retries_for.return_value = 0
    transport.generate_structured.return_value = StructuredGenerationResult(text=response_text)
    return transport


def _pipeline_patches(cache, processor, carrier_hint: str = ""):
    return [
        patch("modules.extraction.pipeline.ExtractionCache", return_value=cache),
        patch("modules.extraction.pipeline.PdfProcessor", return_value=processor),
        patch("modules.extraction.pipeline.resolve_routing", return_value=_decision()),
        patch("modules.extraction.pipeline.routing_needs_llm_classifier", return_value=False),
        patch(
            "modules.extraction.pipeline.get_product_profile", return_value=COMMERCIAL_AUTO_PROFILE
        ),
        patch("modules.extraction.pipeline.get_cached_registry_json", return_value="{}"),
        patch(
            "modules.extraction.pipeline.build_carrier_context",
            return_value=SimpleNamespace(carrier_hint_block=carrier_hint, unreliable_fields=[]),
        ),
        patch("modules.extraction.pipeline.apply_parsed_extraction", return_value=None),
        patch("modules.extraction.pipeline.collect_coverage_text_signals", return_value=[]),
        patch("modules.extraction.pipeline.audit_coverage_signal_gaps", return_value=[]),
        patch("modules.extraction.pipeline.build_field_evidence", return_value={}),
    ]


def _run(pipeline, patches, data=b"%PDF-protection"):
    for context in patches:
        context.__enter__()
    try:
        return pipeline.run(data, force_refresh=True)
    finally:
        for context in reversed(patches):
            context.__exit__(None, None, None)


def test_blocked_protection_never_uploads_and_returns_visible_reason(mock_db_session):
    cache = MagicMock()
    cache.get.return_value = None
    transport = _transport("{}")
    pipeline = ExtractionPipeline(session=mock_db_session, provider=transport)
    blocked = ip.ProtectionResult(
        status=ip.STATUS_BLOCKED,
        protected_bytes=None,
        vault=ip.IdentifierVault(),
        page_count=3,
        reason_code=ip.REASON_NO_TEXT_LAYER,
        message="3 of 3 pages are scanned images without a machine-readable text layer.",
    )
    patches = _pipeline_patches(cache, _processor()) + [
        patch("modules.extraction.pipeline.protect_document", return_value=blocked)
    ]
    data, _usage, error = _run(pipeline, patches)
    assert error is None
    transport.upload_document.assert_not_called()
    transport.generate_structured.assert_not_called()
    assert data["extractable"] is False
    assert data["identifier_protection"]["reason_code"] == ip.REASON_NO_TEXT_LAYER
    assert "3 of 3 pages" in data["message"]
    assert derive_system_review_from_payload(data).disposition == "BLOCK"


def test_pipeline_uploads_protected_bytes_tokenizes_prompts_and_restores_results(mock_db_session):
    cache = MagicMock()
    cache.get.return_value = None
    # The mocked model echoes the token it saw; a second token is unresolvable.
    transport = _transport(
        '{"policy": {"policy_number": "POL-01H"}, "vehicles": [{"vin": "VIN-01H"}, {"vin": "VIN-09Z"}]}'
    )
    pipeline = ExtractionPipeline(session=mock_db_session, provider=transport)
    vault = ip.IdentifierVault()
    vault.token_for(KIND_POL, POLICY)
    vault.token_for(KIND_VIN, VIN_A)
    protection = ip.ProtectionResult(
        status=ip.STATUS_PROTECTED, protected_bytes=b"%PDF-protected", vault=vault, page_count=1
    )
    captured = {}

    def fake_assemble(ctx, processor):
        captured["extracted"] = ctx.extracted_data
        return {
            "classification": _decision().classification,
            "policy": {},
            "coverages": [],
            "vehicles": [],
            "extraction_audit": {},
        }

    patches = _pipeline_patches(cache, _processor(), carrier_hint=f"Known VIN {VIN_B}") + [
        patch("modules.extraction.pipeline.protect_document", return_value=protection),
        patch("modules.extraction.pipeline.assemble_extraction_result", side_effect=fake_assemble),
        patch(
            "modules.extraction.pipeline.parse_json_response",
            side_effect=lambda text, ctx: (
                ctx.extracted_data.update({"raw": text}) or {"policy": {}}
            ),
        ),
    ]
    data, _usage, error = _run(pipeline, patches)
    assert error is None
    transport.upload_document.assert_called_once_with(b"%PDF-protected")
    sent_prompt = transport.generate_structured.call_args.args[0].prompt
    assert VIN_B not in sent_prompt and "VIN-02Q" in sent_prompt
    assert ip.PROTECTED_TOKEN_NOTICE.strip() in sent_prompt
    assert POLICY in captured["extracted"]["raw"] and VIN_A in captured["extracted"]["raw"]
    assert "POL-01H" not in captured["extracted"]["raw"]
    assert '"vin": null' in captured["extracted"]["raw"]
    summary = data["identifier_protection"]
    assert summary["unresolved_tokens"] == 1 and summary["prompt_detections"] == 1
    codes = data["validation"]["summary"]["reason_code_counts"]
    assert codes.get("PROTECTION_TOKEN_UNRESOLVED") == 1
    assert derive_system_review_from_payload(data).disposition in {"REVIEW", "BLOCK"}
    assert any("could not be matched" in note for note in summary["notes"])


def test_cached_result_rederives_protection_findings(mock_db_session):
    cache = MagicMock()
    cached = {
        "classification": _decision().classification,
        "policy": {"policy_number": POLICY},
        "coverages": [],
        "vehicles": [],
        "identifier_protection": {
            "status": "protected",
            "pages_withheld": [2],
            "ocr_pages": [],
            "unresolved_tokens": 0,
        },
    }
    cache.get.return_value = cached
    transport = _transport("{}")
    pipeline = ExtractionPipeline(session=mock_db_session, provider=transport)
    with (
        patch("modules.extraction.pipeline.ExtractionCache", return_value=cache),
        patch("modules.extraction.pipeline.PdfProcessor", return_value=_processor()),
        patch(
            "modules.extraction.pipeline.get_product_profile", return_value=COMMERCIAL_AUTO_PROFILE
        ),
        patch("modules.extraction.pipeline.protect_document") as protect,
    ):
        data, _usage, error = pipeline.run(b"%PDF-cached", force_refresh=False)
    assert error is None
    protect.assert_not_called()
    transport.upload_document.assert_not_called()
    assert data["validation"]["summary"]["reason_code_counts"].get("PROTECTION_PAGES_WITHHELD") == 1


def test_review_read_surfaces_protection_notes_without_treating_block_as_unknown_field():
    review = build_extraction_review_read(
        job_uuid=str(uuid4()),
        display_filename="policy.pdf",
        extraction_run_id=None,
        data={
            "extractable": True,
            "classification": {
                "policy_type": "commercial_auto",
                "document_type": "declarations_page",
            },
            "policy": {"policy_number": POLICY},
            "identifier_protection": {
                "status": "protected",
                "notes": [
                    "Page 2 was withheld from the AI provider.",
                    "OCR located identifiers on 1 page.",
                ],
            },
        },
        preview=None,
        system_review_disposition="REVIEW",
        system_review_priority=2,
        system_reason_codes=("PROTECTION_PAGES_WITHHELD",),
    )
    assert review.protection_notes == (
        "Page 2 was withheld from the AI provider.",
        "OCR located identifiers on 1 page.",
    )
    assert "identifier_protection" not in {field.label for field in review.unknown_fields}


@pytest.mark.parametrize("override", [None, "ocr"])
def test_pipeline_applies_a_per_run_scanned_policy_to_protection_and_cache(
    mock_db_session, override
):
    cache = MagicMock()
    cache.get.return_value = None
    transport = _transport("{}")
    pipeline = ExtractionPipeline(session=mock_db_session, provider=transport)
    blocked = ip.ProtectionResult(
        status=ip.STATUS_BLOCKED,
        protected_bytes=None,
        vault=ip.IdentifierVault(),
        page_count=1,
        reason_code=ip.REASON_NO_TEXT_LAYER,
        message="1 of 1 pages are scanned images.",
    )
    patches = _pipeline_patches(cache, _processor())
    for context in patches:
        context.__enter__()
    try:
        with patch("modules.extraction.pipeline.protect_document", return_value=blocked) as protect:
            pipeline.run(b"%PDF-scan", force_refresh=False, scanned_policy=override)
    finally:
        for context in reversed(patches):
            context.__exit__(None, None, None)
    assert protect.call_args.kwargs["scanned"] == override
    scope = cache.get.call_args.args[1]
    assert scope == ("auto" if override is None else "auto_scanned-ocr")
    transport.upload_document.assert_not_called()
