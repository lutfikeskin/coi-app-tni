from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
import pymupdf

from core.application.errors import ApplicationValidationError, StaleVersionError
from core.application.evaluation_collection import import_collection, write_private_json
from core.application.evaluation_collection_review import (
    load_case,
    save_extraction_review,
    save_pii_review,
)
from core.application.evaluation_corpus import (
    iter_private_fixtures,
    validate_corpus_intake,
)
from modules.extraction.identifier_detection import KINDS


def _pdf_bytes(page_count: int = 1) -> bytes:
    document = pymupdf.open()
    try:
        for page_number in range(1, page_count + 1):
            page = document.new_page()
            page.insert_text(
                (72, 72),
                f"synthetic declarations page {page_number} commercial auto",
            )
        return document.tobytes()
    finally:
        document.close()


def _intake():
    return validate_corpus_intake(
        policy_type="commercial_auto",
        document_type="declarations_page",
        carrier="synthetic_carrier",
        tier="private",
        scanned=False,
        compare_mode="structured",
        source_filename="synthetic.pdf",
    )


def _import_case(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, page_count: int = 1):
    source = tmp_path / "source"
    root = tmp_path / "private"
    source.mkdir()
    (source / "synthetic.pdf").write_bytes(_pdf_bytes(page_count))
    import_collection(
        source,
        "review_batch",
        env={"EXTRACTION_PRIVATE_ACCURACY_ROOT": str(root)},
    )
    monkeypatch.setenv("EXTRACTION_PRIVATE_ACCURACY_ROOT", str(root))
    manifest = json.loads(
        (root / "_collections" / "review_batch" / "manifest.json").read_text(
            encoding="utf-8"
        )
    )
    case_id = manifest["cases"][0]["case_id"]
    return root, load_case("review_batch", case_id)


def _review_page(
    case: dict,
    *,
    page: int,
    expected_version: str,
    edits: dict | None = None,
    complete: bool = True,
    categories: list[str] | None = None,
):
    save_pii_review(
        "review_batch",
        case["entry"]["case_id"],
        expected_version=expected_version,
        page=page,
        categories=list(KINDS) if categories is None else categories,
        complete=complete,
        verdict="pass",
        notes="",
        edits={} if edits is None else edits,
        new_kind="",
        new_value="",
        new_location="",
        verify_new=False,
        reviewer="synthetic-reviewer",
    )


def test_partial_pii_page_review_stays_in_progress_and_stale_version_is_rejected(
    tmp_path, monkeypatch
):
    _root, case = _import_case(tmp_path, monkeypatch)

    _review_page(
        case,
        page=1,
        expected_version=case["version"],
        categories=[KINDS[0]],
    )
    reviewed = load_case("review_batch", case["entry"]["case_id"])
    assert reviewed["pii"]["review_status"] == "human_review_in_progress"
    assert reviewed["metadata"]["pii_review_status"] == "human_review_in_progress"

    with pytest.raises(StaleVersionError):
        _review_page(
            reviewed,
            page=1,
            expected_version="stale-version",
        )


def test_complete_pii_reviews_and_rejected_labels_become_human_verified(
    tmp_path, monkeypatch
):
    _root, case = _import_case(tmp_path, monkeypatch, page_count=2)
    occurrences = [
        {
            "kind": KINDS[0],
            "value": "SYNTHETIC-POLICY-ID",
            "page": 1,
            "source": "synthetic",
            "label_status": "pending",
        },
        {
            "kind": KINDS[1],
            "value": "SYNTHETIC-VIN-ID",
            "page": 2,
            "source": "synthetic",
            "label_status": "pending",
        },
    ]
    pii = case["pii"]
    pii["occurrences"] = occurrences
    write_private_json(case["pii_path"], pii, replace=True)
    case = load_case("review_batch", case["entry"]["case_id"])

    _review_page(
        case,
        page=1,
        expected_version=case["version"],
        edits={0: ("reject", "SYNTHETIC-POLICY-ID")},
    )
    after_page_one = load_case("review_batch", case["entry"]["case_id"])
    assert after_page_one["pii"]["review_status"] == "human_review_in_progress"

    _review_page(
        after_page_one,
        page=2,
        expected_version=after_page_one["version"],
        edits={1: ("verify", "SYNTHETIC-VIN-ID")},
    )
    reviewed = load_case("review_batch", case["entry"]["case_id"])
    assert reviewed["pii"]["review_status"] == "human_verified"
    assert reviewed["metadata"]["pii_review_status"] == "human_verified"
    assert [item["label_status"] for item in reviewed["pii"]["occurrences"]] == [
        "rejected",
        "human_verified",
    ]


def test_extraction_draft_preserves_existing_golden_and_new_draft_is_not_scored(
    tmp_path, monkeypatch
):
    source = tmp_path / "source"
    root = tmp_path / "private"
    source.mkdir()
    legacy_bytes = _pdf_bytes()
    new_bytes = _pdf_bytes(page_count=2)
    legacy_pdf = root / "legacy.synthetic.pdf"
    legacy_golden = root / "legacy.synthetic.json"
    root.mkdir()
    legacy_pdf.write_bytes(legacy_bytes)
    legacy_golden_bytes = b'{"_meta":{"extraction_review_status":"human_verified"},"synthetic":true}\n'
    legacy_golden.write_bytes(legacy_golden_bytes)
    (source / "legacy-copy.pdf").write_bytes(legacy_bytes)
    (source / "new.pdf").write_bytes(new_bytes)

    import_collection(
        source,
        "review_batch",
        env={"EXTRACTION_PRIVATE_ACCURACY_ROOT": str(root)},
    )
    monkeypatch.setenv("EXTRACTION_PRIVATE_ACCURACY_ROOT", str(root))
    manifest = json.loads(
        (root / "_collections" / "review_batch" / "manifest.json").read_text(
            encoding="utf-8"
        )
    )
    legacy_sha = hashlib.sha256(legacy_bytes).hexdigest()
    cases = {row["document_sha256"]: load_case("review_batch", row["case_id"]) for row in manifest["cases"]}
    legacy_case = cases[legacy_sha]
    new_case = cases[hashlib.sha256(new_bytes).hexdigest()]
    intake = _intake()

    original_before = legacy_case["original"].read_bytes()
    golden_before = legacy_case["golden_path"].read_bytes()
    save_extraction_review(
        "review_batch",
        legacy_case["entry"]["case_id"],
        expected_version=legacy_case["version"],
        job_uuid="00000000-0000-0000-0000-000000000001",
        document_sha256=legacy_case["entry"]["document_sha256"],
        intake=intake,
        extracted={"policy": {"number": "SYNTHETIC-EXTRACTED"}},
        expected={"policy": {"number": "SYNTHETIC-EXPECTED"}},
        approve=False,
        replace_reviewed=False,
        reviewer="synthetic-reviewer",
    )
    assert legacy_case["original"].read_bytes() == original_before
    assert legacy_case["golden_path"].read_bytes() == golden_before

    save_extraction_review(
        "review_batch",
        new_case["entry"]["case_id"],
        expected_version=new_case["version"],
        job_uuid="00000000-0000-0000-0000-000000000002",
        document_sha256=new_case["entry"]["document_sha256"],
        intake=intake,
        extracted={"policy": {"number": "SYNTHETIC-EXTRACTED"}},
        expected={"policy": {"number": "SYNTHETIC-EXPECTED"}},
        approve=False,
        replace_reviewed=False,
        reviewer="synthetic-reviewer",
    )
    new_after = load_case("review_batch", new_case["entry"]["case_id"])
    assert new_after["draft"]["review_status"] == "pending"
    assert new_after["golden"] is None
    assert all(pdf != new_after["original"] for pdf, _golden in iter_private_fixtures(root))


def test_approval_creates_development_fixture_but_not_heldout_fixture(
    tmp_path, monkeypatch
):
    root, case = _import_case(tmp_path, monkeypatch)
    save_extraction_review(
        "review_batch",
        case["entry"]["case_id"],
        expected_version=case["version"],
        job_uuid="00000000-0000-0000-0000-000000000003",
        document_sha256=case["entry"]["document_sha256"],
        intake=_intake(),
        extracted={"policy": {"number": "SYNTHETIC-EXTRACTED"}},
        expected={"policy": {"number": "SYNTHETIC-EXPECTED"}},
        approve=True,
        replace_reviewed=False,
        reviewer="synthetic-reviewer",
    )

    approved = load_case("review_batch", case["entry"]["case_id"])
    assert approved["metadata"]["extraction_review_status"] == "human_verified"
    assert approved["golden"]["_meta"]["extraction_review_status"] == "human_verified"
    assert (approved["original"], approved["golden_path"]) in list(
        iter_private_fixtures(root)
    )
    assert (approved["original"], approved["golden_path"]) not in list(
        iter_private_fixtures(root, heldout_only=True)
    )
    assert (approved["original"], approved["golden_path"]) not in list(
        iter_private_fixtures(root, require_provider_authorization=True)
    )


def test_existing_golden_requires_replace_reviewed_and_wrong_job_sha_is_rejected(
    tmp_path, monkeypatch
):
    source = tmp_path / "source"
    root = tmp_path / "private"
    source.mkdir()
    content = _pdf_bytes()
    root.mkdir()
    (root / "legacy.synthetic.pdf").write_bytes(content)
    (root / "legacy.synthetic.json").write_bytes(
        b'{"_meta":{"extraction_review_status":"human_verified"},"original":true}\n'
    )
    (source / "legacy-copy.pdf").write_bytes(content)
    import_collection(
        source,
        "review_batch",
        env={"EXTRACTION_PRIVATE_ACCURACY_ROOT": str(root)},
    )
    monkeypatch.setenv("EXTRACTION_PRIVATE_ACCURACY_ROOT", str(root))
    manifest = json.loads(
        (root / "_collections" / "review_batch" / "manifest.json").read_text(
            encoding="utf-8"
        )
    )
    case = load_case("review_batch", manifest["cases"][0]["case_id"])
    golden_before = case["golden_path"].read_bytes()

    with pytest.raises(ApplicationValidationError, match="existing reference"):
        save_extraction_review(
            "review_batch",
            case["entry"]["case_id"],
            expected_version=case["version"],
            job_uuid="00000000-0000-0000-0000-000000000004",
            document_sha256=case["entry"]["document_sha256"],
            intake=_intake(),
            extracted={"policy": {"number": "SYNTHETIC-EXTRACTED"}},
            expected={"policy": {"number": "SYNTHETIC-EXPECTED"}},
            approve=True,
            replace_reviewed=False,
            reviewer="synthetic-reviewer",
        )
    assert case["golden_path"].read_bytes() == golden_before

    with pytest.raises(ApplicationValidationError, match="does not match"):
        save_extraction_review(
            "review_batch",
            case["entry"]["case_id"],
            expected_version=case["version"],
            job_uuid="00000000-0000-0000-0000-000000000005",
            document_sha256="0" * 64,
            intake=_intake(),
            extracted={"policy": {"number": "SYNTHETIC-EXTRACTED"}},
            expected={"policy": {"number": "SYNTHETIC-EXPECTED"}},
            approve=False,
            replace_reviewed=False,
            reviewer="synthetic-reviewer",
        )

    save_extraction_review(
        "review_batch",
        case["entry"]["case_id"],
        expected_version=case["version"],
        job_uuid="00000000-0000-0000-0000-000000000006",
        document_sha256=case["entry"]["document_sha256"],
        intake=_intake(),
        extracted={"policy": {"number": "SYNTHETIC-EXTRACTED"}},
        expected={"policy": {"number": "SYNTHETIC-EXPECTED"}},
        approve=True,
        replace_reviewed=True,
        reviewer="synthetic-reviewer",
    )
    replaced = load_case("review_batch", case["entry"]["case_id"])
    assert replaced["golden_path"].read_bytes() != golden_before
    assert "usage_role" not in replaced["golden"]["_meta"]
    preserved = (replaced["original"], replaced["golden_path"])
    assert preserved in list(iter_private_fixtures(root, heldout_only=True))
    assert preserved in list(iter_private_fixtures(root, require_provider_authorization=True))
