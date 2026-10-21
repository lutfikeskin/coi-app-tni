"""Idempotent, provider-free intake into the existing private filesystem corpus.

Collection manifests describe membership, not extraction truth. Originals use
the existing carrier/document bucket layout; drafts never occupy golden paths.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
from pathlib import Path
from typing import Any

import pymupdf

from core.application.evaluation_corpus import (
    CorpusIntake,
    _stage_file,
    _validated_json_bytes,
    build_corpus_destination,
    private_corpus_root,
    validate_corpus_slug,
)


def digest_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def private_path(root: Path, reference: str) -> Path:
    path = root / reference
    if Path(reference).is_absolute() or not path.resolve().is_relative_to(root.resolve()):
        raise ValueError("Corpus reference escapes the private root")
    return path


def write_private_json(path: Path, payload: dict, *, replace: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    staged = _stage_file(path.parent, _validated_json_bytes(payload))
    try:
        if replace:
            os.replace(staged, path)
        else:
            # Atomic create, never replace reviewed work (including on retry).
            os.link(staged, path)
    finally:
        staged.unlink(missing_ok=True)


def inspect_pdf(path: Path) -> dict[str, Any]:
    """Basic inventory only; observations are suggestions, never route overrides."""
    result: dict[str, Any] = {
        "page_count": None,
        "pdf_kind": "unknown",
        "product_type": "unknown",
        "document_type": "unknown",
        "carrier_family": "unknown",
        "form_family": "unknown",
        "inventory_status": "unreadable",
        "classification_status": "automatically_suggested",
    }
    if path.suffix.lower() != ".pdf":
        result["inventory_status"] = "unsupported"
        return result
    try:
        with pymupdf.open(path) as doc:
            result["page_count"] = doc.page_count
            if doc.needs_pass:
                result["inventory_status"] = "encrypted"
                return result
            native = scanned = 0
            texts = []
            for page in doc:
                text = page.get_text()
                texts.append(text.lower())
                if len(text.strip()) >= 25:
                    native += 1
                elif page.get_images() or page.get_drawings():
                    scanned += 1
            result["pdf_kind"] = (
                "mixed"
                if native and scanned
                else "scanned"
                if scanned
                else "native"
                if native
                else "unknown"
            )
            result["native_text_pages"] = native
            result["scanned_pages"] = scanned
            result["inventory_status"] = "readable" if doc.page_count else "unreadable"
            text = "\n".join(texts)
            first = texts[0] if texts else ""
            for needle, kind in (
                ("certificate of liability insurance", "certificate_of_insurance"),
                ("memorandum of insurance", "memorandum"),
                ("quotation", "quote"),
                ("quote", "quote"),
                ("application", "application"),
                ("renewal declarations", "renewal_declarations"),
                ("declarations", "declarations_page"),
                ("endorsement", "endorsement"),
            ):
                if needle in first:
                    result["document_type"] = kind
                    break
            if any(
                phrase in text for phrase in ("personal auto", "personal automobile", "family auto")
            ):
                result["product_type"] = "personal_auto"
            elif any(
                phrase in text
                for phrase in (
                    "commercial auto",
                    "business auto",
                    "motor truck",
                    "non-trucking",
                    "nontrucking",
                )
            ):
                result["product_type"] = "commercial_auto"
            families = [
                name
                for name in (
                    "progressive",
                    "geico",
                    "allstate",
                    "liberty mutual",
                    "state farm",
                    "berkshire hathaway",
                    "canal",
                    "root",
                )
                if name in text
            ]
            result["carrier_family"] = families if families else "unknown"
            result["form_family"] = "acord" if "acord" in text else "unknown"
    except Exception as exc:
        result["inventory_error"] = type(exc).__name__
    return result


def import_collection(source: Path, collection: str, *, env=None) -> dict:
    root = private_corpus_root(env=env).resolve()
    collection = validate_corpus_slug(collection)
    if not source.is_dir():
        raise ValueError("Collection source must be an existing directory")
    if source.resolve().is_relative_to(root) or root.is_relative_to(source.resolve()):
        raise ValueError("Source and private destination must not contain one another")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (root / ".collection-intake.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return _import_locked(source, root, collection)


def _import_locked(source: Path, root: Path, collection: str) -> dict:
    manifest_path = private_path(root, f"_collections/{collection}/manifest.json")
    existing = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    originals: dict[str, Path] = {}
    # Existing legacy originals are reused without changing goldens or split.
    for path in sorted(
        p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in {".pdf", ".original"}
    ):
        if "_collections" in path.relative_to(root).parts or path.name.endswith(".protected.pdf"):
            continue
        if not path.resolve().is_relative_to(root):
            raise ValueError("Corpus contains an external PDF symlink")
        originals.setdefault(digest_file(path), path)
    previous = {row["document_sha256"]: row for row in existing.get("cases", [])}
    inputs = []
    cases = {}
    counts = {"inputs": 0, "imported": 0, "duplicates": 0, "blocked": 0}
    ignored = []
    for path in sorted(source.rglob("*")):
        if not path.is_file():
            continue
        if any(part.startswith(".") for part in path.relative_to(source).parts):
            ignored.append(str(path.relative_to(source)))
            continue
        counts["inputs"] += 1
        sha = digest_file(path)
        case_id = f"case_{sha[:20]}"
        duplicate = sha in originals or sha in cases
        original = originals.get(sha)
        row = previous.get(sha)
        if row is None and sha not in cases:
            observed = inspect_pdf(path)
            if original is None:
                intake = CorpusIntake(
                    policy_type=observed["product_type"],
                    document_type=observed["document_type"],
                    carrier="default",
                    tier="private",
                    scanned=observed["pdf_kind"] != "native",
                    compare_mode="structured",
                    source_filename=f"{case_id}.pdf",
                )
                destination = build_corpus_destination(
                    intake, env={"EXTRACTION_PRIVATE_ACCURACY_ROOT": str(root)}, exact_slug=case_id
                )
                original = (
                    destination.pdf_path
                    if path.suffix.lower() == ".pdf"
                    else destination.pdf_path.with_suffix(".original")
                )
                original.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                staged = _stage_file(original.parent, path.read_bytes())
                try:
                    os.link(staged, original)
                finally:
                    staged.unlink(missing_ok=True)
            if digest_file(original) != sha:
                raise ValueError("Original hash verification failed")
            ref = str(original.relative_to(root))
            prefix = original.with_suffix("")
            metadata_path = Path(str(prefix) + ".case.json")
            pii_path = Path(str(prefix) + ".pii.json")
            draft_path = Path(str(prefix) + ".draft.json")
            # One conservative lineage group prevents unreviewed related
            # exports/renewals/templates being split into separate cohorts.
            metadata = {
                "artifact_type": "corpus_case",
                "case_id": case_id,
                "document_sha256": sha,
                "original_pdf_reference": ref,
                **observed,
                "source_group": f"collection_{collection}",
                "source_group_status": "conservative_collection_pending_review",
                "usage_role": "development_regression",
                "source_kind": "real_private",
                "pii_annotation_reference": str(pii_path.relative_to(root)),
                "pii_review_status": "pending",
                "extraction_draft_reference": str(draft_path.relative_to(root)),
                "extraction_review_status": "pending",
                "existing_golden_preserved": original.with_suffix(".json").exists(),
                "permitted_uses": ["local_inspection", "local_protection_evaluation", "annotation"],
                "provider_evaluation_authorized": False,
                "training_authorized": False,
            }
            sidecars = (
                (metadata_path, metadata),
                (
                    pii_path,
                    {
                        "artifact_type": "pii_annotations",
                        "case_id": case_id,
                        "document_sha256": sha,
                        "review_status": "pending",
                        "checked_pages": [],
                        "occurrences": [],
                        "unreviewed_pages": list(range(1, (observed["page_count"] or 0) + 1)),
                    },
                ),
                (
                    draft_path,
                    {
                        "artifact_type": "extraction_draft",
                        "case_id": case_id,
                        "document_sha256": sha,
                        "review_status": "pending",
                        "payload": None,
                        "schema_reference": "modules/extraction/schemas.py",
                        "pending_review": [
                            "Source-backed schema answers and entity relationships have not been reviewed."
                        ],
                    },
                ),
            )
            for target, payload in sidecars:
                private_path(root, str(target.relative_to(root)))
                if not target.exists():
                    write_private_json(target, payload)
            row = {
                "case_id": case_id,
                "document_sha256": sha,
                "original_pdf_reference": ref,
                "metadata_reference": str(metadata_path.relative_to(root)),
                "inventory_status": observed["inventory_status"],
            }
        if sha in cases:
            row = cases[sha]
        assert row is not None
        original = private_path(root, row["original_pdf_reference"])
        if digest_file(original) != sha:
            raise ValueError("Stored original no longer matches collection hash")
        cases[sha] = row
        originals[sha] = original
        status = (
            "duplicate"
            if duplicate
            else "imported"
            if row["inventory_status"] == "readable"
            else "blocked"
        )
        counts["duplicates" if status == "duplicate" else status] += 1
        inputs.append(
            {
                "source_filename": str(path.relative_to(source)),
                "case_id": case_id,
                "document_sha256": sha,
                "status": status,
            }
        )
    # A changed source folder cannot silently delete earlier membership.
    for sha, row in previous.items():
        cases.setdefault(sha, row)
    manifest = {
        "artifact_type": "private_collection",
        "schema_version": 1,
        "collection": collection,
        "source_directory": str(source.resolve()),
        "usage_role": "development_regression",
        "inputs": inputs,
        "cases": sorted(cases.values(), key=lambda row: row["case_id"]),
        "ignored_system_files": ignored,
        "last_import_counts": counts,
    }
    write_private_json(manifest_path, manifest, replace=True)
    return {
        **counts,
        "unique_cases": len({row["document_sha256"] for row in inputs}),
        "original_hashes_verified": len(cases),
        "unsupported_or_unreadable_unique": sum(
            row["inventory_status"] != "readable" for row in cases.values()
        ),
    }
