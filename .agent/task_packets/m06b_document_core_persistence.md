# Task Packet — M06b Save-Time Path B Document-Core Persistence

Status: **APPROVED FOR IMPLEMENTATION (2026-08-06, explicit user approval of D-M06B-1 through D-M06B-7 and ADR-0001)**

## Task identity

- Milestone: M06b — save-time Path B document-core persistence (walking-skeleton persistence leg)
- Task: Persist provider-neutral `pipeline_component_runs` + `document_pages` + `document_regions` (geometry only) at save time, flag-gated and shadow-only, from a re-parse of the retained source artifact
- Repository: `lutfikeskin/coi-app-tni`
- Base branch: `new-extraction-pipeline` (tip `4ffc2e3`)
- Milestone branch: `extract/06b-document-core-persistence`
- Authority effect: `shadow` (persistence-only observation; canonical save semantics unchanged)
- Checklist coverage required: schema | security | cost/latency | docs/ExecPlan | authority/flags | rollback | merge evidence

## Required reading

1. `AGENTS.md` (M03–M06, feature flags, database evolution, security)
2. Accepted ADR: none yet — this packet delivers ADR-0001 (document identity at save time)
3. Active ExecPlan: `docs/execplans/insurance_document_intelligence_m06b_document_core_persistence.md` (draft below; Worker instantiates)
4. Architecture roadmap sections: provider-neutral pages/regions; candidate validation and evidence
5. Relevant implementation files:
   - `core/application/extraction_jobs.py` (`ExtractionJobService.save_review_for_job`, `_dispose_extraction_artifacts`, `source_artifact_for_job` retry pattern at lines 347–357)
   - `core/application/document_provenance.py` (`persist_extraction_document`, run linking, ExtractedField rewrite pattern at lines 141–149)
   - `core/application/extraction_runs.py` (`apply_run_entity_links`)
   - `modules/extraction/document_core_processor.py` (`process_document_core`, limits, `CONFIGURATION_FINGERPRINT`)
   - `core/document_intelligence_contracts.py` (`DocumentRepresentation`, `DocumentPage`, `DocumentRegion`, `ProcessorIdentity`)
   - `core/database.py` (`PipelineComponentRun` :680, `DocumentPage` :712, `DocumentRegion` :735)
   - `core/platform/config.py` (mode resolvers, `RuntimeSettings`)
   - `core/platform/runtime.py` (`AppRuntime.extraction_jobs` :218–223 — sole `ExtractionJobService` construction site)
6. Relevant tests: `tests/test_document_core_schema.py`, `tests/test_document_core_shadow.py`, `tests/test_policy_number_shadow.py`, `tests/test_extraction_runs.py`
7. Database/security docs: `docs/DATABASE.md`, `docs/SECURITY.md`, `docs/EXTRACTION.md`

## Verified current behavior

- Entry point: durable saves flow through `ExtractionJobService.save_review_for_job` → `PolicyReviewService.save_reviewed(commit=False)` → `PolicyPersistence` → `DocumentProvenanceService.persist_extraction_document`, all in one caller-owned unit of work.
- Current authoritative path: Gemini one-shot pipeline; M04/M06a shadows are in-memory, telemetry-only, hooked in `ExtractionService.process_pdf` after baseline success.
- Current persistence: `Document`, `ExtractedField`, run links are written at save. M03 tables (`pipeline_component_runs`, `document_pages`, `document_regions`) and M05 tables have **zero runtime writers**.
- Source bytes: retained as a quarantined→ready `Artifact` (kind `pdf_upload`, TTL 24h) and disposed by `_dispose_extraction_artifacts(job)` only after a terminal review decision (`extraction_jobs.py:919, 959, 295`). Bytes are therefore retrievable inside `save_review_for_job` before disposal.
- Streamlit direct save (`views/process_policies_review_form.py:966`) has no artifact bytes; it bypasses the job service.
- Current feature flags: `DOCUMENT_CORE_MODE`, `CANDIDATE_GENERATION_MODE`, `SHADOW_FIELD_COMPARISON_MODE` — all `disabled|shadow`, default `disabled`, resolved in `core/platform/config.py`.
- Known limitations: `extraction_candidate_evidence.region_id` NOT NULL blocks candidate/evidence persistence until regions exist (this packet's purpose); `pipeline_component_runs` FK requires `extraction_runs.document_id` set first.

## Objective

> After a successful job-mediated save with `DOCUMENT_CORE_PERSISTENCE_MODE=shadow`, the saved document has one `pipeline_component_runs` row (component_type `document_processor`), one `document_pages` row per page, and geometry-only `document_regions` rows, produced from a SHA-verified re-parse of the retained source artifact — idempotent on re-save, invisible when disabled, and never able to fail the save.

## Scope

Allowed files/modules:

- `core/application/document_core_persistence.py` (new writer module)
- `core/application/extraction_jobs.py` (hook in `save_review_for_job` + constructor kwarg)
- `core/platform/config.py` (`resolve_document_core_persistence_mode`, `RuntimeSettings` field)
- `core/platform/runtime.py` (pass mode at `ExtractionJobService` construction, line ~223)
- `core/platform/streamlit_adapter.py` (only if settings threading requires it, following the M06a pattern)
- `.env.example`
- `tests/test_document_core_persistence.py` (new)
- `docs/EXTRACTION.md`, `docs/architecture/adr-0001-document-identity-at-save-time.md` (new), `docs/execplans/insurance_document_intelligence_m06b_document_core_persistence.md` (new), `docs/execplans/README.md` (index row)

Expected additions or changes:

- New flag `DOCUMENT_CORE_PERSISTENCE_MODE` (`disabled|shadow`, default `disabled`), resolver + `RuntimeSettings` + wiring into `ExtractionJobService`.
- New application function, e.g. `persist_document_core(session, *, document, extraction_run_id, representation) -> DocumentCorePersistenceOutcome`, that maps the M02 `DocumentRepresentation` into M03 ORM rows.
- Hook in `save_review_for_job`: when mode is `shadow`, fetch source artifact bytes (existing `source_artifact_for_job` + `artifact_store.get` pattern) and parse via `process_document_core` **before** invoking `save_reviewed`; after a successful save with disposition `saved` and a linked run/document, flush the session, then write rows. Entire hook wrapped so no failure can affect the save result.
- SHA-256 gate: artifact `sha256` must equal the payload `_source_document_sha256`; mismatch → skip with reason code.
- Idempotent rewrite: delete this document's prior `document_regions` → `document_pages` → `document_processor` component runs, then insert fresh (mirrors the ExtractedField delete-and-rewrite pattern). Safe now because no evidence rows can reference regions yet.
- Telemetry event (e.g. `document_core_persistence_observed`) with allowlisted fields: status, reason code, page/region counts, duration_ms — never text, filenames, or PII.

## Non-goals

Do not:

- write `extraction_candidates` or `extraction_candidate_evidence` rows (deferred to M06c);
- touch `extracted_fields.selected_candidate_id` or any M05 resolution column;
- create `Document` rows at extraction time or change when/what `DocumentProvenanceService` writes;
- persist native text, region text, page images, or `artifact_reference` values;
- add OCR, new providers, or new artifact retention (bytes are read transiently and not re-stored);
- hook the Streamlit direct save path (no durable bytes exist there — recorded as a documented limitation, not worked around);
- add a migration or alter any table;
- change canonical save behavior;
- remove the current Gemini baseline;
- add unrelated future architecture.

## Architecture invariants

- Provider outputs map into provider-neutral contracts (`DocumentRepresentation` → M03 rows; PyMuPDF stays inside the M04 processor).
- Missing evidence does not become invented data (parse failure/missing artifact → no rows + reason code, never partial fabrication).
- New behavior defaults to disabled; shadow mode never alters the save result, message, disposition, or policy data.
- Previous extraction and policy history remains immutable.
- No external provider calls occur; the local PyMuPDF parse happens before the write phase and no new provider/network call is introduced inside the transaction.
- Tenant boundaries: all rows carry `document.tenant_id`; composite FKs enforce consistency.
- Old Alembic revisions are immutable (no migration in this packet).

## Expected interfaces

```python
# core/application/document_core_persistence.py
@dataclass(frozen=True)
class DocumentCorePersistenceOutcome:
    status: str            # "persisted" | "skipped" | "failed"
    reason_code: str | None  # e.g. "flag_disabled", "artifact_unavailable",
                             # "sha256_mismatch", "parse_failed", "run_not_linked"
    page_count: int = 0
    region_count: int = 0
    duration_ms: int | None = None

def persist_document_core(
    session,
    *,
    document,                      # core.database.Document (already flushed)
    extraction_run_id: int,
    representation,                # core.document_intelligence_contracts.DocumentRepresentation
) -> DocumentCorePersistenceOutcome:
    """Idempotently rewrite this document's document-core rows in the caller's unit of work."""
```

`ExtractionJobService.__init__` gains `document_core_persistence_mode: str = "disabled"` keyword; `AppRuntime.extraction_jobs` passes `self._settings.document_core_persistence_mode`.

## Database impact

- New migration required: **no** — exercises existing M03 tables (`o1p2q3r4s5t6`) exactly as shipped.
- Tables written (first runtime writers): `pipeline_component_runs`, `document_pages`, `document_regions`.
- Columns: geometry/identity columns only; `document_pages.artifact_reference` and `document_regions.confidence` stay NULL; `native text is never persisted` (tables have no text columns by design).
- Constraints exercised: composite tenant FKs; `uq_document_pages_document_page`; bbox check constraints (processor already normalizes to [0,1]).
- Ordering constraint: `pipeline_component_runs` FK `(tenant_id, document_id, extraction_run_id)` requires the run's `document_id` UPDATE to be flushed before inserts — Worker must `session.flush()` after save completes, before writing rows.
- Backfill: none. Upgrade/downgrade: n/a. 
- Tenant isolation: rows copy `document.tenant_id`; test asserts consistency.
- Binary/artifact handling: bytes read via existing authorized `ArtifactStore` path; not persisted anywhere new.

## Feature flags and authority

- Flag: `DOCUMENT_CORE_PERSISTENCE_MODE`
- Default: `disabled`
- Disabled behavior: byte-for-byte current save behavior; no artifact read, no parse, no rows, no telemetry event (or a no-op), no dependency on M03 tables beyond their existing presence in shared schema.
- Shadow behavior: rows written post-save in the same unit of work; save outcome identical whether the writer succeeds, skips, or fails.
- Promotion not included: nothing reads these rows for canonical purposes; Gemini remains sole authority; `SHADOW`-mode output is observational.

## Telemetry

Record per attempt: stage (`document_core_persistence`), implementation name/version (`pymupdf` + library version) and `CONFIGURATION_FINGERPRINT` (also stored on the component-run row), latency (parse + write `duration_ms`), result status, reason code, page/region counts, attempt number (retries are new rows only via re-save; the writer itself does not retry). No tokens/cost (no provider). No document text, filenames, or PII in any event.

## Test matrix

| Case | Test type | Expected result |
|---|---|---|
| Success (shadow, job save) | integration (in-memory DB) | component run + N pages + M regions exist; tenant-consistent; save result unchanged |
| Empty/missing (zero-page PDF or no regions) | unit/integration | pages persisted, zero regions, status `persisted`, no error |
| Invalid (malformed PDF / parse failure) | integration | status `failed`, reason `parse_failed`, save succeeds, no partial rows |
| Duplicate/idempotent (re-save same document+run) | integration | rewrite: old rows replaced, counts stable, no unique-constraint error |
| Feature flag disabled | integration | zero rows, zero artifact reads, save result byte-identical |
| Provider failure (artifact missing/expired) | integration | status `skipped`, reason `artifact_unavailable`, save succeeds |
| SHA mismatch | unit | status `skipped`, reason `sha256_mismatch`, no rows |
| Tenant mismatch | unit | writer refuses rows whose tenant differs from document tenant |
| Baseline unchanged | regression | `save_review_for_job` disposition/message/policy_id identical flag on vs off; M04/M06a suites untouched |
| Evidence integrity | assertion | no text/PII in any persisted column or telemetry payload |
| Migration | n/a | no schema change; existing `test_document_core_schema.py` still green |

## Verification commands

```text
pytest tests/test_document_core_persistence.py -v
pytest tests/test_document_core_shadow.py tests/test_policy_number_shadow.py tests/test_extraction_runs.py -v
pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
```

Additional commands:

```text
git diff --check
```

No migration commands (no schema change). Live accuracy intentionally skipped: no provider behavior changes.

## Acceptance criteria

- [ ] ADR-0001 (document identity at save time) written and indexed.
- [ ] `DOCUMENT_CORE_PERSISTENCE_MODE` resolver + threading, defaulting disabled, both states tested.
- [ ] Shadow save produces component run, pages, geometry-only regions with correct fingerprint/version and tenant consistency.
- [ ] Re-save of the same document is an idempotent rewrite.
- [ ] Artifact-missing, SHA-mismatch, parse-failure, and noop/discard dispositions all leave the save untouched with reason-coded telemetry.
- Baseline remains available.
- Canonical save behavior is unchanged.
- Required tests pass (focused + deterministic suite).
- Documentation and ExecPlan are updated.
- Rollback is documented.

## Stop conditions

Stop when:

- repository contradicts the packet (e.g. a second `ExtractionJobService` construction site or an existing M03 writer appears);
- an old migration would need editing;
- authority would change (anything starts *reading* these rows for canonical decisions);
- the flag cannot reach `save_review_for_job` without refactoring unrelated wiring;
- Streamlit-path coverage is demanded (that is a scope change requiring a new packet or ADR revision);
- rollback cannot be defined.

## Rollback

- Runtime: set `DOCUMENT_CORE_PERSISTENCE_MODE=disabled` (immediate; restores exact current behavior; no reader depends on rows).
- Data: written rows are inert shadow data; if removal is desired, delete in FK order `document_regions` → `document_pages` → `pipeline_component_runs` (no evidence rows can reference them in M06b).
- Code: revert milestone branch commits; no schema rollback exists or is needed.
- Gemini baseline untouched throughout.

## Required final report

Standard 12-point Worker report per template, including explicit confirmation that flag-disabled behavior required no M03 access and that no text column or telemetry field carries document content.
