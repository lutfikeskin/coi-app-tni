# Insurance Document Intelligence — M06b Save-Time Path B Document-Core Persistence

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). M06b has authority effect `shadow` (persistence-only observation): Gemini remains the sole authoritative extraction baseline and rollback path. No persisted page, region, or component-run row may affect a canonical policy save, revision, or returned result.

## Purpose / Big Picture

Give the walking skeleton durable legs: persist the provider-neutral document representation (component run, pages, geometry-only regions) for saved documents, so M06c can attach candidates and NOT-NULL evidence region links. Document identity stays save-time (ADR-0001); geometry comes from a SHA-verified re-parse of the retained source artifact inside the job-mediated save.

## Scope

- ADR-0001 `docs/architecture/adr-0001-document-identity-at-save-time.md`.
- New writer `core/application/document_core_persistence.py` mapping `DocumentRepresentation` → M03 rows, idempotent rewrite semantics.
- Flag `DOCUMENT_CORE_PERSISTENCE_MODE` (`disabled|shadow`, default `disabled`) in config/runtime; kwarg on `ExtractionJobService`.
- Hook in `save_review_for_job`: parse before save, write after successful `saved` disposition, flush-before-insert, full failure containment.
- Focused tests `tests/test_document_core_persistence.py`; `docs/EXTRACTION.md` section; `.env.example`; README index row.

## Explicit non-goals

No candidate/evidence writers (M06c), no `selected_candidate_id` use, no extraction-time `Document` creation, no text persistence, no OCR/providers, no new artifact retention, no migration, no Streamlit direct-save coverage, no canonical save change, no authority.

## Progress

- [x] Task packet approved (2026-08-06) — `.agent/task_packets/m06b_document_core_persistence.md`
- [x] Branch `extract/06b-document-core-persistence` created from `new-extraction-pipeline` (base `4ffc2e3`)
- [x] ADR-0001 accepted
- [x] Flag resolution + threading (config, runtime, streamlit adapter, `.env.example`)
- [x] Writer module with idempotent rewrite + outcome/reason codes
- [x] `save_review_for_job` hook with containment + telemetry
- [x] Focused tests `tests/test_document_core_persistence.py` (12 passed)
- [x] Related + deterministic suites green (45 related; 1045 passed / 14 skipped)
- [x] Docs updated (`docs/EXTRACTION.md`, ExecPlan Validation)
- [x] Independent Tester verification (PASS — 1045 passed / 14 skipped)
- [x] Independent Reviewer approval (ready — MEDIUM: noop disposition test gap; LOW: uncommitted WT)
- [x] Commit + merge to `new-extraction-pipeline` (FF-merged at `c60b7f6`, 2026-08-06).

## Surprises & Discoveries

- (planning) Source PDF bytes ARE available at save time: `_dispose_extraction_artifacts` runs only after a successful terminal disposition (`extraction_jobs.py:919`), so Path B needs no new retention.
- (planning) The M03 schema already proves save-time identity: `pipeline_component_runs.extraction_run_id` FK requires `extraction_runs.document_id`, which exists only after save-time linking.
- (planning) M03 tables have no text columns, so "geometry only" is schema-enforced.
- (planning) Streamlit direct save (`views/process_policies_review_form.py:966`) has no artifact bytes; M06b covers only the durable job-mediated flow.
- (implementation) Persistence mutations use `session.begin_nested()` (SAVEPOINT) so a mid-write failure rolls back only document-core rows and cannot poison the outer save unit of work.

## Decision Log

- Decision (D-M06B-1): Implement save-time Path B persistence rather than extraction-time Document creation; record as ADR-0001.
  Rationale: bytes are retrievable at save; extraction-time Documents would change provenance semantics and create rows for never-saved uploads, contradicting current disposal/audit behavior. Save-time is sufficient for M06c evidence.
- Decision (D-M06B-2): Hook point is `ExtractionJobService.save_review_for_job` only, after `saved` disposition and run/document link; Streamlit direct save is a documented gap, not a workaround target.
  Rationale: only the job flow owns durable artifacts; Streamlit is being migrated away per `htmx_jinja_migration`.
- Decision (D-M06B-3): Geometry source is a re-parse via the existing M04 `process_document_core` on artifact bytes SHA-verified against `_source_document_sha256`; missing/expired/mismatched artifact → reason-coded skip.
  Rationale: reuses the bounded, tested processor and its `CONFIGURATION_FINGERPRINT`; no new artifact kinds.
- Decision (D-M06B-4): Persist geometry only (word regions with reading order and normalized bboxes); leave `artifact_reference`, `confidence`, text out.
  Rationale: schema design intent; avoids PII-at-rest expansion before a retention decision.
- Decision (D-M06B-5): Idempotent rewrite = per-document delete (regions → pages → `document_processor` component runs) then insert, mirroring the ExtractedField rewrite pattern.
  Rationale: safe while no evidence rows exist; M06c must revisit rewrite vs append once RESTRICT evidence FKs land on real rows.
- Decision (D-M06B-6): One new independent flag `DOCUMENT_CORE_PERSISTENCE_MODE`, not an extension of `DOCUMENT_CORE_MODE`.
  Rationale: AGENTS.md requires document-core processing and document-core persistence to be independently controllable.
- Decision (D-M06B-7): Parse before the save write path; flush after save; then insert.
  Rationale: keeps heavy local work out of the widest write window and guarantees the run's `document_id` UPDATE is flushed before FK-dependent inserts.

## Validation and Acceptance

```text
pytest tests/test_document_core_persistence.py -v
# → 12 passed

pytest tests/test_document_core_shadow.py tests/test_policy_number_shadow.py tests/test_extraction_runs.py -v
# → 45 passed

pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
# → 1045 passed, 14 skipped

git diff --check
# → clean
```

No migration commands (no schema change). Live accuracy intentionally skipped: no provider behavior changes.

Worker confirmation:
- Flag-disabled path performs no document-core parse and writes zero M03 rows.
- No text column exists on persisted pages/regions; telemetry allowlist excludes document content, filenames, and PII.
- Canonical save disposition/message/policy data unchanged under shadow success and failure containment.

## Rollback

- Runtime: `DOCUMENT_CORE_PERSISTENCE_MODE=disabled` (immediate).
- Data: optional delete in FK order (regions → pages → component runs); rows are inert shadow data.
- Code: revert milestone branch; no schema rollback needed.

## Outcomes & Retrospective

(Complete at closure. M06c candidate + evidence persistence requires a separate approved packet.)

## Approval record

- **Packet:** `.agent/task_packets/m06b_document_core_persistence.md`
- **Approved by:** user (explicit chat approval)
- **Approved at:** 2026-08-06
- **Scope approved:** M06b save-time Path B including D-M06B-1..7 and ADR-0001
- **Authority effect:** `shadow`
- **Implementation authorized:** yes


