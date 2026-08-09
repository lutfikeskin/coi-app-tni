# M07R-E component telemetry

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). Keep its `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` current. The milestone has no authority effect: Gemini remains the sole authoritative extraction baseline, and document-core/candidate persistence remains disabled by default or shadow-only.

## Purpose / Big Picture

Save-time document-core and candidate persistence already create `pipeline_component_runs` rows and value-free observation events, but each run's duration was recorded before the durable pages, regions, candidates, and evidence finished. This milestone makes the duration an honest wall-clock measure of the completed component work and links each successful persistence event to the exact component row through its integer ID. Operators can therefore correlate a value-free persistence observation with its completed run without receiving document values or changing the canonical save.

The observable proof is the focused persistence suite: successful shadow saves return the component ID, the database row has a completed duration, and the matching persistence event carries the same ID. Disabled, skipped, and failed paths continue to write no new DI rows and expose no fabricated ID.

## Progress

- [x] (2026-08-08) Confirmed branch `extract/07re-component-telemetry`, whose historical base lineage included the local M07R-D merge `eefcb23153610cccccbc1e862f807488dd448035`, and the approved packet/approval record. This was not the later NEP integration commit.
- [x] (2026-08-08) Updated document-core and field-extractor persistence outcomes and component-row timing; successful outcomes now carry the persisted component ID.
- [x] (2026-08-08) Threaded component IDs through job-mediated save outcomes and added them only to successful value-free persistence telemetry.
- [x] (2026-08-08) Added focused tests for completed durations, event linkage, disabled telemetry, and absent IDs on skipped/failed outcomes.
- [x] (2026-08-08) Updated extraction documentation, alignment status, and the ExecPlan index; corrected M07R-D to MERGED.
- [x] (2026-08-08) Focused persistence checks passed: document-core 13 passed; candidate persistence 82 passed.
- [x] (2026-08-08) Schema/head checks passed: `alembic heads` reported `s5t6u7v8w9x0`; stamp and candidate-evidence checks 4 passed.
- [x] (2026-08-08) Required non-browser deterministic suite passed: 1426 passed, 14 skipped.
- [x] (2026-08-08) Re-ran all required focused and non-browser checks after the processor-timer entry correction; results remained green.
- [x] (2026-08-08) Created reviewable implementation, documentation, and verification commits through `e21f45f`; no merge or authority promotion performed.
- [x] (2026-08-08) Accepted parent-review remediation findings REV-M07RE-001 through REV-M07RE-004 without broadening M07R-E; the exact approved packet and approval record are now tracked on this branch.
- [x] (2026-08-08) Changed job-mediated persistence observations to durable caller-owned `AppEvent` rows with `commit=False`, preserving the structured log and rollback containment.
- [x] (2026-08-08) Added deterministic clock/timestamp tests proving extraction and final geometry/evidence flushes are included and `completed_at` follows finalized duration.
- [x] (2026-08-08) Re-ran focused remediation checks successfully: document-core 15 passed and candidate persistence 83 passed.
- [x] (2026-08-08) Re-ran documentation contracts (11 passed) and schema/head checks (4 passed); Alembic head remained `s5t6u7v8w9x0`.
- [x] (2026-08-08) Re-ran the required non-browser suite: 1429 passed and 14 skipped.
- [x] (2026-08-09) Confirmed M07R-D integration to `new-extraction-pipeline` through GitHub PR #24 at integration commit `c9db5d1`.
- [x] (2026-08-09) Completed recovery validation: focused checks 115 passed; the full deterministic suite passed 1471 with 14 skipped, including 42 Chromium tests; no live/provider checks were run.
- [x] (2026-08-09) Received independent gates: Reviewer **READY**, Security **APPROVE**, and Performance **APPROVE**. The SQLite probe measured base 91.78 ms versus M07R-E 93.48 ms (+1.70 ms / +1.85%); PostgreSQL measurement is deferred to M01/M08.
- [x] (2026-08-09) M07R-E is implemented and independently verified, pending PR/merge. M07R-F remains deferred.

## Surprises & Discoveries

- Observation: the existing component duration was assigned while constructing the component row, before pages/regions or candidates/evidence were flushed.
  Evidence: prior implementations used `write_started` immediately before constructing `PipelineComponentRun`; the new tests assert the persisted duration is non-NULL after all rows are written.
- Observation: the repository's working tree contained the approved packet and approval record as pre-existing untracked files.
  Evidence: the starting `git status --short --branch` listed only `.agent/task_packets/m07re_component_telemetry.md` and `.agent/task_packets/m07re_component_telemetry_approval.md`; implementation commits intentionally leave them untouched.
- Observation: `core.telemetry.persist_event` commits by default, so it could not be used directly inside the save service without violating caller-owned transaction boundaries.
  Evidence: `core/telemetry.py` passes `commit=True` to `TelemetryService.record_event` unless a caller overrides it; remediation uses `record_event(commit=False)` from `core/application/extraction_jobs.py` and verifies rollback in `test_persistence_observation_uses_caller_owned_transaction`.
- Observation: the completed component-row duration and the returned persistence-outcome duration have different boundaries.
  Evidence: the component row measures only component work, while the outcome also includes surrounding persistence-service overhead; tests assert the row duration covers the required marker and does not exceed the outer outcome duration.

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
- Decision: persist persistence observations with `TelemetryService.record_event(commit=False)` in the job service and keep `log_event` as the structured-log emission.
  Rationale: this creates the required durable `AppEvent` metadata link while leaving commit and rollback ownership with the caller's `UnitOfWork`; the default-commit `persist_event` helper would independently commit the save transaction.
  Date/Author: 2026-08-08 / Worker remediation.
- Decision: retain the static structured-log emitter surface and add instance-level durable wrappers for job-mediated calls.
  Rationale: existing telemetry allowlist tests and non-job callers can continue to exercise the log-only helper, while the actual shadow save path receives the session needed for durable persistence.
  Date/Author: 2026-08-08 / Worker remediation.
- Decision: set `completed_at` only when the component duration is finalized, and pass the pre-extraction timestamp into field-extractor row creation.
  Rationale: persisted timestamps must describe completed work rather than reuse a start timestamp; field-extractor `started_at` must also align with the approved pre-`spec.extract` boundary.
  Date/Author: 2026-08-08 / Worker remediation.

## Outcomes & Retrospective

The original six-commit M07R-E implementation remains intact and shadow-only. Remediation commit `75ba363` adds durable `AppEvent` linkage, deterministic timing-boundary assertions, and semantically completed component timestamps; the following documentation/control commit tracks the exact approved packet and approval record and updates this evidence. Recovery validation is green: focused checks 115 passed, and the full deterministic suite passed 1471 with 14 skipped, including 42 Chromium tests. Independent gates concluded Reviewer **READY**, Security **APPROVE**, and Performance **APPROVE**. The SQLite probe measured base 91.78 ms versus M07R-E 93.48 ms (+1.70 ms / +1.85%); PostgreSQL measurement is deferred to M01/M08. No live/provider checks were run. M07R-E is implemented and independently verified but remains pending PR/merge; M07R-F remains deferred. No authority promotion is included.

## Context and Orientation

`core/application/document_core_persistence.py` owns the save-time geometry-only writer. Its `persist_document_core` function creates one `document_processor` component row and appends pages and geometry-only regions inside a SAVEPOINT. `core/application/candidate_persistence.py` owns the generalized per-field writer. Its `persist_field_candidates` function extracts one field's candidates and then writes one `field_extractor` component row plus candidate/evidence rows inside a SAVEPOINT. `core/application/extraction_jobs.py` prepares the retained artifact representation, calls those writers during job-mediated review saves, and emits the existing value-free `document_core_persistence_observed` and `candidate_persistence_observed` events.

The component ID is an ordinary integer primary-key value already present in `pipeline_component_runs`; no database column or migration is added. It is carried in `DocumentCorePersistenceOutcome` and `CandidatePersistenceOutcome` only when persistence succeeds. Telemetry metadata remains an allowlist: the new ID joins statuses, counts, implementation identities, durations, zero provider/retry/cost fields, and reason codes, but never source text, extracted values, filenames, bytes, hashes, VINs, names, policy text, or exception details.

The two existing persistence modes remain independently controlled. `DOCUMENT_CORE_PERSISTENCE_MODE` and `CANDIDATE_PERSISTENCE_MODE` accept `disabled` or `shadow`, default to `disabled`, and are not changed by this milestone. Gemini's baseline tuple, canonical policy save, disposition/message, and immutable history remain unchanged. M07R-F, cross-request parse caching, executor flag parity, and broader telemetry/dashboard work are not part of this plan.

## Plan of Work

In `core/application/document_core_persistence.py`, add an optional component ID to the outcome. Start the document-processor timer at `_append_document_core_rows` entry, leave the new component row's duration unset while pages and regions are appended, and set/flush the completed duration after the final durable rows flush. Return the component ID with the counts and copy it into only the persisted outcome.

In `core/application/candidate_persistence.py`, add the same optional ID to the candidate outcome. Start a component timer immediately before `spec.extract`, pass it into `_write_candidates_and_evidence`, leave the row duration unset while candidates and evidence are written, and set/flush the completed duration after the final durable write. Return the ID in the successful outcome; extractor and persistence failures remain ID-free.

In `core/application/extraction_jobs.py`, copy successful writer IDs while threading outcomes through `_document_core_persistence_outcome_after_save`. Extend each existing persistence event's metadata conditionally for successful outcomes only. Record every emitted persistence observation as an `AppEvent` through `TelemetryService.record_event(commit=False)` before emitting the existing structured log, so the caller's unit of work controls commit/rollback. Do not alter the disabled/shadow mode gates or the source artifact verification/re-parse path.

In the two focused test modules, verify direct successful persistence IDs and non-NULL completed durations, job-mediated event-to-row ID equality in durable `AppEvent.metadata_json`, caller-transaction rollback, disabled mode absence of persistence events, and ID absence on skipped/failed outcomes. Use a deterministic clock to inject time into extraction and the final geometry/evidence flush, and deterministic UTC values to prove `completed_at` is later than `started_at` and is stored with finalized duration. Preserve existing append-only, evidence, baseline-containment, and resolution-null assertions.

Update `docs/EXTRACTION.md` with the telemetry contract, correct M07R-D's stale status in `docs/architecture/nep_architecture_alignment.md` and `docs/execplans/README.md`, and keep this plan as the living implementation record. No migration or schema file is allowed.

## Concrete Steps

Run from `/Users/lutfikeskin/Documents/GitHub/coi-app-tni`:

    .venv/bin/pytest tests/test_document_core_persistence.py -v
    .venv/bin/pytest tests/test_candidate_persistence.py -v
    .venv/bin/pytest tests/test_stamp_alembic_head.py tests/test_candidate_evidence_schema.py -v
    .venv/bin/pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e

The first two commands are the focused implementation checks. The third must continue to report Alembic head `s5t6u7v8w9x0` and preserve the M07R-D schema tests. The final command is the required non-browser deterministic closure suite; record its pass/skip/failure counts exactly. Live accuracy/provider checks are intentionally skipped by the milestone commands; recovery validation separately includes the Chromium deterministic tests.

Also run `.venv/bin/pytest tests/test_documentation_contracts.py -v` to verify the living plan, alignment map, extraction contract, and task-control documentation.

The pre-remediation results were 13 passed, 82 passed, 4 passed, and 1426 passed / 14 skipped; `.venv/bin/alembic heads` separately reported `s5t6u7v8w9x0`. Post-remediation results were 15 passed, 83 passed, 4 passed, 11 passed, and 1429 passed / 14 skipped respectively; `.venv/bin/alembic heads` still reported `s5t6u7v8w9x0`. Final recovery validation supersedes the closure totals: focused checks 115 passed, and the full deterministic suite passed 1471 with 14 skipped, including 42 Chromium tests. No live/provider checks were run.

Before each commit, run `git diff --check`, inspect `git diff --stat`, and verify that no Alembic file, provider adapter, authority flag, parse path, or unrelated user file is staged. The original milestone commits are `2b079c0`, `df5a0ca`, `efb3ed1`, `bf05678`, `e21f45f`, and `4936f70`. Remediation implementation commit `75ba363` contains the runtime and focused-test fixes; the following documentation/control and test-hardening commits contain this plan, the unchanged packet/approval artifacts, and skipped/failed-ID assertions. Rollback of the complete `new-extraction-pipeline..HEAD` range reverts all remediation commits and all six original M07R-E commits together.

## Validation and Acceptance

Direct document-core persistence must return `status == "persisted"` and a non-NULL `component_run_id`; the corresponding `document_processor` row must have that same ID and a non-NULL `duration_ms` after page and region writes. A shadow job save must emit one `document_core_persistence_observed` event whose successful metadata ID equals that row.

Direct candidate persistence and a shadow job save must provide the analogous `field_extractor` ID and completed duration. Each successful per-field candidate event may carry only its own component ID, and the nine emitted IDs must correspond to the nine persisted field-extractor rows.

Skipped and failed outcomes must retain `component_run_id is None`. With either persistence mode disabled, no corresponding DI rows or persistence telemetry events may be produced. Durable persistence observations must roll back with the caller UoW. Existing tests must continue to prove append-only re-save, evidence lineage, baseline save disposition/message/policy behavior, and NULL selected-candidate/resolution fields. `alembic heads` and its stamp test must remain `s5t6u7v8w9x0`; no old migration may change.

## Idempotence and Recovery

The change is additive at the application-contract and telemetry layers. Re-running tests is safe because their temporary databases are isolated. If the branch must be rolled back before integration, revert the remediation commits and the six original M07R-E commits (`2b079c0`, `df5a0ca`, `efb3ed1`, `bf05678`, `e21f45f`, and `4936f70`) in reverse order, or revert the complete `new-extraction-pipeline..HEAD` range after recording the exact final tip. There is no schema downgrade and no flag rollback. Gemini remains the baseline and shadow persistence can be disabled immediately through the existing modes. Do not merge the branch, change authority, or start M07R-F as part of rollback or recovery.

## Artifacts and Notes

No source documents, provider payloads, credentials, extracted values, telemetry caches, generated PDFs, or database artifacts are added. The exact approved packet and approval record are tracked task-control artifacts on this branch; their approved substance is unchanged.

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

`component_run_id` is an integer existing primary-key reference carried only by successful outcomes and successful persistence event metadata. `PipelineComponentRun.duration_ms` remains nullable for legacy rows and is populated after the current run's durable work completes; `completed_at` is assigned in the same finalization step. Job-mediated events use `TelemetryService.record_event(commit=False)` so the caller's `UnitOfWork` owns durability. SQLAlchemy SAVEPOINT containment, existing extractor specs, `time.perf_counter`, and the existing `core.telemetry.log_event` allowlist are the only dependencies introduced.

## Change Note

2026-08-08: Created the M07R-E living plan with the approved telemetry/timing scope, implementation evidence, and explicit M07R-F/parse-path/schema non-goals.
2026-08-08: Recorded focused, schema/head, documentation-contract, and non-browser deterministic validation plus commits `2b079c0` and `df5a0ca`.
2026-08-08: Corrected the processor timer to begin at `_append_document_core_rows` entry, re-ran the required checks successfully, and recorded final implementation commit `e21f45f`.
2026-08-09: Remediated Reviewer findings REV-M07RE-001 through REV-M07RE-004: durable caller-owned AppEvents, deterministic timer-boundary tests, completion timestamp semantics, and accurate task-control/rollback evidence. Recovery validation passed: focused 115 passed; full deterministic 1471 passed / 14 skipped, including 42 Chromium tests. Reviewer: **READY**. Security: **APPROVE**. Performance: **APPROVE**, with SQLite probe base 91.78 ms versus M07R-E 93.48 ms (+1.70 ms / +1.85%); PostgreSQL measurement deferred to M01/M08. No live/provider checks were run. M07R-E is implemented and independently verified, pending PR/merge; M07R-F remains deferred.
