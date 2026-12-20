from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from core.application.errors import ApplicationValidationError
from core.application.evaluation_corpus import (
    SANITIZED_DATA_DIR,
    build_corpus_destination,
    build_expected_payload,
    build_extracted_payload,
    build_golden_meta,
    build_manifest_stub,
    corpus_root_for_tier,
    corpus_slug_from_summary,
    label_from_form,
    slugify_filename,
    validate_corpus_intake,
    write_corpus_case,
)


def _intake(**overrides):
    values = {
        "policy_type": "commercial_auto",
        "document_type": "declarations_page",
        "carrier": "Progressive",
        "tier": "sanitized",
        "scanned": False,
        "compare_mode": "structured",
        "source_filename": "Acme Dec Page.PDF",
        "state": "MA",
        "covers_variants": "single vehicle, cargo included",
        "known_issues": (),
    }
    values.update(overrides)
    return validate_corpus_intake(**values)


def test_validate_corpus_intake_normalizes_carrier_and_lists():
    intake = _intake()
    assert intake.carrier == "progressive"
    assert intake.covers_variants == ("single vehicle", "cargo included")
    assert slugify_filename(intake.source_filename) == "acme_dec_page"


def test_validate_corpus_intake_maps_generic_carrier_to_default():
    intake = _intake(carrier="generic")
    assert intake.carrier == "default"


def test_quote_document_type_is_rejected():
    with pytest.raises(ApplicationValidationError) as exc_info:
        _intake(document_type="quote")
    assert exc_info.value.field_errors[0].field == "document_type"


def test_empty_required_fields_are_rejected():
    with pytest.raises(ApplicationValidationError) as exc_info:
        validate_corpus_intake(
            policy_type="",
            document_type="",
            carrier="",
            tier="",
            scanned=False,
            compare_mode="",
            source_filename="a.pdf",
        )
    fields = {error.field for error in exc_info.value.field_errors}
    assert fields == {"policy_type", "document_type", "carrier", "tier", "compare_mode"}


def test_unregistered_product_type_is_rejected():
    with pytest.raises(ApplicationValidationError) as exc_info:
        _intake(policy_type="general_liability")
    assert exc_info.value.field_errors[0].field == "policy_type"


def test_sanitized_root_is_tests_data(tmp_path):
    root = corpus_root_for_tier("sanitized", repo_root=tmp_path)
    assert root == tmp_path / SANITIZED_DATA_DIR


def test_private_root_refuses_missing_env():
    with pytest.raises(ApplicationValidationError) as exc_info:
        corpus_root_for_tier("private", env={})
    assert exc_info.value.field_errors[0].field == "tier"


def test_private_root_uses_env(tmp_path):
    root = corpus_root_for_tier("private", env={"EXTRACTION_PRIVATE_ACCURACY_ROOT": str(tmp_path)})
    assert root == tmp_path


def test_private_root_rejects_relative_or_repository_storage():
    with pytest.raises(ApplicationValidationError, match="absolute root"):
        corpus_root_for_tier("private", env={"EXTRACTION_PRIVATE_ACCURACY_ROOT": "relative"})
    with pytest.raises(ApplicationValidationError, match="outside the repository"):
        corpus_root_for_tier(
            "private",
            env={
                "EXTRACTION_PRIVATE_ACCURACY_ROOT": str(
                    Path(__file__).resolve().parents[1] / "tests" / "data"
                )
            },
        )


def test_destination_and_manifest_stub_match_meta(tmp_path):
    intake = _intake()
    destination = build_corpus_destination(intake, repo_root=tmp_path)
    stub = build_manifest_stub(intake, destination)
    meta = build_golden_meta(intake, {"layout_fingerprint": "abc123"})

    assert destination.slug == "acme_dec_page"
    assert destination.pdf_path == (
        tmp_path / "tests" / "data" / "progressive" / "declarations_page" / "acme_dec_page.pdf"
    )
    assert stub["pdf_path"] == "tests/data/progressive/declarations_page/acme_dec_page.pdf"
    assert stub["golden_path"] == "tests/data/progressive/declarations_page/acme_dec_page.json"
    assert stub["id"] == "progressive-acme_dec_page"
    assert stub["tier"] == "sanitized"
    assert stub["scanned"] is False
    assert meta["carrier"] == stub["carrier"] == intake.carrier
    assert meta["document_type"] == stub["document_type"]
    assert meta["policy_type"] == stub["policy_type"]
    assert meta["compare_mode"] == stub["compare_mode"]
    assert meta["layout_fingerprint"] == "abc123"
    assert meta["state"] == "MA"
    assert meta["covers_variants"] == ["single vehicle", "cargo included"]


def test_extracted_payload_strips_meta_and_expected_adds_golden_meta():
    extracted = build_extracted_payload(
        {"policy": {"insured_name": "A"}, "_meta": {"carrier": "wrong"}}
    )
    assert "_meta" not in extracted
    expected = build_expected_payload(
        _intake(),
        extracted={"policy": {"insured_name": "A"}, "variant_fingerprint": "fp"},
        edited={"policy": {"insured_name": "B"}},
    )
    assert expected["policy"]["insured_name"] == "B"
    assert expected["_meta"]["carrier"] == "progressive"
    assert expected["_meta"]["layout_fingerprint"] == "fp"


def test_collision_uses_suffix_and_does_not_overwrite(tmp_path):
    intake = _intake()
    first = write_corpus_case(
        intake,
        pdf_bytes=b"%PDF-first",
        extracted={"policy": {"insured_name": "Original"}},
        repo_root=tmp_path,
    )
    second = write_corpus_case(
        intake,
        pdf_bytes=b"%PDF-second",
        extracted={"policy": {"insured_name": "Original"}},
        edited={"policy": {"insured_name": "Corrected"}},
        repo_root=tmp_path,
    )

    assert first.slug == "acme_dec_page"
    assert second.slug == "acme_dec_page_2"
    assert first.pdf_path.read_bytes() == b"%PDF-first"
    assert second.pdf_path.read_bytes() == b"%PDF-second"
    golden = json.loads(second.golden_path.read_text(encoding="utf-8"))
    extracted = json.loads(second.extracted_path.read_text(encoding="utf-8"))
    stub = json.loads(second.manifest_stub_path.read_text(encoding="utf-8"))
    assert extracted["policy"]["insured_name"] == "Original"
    assert golden["policy"]["insured_name"] == "Corrected"
    assert golden["_meta"]["document_type"] == "declarations_page"
    assert stub["golden_path"].endswith("acme_dec_page_2.json")


def test_a_pdf_already_in_the_corpus_without_a_golden_keeps_its_name(tmp_path):
    intake = _intake()
    directory = tmp_path / SANITIZED_DATA_DIR / "progressive" / "declarations_page"
    directory.mkdir(parents=True)
    (directory / "acme_dec_page.pdf").write_bytes(b"%PDF-imported")
    (directory / "acme_dec_page.case.json").write_text("{}", encoding="utf-8")

    saved = write_corpus_case(
        intake,
        pdf_bytes=b"%PDF-imported",
        extracted={"policy": {"insured_name": "Original"}},
        edited={"policy": {"insured_name": "Corrected"}},
        repo_root=tmp_path,
    )

    assert saved.slug == "acme_dec_page"
    assert not (directory / "acme_dec_page_2.pdf").exists()
    assert json.loads(saved.golden_path.read_text(encoding="utf-8"))["policy"] == {
        "insured_name": "Corrected"
    }
    # Files that are not the fixture's own stay untouched.
    assert (directory / "acme_dec_page.case.json").read_text(encoding="utf-8") == "{}"

    # A different PDF, or one that already has a golden, still gets its own name.
    other = write_corpus_case(
        intake, pdf_bytes=b"%PDF-other", extracted={"policy": {}}, repo_root=tmp_path
    )
    again = write_corpus_case(
        intake, pdf_bytes=b"%PDF-imported", extracted={"policy": {}}, repo_root=tmp_path
    )
    assert other.slug == "acme_dec_page_2"
    assert again.slug == "acme_dec_page_3"


def test_replace_overwrites_existing_slug(tmp_path):
    intake = _intake()
    write_corpus_case(
        intake,
        pdf_bytes=b"%PDF-old",
        extracted={"policy": {"insured_name": "Old"}},
        repo_root=tmp_path,
    )
    replaced = write_corpus_case(
        intake,
        pdf_bytes=b"%PDF-new",
        extracted={"policy": {"insured_name": "New"}},
        repo_root=tmp_path,
        replace=True,
    )
    assert replaced.slug == "acme_dec_page"
    assert replaced.pdf_path.read_bytes() == b"%PDF-new"


def test_replace_uses_exact_suffixed_slug_without_touching_first_fixture(tmp_path):
    intake = _intake()
    first = write_corpus_case(
        intake,
        pdf_bytes=b"%PDF-first",
        extracted={"policy": {"insured_name": "First"}},
        repo_root=tmp_path,
    )
    second = write_corpus_case(
        intake,
        pdf_bytes=b"%PDF-second",
        extracted={"policy": {"insured_name": "Second"}},
        repo_root=tmp_path,
    )

    replaced = write_corpus_case(
        intake,
        pdf_bytes=b"%PDF-second-replaced",
        extracted={"policy": {"insured_name": "Updated second"}},
        repo_root=tmp_path,
        replace=True,
        exact_slug=second.slug,
    )

    assert replaced.slug == "acme_dec_page_2"
    assert first.pdf_path.read_bytes() == b"%PDF-first"
    assert second.pdf_path.read_bytes() == b"%PDF-second-replaced"


def test_legacy_summary_slug_is_derived_only_from_matching_safe_paths():
    intake = _intake(tier="private")
    summary = {
        "corpus_pdf_path": "progressive/declarations_page/acme_dec_page_2.pdf",
        "corpus_golden_path": "progressive/declarations_page/acme_dec_page_2.json",
    }
    assert corpus_slug_from_summary(summary, intake) == "acme_dec_page_2"

    summary["corpus_golden_path"] = "progressive/declarations_page/acme_dec_page.json"
    with pytest.raises(ApplicationValidationError, match="cannot be verified"):
        corpus_slug_from_summary(summary, intake)


def test_json_validation_finishes_before_existing_files_are_changed(tmp_path):
    intake = _intake()
    existing = write_corpus_case(
        intake,
        pdf_bytes=b"%PDF-before",
        extracted={"policy": {"insured_name": "Before"}},
        repo_root=tmp_path,
    )

    with pytest.raises(ValueError):
        write_corpus_case(
            intake,
            pdf_bytes=b"%PDF-after",
            extracted={"invalid": float("nan")},
            repo_root=tmp_path,
            replace=True,
            exact_slug=existing.slug,
        )

    assert existing.pdf_path.read_bytes() == b"%PDF-before"


def test_write_does_not_touch_accuracy_manifest(tmp_path):
    manifest = tmp_path / "tests" / "accuracy_manifest.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text('{"fixtures": []}', encoding="utf-8")
    write_corpus_case(
        _intake(),
        pdf_bytes=b"%PDF-1",
        extracted={"policy": {}},
        repo_root=tmp_path,
    )
    assert json.loads(manifest.read_text(encoding="utf-8")) == {"fixtures": []}


def _form(**overrides):
    form = {
        "policy_number": " DEMO-1 ",
        "effective_date": "2026-01-01",
        "section_policy": "listed",
        "section_vehicles": "listed",
        "vehicles.0.vin": "1" * 17,
        "vehicles.0.make": "Demo",
        "vehicles.1.vin": "2" * 17,
        "section_coverages": "listed",
        "coverages.0.coverage_code": "COLL",
        "coverages.0.vehicle_vin": "2" * 17,
        "coverages.0.deductible": "$1,000",
        "expected_disposition": "REVIEW",
    }
    form.update(overrides)
    return list(form.items())


def test_a_label_holds_only_what_the_form_says():
    golden = label_from_form(_form())

    assert golden["_meta"] == {
        "schema_version": 2,
        "sections": {"policy": "listed", "vehicles": "listed", "coverages": "listed"},
        "expected_disposition": "REVIEW",
    }
    assert golden["policy"]["policy_number"] == "DEMO-1"
    assert golden["policy"]["carrier_name"] == ""
    assert golden["vehicles"] == [
        {"vin": "1" * 17, "year": None, "make": "Demo", "model": None},
        {"vin": "2" * 17, "year": None, "make": None, "model": None},
    ]
    assert golden["coverages"] == [
        {"coverage_code": "COLL", "vehicle_vin": "2" * 17, "limits": {}, "deductible": 1000}
    ]


def test_a_label_records_a_document_that_names_no_vehicle_or_deductible():
    golden = label_from_form(
        _form(
            **{
                "coverages.0.vehicle_vin": "",
                "coverages.1.coverage_code": "COLL",
                "coverages.1.deductible": "500",
                "coverages.2.coverage_code": "COMP",
            }
        )
    )

    assert [
        (row["coverage_code"], row["vehicle_vin"], row["deductible"]) for row in golden["coverages"]
    ] == [("COLL", None, 1000), ("COLL", None, 500), ("COMP", None, None)]


def test_a_label_refuses_a_vehicle_that_is_not_on_the_form():
    with pytest.raises(ApplicationValidationError) as exc_info:
        label_from_form(_form(**{"coverages.0.vehicle_vin": "3" * 17}))

    assert [error.field for error in exc_info.value.field_errors] == ["coverages.1.vehicle_vin"]


def test_an_unfinished_label_can_be_compared_but_leaves_unchecked_sections_out():
    golden = label_from_form(_form(section_vehicles="", expected_disposition=""), complete=False)

    assert golden["_meta"]["sections"] == {"policy": "listed", "coverages": "listed"}


def test_a_labelled_golden_keeps_its_meta_and_the_digest_of_its_own_pdf(tmp_path):
    label = label_from_form(_form())
    label["_meta"]["source_sha256"] = "digest of another file"

    saved = write_corpus_case(
        _intake(),
        pdf_bytes=b"%PDF-deidentified",
        extracted={"policy": {"insured_name": "Pipeline"}, "layout_fingerprint": "fp"},
        edited=label,
        repo_root=tmp_path,
    )

    golden = json.loads(saved.golden_path.read_text(encoding="utf-8"))
    assert golden["_meta"]["sections"] == label["_meta"]["sections"]
    assert golden["_meta"]["carrier"] == "progressive"
    assert golden["_meta"]["source_sha256"] == hashlib.sha256(b"%PDF-deidentified").hexdigest()
    assert "layout_fingerprint" not in golden["_meta"]
    assert "insured_name" in golden["policy"] and "Pipeline" not in json.dumps(golden)
