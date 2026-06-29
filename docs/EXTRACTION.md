# Extraction Pipeline Architecture

Agent constraints and change blast radius: [`AGENTS.md`](../AGENTS.md).

This document describes the decomposed extraction pipeline under `modules/extraction/`. Behavior, prompts, and schemas are unchanged from the one-shot Gemini architecture; structure and service boundaries were refactored in 2026-06 with a polish pass that collapsed telemetry exits and centralized routing.

## Public API

| Entry | Use when |
|-------|----------|
| `core.extraction_service.ExtractionService.process_pdf` | Streamlit UI and integration callers with an injected SQLAlchemy session |
| `modules.extraction.process_pdf` | Tests, scripts, and backward-compatible callers (creates a short-lived session when none is passed) |

`ExtractionService` is intentionally thin: it forwards to `process_pdf` with an injected session so Streamlit and future Flask routes share one boundary without duplicating orchestration logic.

Both return `(data, usage_metadata, error_message)`.

## Phase flow

```text
process_pdf / ExtractionService
  └─ GeminiExtractionPipeline.run()
       1. Validate user_policy_type
       2. Local JSON cache lookup → extraction_outcomes.cache_hit_outcome
       3. Gemini file upload + context cache reuse/create
       4. document_routing.resolve_routing()  ← hints inside; optional classify_policy
       5. Non-extractable early exit → extraction_outcomes.non_extractable_outcome
       6. extraction_hints.build_carrier_context()
       7. extraction_invoke.invoke_extraction()  ← EXTRACTION_DISPATCH table
       8. parse_json_response + extraction_postprocess.apply_parsed_extraction()
       9. assemble_extraction_result (or endorsement shape)
      10. Local cache save + extraction_outcomes.success_outcome
```

## Classification layers

Three complementary layers (not redundant replacements):

1. **Regex pre-pass** (`document_routing.infer_document_type_hint`, `infer_policy_type_hint`) — uses cached `PdfProcessor.early_page_text()`; skips the LLM classifier when both hints are confident.
2. **Optional LLM classifier** (`document_routing.classify_policy`) — lightweight routing model when hints are insufficient.
3. **Extraction-time refinement** — the one-shot extraction prompt emits a `classification` block; `apply_parsed_extraction` merges it with user-pinned types.

Taxonomy routing uses `core.document_taxonomy.DOCUMENT_TYPES` → `extraction_goal` (`full_policy`, `coi_summary`, `endorsement_summary`). Use `effective_extraction_goal(decision)` for the canonical goal string on extractable paths.

## Module responsibilities

| Module | Role |
|--------|------|
| `pipeline.py` | Thin orchestration (~280 lines): cache lifecycle, run phases, variant tracking |
| `document_routing.py` | Hints, `classify_policy`, `resolve_routing`, `RoutingDecision` |
| `extraction_hints.py` | Carrier match + unreliable-field context for prompts |
| `extraction_outcomes.py` | Telemetry-backed exit paths (`cache_hit`, parse error, success, etc.) |
| `extraction_invoke.py` | `EXTRACTION_DISPATCH` map + unified LLM dispatch |
| `extraction_postprocess.py` | Post-parse normalization and `ExtractionContext` population |
| `extraction_response.py` | JSON parse, COI/endorsement shaping |
| `extraction_assembly.py` | Ontology validation, vehicle refinement, coverage backfill |
| `gemini_transport.py` | File upload, context cache, budgeted `generate_content` |
| `pdf_ops.py` | PDF I/O; `early_page_text()` caches pages 0–1 text |
| `extraction_local_cache.py` | Disk JSON cache + Gemini cache metadata index |
| `cache_version.py` | Auto-derived cache version from prompt + schema hash |
| `prompts.py` / `schemas.py` | Declarative LLM contracts (do not change casually) |

## Session injection

`GeminiExtractionPipeline` requires a caller-provided SQLAlchemy session for usage logging and telemetry. The Streamlit app passes `get_session(st.session_state.db_engine)` via `ExtractionService`. Parallel batch workers each open and close their own session against the shared cached engine.

## Cache versioning

Local extraction cache keys include `CACHE_VERSION` from `cache_version.py`, derived from all prompt and schema variants. Changing prompts or schemas invalidates cached results automatically.

## Known follow-up

- **Local cache index locking:** `extraction_local_cache.py` read-modify-writes `index.json` without file locking; Streamlit multi-worker deployments may race on Gemini cache metadata (low frequency).

## Verification

```bash
pytest tests/ -v --ignore=tests/test_accuracy.py
pytest tests/test_document_routing.py tests/test_extraction_invoke.py tests/test_pdf_ops.py tests/test_pipeline_parse_error.py -v
```

Optional live accuracy: `pytest tests/test_accuracy.py` with `GEMINI_API_KEY` set.

**Accuracy status (2026-06-27):** With `GEMINI_API_KEY`, 6/8 accuracy tests pass. COI goldens (`generic/coi_generic_seed`, `geico/coi_standard`) pass. Progressive `declarations_page/commercial_auto_*` fail on coverage-row and `liability_limit` format mismatches vs golden JSON — triage whether to update goldens or tune prompts/post-process (prompts/schemas unchanged in the refactor). Re-run with `force_refresh=True` or clear `.cache/extraction_cache/` after prompt changes.
