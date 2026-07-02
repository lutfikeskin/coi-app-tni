# Ontology-Driven Prompt Vocabulary and Coverage-Signal Audit

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds.

This document follows `.agent/PLANS.md` from the repository root. It is self-contained so a future contributor can continue from only this file and the current working tree.

## Purpose / Big Picture

The extraction pipeline already sends the original PDF to Gemini and validates the returned coverage rows against a canonical coverage ontology. Progressive commercial auto accuracy failures showed that hard-coding more coverage wording into prompts would grow prompts and still miss future carrier wording. After this change, compact coverage wording lives in a deterministic vocabulary next to the ontology, the prompt receives generated aliases from that vocabulary, and a local warning-only audit flags cases where PDF text suggests a coverage that Gemini omitted.

The user-visible behavior is that policy extraction remains one-shot Gemini PDF extraction, but review JSON can include `extraction_audit.coverage_signal_audit` warnings such as missing `UM_CSL`, `UIM_CSL`, `AUTO_LIAB_PD`, or `RENTAL` limits. The audit never invents coverage rows, never blocks saves, and never runs a second Gemini call in this phase.

## Progress

- [x] (2026-06-29 17:45Z) Read `.agent/PLANS.md`, extraction docs, current prompt/registry/pipeline modules, and README.
- [x] (2026-06-29 17:55Z) Added ontology-adjacent extraction vocabulary and generated compact aliases in the prompt registry.
- [x] (2026-06-29 18:00Z) Added warning-only coverage-signal audit and wired it into full-policy extraction after assembly.
- [x] (2026-06-29 18:05Z) Added focused unit tests for vocabulary integrity, generated prompt aliases, and audit warnings.
- [x] (2026-06-29 18:10Z) Updated extraction docs and README coverage-extension guide.
- [x] (2026-06-29 18:15Z) Ran focused validation: 35 passed under `.venv`.
- [x] (2026-06-29 18:20Z) Ran full non-accuracy validation: 351 passed, 1 skipped.
- [x] (2026-06-29 18:20Z) Checked optional live accuracy; `GEMINI_API_KEY` was not set in this shell, so live accuracy was not run.
- [x] (2026-06-29 18:05 local) Ran live accuracy after user supplied a temporary key: 8 passed, 2 failed. The two failures remain Progressive commercial-auto fixtures.
- [x] (2026-06-29 18:10 local) Adjusted audit collection to use final assembled policy type and fixed deterministic routing so Commercial Auto + cargo wording stays `commercial_auto`.
- [x] (2026-06-29 18:15 local) Suppressed noisy `AUTO_LIAB_BI` audit warnings when `AUTO_LIAB_CSL` is present after CSL dominance.
- [x] (2026-06-29 18:20 local) Final focused validation: 37 passed.
- [x] (2026-06-29 18:25 local) Final full non-accuracy validation: 353 passed, 1 skipped.

## Surprises & Discoveries

- Observation: The full-policy prompt body was about 5,184 characters with a placeholder registry before this work.
  Evidence: A local `python -c` check measured 5,184 before edits and 5,142 after replacing the inline coverage label map with generated aliases.
- Observation: `CSL` is too generic for deterministic auto-liability audit matching because UM/UIM rows also use CSL.
  Evidence: The vocabulary keeps `combined single limit` as a prompt alias but requires auto-liability context for the `AUTO_LIAB_CSL` audit pattern.
- Observation: The Progressive commercial-auto PDF includes both `Commercial Auto` and cargo wording, and the old deterministic routing chose `motor_truck_cargo` before Gemini later classified the document as `commercial_auto`.
  Evidence: Live accuracy logs showed `Classifier skipped via text hints: document_type=declarations_page, policy_type=motor_truck_cargo`, followed by `Policy Classified: commercial_auto (high)`.
- Observation: The new audit initially warned for `AUTO_LIAB_BI` even when `AUTO_LIAB_CSL` was present.
  Evidence: Cached Progressive output had `AUTO_LIAB_CSL` and an audit warning for `AUTO_LIAB_BI`; assembly intentionally prunes split BI when CSL is authoritative.

## Decision Log

- Decision: Keep coverage extraction vocabulary in `core/coverage_extraction_vocabulary.py`, not inside `core/coverage_ontology.py`.
  Rationale: `coverage_ontology.py` owns validation semantics. Prompt aliases and regex signals need to evolve without changing canonical coverage validation.
  Date/Author: 2026-06-29 / Codex.
- Decision: Make the audit warning-only in v1.
  Rationale: Warnings cannot decrease extraction quality, add cost, or invent data. Repair retries can be considered later once warning precision is proven.
  Date/Author: 2026-06-29 / Codex.
- Decision: Include vocabulary, registry-minify, and signal-audit modules in cache-version hashing.
  Rationale: These files affect generated prompts or extraction output warnings, so stale local caches should not hide changed behavior.
  Date/Author: 2026-06-29 / Codex.
- Decision: Run coverage-signal audit using the final assembled policy type instead of the pre-Gemini routing hint.
  Rationale: Gemini can refine classification after routing. Audit warnings should reflect the final document type used by review output.
  Date/Author: 2026-06-29 / Codex.
- Decision: Prefer `commercial_auto` when deterministic early text contains both Commercial Auto and cargo wording.
  Rationale: In this repo's dominance rule, commercial auto with cargo endorsement remains commercial auto; dedicated motor-truck-cargo should only win when commercial-auto wording is absent.
  Date/Author: 2026-06-29 / Codex.
- Decision: Treat `AUTO_LIAB_CSL` as satisfying `AUTO_LIAB_BI` audit signals.
  Rationale: The assembly layer applies CSL dominance and prunes split BI when CSL is authoritative; the audit should not warn for behavior the canonicalizer intentionally creates.
  Date/Author: 2026-06-29 / Codex.

## Outcomes & Retrospective

Implementation completed with stable one-shot extraction, compact ontology-driven alias hints, warning-only audit visibility for missed coverage rows or missing limits, and README guidance for future coverage types. Final focused validation passed with 37 passed. Final full non-accuracy validation passed with 353 passed and 1 skipped. Live Gemini accuracy after routing refinement was 8 passed and 2 failed; remaining failures are Progressive commercial-auto fixtures, including UM/UIM recall, known comparator null-identity noise on COMP/COLL, and rental limit normalization (`1200` extracted versus expected per-day `40`).

## Context and Orientation

`modules/extraction/pipeline.py` orchestrates extraction. It creates a `PdfProcessor`, checks local cache, uploads the PDF to Gemini, resolves routing, builds a minified coverage registry, invokes Gemini, parses JSON, and assembles canonical output. `modules/extraction/pdf_ops.py` uses `pypdf` for deterministic local metadata and text extraction. Gemini still receives the original PDF and performs the actual structured extraction.

`core/coverage_ontology.py` is the canonical contract for coverage codes, families, limit structures, and allowed limit fields. Validation logic must not change in this plan. `modules/extraction/coverage_registry_minify.py` serializes the registry into compact JSON for the prompt. `modules/extraction/prompts.py` contains the Gemini prompt text.

In this plan, "coverage vocabulary" means a small metadata layer keyed by canonical `coverage_code`. It provides short prompt aliases and deterministic audit regexes. "Coverage-signal audit" means local text scanning that can warn about likely extraction omissions but cannot create or modify coverage rows.

## Plan of Work

First, add `core/coverage_extraction_vocabulary.py`. It must import the canonical registry, define compact `prompt_aliases`, deterministic `audit_patterns`, relevant `policy_types`, and whether a detected signal should have a limit. It must provide `get_coverage_vocabulary_for_policy_type(policy_type)` and `prompt_aliases_for_code(coverage_code, policy_type)`.

Second, update `modules/extraction/coverage_registry_minify.py` so each minified registry entry may include `a`, a compact list of aliases generated from the vocabulary. Keep aliases short and policy-type filtered.

Third, simplify the full-policy coverage prompt in `modules/extraction/prompts.py`. The prompt should say that `a` lists compact aliases, should require separate rows when separately shown, and should not include hard-coded long wording maps such as `Common labels: BI/LIAB -> ...`.

Fourth, add `modules/extraction/coverage_signal_audit.py`. It should read text page by page with `PdfProcessor.extract_text`, use vocabulary audit patterns to collect signals, and compare those signals with final assembled `coverages[]`. It returns warning dicts only.

Fifth, wire the audit into `GeminiExtractionPipeline.run()` only for `full_policy` extraction goals. Collect signals after routing chooses the scoped policy type. After `assemble_extraction_result()`, write warnings under `extraction_audit.coverage_signal_audit` if any are found. Do not mutate `coverages[]`.

Sixth, update `modules/extraction/cache_version.py` to include the new vocabulary and audit files so local cache keys change when this behavior changes.

Seventh, document the behavior in `docs/EXTRACTION.md` and add a README section named `Adding Extractable Coverage Types`.

## Concrete Steps

Run commands from `C:\Users\Lutfy\Projects\coi-app-tni`.

1. Inspect worktree:

        git status --short --branch

2. Run focused tests:

        python -m pytest tests/test_coverage_extraction_vocabulary.py tests/test_coverage_signal_audit.py tests/test_extraction_prompt_vocabulary.py -v

3. Run existing extraction-focused tests:

        python -m pytest tests/test_document_routing.py tests/test_extraction_invoke.py tests/test_pdf_ops.py tests/test_pipeline_parse_error.py -v

4. Run the non-accuracy suite:

        python -m pytest tests/ -v --ignore=tests/test_accuracy.py

5. If `GEMINI_API_KEY` is available, run live accuracy with cache refresh:

        $env:ACCURACY_FORCE_REFRESH = "1"
        python -m pytest tests/test_accuracy.py -v

Expected non-accuracy result: all tests pass. Expected live accuracy result: no previously passing fixture regresses. Progressive commercial auto failures may still exist, but the output should now include deterministic audit warnings for text signals that Gemini omitted.

## Validation and Acceptance

Acceptance is behavior-based. A commercial auto document whose text contains `Uninsured Motorists`, `Underinsured Motorists`, `Compulsory Property Damage`, or `Rental Reimbursement` but whose final `coverages[]` omits the matching canonical row should show warning dicts under `extraction_audit.coverage_signal_audit`. If the coverage row exists with its expected limit, no warning should appear. The audit must never add coverage rows.

Prompt validation must prove aliases come from generated registry JSON and the full-policy prompt no longer contains the old inline `Common labels` map. Prompt body length with a placeholder registry should remain at or below 5,200 characters.

## Idempotence and Recovery

This plan does not change database schema, migrations, or persisted policy records. Re-running tests is safe. Local extraction cache keys change automatically through `cache_version.py`; deleting `.cache/extraction_cache/` is optional and should not be required for tests that pass `force_refresh=True`.

If the audit becomes noisy, narrow `audit_patterns` in `core/coverage_extraction_vocabulary.py` rather than weakening ontology validation or hiding warnings downstream. If a pattern can match multiple coverage families, require more contextual words in the pattern.

## Artifacts and Notes

The key new files are `core/coverage_extraction_vocabulary.py`, `modules/extraction/coverage_signal_audit.py`, and focused tests under `tests/`. The README coverage-extension guide should direct future contributors to add vocabulary and tests when adding a new extractable coverage type.

## Interfaces and Dependencies

New public helper functions:

    core.coverage_extraction_vocabulary.get_coverage_vocabulary_for_policy_type(policy_type: str) -> dict[str, dict]
    core.coverage_extraction_vocabulary.prompt_aliases_for_code(coverage_code: str, policy_type: str) -> list[str]
    modules.extraction.coverage_signal_audit.collect_coverage_text_signals(processor, policy_type: str) -> list[dict]
    modules.extraction.coverage_signal_audit.audit_coverage_signal_gaps(signals: list[dict], coverages: list[dict]) -> list[dict]

No external dependency is added. The audit uses existing `pypdf` access through `PdfProcessor`.
