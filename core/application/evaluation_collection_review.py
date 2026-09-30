"""Human review of registered private cases using the existing corpus artifacts."""

from __future__ import annotations

import fcntl
import hashlib
import json
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from core.application.errors import (
    ApplicationValidationError,
    ResourceNotFoundError,
    StaleVersionError,
)
from core.application.evaluation_collection import digest_file, private_path, write_private_json
from core.application.evaluation_corpus import (
    CorpusDestination,
    build_expected_payload,
    private_corpus_root,
    validate_corpus_slug,
)
from modules.extraction.identifier_detection import KINDS


def _read(path: Path) -> dict:
    try:
        value = json.loads(path.read_text())
    except (OSError, ValueError):
        value = None
    if not isinstance(value, dict):
        raise ResourceNotFoundError("Private collection artifact is unavailable.")
    return value


def collection_manifest(collection: str) -> tuple[Path, dict]:
    root = private_corpus_root().resolve()
    name = validate_corpus_slug(collection)
    return root, _read(private_path(root, f"_collections/{name}/manifest.json"))


def list_collections() -> list[dict]:
    try:
        root = private_corpus_root().resolve()
    except ApplicationValidationError:
        return []
    rows = []
    for path in sorted((root / "_collections").glob("*/manifest.json")):
        if not path.resolve().is_relative_to(root):
            continue
        manifest = _read(path)
        name = validate_corpus_slug(path.parent.name)
        rows.append(
            {
                "name": name,
                "cases": len(manifest.get("cases", [])),
                "inputs": len(manifest.get("inputs", [])),
            }
        )
    return rows


def collection_cases(collection: str) -> list[dict]:
    root, manifest = collection_manifest(collection)
    rows = []
    for entry in manifest["cases"]:
        meta = _read(private_path(root, entry["metadata_reference"]))
        aliases = [
            x["source_filename"] for x in manifest["inputs"] if x["case_id"] == entry["case_id"]
        ]
        rows.append(
            {
                **meta,
                "filenames": aliases,
                "copies": len(aliases),
                "filename": aliases[0] if aliases else entry["case_id"],
            }
        )
    return rows


def load_case(collection: str, case_id: str) -> dict:
    root, manifest = collection_manifest(collection)
    entry = next((c for c in manifest["cases"] if c["case_id"] == case_id), None)
    if entry is None:
        raise ResourceNotFoundError("Collection case was not found.")
    metadata_path = private_path(root, entry["metadata_reference"])
    meta = _read(metadata_path)
    original = private_path(root, entry["original_pdf_reference"])
    if (
        meta.get("document_sha256") != entry["document_sha256"]
        or digest_file(original) != entry["document_sha256"]
    ):
        raise ApplicationValidationError("The original no longer matches its registered hash.")
    pii_path = private_path(root, meta["pii_annotation_reference"])
    draft_path = private_path(root, meta["extraction_draft_reference"])
    golden_path = private_path(root, str(original.with_suffix(".json").relative_to(root)))
    version = hashlib.sha256()
    for path in (metadata_path, pii_path, draft_path, golden_path):
        version.update(path.read_bytes() if path.exists() else b"absent")
    aliases = [x["source_filename"] for x in manifest["inputs"] if x["case_id"] == case_id]
    return {
        "root": root,
        "collection": collection,
        "entry": entry,
        "metadata": meta,
        "metadata_path": metadata_path,
        "original": original,
        "pii_path": pii_path,
        "draft_path": draft_path,
        "golden_path": golden_path,
        "pii": _read(pii_path),
        "draft": _read(draft_path),
        "golden": _read(golden_path) if golden_path.exists() else None,
        "version": version.hexdigest(),
        "filenames": aliases,
        "filename": aliases[0] if aliases else case_id,
    }


def protection_runs(case: dict) -> list[dict]:
    rows = []
    root = case["root"]
    directory = root / "_collections" / case["collection"] / "runs"
    for path in directory.glob("*/report.json"):
        private_path(root, str(path.relative_to(root)))
        report = _read(path)
        if "totals" not in report:
            continue
        result = next(
            (
                r
                for r in report.get("results", [])
                if r["case_id"] == case["entry"]["case_id"]
                and r["document_sha256"] == case["entry"]["document_sha256"]
            ),
            None,
        )
        if result:
            rows.append(
                {
                    "label": path.parent.name,
                    "created_at": report.get("created_at", ""),
                    "result": result,
                }
            )
    return sorted(rows, key=lambda row: row["created_at"], reverse=True)


@contextmanager
def _edit(collection: str, case_id: str, expected_version: str):
    root, _ = collection_manifest(collection)
    lock_path = private_path(root, ".collection-intake.lock")
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        case = load_case(collection, case_id)
        if not expected_version or case["version"] != expected_version:
            raise StaleVersionError("This case changed. Reload it before saving your review.")
        yield case


def save_pii_review(
    collection: str,
    case_id: str,
    *,
    expected_version: str,
    page: int,
    categories: list[str],
    complete: bool,
    verdict: str,
    notes: str,
    edits: dict,
    new_kind: str,
    new_value: str,
    new_location: str,
    verify_new: bool,
    reviewer: str,
    protection_run: str = "",
) -> None:
    if verdict not in {"pending", "pass", "issues_found"} or not set(categories) <= set(KINDS):
        raise ApplicationValidationError("Choose valid review categories and a page result.")
    if complete and not categories:
        raise ApplicationValidationError("Select the categories you checked on this page.")
    if verdict == "pass" and not complete:
        raise ApplicationValidationError(
            "Confirm the reviewed page coverage before marking it passed."
        )
    if verdict == "issues_found" and not notes.strip():
        raise ApplicationValidationError("Describe the issue so it can be reproduced.")
    if len(notes) > 8000 or len(new_value) > 400 or len(new_location) > 1000:
        raise ApplicationValidationError("Review text is too long.")
    with _edit(collection, case_id, expected_version) as case:
        meta, pii = case["metadata"], case["pii"]
        if not 1 <= page <= (meta.get("page_count") or 0):
            raise ApplicationValidationError("Choose a page within the original document.")
        now = datetime.now(UTC).isoformat()
        run_evidence = None
        if protection_run:
            run_evidence = next(
                (r for r in protection_runs(case) if r["label"] == protection_run), None
            )
            if run_evidence is None:
                raise ApplicationValidationError("The selected protection run is unavailable.")
            if verdict == "pass" and (
                not run_evidence["result"].get("protected_reference")
                or page in run_evidence["result"].get("withheld_page_numbers", [])
            ):
                raise ApplicationValidationError(
                    "An unavailable or withheld page cannot pass usable protection review."
                )
        occurrences = pii.setdefault("occurrences", [])
        for index, edit in edits.items():
            if index < 0 or index >= len(occurrences) or occurrences[index]["page"] != page:
                raise ApplicationValidationError("An occurrence does not belong to this page.")
            item = occurrences[index]
            action, value = edit
            if action not in {"keep", "verify", "reject"} or not value.strip() or len(value) > 400:
                raise ApplicationValidationError("Choose a valid occurrence action and value.")
            if value != item["value"]:
                item["previous_value"] = item["value"]
                item["value"] = value
                item["label_status"] = "pending"
            if action != "keep":
                item["label_status"] = "human_verified" if action == "verify" else "rejected"
                item["reviewer"] = reviewer
                item["reviewed_at"] = now
        if new_value.strip():
            if new_kind not in KINDS:
                raise ApplicationValidationError("Choose an identifier category.")
            occurrences.append(
                {
                    "kind": new_kind,
                    "value": new_value.strip(),
                    "page": page,
                    "source": "human_source_review",
                    "source_location": new_location.strip(),
                    "label_status": "human_verified" if verify_new else "pending",
                    "reviewer": reviewer,
                    "reviewed_at": now,
                }
            )
        reviews = pii.setdefault("human_page_reviews", {})
        reviews[str(page)] = {
            "categories": sorted(set(categories)),
            "complete": complete,
            "verdict": verdict,
            "notes": notes.strip(),
            "reviewer": reviewer,
            "reviewed_at": now,
            "protection_run": protection_run or None,
            "protected_reference": run_evidence["result"].get("protected_reference")
            if run_evidence
            else None,
        }
        all_pages = range(1, (meta.get("page_count") or 0) + 1)
        exhaustive = bool(meta.get("page_count")) and all(
            reviews.get(str(p), {}).get("complete")
            and set(reviews[str(p)]["categories"]) == set(KINDS)
            for p in all_pages
        )
        all_labels = all(
            o.get("label_status") in {"human_verified", "rejected"} for o in occurrences
        )
        pii["review_status"] = (
            "human_verified" if exhaustive and all_labels else "human_review_in_progress"
        )
        meta["pii_review_status"] = pii["review_status"]
        reviewed_runs = {r.get("protection_run") for r in reviews.values()}
        same_run = len(reviewed_runs) == 1 and None not in reviewed_runs
        meta["pii_quality_status"] = (
            "issues_found"
            if any(r["verdict"] == "issues_found" for r in reviews.values())
            else "pass"
            if exhaustive
            and all_labels
            and same_run
            and all(r["verdict"] == "pass" for r in reviews.values())
            else "pending"
        )
        meta["pii_quality_run"] = protection_run if same_run else None
        write_private_json(case["pii_path"], pii, replace=True)
        write_private_json(case["metadata_path"], meta, replace=True)


def record_extraction_job(
    collection: str, case_id: str, *, expected_version: str, job_uuid: str
) -> None:
    with _edit(collection, case_id, expected_version) as case:
        meta = case["metadata"]
        meta["latest_extraction_job_uuid"] = job_uuid
        write_private_json(case["metadata_path"], meta, replace=True)


def save_extraction_review(
    collection: str,
    case_id: str,
    *,
    expected_version: str,
    job_uuid: str,
    document_sha256: str,
    intake,
    extracted: dict,
    expected: dict,
    approve: bool,
    replace_reviewed: bool,
    reviewer: str,
) -> CorpusDestination:
    with _edit(collection, case_id, expected_version) as case:
        meta, root = case["metadata"], case["root"]
        if document_sha256 != meta["document_sha256"]:
            raise ApplicationValidationError("The extraction job does not match this original.")
        if approve and case["golden"] is not None and not replace_reviewed:
            raise ApplicationValidationError(
                "An existing reference is preserved. Explicitly confirm replacement to update it."
            )
        now = datetime.now(UTC).isoformat()
        prediction_path = private_path(
            root,
            f"_collections/{collection}/extractions/{case_id}/{validate_corpus_slug(job_uuid.replace('-', '_'))}.json",
        )
        if not prediction_path.exists():
            write_private_json(
                prediction_path,
                {
                    "artifact_type": "extraction_prediction",
                    "case_id": case_id,
                    "document_sha256": document_sha256,
                    "payload": extracted,
                },
            )
        draft = {
            "artifact_type": "extraction_draft",
            "case_id": case_id,
            "document_sha256": document_sha256,
            "review_status": "human_verified" if approve else "pending",
            "origin": "human_review",
            "source_job_uuid": job_uuid,
            "payload": expected,
            "reviewer": reviewer,
            "updated_at": now,
            "prediction_reference": str(prediction_path.relative_to(root)),
        }
        if approve:
            golden = build_expected_payload(
                intake, extracted=extracted, edited=expected, reviewed=True
            )
            golden["_meta"].update(
                usage_role=meta["usage_role"],
                source_group=meta["source_group"],
                case_id=case_id,
                document_sha256=document_sha256,
                reviewer=reviewer,
                reviewed_at=now,
            )
            write_private_json(case["golden_path"], golden, replace=case["golden_path"].exists())
            meta["extraction_review_status"] = "human_verified"
        write_private_json(case["draft_path"], draft, replace=True)
        meta["product_type"], meta["document_type"] = intake.policy_type, intake.document_type
        meta["latest_extraction_job_uuid"] = job_uuid
        write_private_json(case["metadata_path"], meta, replace=True)
        original = case["original"]
        return CorpusDestination(
            root=root,
            directory=original.parent,
            slug=original.stem,
            pdf_path=original,
            golden_path=case["golden_path"],
            extracted_path=prediction_path,
            manifest_stub_path=original.with_suffix(".manifest-stub.json"),
            relative_pdf=str(original.relative_to(root)),
            relative_golden=str(case["golden_path"].relative_to(root)),
        )
