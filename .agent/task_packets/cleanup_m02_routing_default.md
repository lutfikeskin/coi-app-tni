# Implementation Task Packet — cleanup-m02-routing-default

Status: **APPROVED for implementation** (user authorized Worker→Tester→Reviewer on 2026-08-07 in BB thread thr_naruhdcjqe).

## Task identity

- Milestone: NEP-cleanup-replan (Phase-1 / M02 leftover repair)
- Task: Stop inventing `declarations_page` when the user pins a policy type and early-page text yields no document-type hint; use taxonomy `unknown` instead; add a focused regression test for the empty-text pinned case; preserve quote non-extractability and hint-driven document types.
- Repository: `lutfikeskin/coi-app-tni`
- Base branch: `new-extraction-pipeline`
- Milestone branch: `extract/cleanup-m02-routing-default`
- Authority effect: `none` (no DI flag / new-runtime change). **Baseline Gemini routing label change** for one edge case: pinned policy + empty early text → `document_type=unknown` instead of invented `declarations_page`. Extractability remains `True` with `extraction_goal=full_policy` per `DOCUMENT_TYPES["unknown"]`.
- Checklist coverage required: schema | security | cost/latency | docs/ExecPlan | authority/flags | rollback | merge evidence

## Required reading

1. `AGENTS.md`
2. Accepted ADR: none new; do not reopen ADR-0001
3. Active ExecPlan: `docs/execplans/insurance_document_intelligence_nep_cleanup_and_replan.md` (create/update Progress for this packet if file exists; if missing, Worker may create the living ExecPlan from the Migration Planner outline as docs-only companion in the same PR)
4. Architecture / historical intent:
   - `docs/architecture/insurance_document_intelligence_nep_deviation_record.md` §8–§9 (routing debt)
   - `docs/execplans/historical/new_extraction_pipeline_execplan.md` Milestone 2 line: user-selected policy type must not make an unknown scanned document a declarations page; preserve quote non-extractability
   - `docs/architecture/SOL_CLEANUP_AND_ROADMAP_REPLAN_BRIEF.md` (context only)
5. Relevant implementation files:
   - `modules/extraction/document_routing.py` — `resolve_routing` user-pinned branch (~L231–246)
   - `core/document_taxonomy.py` — `DOCUMENT_TYPES["unknown"]` / `["quote"]` / `["declarations_page"]`
6. Relevant tests: `tests/test_document_routing.py` (especially `test_pinned_policy_type_cannot_extract_application_quote_conflict`)
7. Database/security/operations: no schema; do not log PDF text; `docs/EXTRACTION.md` only if it documents this default (update if such prose exists)

## Verified current behavior

- Entry point: `resolve_routing` in `modules/extraction/document_routing.py`
- Current authoritative path: Gemini baseline via `GeminiExtractionPipeline`; routing runs before extraction; user-pinned path skips LLM classifier (`routing_needs_llm_classifier` returns false when `user_policy_type` set)
- Current persistence: none for this packet
- Current feature flags: DI flags untouched
- Current tests: quote+pinned covered; **no** test for `user_policy_type` set + empty early text → invented `declarations_page`
- Current telemetry: log line records `source=default` when inventing declarations
- Known limitations: `unknown` remains extractable (`full_policy`); this packet does not force classifier and does not block extraction for unknown

## Objective

> When `user_policy_type` is set and `infer_document_type_hint(processor)` is `None`, `resolve_routing` must set `classification["document_type"]` to `"unknown"` (never `"declarations_page"`), keep `skip_reason="user_pinned"`, keep user policy as `scoped_policy_type`, and leave quote/hint paths unchanged. A new unit test with `StubPdfProcessor("")` + pinned policy must lock this.

## Implementation steps (for Luna Worker)

1. Confirm branch: create `extract/cleanup-m02-routing-default` from latest `new-extraction-pipeline` (not from `extract/00-docs-staple-repair` unless that tip is already merged into NEP).
2. Open `modules/extraction/document_routing.py` `resolve_routing` user-pinned branch. Replace `doc_type_hint or "declarations_page"` with: use `doc_type_hint` when present; otherwise `"unknown"`.
3. Update the log message so the no-hint source is clearly `unknown` / absent hint (not “default” implying declarations). Keep signals as `["user_selected"]` only when no hint; when hint present keep `text_hint:<type>` as today.
4. Do **not** change `routing_needs_llm_classifier`, taxonomy extractability of `unknown`, or LLM classify path.
5. Add test(s) in `tests/test_document_routing.py`:
   - Pinned policy + empty text + classify_fn that would fail if called → `document_type=="unknown"`, `extractable is True`, `extraction_goal=="full_policy"`, `scoped_policy_type` equals pin, `skip_reason=="user_pinned"`, classifier not called.
   - Keep existing quote+pinned test green.
   - Optional guard: pinned + declarations-like text still uses hint `declarations_page` (proves hint path intact).
6. If living cleanup ExecPlan exists, check Progress for this packet and add Decision Log entry D-CLEAN-3 applied. If creating the ExecPlan file in-repo, use the Migration Planner outline; register in `docs/execplans/README.md`.
7. Run focused then deterministic suite (commands below). Do not run live accuracy unless explicitly authorized and key present; report skip accurately.
8. Fill Worker handoff; stop for Tester then Reviewer. Do not merge or start Packet 2/M07d.

## Scope

Allowed files/modules:

- `modules/extraction/document_routing.py`
- `tests/test_document_routing.py`
- `docs/execplans/insurance_document_intelligence_nep_cleanup_and_replan.md` (create or Progress/Decision Log only)
- `docs/execplans/README.md` (register cleanup ExecPlan if newly created)
- `docs/EXTRACTION.md` and/or `tools/gold_labeler/README.md` **only** if they currently claim pinned+missing-hint defaults to declarations (one-line correction)

Expected additions or changes:

- User-pinned no-hint default document type: `unknown`
- New regression test(s) for empty early text + pinned policy
- ExecPlan Progress checkbox for Packet 1

## Non-goals

Do not:

- force the LLM classifier when policy is user-pinned;
- change `DOCUMENT_TYPES` extractability (do not make `unknown` non-extractable);
- change quote detection / application bound-evidence rules beyond preserving current quote non-extractability;
- touch `core/extraction_contract.py`, cache, stage timing, model env config (later packets);
- implement M07d or any candidate persistence;
- add/edit Alembic migrations or execute `docs/database/coi_platform_core_31_tables.sql`;
- rename DI tables or add `field_path`;
- change DI feature flags or grant new-runtime authority;
- change canonical save behavior;
- remove the current Gemini baseline;
- expand into Packets 2–4 surfaces.

## Architecture invariants

- Provider outputs map into provider-neutral contracts.
- Missing evidence does not become invented data. **(This packet: do not invent document type `declarations_page` without a text hint.)**
- New DI behavior defaults to disabled or shadow mode (unchanged here).
- Previous extraction and policy history remains immutable.
- External calls do not occur inside DB transactions.
- Tenant boundaries remain enforceable.
- Old Alembic revisions are immutable.

## Expected interfaces

```python
# resolve_routing user-pinned branch (behavioral contract):
# if user_policy_type:
#     detected_doc = doc_type_hint if doc_type_hint is not None else "unknown"
#     classification = {
#         "document_type": detected_doc,
#         "policy_type": user_policy_type,
#         "confidence": "high",
#         "signals": ["user_selected"] + ([f"text_hint:{doc_type_hint}"] if doc_type_hint else []),
#     }
#     scoped_policy_type = user_policy_type
#     skip_reason = "user_pinned"
# Taxonomy lookup then yields extractable=True, extraction_goal="full_policy" for "unknown".
