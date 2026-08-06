"""Background Gemini extract queue for the gold labeler."""

from __future__ import annotations

import logging
import os
import queue
import threading
from dataclasses import dataclass

from tools.gold_labeler.store import GoldLabelStore

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ExtractJob:
    batch_id: str
    doc_id: str


class ExtractQueue:
    """Single-worker FIFO queue: one Gemini extract at a time."""

    def __init__(self, store: GoldLabelStore) -> None:
        self.store = store
        self._q: queue.Queue[ExtractJob | None] = queue.Queue()
        self._worker = threading.Thread(
            target=self._run,
            name="gold-labeler-extract",
            daemon=True,
        )
        self._started = False
        self._lock = threading.Lock()

    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            self._worker.start()
            self._started = True

    def enqueue(self, batch_id: str, doc_id: str) -> None:
        self.start()
        doc = self.store.get_doc(batch_id, doc_id)
        if doc.status in {"queued", "extracting", "extracted", "saved"}:
            return
        doc.status = "queued"
        doc.error = None
        self.store.update_doc(batch_id, doc)
        self._q.put(ExtractJob(batch_id=batch_id, doc_id=doc_id))

    def enqueue_pending(self, batch_id: str) -> int:
        batch = self.store.load_batch(batch_id)
        count = 0
        for doc in batch.docs:
            if doc.status in {"pending", "error"}:
                self.enqueue(batch_id, doc.doc_id)
                count += 1
        return count

    def _run(self) -> None:
        while True:
            job = self._q.get()
            if job is None:
                return
            try:
                self._extract_one(job.batch_id, job.doc_id)
            except Exception:  # noqa: BLE001
                logger.exception(
                    "gold labeler extract worker failed for %s/%s",
                    job.batch_id,
                    job.doc_id,
                )
            finally:
                self._q.task_done()

    def _extract_one(self, batch_id: str, doc_id: str) -> None:
        api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
        doc = self.store.get_doc(batch_id, doc_id)
        if not api_key:
            doc.status = "error"
            doc.error = "GEMINI_API_KEY is not set in the labeler process"
            self.store.update_doc(batch_id, doc)
            return

        doc.status = "extracting"
        doc.error = None
        self.store.update_doc(batch_id, doc)

        # Lazy import: keep worker start light; Gemini stack loads on first job.
        from modules.extraction import process_pdf

        try:
            pdf_bytes = self.store.pdf_path(batch_id, doc_id).read_bytes()
            data, usage, error = process_pdf(
                pdf_bytes,
                api_key,
                force_refresh=False,
                user_policy_type=doc.requested_policy_type,
            )
        except Exception as exc:  # noqa: BLE001
            doc = self.store.get_doc(batch_id, doc_id)
            doc.status = "error"
            doc.error = f"Extraction raised: {exc.__class__.__name__}: {exc}"
            self.store.update_doc(batch_id, doc)
            return

        doc = self.store.get_doc(batch_id, doc_id)
        if error or not isinstance(data, dict):
            doc.status = "error"
            doc.error = str(error or "Extraction returned no data")
            self.store.update_doc(batch_id, doc)
            return

        usage_dict = usage if isinstance(usage, dict) else {}
        # Immutable machine extract — human Save writes golden.json separately.
        self.store.write_json(self.store.draft_path(batch_id, doc_id), data)
        self.store.write_json(self.store.usage_path(batch_id, doc_id), usage_dict)
        # Drop any prior reviewed golden so re-extract starts from the new draft.
        golden_path = self.store.golden_path(batch_id, doc_id)
        if golden_path.is_file():
            golden_path.unlink()
        diff_path = self.store.edit_diff_path(batch_id, doc_id)
        if diff_path.is_file():
            diff_path.unlink()
        doc.status = "extracted"
        doc.error = None
        doc.draft_model = str(usage_dict.get("model") or usage_dict.get("source") or "") or None
        self.store.update_doc(batch_id, doc)
