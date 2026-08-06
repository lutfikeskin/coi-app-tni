# Gold fixture labeler

Local-only tool to draft accuracy goldens from Gemini one-shot extraction, correct them in a minimal UI, and save PDF+JSON pairs under `artifacts/gold_labeling/` (gitignored).

## Golden shape vs new extraction architecture

**Accuracy goldens stay in the current Gemini-compatible shape** used by [`tests/test_accuracy.py`](../../tests/test_accuracy.py) and fixtures under `tests/data/`:

- `_meta` (carrier, document_type, policy_type, compare_mode, …)
- `policy` scalars
- `coverages` / vehicles / drivers when present

The new runtime’s `FieldCandidate` / evidence contracts are **predictions**, not a replacement golden format. Field accuracy still scores resolved values against these goldens. Evidence-location gold is a later evaluation enhancement.

This tool stamps labeling provenance on `_meta`:

- `label_source`: `gemini_draft_human_reviewed`
- `labeled_at`: UTC ISO timestamp
- `draft_model`: when Gemini usage metadata provides it

## Run

From the repo root (requires `GEMINI_API_KEY`):

```bash
set -a && source .env && set +a
.venv/bin/python -m uvicorn tools.gold_labeler.app:app --host 127.0.0.1 --port 8099
```

Open http://127.0.0.1:8099

## Workflow

1. Upload one or more PDFs (optional policy-type hint). **Auto-queue extract is on by default.**
2. Batch page shows the extract queue (`queued` → `extracting` → `extracted`) and auto-refreshes while work is in flight.
3. Click **Review next** when docs are extracted. The review page shows:
   - document type display (COI vs Memorandum of Insurance — not interchangeable)
   - all `policy` scalars
   - skim tables + JSON editors for `coverages` / `vehicles` / `drivers`
   - other extracted sections (classification, field_evidence, …)
   - **Preview generated COI PDF** from the current extract (verification aid)
   - original `draft.json` (immutable) vs editable reviewed fields
4. **Save** writes:
   - `golden.json` — human-reviewed accuracy golden (also exported)
   - `edit_diff.json` — paths that differ from the extract baseline
   - leaves `draft.json` unchanged
5. **Save + next review** also copies `exports/<doc_id>.pdf` + `.json` (+ `.draft.json` / `.edit_diff.json`).

Gemini must be available: start the process with `GEMINI_API_KEY` loaded (e.g. `set -a && source .env && set +a`).

Sanitize before copying anything into `tests/data/`. Then add a row to `tests/accuracy_manifest.json` when promoting a fixture.

## Non-goals

- Production review / policy save
- Auto-updating `tests/data` or the accuracy manifest
- Candidate/evidence gold schema
- Shadow extractors (drafts are Gemini-only so gold stays baseline-independent)
