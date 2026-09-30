"""Local identifier checks; all value-bearing evidence stays in the private corpus."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import pymupdf

from core.application.evaluation_collection import digest_file, private_path, write_private_json
from core.application.evaluation_corpus import private_corpus_root, validate_corpus_slug
from modules.extraction import identifier_protection as protection
from modules.extraction.identifier_detection import KINDS, compact, detect_identifiers
from modules.extraction.identifier_redaction import native_rows
from modules.extraction.identifier_vault import TOKEN_RE


def code_identity():
    files = sorted((ROOT / "modules/extraction").glob("identifier_*.py"))
    return {
        "git_revision": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "protection_files": {p.name: digest_file(p) for p in files},
        "scanned_policy": "ocr",
        "mode": "enforce",
        "ocr_available": protection.ocr_available(),
        "ocr_workers": protection.ocr_workers(),
        "pymupdf_version": pymupdf.VersionBind,
    }


def prepare(root, manifest):
    """Candidate suggestions are distinct from independently checked annotations."""
    directory = root / "_collections" / manifest["collection"] / "source_review"
    for case in manifest["cases"]:
        target = directory / f"{case['case_id']}.source.json"
        if target.exists():
            continue
        original = private_path(root, case["original_pdf_reference"])
        pages = []
        try:
            with pymupdf.open(original) as doc:
                for index, page in enumerate(doc):
                    rows = native_rows(page, index)
                    pages.append(
                        {
                            "page": index + 1,
                            "rows": [{"text": row.text, "boxes": row.boxes} for row in rows],
                            "automatic_candidates": [
                                {
                                    "kind": d.kind,
                                    "value": d.value,
                                    "row": d.row_index,
                                    "start": d.start,
                                    "end": d.end,
                                    "bbox": rows[d.row_index].span_box(d.start, d.end),
                                    "label_status": "automatically_suggested",
                                }
                                for d in detect_identifiers(rows)
                            ],
                        }
                    )
        except Exception as exc:
            pages.append({"error": type(exc).__name__})
        write_private_json(
            target,
            {
                "case_id": case["case_id"],
                "pages": pages,
                "note": "Detector suggestions are incomplete and are not expected answers.",
            },
        )
    return {"source_review_cases": len(manifest["cases"])}


def check_annotations(root, case, result):
    meta = json.loads(private_path(root, case["metadata_reference"]).read_text())
    annotation = json.loads(private_path(root, meta["pii_annotation_reference"]).read_text())
    metrics = Counter(
        expected=0,
        detected=0,
        text_residuals=0,
        restored_exact=0,
        restoration_failures=0,
        withheld_expected=0,
        blocked_expected=0,
        source_location_checked_occurrences=0,
        located_restored_exact=0,
        located_token_missing=0,
        located_token_wrong_value=0,
        located_token_ambiguous=0,
    )
    checked = [
        o
        for o in annotation.get("occurrences", [])
        if o.get("label_status") in {"agent_checked", "human_verified"}
    ]
    doc = (
        pymupdf.open(stream=result.protected_bytes, filetype="pdf")
        if result.protected_bytes
        else None
    )
    try:
        for occurrence in checked:
            metrics["expected"] += 1
            value = occurrence["value"]
            # Read the existing mapping; never call token_for/protect_text here,
            # as that would manufacture detection success from the oracle.
            token = result.vault.lookup_token(value=value)
            if token:
                metrics["detected"] += 1
                restored = json.loads(result.vault.restore_text(json.dumps({"value": token})))
                if restored["value"] == value:
                    metrics["restored_exact"] += 1
                else:
                    metrics["restoration_failures"] += 1
            if result.blocked:
                metrics["blocked_expected"] += 1
            elif occurrence["page"] in result.pages_withheld:
                metrics["withheld_expected"] += 1
            elif doc is not None:
                page = doc[occurrence["page"] - 1]
                # Independent expected values, not production detector recall.
                if compact(value) in compact(page.get_text()):
                    metrics["text_residuals"] += 1
                if occurrence.get("bbox"):
                    metrics["source_location_checked_occurrences"] += 1
                    rect = pymupdf.Rect(occurrence["bbox"])
                    rect = pymupdf.Rect(rect.x0 - 3, rect.y0 - 3, rect.x1 + 3, rect.y1 + 3)
                    visible = [
                        w[4]
                        for w in page.get_text("words")
                        if TOKEN_RE.fullmatch(w[4]) and pymupdf.Rect(w[:4]).intersects(rect)
                    ]
                    restored_values = [
                        json.loads(result.vault.restore_text(json.dumps(t))) for t in visible
                    ]
                    same_kind = {
                        v
                        for t, v in zip(visible, restored_values)
                        if t.startswith(occurrence["kind"] + "-")
                    }
                    if len(same_kind) > 1:
                        metrics["located_token_ambiguous"] += 1
                    if value in restored_values:
                        metrics["located_restored_exact"] += 1
                    elif visible:
                        metrics["located_token_wrong_value"] += 1
                    else:
                        metrics["located_token_missing"] += 1
        return dict(
            metrics,
            checked_page_categories=len(annotation.get("checked_pages", [])),
            human_complete_page_categories=sum(
                len(r.get("categories", []))
                for r in annotation.get("human_page_reviews", {}).values()
                if r.get("complete")
            ),
            human_verified_occurrences=sum(
                o.get("label_status") == "human_verified" for o in checked
            ),
            annotation_sha256=digest_file(private_path(root, meta["pii_annotation_reference"])),
        )
    finally:
        if doc is not None:
            doc.close()


def run(root, manifest, label):
    directory = private_path(root, f"_collections/{manifest['collection']}/runs/{label}")
    if directory.exists():
        raise ValueError("Run label already exists; use a new label to preserve evidence")
    directory.mkdir(parents=True, mode=0o700)
    identity = code_identity()
    rows = []
    started = time.perf_counter()
    cases = {c["case_id"]: c for c in manifest["cases"]}
    # Execute every supplied input, including duplicates. No silent truncation.
    for number, member in enumerate(manifest["inputs"], 1):
        case = cases[member["case_id"]]
        original = private_path(root, case["original_pdf_reference"])
        if digest_file(original) != member["document_sha256"]:
            raise ValueError("Original hash changed")
        result = protection.protect_document(original.read_bytes(), mode="enforce", scanned="ocr")
        metrics = check_annotations(root, case, result)
        checked_records, restoration_failures = result.vault.restoration_self_check()
        artifact = directory / f"{number:03d}_{case['case_id']}.protected.pdf"
        token_occurrences = 0
        if result.protected_bytes is not None:
            artifact.write_bytes(result.protected_bytes)
            with pymupdf.open(artifact) as doc:
                token_occurrences = sum(len(TOKEN_RE.findall(page.get_text())) for page in doc)
        summary = result.step_metadata()
        row = {
            "input_index": number,
            "case_id": case["case_id"],
            "document_sha256": member["document_sha256"],
            **summary,
            "withheld_page_numbers": list(result.pages_withheld),
            "restoration_self_check_failures": restoration_failures,
            "restoration_self_check_records": checked_records,
            "readable_token_occurrences": token_occurrences,
            "annotations": metrics,
            "protected_reference": str(artifact.relative_to(root))
            if result.protected_bytes
            else None,
        }
        rows.append(row)
        # Incremental reports contain counts/IDs only. No vault is persisted.
        write_private_json(
            directory / "report.json", {"identity": identity, "results": rows}, replace=True
        )
        print(
            json.dumps(
                {
                    "completed": number,
                    "total": len(manifest["inputs"]),
                    "case_id": case["case_id"],
                    "status": result.status,
                    "pages": result.page_count,
                    "withheld": len(result.pages_withheld),
                    "duration_ms": result.duration_ms,
                }
            ),
            flush=True,
        )
    totals = Counter()
    for row in rows:
        totals[row["status"]] += 1
        for key in (
            "page_count",
            "pages_withheld",
            "images_blanked",
            "token_count",
            "duration_ms",
            "restoration_self_check_failures",
            "restoration_self_check_records",
        ):
            totals[key] += row[key]
        for key, value in row["annotations"].items():
            if isinstance(value, int):
                totals[f"annotated_{key}"] += value
    report = {
        "identity": identity,
        "collection": manifest["collection"],
        "created_at": datetime.now(UTC).isoformat(),
        "inputs": len(rows),
        "unique_cases": len(cases),
        "elapsed_seconds": round(time.perf_counter() - started, 3),
        "selection_sha256": hashlib.sha256(
            json.dumps([r["document_sha256"] for r in rows]).encode()
        ).hexdigest(),
        "totals": dict(totals),
        "results": rows,
        "limitations": [
            "Self restoration checks do not establish source reading correctness.",
            "Unchecked pages/categories are unknown; OCR is not an independent oracle.",
            "Text residual checks do not prove pixel removal; use source-location rendering review.",
        ],
    }
    write_private_json(directory / "report.json", report, replace=True)
    print(json.dumps({"totals": dict(totals), "elapsed_seconds": report["elapsed_seconds"]}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collection", required=True)
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--run-label")
    parser.add_argument("--render-case")
    parser.add_argument("--render-run")
    parser.add_argument("--page", type=int, default=1)
    parser.add_argument("--readiness", action="store_true")
    args = parser.parse_args()
    if args.env_file:
        from dotenv import dotenv_values

        configured = dotenv_values(args.env_file).get("EXTRACTION_PRIVATE_ACCURACY_ROOT")
        if configured:
            os.environ.setdefault("EXTRACTION_PRIVATE_ACCURACY_ROOT", configured)
    os.umask(0o077)
    pymupdf.TOOLS.mupdf_display_errors(False)
    pymupdf.TOOLS.mupdf_display_warnings(False)
    root = private_corpus_root().resolve()
    collection = validate_corpus_slug(args.collection)
    manifest = json.loads(
        private_path(root, f"_collections/{collection}/manifest.json").read_text()
    )
    if args.readiness:
        from core.application.evaluation_corpus import iter_private_fixtures

        eligible = {str(pdf.relative_to(root)) for pdf, _ in iter_private_fixtures(root)}
        counts = Counter(inputs=len(manifest["inputs"]), unique_cases=len(manifest["cases"]))
        for case in manifest["cases"]:
            original = private_path(root, case["original_pdf_reference"])
            counts[
                "original_hashes_verified"
                if digest_file(original) == case["document_sha256"]
                else "hash_mismatches"
            ] += 1
            meta = json.loads(private_path(root, case["metadata_reference"]).read_text())
            draft = json.loads(private_path(root, meta["extraction_draft_reference"]).read_text())
            pii = json.loads(private_path(root, meta["pii_annotation_reference"]).read_text())
            counts["scorable_existing_or_reviewed"] += case["original_pdf_reference"] in eligible
            counts["partial_extraction_drafts"] += draft.get("payload") is not None
            counts["pending_extraction_drafts"] += draft.get("review_status") != "human_verified"
            counts["agent_checked_occurrences"] += sum(
                o.get("label_status") == "agent_checked" for o in pii.get("occurrences", [])
            )
            counts["human_verified_occurrences"] += sum(
                o.get("label_status") == "human_verified" for o in pii.get("occurrences", [])
            )
            counts["human_completely_reviewed_pages"] += sum(
                bool(r.get("complete")) and set(r.get("categories", [])) == set(KINDS)
                for r in pii.get("human_page_reviews", {}).values()
            )
            counts["pages"] += meta.get("page_count") or 0
        print(json.dumps(dict(counts), sort_keys=True))
    if args.prepare:
        print(json.dumps(prepare(root, manifest)))
    if args.run_label:
        run(root, manifest, validate_corpus_slug(args.run_label))
    if args.render_case:
        case = next(c for c in manifest["cases"] if c["case_id"] == args.render_case)
        directory = private_path(root, f"_collections/{collection}/source_review")
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        reference = case["original_pdf_reference"]
        suffix = ""
        if args.render_run:
            label = validate_corpus_slug(args.render_run)
            report = json.loads(
                private_path(
                    root, f"_collections/{collection}/runs/{label}/report.json"
                ).read_text()
            )
            reference = next(
                r["protected_reference"]
                for r in report["results"]
                if r["case_id"] == case["case_id"]
            )
            suffix = f"_{label}"
        with pymupdf.open(private_path(root, reference)) as doc:
            doc[args.page - 1].get_pixmap(dpi=120).save(
                directory / f"{case['case_id']}_p{args.page}{suffix}.png"
            )
        print(json.dumps({"rendered_case": case["case_id"], "page": args.page}))
    if not args.prepare and not args.run_label and not args.render_case and not args.readiness:
        parser.error("Specify --prepare and/or --run-label")


if __name__ == "__main__":
    main()
