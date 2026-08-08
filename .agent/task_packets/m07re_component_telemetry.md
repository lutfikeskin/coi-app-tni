# Task Packet — M07R-E Component telemetry

Status: **APPROVED FOR IMPLEMENTATION.**

## Identity and objective

- **Milestone:** M07R-E — component telemetry.
- **Base:** create `extract/07re-component-telemetry` from
  `new-extraction-pipeline` at `eefcb23153610cccccbc1e862f807488dd448035`.
- **Objective:** On shadow-enabled job-mediated saves, make each persisted
  `pipeline_component_runs.duration_ms` describe completed component work and
  link its existing value-free persistence AppEvent to that row through
  `component_run_id`.
- **Authority / flags / schema:** none changed; no migration.

## Binding decisions

1. This is **M07R-E only**. Do not implement M07R-F executor flag parity,
   cross-request parsing, or a parse cache.
2. `document_processor` duration is wall time from entry to
   `_append_document_core_rows` through its final flush (pages and regions).
3. `field_extractor` duration is wall time from before `spec.extract` through
   `_write_candidates_and_evidence` (extraction plus durable writes).
4. Add `component_run_id: int | None = None` to
   `DocumentCorePersistenceOutcome` and `CandidatePersistenceOutcome`. Set it
   only for `status == "persisted"`; skipped and failed outcomes keep `None`.
5. Add the integer `component_run_id` only to successful
   `document_core_persistence_observed` and
   `candidate_persistence_observed` metadata. Telemetry remains value-free:
   never add values, source text, filenames, document bytes, hashes, VINs,
   names, policy text, or exception details.
6. Keep existing `DOCUMENT_CORE_MODE` and `CANDIDATE_GENERATION_MODE`
   disabled/shadow behavior unchanged. Gemini remains the authoritative
   baseline and canonical save disposition/message/policy data is unchanged.
7. ADR-0001 remains binding: save-time SHA verification and artifact re-parse
   remain in place. Do not alter parse paths.
8. Create the M07R-E ExecPlan and correct stale M07R-D status to **MERGED** in
   the alignment map and ExecPlan index.

## Allowed scope

- `core/application/document_core_persistence.py`
- `core/application/candidate_persistence.py`
- `core/application/extraction_jobs.py` (outcome threading and event emitters)
- `tests/test_document_core_persistence.py`
- `tests/test_candidate_persistence.py`
- `docs/EXTRACTION.md`
- `docs/architecture/nep_architecture_alignment.md`
- `docs/execplans/README.md`
- `docs/execplans/insurance_document_intelligence_m07re_component_telemetry.md` (new)
- this packet and its approval record

## Non-goals

No Alembic changes, new tables/columns/flags, telemetry dashboard or
`telemetry_queries.py` work, extraction-path event schema changes, Streamlit
direct-save coverage, M07R-C2, M08b/M08d, selected-candidate writes, provider
calls, authority promotion, or change to canonical save behavior.

## Required tests and acceptance

- Successful document-core persistence returns a matching component-run ID;
  its `document_processor` row has duration set after durable work; its event
  contains the same ID.
- Successful candidate persistence proves the same for a `field_extractor`,
  with duration covering extraction plus writes.
- Skipped/failed outcomes expose no fabricated ID; disabled flags still write
  no DI rows or persistence telemetry.
- Existing append-only re-save, baseline-containment, and evidence behavior
  remain intact.
- `alembic heads` remains `s5t6u7v8w9x0`; prior migrations are untouched.
- Run:

  ```text
  pytest tests/test_document_core_persistence.py -v
  pytest tests/test_candidate_persistence.py -v
  pytest tests/test_stamp_alembic_head.py tests/test_candidate_evidence_schema.py -v
  pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
  ```

Live accuracy and browser checks are out of scope. Timer arithmetic has
negligible cost and introduces no external provider/OCR call.

## Stop conditions and rollback

Stop if satisfying this packet requires schema work, an old migration edit,
authority/flag change, parsing-path/ADR change, or broader telemetry work.
Rollback is a revert of the milestone commit; no schema downgrade or flag
rollback is needed.

## Follow-on (not authorized)

M07R-F: executor `extraction_plan_mode` parity and in-request parse dedup only;
explicitly do not eliminate extraction-to-save re-parsing while ADR-0001 holds.
