from __future__ import annotations

import hashlib
import json
from io import BytesIO
from pathlib import Path

import pymupdf
from pypdf import PdfWriter

from core.application.evaluation_collection import digest_file, import_collection
from core.application.evaluation_corpus import iter_private_fixtures


def _pdf_bytes(text: str = "declarations commercial auto progressive") -> bytes:
    document = pymupdf.open()
    try:
        page = document.new_page()
        page.insert_text((72, 72), text)
        return document.tobytes()
    finally:
        document.close()


def _blank_pdf_bytes() -> bytes:
    document = pymupdf.open()
    try:
        document.new_page()
        return document.tobytes()
    finally:
        document.close()


def _encrypted_pdf_bytes() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.encrypt("collection-test-password")
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def _import(source: Path, root: Path, collection: str = "batch") -> dict:
    return import_collection(
        source,
        collection,
        env={"EXTRACTION_PRIVATE_ACCURACY_ROOT": str(root)},
    )


def _manifest(root: Path, collection: str = "batch") -> dict:
    return json.loads(
        (root / "_collections" / collection / "manifest.json").read_text(
            encoding="utf-8"
        )
    )


def _case_artifact_paths(root: Path, row: dict) -> tuple[Path, Path, Path]:
    metadata = root / row["metadata_reference"]
    assert metadata.name.endswith(".case.json")
    stem = metadata.name[: -len(".case.json")]
    return (
        metadata,
        metadata.with_name(f"{stem}.pii.json"),
        metadata.with_name(f"{stem}.draft.json"),
    )


def test_import_collection_deduplicates_identical_inputs_and_preserves_original(
    tmp_path,
):
    source = tmp_path / "source"
    root = tmp_path / "private"
    source.mkdir()
    content = _pdf_bytes()
    (source / "first.pdf").write_bytes(content)
    (source / "second.pdf").write_bytes(content)

    result = _import(source, root)

    assert result["inputs"] == 2
    assert result["imported"] == 1
    assert result["duplicates"] == 1
    assert result["unique_cases"] == 1

    manifest = _manifest(root)
    assert len(manifest["cases"]) == 1
    case = manifest["cases"][0]
    original = root / case["original_pdf_reference"]
    assert original.read_bytes() == content
    assert digest_file(original) == hashlib.sha256(content).hexdigest()
    assert case["document_sha256"] == hashlib.sha256(content).hexdigest()


def test_import_collection_rerun_preserves_existing_annotations_and_draft(
    tmp_path,
):
    source = tmp_path / "source"
    root = tmp_path / "private"
    source.mkdir()
    content = _pdf_bytes()
    (source / "first.pdf").write_bytes(content)
    (source / "second.pdf").write_bytes(content)

    _import(source, root)
    first_manifest = _manifest(root)
    first_case = first_manifest["cases"][0]
    original = root / first_case["original_pdf_reference"]
    original_before = original.read_bytes()
    original_hash_before = digest_file(original)
    metadata, pii, draft = _case_artifact_paths(root, first_case)
    metadata_before = metadata.read_bytes()
    pii_bytes = b'{"review_status":"human_verified","reviewer":"test"}\n'
    draft_bytes = b'{"review_status":"reviewed","payload":{"policy":{}}}\n'
    pii.write_bytes(pii_bytes)
    draft.write_bytes(draft_bytes)

    result = _import(source, root)

    assert result["inputs"] == 2
    assert result["imported"] == 0
    assert result["duplicates"] == 2
    assert result["unique_cases"] == 1
    assert original.read_bytes() == original_before
    assert digest_file(original) == original_hash_before
    assert metadata.read_bytes() == metadata_before
    assert pii.read_bytes() == pii_bytes
    assert draft.read_bytes() == draft_bytes


def test_import_collection_marks_preexisting_legacy_pair_duplicate_and_preserves_golden(
    tmp_path,
):
    source = tmp_path / "source"
    root = tmp_path / "private"
    source.mkdir()
    content = _pdf_bytes()
    legacy_pdf = root / "legacy.policy.pdf"
    legacy_golden = root / "legacy.policy.json"
    root.mkdir()
    legacy_pdf.write_bytes(content)
    golden_bytes = b"{}"
    legacy_golden.write_bytes(golden_bytes)
    (source / "incoming.pdf").write_bytes(content)

    result = _import(source, root)

    assert result["inputs"] == 1
    assert result["imported"] == 0
    assert result["duplicates"] == 1
    assert result["unique_cases"] == 1
    assert legacy_pdf.read_bytes() == content
    assert digest_file(legacy_pdf) == hashlib.sha256(content).hexdigest()
    assert legacy_golden.read_bytes() == golden_bytes

    manifest = _manifest(root)
    case = manifest["cases"][0]
    assert case["original_pdf_reference"] == "legacy.policy.pdf"
    metadata, pii, draft = _case_artifact_paths(root, case)
    assert metadata.name == "legacy.policy.case.json"
    assert pii.name == "legacy.policy.pii.json" and pii.is_file()
    assert draft.name == "legacy.policy.draft.json" and draft.is_file()
    assert json.loads(metadata.read_text(encoding="utf-8"))["existing_golden_preserved"] is True


def test_import_collection_accounts_for_unknown_unsupported_encrypted_and_unreadable_inputs(
    tmp_path,
):
    source = tmp_path / "source"
    root = tmp_path / "private"
    source.mkdir()
    files = {
        "unknown.pdf": _blank_pdf_bytes(),
        "unsupported.txt": b"not a PDF document",
        "encrypted.pdf": _encrypted_pdf_bytes(),
        "unreadable.pdf": b"%PDF-this-is-not-readable",
    }
    for name, content in files.items():
        (source / name).write_bytes(content)

    result = _import(source, root, collection="statuses")

    assert result["inputs"] == 4
    assert result["imported"] == 1
    assert result["duplicates"] == 0
    assert result["blocked"] == 3
    assert result["unique_cases"] == 4
    assert result["unsupported_or_unreadable_unique"] == 3

    manifest = _manifest(root, "statuses")
    cases = {row["document_sha256"]: row for row in manifest["cases"]}
    expected_statuses = {
        hashlib.sha256(files["unknown.pdf"]).hexdigest(): "readable",
        hashlib.sha256(files["unsupported.txt"]).hexdigest(): "unsupported",
        hashlib.sha256(files["encrypted.pdf"]).hexdigest(): "encrypted",
        hashlib.sha256(files["unreadable.pdf"]).hexdigest(): "unreadable",
    }
    assert {row["inventory_status"] for row in cases.values()} == set(
        expected_statuses.values()
    )
    for sha, status in expected_statuses.items():
        case = cases[sha]
        assert case["inventory_status"] == status
        original = root / case["original_pdf_reference"]
        assert original.read_bytes() == next(
            content for content in files.values() if hashlib.sha256(content).hexdigest() == sha
        )
        assert digest_file(original) == sha


def test_iter_private_fixtures_filters_sidecars_and_review_statuses(tmp_path):
    root = tmp_path / "private"
    root.mkdir()
    pdf = _pdf_bytes()

    (root / "legacy.pdf").write_bytes(pdf)
    (root / "legacy.json").write_bytes(b"{}")

    for suffix in ("draft", "pii", "case", "protected"):
        (root / f"excluded.{suffix}.pdf").write_bytes(pdf)
        (root / f"excluded.{suffix}.json").write_text("{}", encoding="utf-8")

    (root / "pending.pdf").write_bytes(pdf)
    (root / "pending.json").write_text(
        json.dumps({"_meta": {"extraction_review_status": "pending"}}),
        encoding="utf-8",
    )

    (root / "development.pdf").write_bytes(pdf)
    (root / "development.json").write_text(
        json.dumps(
            {
                "_meta": {
                    "extraction_review_status": "human_verified",
                    "usage_role": "development_regression",
                }
            }
        ),
        encoding="utf-8",
    )
    (root / "development.case.json").write_text(
        json.dumps(
            {
                "artifact_type": "corpus_case",
                "extraction_review_status": "human_verified",
                "usage_role": "development_regression",
                "existing_golden_preserved": False,
            }
        ),
        encoding="utf-8",
    )

    private = {
        (pdf_path.name, golden_path.name)
        for pdf_path, golden_path in iter_private_fixtures(root)
    }
    heldout = {
        (pdf_path.name, golden_path.name)
        for pdf_path, golden_path in iter_private_fixtures(root, heldout_only=True)
    }

    assert private == {("legacy.pdf", "legacy.json"), ("development.pdf", "development.json")}
    assert heldout == {("legacy.pdf", "legacy.json")}
