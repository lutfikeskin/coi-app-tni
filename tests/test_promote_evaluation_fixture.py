from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path

import pytest
from pypdf import PdfWriter

from scripts.promote_evaluation_fixture import PromotionError, promote_bundle


def _pdf() -> bytes:
    output = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.write(output)
    return output.getvalue()


def _bundle(tmp_path: Path, **metadata_overrides) -> Path:
    bundle = tmp_path / "reviewed-bundle"
    bundle.mkdir()
    metadata = {
        "schema_version": "sanitized-bundle/v1",
        "deidentified": True,
        "slug": "reviewed_fixture",
        "policy_type": "commercial_auto",
        "document_type": "declarations_page",
        "carrier": "progressive",
        "scanned": False,
        "compare_mode": "structured",
    }
    metadata.update(metadata_overrides)
    (bundle / "metadata.json").write_text(json.dumps(metadata), encoding="utf-8")
    (bundle / "fixture.pdf").write_bytes(_pdf())
    (bundle / "extracted.json").write_text(
        json.dumps({"policy": {"insured_name": "Example Company"}}), encoding="utf-8"
    )
    (bundle / "expected.json").write_text(
        json.dumps({"policy": {"insured_name": "Reviewed Company"}}), encoding="utf-8"
    )
    return bundle


def _promote(bundle: Path, repo_root: Path, **overrides):
    values = {
        "bundle_path": str(bundle.resolve()),
        "reviewer": "reviewer-123",
        "confirm_deidentified": True,
        "replace": False,
        "apply": False,
        "repo_root": repo_root,
    }
    values.update(overrides)
    return promote_bundle(**values)


def test_promotion_defaults_to_dry_run_and_writes_nothing(tmp_path):
    bundle = _bundle(tmp_path)
    repo_root = tmp_path / "target-repo"

    result = _promote(bundle, repo_root)

    assert result["mode"] == "dry-run"
    assert result["targets"]["pdf"].endswith("reviewed_fixture.pdf")
    assert not repo_root.exists()


def test_apply_writes_fixture_and_content_free_privacy_receipt(tmp_path):
    bundle = _bundle(tmp_path)
    repo_root = tmp_path / "target-repo"
    manifest = repo_root / "tests" / "accuracy_manifest.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text('{"fixtures": []}', encoding="utf-8")

    result = _promote(bundle, repo_root, apply=True)

    target_dir = repo_root / "tests" / "data" / "progressive" / "declarations_page"
    receipt = json.loads(
        (target_dir / "reviewed_fixture.privacy-receipt.json").read_text(encoding="utf-8")
    )
    assert result["mode"] == "apply"
    assert (target_dir / "reviewed_fixture.pdf").is_file()
    assert (target_dir / "reviewed_fixture.extracted.json").is_file()
    assert receipt["reviewer"] == "reviewer-123"
    assert set(receipt) == {"schema_version", "reviewer", "reviewed_at", "targets", "hashes"}
    assert "Example Company" not in json.dumps(receipt)
    assert json.loads(manifest.read_text(encoding="utf-8")) == {"fixtures": []}


def test_promotion_requires_both_attestations(tmp_path):
    repo_root = tmp_path / "target-repo"
    bundle = _bundle(tmp_path)
    with pytest.raises(PromotionError, match="confirm-deidentified"):
        _promote(bundle, repo_root, confirm_deidentified=False)

    unconfirmed = tmp_path / "unconfirmed"
    bundle.rename(unconfirmed)
    metadata_path = unconfirmed / "metadata.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    metadata["deidentified"] = False
    metadata_path.write_text(json.dumps(metadata), encoding="utf-8")
    with pytest.raises(PromotionError, match="deidentified=true"):
        _promote(unconfirmed, repo_root)


def test_promotion_rejects_symlink_before_writing(tmp_path, monkeypatch):
    repo_root = tmp_path / "target-repo"
    bundle = _bundle(tmp_path)
    extracted = bundle / "extracted.json"
    # Test our rejection policy, not the OS permission to create a symlink.
    original_is_symlink = Path.is_symlink
    monkeypatch.setattr(
        Path,
        "is_symlink",
        lambda path: path == extracted or original_is_symlink(path),
    )
    with pytest.raises(PromotionError, match="symlink"):
        _promote(bundle, repo_root, apply=True)
    assert not repo_root.exists()


def test_promotion_rejects_malformed_and_provider_response(tmp_path):
    repo_root = tmp_path / "target-repo"
    bundle = _bundle(tmp_path)
    extracted = bundle / "extracted.json"
    extracted.write_text("not-json", encoding="utf-8")
    with pytest.raises(PromotionError, match="valid JSON"):
        _promote(bundle, repo_root)

    extracted.write_text('{"value": NaN}', encoding="utf-8")
    with pytest.raises(PromotionError, match="valid JSON"):
        _promote(bundle, repo_root)

    extracted.write_text(json.dumps({"raw_provider_response": "secret"}), encoding="utf-8")
    with pytest.raises(PromotionError, match="forbidden field"):
        _promote(bundle, repo_root)

    (bundle / "extracted.json").write_text("{}", encoding="utf-8")
    (bundle / "fixture.pdf").write_bytes(b"not-a-pdf")
    with pytest.raises(PromotionError, match="not a PDF"):
        _promote(bundle, repo_root)


def test_replace_requires_complete_exact_target(tmp_path):
    bundle = _bundle(tmp_path)
    repo_root = tmp_path / "target-repo"
    target_dir = repo_root / "tests" / "data" / "progressive" / "declarations_page"
    target_dir.mkdir(parents=True)
    (target_dir / "reviewed_fixture.pdf").write_bytes(_pdf())

    with pytest.raises(PromotionError, match="complete existing fixture"):
        _promote(bundle, repo_root, replace=True, apply=True)


def test_promotion_rejects_relative_and_repository_source_paths(tmp_path):
    bundle = _bundle(tmp_path)
    with pytest.raises(PromotionError, match="absolute path"):
        promote_bundle(
            bundle_path="reviewed-bundle",
            reviewer="reviewer-123",
            confirm_deidentified=True,
            replace=False,
            apply=False,
            repo_root=tmp_path / "repo",
        )

    repository_bundle = Path(__file__).resolve().parents[1] / ".promotion-test-bundle"
    repository_bundle.mkdir(exist_ok=True)
    try:
        with pytest.raises(PromotionError, match="outside the repository"):
            _promote(repository_bundle, tmp_path / "repo")
    finally:
        repository_bundle.rmdir()
