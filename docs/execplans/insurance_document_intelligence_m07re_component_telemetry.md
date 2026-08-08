# M07R-E component telemetry

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). Keep its `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` current. The milestone has no authority effect: Gemini remains the sole authoritative extraction baseline, and document-core/candidate persistence remains disabled by default or shadow-only.

## Purpose / Big Picture

Save-time document-core and candidate persistence already create `pipeline_component_runs` rows and value-free observation events, but each run's duration was recorded before the durable pages, regions, candidates, and evidence finished. This milestone makes the duration an honest wall-clock measure of the completed component work and links each successful persistence event to the exact component row through its integer ID. Operators can therefore correlate a value-free persistence observation with its completed run without receiving document values or changing the canonical save.

The observable proof is the focused persistence suite: successful shadow saves return the component ID, the database row has a completed duration, and the matching persistence event carries the same ID. Disabled, skipped, and failed paths continue to write no new DI rows and expose no fabricated ID.

## Progress

- [x] (2026-08-08) Confirmed branch `extract/07re-component-telemetry`, base `new-extraction-pipeline` at `eefcb23153610cccccbc1e862f807488dd448035`, and the approved packet/approval record.
- [x] (2026-08-08) Updated document-core and field-extractor persistence outcomes and component-row timing; successful outcomes now carry the persisted component ID.
- [x] (2026-08-08) Threaded component IDs through job-mediated save outcomes and added them only to successful value-free persistence telemetry.
- [x] (2026-08-08) Added focused tests for completed durations, event linkage, disabled telemetry, and absent IDs on skipped/failed outcomes.
- [x] (2026-08-08) Updated extraction documentation, alignment status, and the ExecPlan index; corrected M07R-D to MERGED.
- [x] (2026-08-08) Focused persistence checks passed: document-core 13 passed; candidate persistence 82 passed.
- [x] (2026-08-08) Schema/head checks passed: `alembic heads` reported `s5t6u7v8w9x0`; stamp and candidate-evidence checks 4 passed.
- [x] (2026-08-08) Required non-browser deterministic suite passed: 1426 passed, 14 skipped.
- [x] (2026-08-08) Re-ran all required focused and non-browser checks after the processor-timer entry correction; results remained green.
- [x] (2026-08-08) Created reviewable implementation, documentation, and verification commits through `e21f45f`; no merge or authority promotion performed.

## Surprises & Discoveries

- Observation: the existing component duration was assigned while constructing the component row, before pages/regions or candidates/evidence were flushed.
  Evidence: prior implementations used `write_started` immediately before constructing `PipelineComponentRun`; the new tests assert the persisted duration is non-NULL after all rows are written.
- Observation: the repository's working tree contained the approved packet and approval record as pre-existing untracked files.
  Evidence: the starting `git status --short --branch` listed only `.agent/task_packets/m07re_component_telemetry.md` and `.agent/task_packets/m07re_component_telemetry_approval.md`; implementation commits intentionally leave them untouched.

## Decision Log

- Decision: measure document-core time from `_append_document_core_rows` entry through the final flush, including pages and regions.
  Rationale: the packet defines completed component work as the durable document-core operation, not the earlier run lookup or later telemetry call.
  Date/Author: 2026-08-08 / Worker.
- Decision: measure field-extractor time from immediately before `spec.extract` through `_write_candidates_and_evidence`, including extraction and durable candidate/evidence writes.
  Rationale: the packet explicitly requires extraction work and writes to be covered by the component duration.
  Date/Author: 2026-08-08 / Worker.
- Decision: initialize the new component row with no duration, then set the duration and flush after durable rows are flushed.
  Rationale: this prevents the persisted duration from describing only row construction and ensures the completed value itself is persisted.
  Date/Author: 2026-08-08 / Worker.
- Decision: include `component_run_id` conditionally only for `status == "persisted"` outcomes.
  Rationale: skipped and failed outcomes have no completed component row and must not fabricate an identifier; the event remains value-free.
  Date/Author: 2026-08-08 / Worker.
- Decision: make no Alembic, ORM schema, flag, parse-path, cross-request, or canonical-save changes.
  Rationale: M07R-E is telemetry linkage only and ADR-0001 still requires save-time SHA verification and artifact re-parse.
  Date/Author: 2026-08-08 / Worker.

## Outcomes & Retrospective

Implementation is complete and the packet-required validation is green: focused document-core (13) and candidate (82) suites passed, schema/head checks passed with Alembic head `s5t6u7v8w9x0`, documentation contracts passed (11), and the non-browser deterministic suite passed with 1426 passed and 14 skipped. Commits `2b079c0`, `df5a0ca`, `efb3ed1`, `bf05678`, and `e21f45f` contain the implementation and documentation/plan changes. No live provider or browser check is part of this milestone.

## Context and Orientation

`core/application/document_core_persistence.py` owns the save-time geometry-only writer. Its `persist_document_core` function creates one `document_processor` component row and appends pages and geometry-only regions inside a SAVEPOINT. `core/application/candidate_persistence.py` owns the generalized per-field writer. Its `persist_field_candidates` function extracts one field's candidates and then writes one `field_extractor` component row plus candidate/evidence rows inside a SAVEPOINT. `core/application/extraction_jobs.py` prepares the retained artifact representation, calls those writers during job-mediated review saves, and emits the existing value-free `document_core_persistence_observed` and `candidate_persistence_observed` events.

The component ID is an ordinary integer primary-key value already present in `pipeline_component_runs`; no database column or migration is added. It is carried in `DocumentCorePersistenceOutcome` and `CandidatePersistenceOutcome` only when persistence succeeds. Telemetry metadata remains an allowlist: the new ID joins statuses, counts, implementation identities, durations, zero provider/retry/cost fields, and reason codes, but never source text, extracted values, filenames, bytes, hashes, VINs, names, policy text, or exception details.

The two existing persistence modes remain independently controlled. `DOCUMENT_CORE_PERSISTENCE_MODE` and `CANDIDATE_PERSISTENCE_MODE` accept `disabled` or `shadow`, default to `disabled`, and are not changed by this milestone. Gemini's baseline tuple, canonical policy save, disposition/message, and immutable history remain unchanged. M07R-F, cross-request parse caching, executor flag parity, and broader telemetry/dashboard work are not part of this plan.

## Plan of Work

In `core/application/document_core_persistence.py`, add an optional component ID to the outcome. Start the document-processor timer at `_append_document_core_rows` entry, leave the new component row's duration unset while pages and regions are appended, and set/flush the completed duration after the final durable rows flush. Return the component ID with the counts and copy it into only the persisted outcome.

In `core/application/candidate_persistence.py`, add the same optional ID to the candidate outcome. Start a component timer immediately before `spec.extract`, pass it into `_write_candidates_and_evidence`, leave the row duration unset while candidates and evidence are written, and set/flush the completed duration after the final durable write. Return the ID in the successful outcome; extractor and persistence failures remain ID-free.

In `core/application/extraction_jobs.py`, copy successful writer IDs while threading outcomes through `_document_core_persistence_outcome_after_save`. Extend each existing persistence event's metadata conditionally for successful outcomes only. Do not alter the disabled/shadow mode gates or the source artifact verification/re-parse path.

In the two focused test modules, verify direct successful persistence IDs and non-NULL completed durations, job-mediated event-to-row ID equality, disabled mode absence of persistence events, and ID absence on skipped/failed outcomes. Preserve existing append-only, evidence, baseline-containment, and resolution-null assertions.

Update `docs/EXTRACTION.md` with the telemetry contract, correct M07R-D's stale status in `docs/architecture/nep_architecture_alignment.md` and `docs/execplans/README.md`, and keep this plan as the living implementation record. No migration or schema file is allowed.

## Concrete Steps

Run from `/Users/lutfikeskin/Documents/GitHub/coi-app-tni`:

    .venv/bin/pytest tests/test_document_core_persistence.py -v
    .venv/bin/pytest tests/test_candidate_persistence.py -v
    .venv/bin/pytest tests/test_stamp_alembic_head.py tests/test_candidate_evidence_schema.py -v
    .venv/bin/pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e

The first two commands are the focused implementation checks. The third must continue to report Alembic head `s5t6u7v8w9x0` and preserve the M07R-D schema tests. The final command is the required non-browser deterministic closure suite; record its pass/skip/failure counts exactly. Live accuracy and browser checks are intentionally skipped.

Observed results on 2026-08-08 were 13 passed, 82 passed, 4 passed, and 1426 passed / 14 skipped respectively; `.venv/bin/alembic heads` separately reported `s5t6u7v8w9x0`.

Before each commit, run `git diff --check`, inspect `git diff --stat`, and verify that no Alembic file, provider adapter, authority flag, parse path, or unrelated user file is staged. The implementation commits are `2b079c0` (`feat(extraction): link component telemetry to completed runs`) and `e21f45f` (`fix(extraction): start processor timer at append entry`); documentation/plan commits are `df5a0ca`, `efb3ed1`, and `bf05678`.

## Validation and Acceptance

Direct document-core persistence must return `status == "persisted"` and a non-NULL `component_run_id`; the corresponding `document_processor` row must have that same ID and a non-NULL `duration_ms` after page and region writes. A shadow job save must emit one `document_core_persistence_observed` event whose successful metadata ID equals that row.

Direct candidate persistence and a shadow job save must provide the analogous `field_extractor` ID and completed duration. Each successful per-field candidate event may carry only its own component ID, and the nine emitted IDs must correspond to the nine persisted field-extractor rows.

Skipped and failed outcomes must retain `component_run_id is None`. With either persistence mode disabled, no corresponding DI rows or persistence telemetry events may be produced. Existing tests must continue to prove append-only re-save, evidence lineage, baseline save disposition/message/policy behavior, and NULL selected-candidate/resolution fields. `alembic heads` and its stamp test must remain `s5t6u7v8w9x0`; no old migration may change.

## Idempotence and Recovery

The change is additive at the application-contract and telemetry layers. Re-running tests is safe because their temporary databases are isolated. If the milestone must be rolled back before integration, revert the implementation commit and the documentation commit on `extract/07re-component-telemetry`; there is no schema downgrade and no flag rollback. Gemini remains the baseline and shadow persistence can be disabled immediately through the existing modes. Do not merge the branch, change authority, or start M07R-F as part of rollback or recovery.

## Artifacts and Notes

No source documents, provider payloads, credentials, extracted values, telemetry caches, generated PDFs, or database artifacts are added. The approved packet and approval record remain pre-existing task-control files and are intentionally not included in the implementation commits.

## Interfaces and Dependencies

The final persistence outcome contracts include:

    @dataclass(frozen=True)
    class DocumentCorePersistenceOutcome:
        status: str
        reason_code: str | None
        component_run_id: int | None = None
        ...

    @dataclass(frozen=True)
    class CandidatePersistenceOutcome:
        status: str
        reason_code: str | None
        component_run_id: int | None = None
        ...

`component_run_id` is an integer existing primary-key reference carried only by successful outcomes and successful persistence event metadata. `PipelineComponentRun.duration_ms` remains nullable for legacy rows and is populated after the current run's durable work completes. SQLAlchemy SAVEPOINT containment, existing extractor specs, `time.perf_counter`, and the existing `core.telemetry.log_event` allowlist are the only dependencies introduced.

## Change Note

2026-08-08: Created the M07R-E living plan with the approved telemetry/timing scope, implementation evidence, and explicit M07R-F/parse-path/schema non-goals.
2026-08-08: Recorded focused, schema/head, documentation-contract, and non-browser deterministic validation plus commits `2b079c0` and `df5a0ca`.
2026-08-08: Corrected the processor timer to begin at `_append_document_core_rows` entry, re-ran the required checks successfully, and recorded final implementation commit `e21f45f`.
