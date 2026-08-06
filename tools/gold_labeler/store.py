"""Filesystem batch store for local gold labeling sessions."""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ROOT = REPO_ROOT / "artifacts" / "gold_labeling"

_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


def _slug(name: str) -> str:
    base = Path(name).stem.strip() or "document"
    cleaned = _SAFE_NAME.sub("_", base).strip("._") or "document"
    return cleaned[:80]


@dataclass
class DocRecord:
    doc_id: str
    original_filename: str
    status: str
    error: str | None = None
    requested_policy_type: str | None = None
    draft_model: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "doc_id": self.doc_id,
            "original_filename": self.original_filename,
            "status": self.status,
            "error": self.error,
            "requested_policy_type": self.requested_policy_type,
            "draft_model": self.draft_model,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "DocRecord":
        return cls(
            doc_id=str(data["doc_id"]),
            original_filename=str(data.get("original_filename") or "document.pdf"),
            status=str(data.get("status") or "pending"),
            error=(str(data["error"]) if data.get("error") else None),
            requested_policy_type=(
                str(data["requested_policy_type"])
                if data.get("requested_policy_type")
                else None
            ),
            draft_model=(str(data["draft_model"]) if data.get("draft_model") else None),
        )


@dataclass
class BatchRecord:
    batch_id: str
    docs: list[DocRecord]

    def to_dict(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "docs": [doc.to_dict() for doc in self.docs],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "BatchRecord":
        docs = [DocRecord.from_dict(item) for item in (data.get("docs") or [])]
        return cls(batch_id=str(data["batch_id"]), docs=docs)


class GoldLabelStore:
    def __init__(self, root: Path | None = None) -> None:
        self.root = Path(root) if root is not None else DEFAULT_ROOT
        self.root.mkdir(parents=True, exist_ok=True)

    def _batch_dir(self, batch_id: str) -> Path:
        path = self.root / batch_id
        if not path.exists():
            raise FileNotFoundError(f"Unknown batch: {batch_id}")
        return path

    def _manifest_path(self, batch_id: str) -> Path:
        return self._batch_dir(batch_id) / "manifest.json"

    def _doc_dir(self, batch_id: str, doc_id: str) -> Path:
        return self._batch_dir(batch_id) / doc_id

    def create_batch(
        self,
        files: list[tuple[str, bytes]],
        *,
        requested_policy_type: str | None,
    ) -> BatchRecord:
        batch_id = uuid.uuid4().hex[:12]
        batch_dir = self.root / batch_id
        batch_dir.mkdir(parents=True, exist_ok=False)
        docs: list[DocRecord] = []
        used_slugs: set[str] = set()
        for filename, content in files:
            slug = _slug(filename)
            doc_id = slug
            suffix = 2
            while doc_id in used_slugs:
                doc_id = f"{slug}_{suffix}"
                suffix += 1
            used_slugs.add(doc_id)
            doc_dir = batch_dir / doc_id
            doc_dir.mkdir(parents=True, exist_ok=False)
            (doc_dir / "source.pdf").write_bytes(content)
            docs.append(
                DocRecord(
                    doc_id=doc_id,
                    original_filename=filename,
                    status="pending",
                    requested_policy_type=requested_policy_type,
                )
            )
        batch = BatchRecord(batch_id=batch_id, docs=docs)
        self._write_manifest(batch)
        return batch

    def load_batch(self, batch_id: str) -> BatchRecord:
        raw = json.loads(self._manifest_path(batch_id).read_text(encoding="utf-8"))
        return BatchRecord.from_dict(raw)

    def _write_manifest(self, batch: BatchRecord) -> None:
        path = self.root / batch.batch_id / "manifest.json"
        path.write_text(
            json.dumps(batch.to_dict(), indent=2, ensure_ascii=True) + "\n",
            encoding="utf-8",
        )

    def get_doc(self, batch_id: str, doc_id: str) -> DocRecord:
        batch = self.load_batch(batch_id)
        for doc in batch.docs:
            if doc.doc_id == doc_id:
                return doc
        raise FileNotFoundError(f"Unknown doc: {batch_id}/{doc_id}")

    def update_doc(self, batch_id: str, doc: DocRecord) -> None:
        batch = self.load_batch(batch_id)
        updated = False
        for index, existing in enumerate(batch.docs):
            if existing.doc_id == doc.doc_id:
                batch.docs[index] = doc
                updated = True
                break
        if not updated:
            raise FileNotFoundError(f"Unknown doc: {batch_id}/{doc.doc_id}")
        self._write_manifest(batch)

    def pdf_path(self, batch_id: str, doc_id: str) -> Path:
        path = self._doc_dir(batch_id, doc_id) / "source.pdf"
        if not path.is_file():
            raise FileNotFoundError(path)
        return path

    def draft_path(self, batch_id: str, doc_id: str) -> Path:
        return self._doc_dir(batch_id, doc_id) / "draft.json"

    def golden_path(self, batch_id: str, doc_id: str) -> Path:
        return self._doc_dir(batch_id, doc_id) / "golden.json"

    def edit_diff_path(self, batch_id: str, doc_id: str) -> Path:
        return self._doc_dir(batch_id, doc_id) / "edit_diff.json"

    def coi_preview_path(self, batch_id: str, doc_id: str) -> Path:
        return self._doc_dir(batch_id, doc_id) / "coi_preview.pdf"

    def usage_path(self, batch_id: str, doc_id: str) -> Path:
        return self._doc_dir(batch_id, doc_id) / "usage.json"

    def write_json(self, path: Path, payload: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=True, default=str) + "\n",
            encoding="utf-8",
        )

    def read_json(self, path: Path) -> dict[str, Any] | None:
        if not path.is_file():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None

    def export_saved_pair(self, batch_id: str, doc_id: str) -> Path:
        """Copy saved PDF+JSON into batch exports/ as a ready fixture pair."""
        doc = self.get_doc(batch_id, doc_id)
        golden = self.read_json(self.golden_path(batch_id, doc_id))
        if golden is None:
            raise FileNotFoundError("Golden not saved yet")
        export_dir = self._batch_dir(batch_id) / "exports"
        export_dir.mkdir(parents=True, exist_ok=True)
        stem = doc.doc_id
        pdf_out = export_dir / f"{stem}.pdf"
        json_out = export_dir / f"{stem}.json"
        draft_out = export_dir / f"{stem}.draft.json"
        diff_out = export_dir / f"{stem}.edit_diff.json"
        pdf_out.write_bytes(self.pdf_path(batch_id, doc_id).read_bytes())
        self.write_json(json_out, golden)
        draft = self.read_json(self.draft_path(batch_id, doc_id))
        if draft is not None:
            self.write_json(draft_out, draft)
        diff = self.read_json(self.edit_diff_path(batch_id, doc_id))
        if diff is not None:
            self.write_json(diff_out, diff)
        return export_dir

    def first_review_doc_id(self, batch_id: str) -> str | None:
        """Next document ready for human review (extracted, not yet saved)."""
        batch = self.load_batch(batch_id)
        for doc in batch.docs:
            if doc.status == "extracted":
                return doc.doc_id
        return None

    def queue_counts(self, batch_id: str) -> dict[str, int]:
        batch = self.load_batch(batch_id)
        counts = {
            "pending": 0,
            "queued": 0,
            "extracting": 0,
            "extracted": 0,
            "saved": 0,
            "error": 0,
        }
        for doc in batch.docs:
            counts[doc.status] = counts.get(doc.status, 0) + 1
        return counts

    def extraction_in_flight(self, batch_id: str) -> bool:
        counts = self.queue_counts(batch_id)
        return (counts.get("queued", 0) + counts.get("extracting", 0)) > 0
