# Progressive Accuracy Hardening With Deterministic Coverage Candidates

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds.

This document follows `.agent/PLANS.md` from the repository root. It is self-contained so a future contributor can continue from only this file and the current working tree.

## Purpose / Big Picture

The extraction pipeline now has ontology-driven prompt aliases and a warning-only coverage-signal audit. Live accuracy still fails on Progressive commercial auto fixtures because Gemini sometimes omits visible UM/UIM rows, misreads rental reimbursement as the maximum amount instead of the per-day amount, and the comparator treats fixture `"null"` strings as different from missing values.

After this change, accuracy comparison noise is removed and visible, high-confidence PDF table text can repair missing or incorrect structured coverage rows before review display and persistence. Gemini remains the primary one-shot PDF extractor. The deterministic repair layer only applies ontology-valid rows from explicit text and records provenance under `extraction_audit.coverage_text_candidates`.

## Progress

- [x] (2026-06-29 18:30Z) Read current comparator, assembly, backfill, signal-audit, and Progressive fixture text.
- [x] (2026-06-29 18:40Z) Implemented comparator nullish identity normalization and missing-coverage dedupe.
- [x] (2026-06-29 18:50Z) Added deterministic coverage text candidates for UM/UIM CSL, rental per-day, and physical-damage deductibles.
- [x] (2026-06-29 18:55Z) Wired candidate application into extraction assembly before VIN binding and derived flat display.
- [x] (2026-06-29 19:00Z) Added focused comparator, candidate, and assembly tests.
- [x] (2026-06-29 19:20Z) Focused validation passed: `9 passed, 1 warning`.
- [x] (2026-06-29 19:25Z) Related extraction validation passed: `30 passed, 3 warnings`.
- [x] (2026-06-29 19:35Z) Full non-accuracy validation passed: `362 passed, 1 skipped, 468 warnings`.
- [x] (2026-06-29 19:45Z) Live accuracy with `ACCURACY_FORCE_REFRESH=1` passed: `10 passed, 18 warnings`.
- [x] (2026-06-29 20:05Z) Moved candidate wording patterns into `core/coverage_extraction_vocabulary.py` and reran validation.
- [x] (2026-06-29 20:10Z) Final focused validation passed: `17 passed, 1 warning`.
- [x] (2026-06-29 20:15Z) Final full non-accuracy validation passed: `363 passed, 1 skipped, 468 warnings`.
- [x] (2026-06-29 20:20Z) Final live accuracy with `ACCURACY_FORCE_REFRESH=1` passed: `10 passed, 18 warnings`.

## Surprises & Discoveries

- Observation: Progressive rental text contains both `$40 per day` and `Max $1,200`.
  Evidence: `PdfProcessor.extract_text()` over the fixture shows `Rental`, `Limit`, `$40 per day`, and `Max $1,200` in nearby lines.
- Observation: Progressive physical damage deductibles are visible in schedule lines, not the summary rows.
  Evidence: The fixture text shows `Comp/Glass`, `Deductible`, `$1,000/$0`, then `Coll Waiver`, `Deductible`, `$1,000`.

## Decision Log

- Decision: Repair only explicit, high-confidence text candidates that validate against the ontology.
  Rationale: This keeps the deterministic layer from inventing data and preserves the existing canonical coverage contract.
  Date/Author: 2026-06-29 / Codex.
- Decision: Treat multi-vehicle physical-damage candidates as suggestions only.
  Rationale: Assigning COMP/COLL deductibles to a vehicle is only unambiguous when there is exactly one valid VIN.
  Date/Author: 2026-06-29 / Codex.
- Decision: Replace an existing rental limit only when explicit per-day text is present.
  Rationale: The canonical `RENTAL.per_occurrence` expected by the app and goldens is the visible per-day amount; max amounts remain provenance only.
  Date/Author: 2026-06-29 / Codex.
- Decision: Keep deterministic candidate wording in `core/coverage_extraction_vocabulary.py`, not in the prompt or parser module.
  Rationale: The parser should own structure and repair policy, while the ontology-adjacent vocabulary owns wording. This prevents prompt bloat and gives future coverage additions one metadata location.
  Date/Author: 2026-06-29 / Codex.

## Outcomes & Retrospective

Validation passed. The non-accuracy suite stayed green, and live accuracy now passes the Progressive commercial-auto fixtures without comparator identity noise, missing UM/UIM rows, missing or mismatched COMP/COLL rows, or rental `1200` versus `40`.

The deterministic repair layer stayed narrow: it only applied explicit UM/UIM CSL rows, rental per-day correction, and single-vehicle physical-damage deductibles that validate through the coverage ontology. Ambiguous physical-damage text remains audit-only suggestion data.

## Context and Orientation

`modules/extraction/extraction_assembly.py` builds the final extraction payload. It validates Gemini `coverages[]`, applies flat-field backfill, binds the sole vehicle VIN to physical-damage rows, and derives flat policy display fields from structured coverage rows.

`modules/extraction/coverage_signal_audit.py` already warns when local PDF text suggests a missing coverage, but it does not change output. The new `modules/extraction/coverage_text_candidates.py` is a stricter sibling: it extracts explicit candidate rows and applies only high-confidence repairs that pass `core.coverage_ontology.validate_coverage()`.

`core/extraction_compare.py` compares canonical extraction output to JSON goldens. Its identity comparison must normalize absent optional fields consistently so tests do not fail on `"null"` versus `None`.

## Plan of Work

First, clean comparator behavior in `core/extraction_compare.py`. Add nullish identity normalization for `"null"`, `"none"`, empty strings, and missing values. Match identity-required physical-damage rows by VIN when HNOA fields are nullish. Avoid duplicate errors when a required coverage is already reported missing.

Second, add `modules/extraction/coverage_text_candidates.py`. It reads `PdfProcessor.extract_text()` page by page, parses line windows for explicit UM/UIM CSL rows, rental per-day limits, and sole-vehicle COMP/COLL deductibles, then emits candidate dicts with source text and action.

Third, apply candidates in `assemble_extraction_result()` after flat backfill and before `bind_single_vehicle_coverage_vins()` / `apply_derived_limit_display()`. Candidate application mutates only the in-memory `final` payload and records audit entries for applied, skipped, rejected, and suggested candidates.

Fourth, clean Progressive fixture HNOA identity fields from string `"null"` to JSON `null`.

Fifth, update cache hashing and documentation. Add the candidate module to `cache_version.py`, and document the deterministic repair policy in `docs/EXTRACTION.md`.

## Concrete Steps

Run commands from `C:\Users\Lutfy\Projects\coi-app-tni`.

1. Run focused tests:

        .venv\Scripts\python.exe -m pytest tests/test_extraction_compare.py tests/test_coverage_text_candidates.py tests/test_extraction_assembly.py -v

2. Run related extraction tests:

        .venv\Scripts\python.exe -m pytest tests/test_coverage_signal_audit.py tests/test_document_routing.py tests/test_extraction_invoke.py tests/test_pdf_ops.py tests/test_pipeline_parse_error.py -v

3. Run the full non-accuracy suite:

        .venv\Scripts\python.exe -m pytest tests/ -v --ignore=tests/test_accuracy.py

4. If a valid Gemini key is available, run live accuracy:

        $env:ACCURACY_FORCE_REFRESH = "1"
        .venv\Scripts\python.exe -m pytest tests/test_accuracy.py -v

## Validation and Acceptance

Acceptance requires the focused tests to pass and the full non-accuracy suite to stay green. Live accuracy should improve the Progressive failures by repairing missing UM/UIM rows, adding COMP/COLL when the sole vehicle schedule is explicit, normalizing rental per-day limits, and removing comparator identity noise.

If live accuracy still fails, record the remaining failures in this ExecPlan before continuing. Do not loosen Progressive goldens to hide real extraction gaps.

## Idempotence and Recovery

This change does not alter database schema or Alembic migrations. The repair layer runs only during extraction assembly and writes no persistent state until the existing save flow persists the assembled result. If a candidate rule is noisy, narrow the parsing pattern or downgrade it to `suggest_only`; do not weaken ontology validation.

## Interfaces and Dependencies

New public helpers:

    modules.extraction.coverage_text_candidates.extract_coverage_text_candidates(processor, policy_type: str, vehicles: list[dict]) -> list[dict]
    modules.extraction.coverage_text_candidates.apply_coverage_text_candidates(final: dict, candidates: list[dict], policy_type: str) -> None

No new third-party dependency is added. The implementation uses existing `pypdf` text access through `PdfProcessor`, existing vehicle VIN normalization, and existing coverage ontology validation.
