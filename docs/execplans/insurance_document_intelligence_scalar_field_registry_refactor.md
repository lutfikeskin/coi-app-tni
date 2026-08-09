# Scalar field registry refactor ExecPlan

This living plan implements a behavior-preserving internal consolidation: one ordered registry will drive the nine scalar shadow calls, candidate-persistence iteration, and extraction-plan extractor identities. Operators should observe no extraction, persistence, telemetry, flag, latency-path, or authority change; developers gain one tested extension boundary instead of three repeated lists.

Authority effect: `none`. Gemini remains authoritative. M07R-F one-parse remains deferred.

## Progress

- [x] (2026-08-09) User/operator approved the exact bounded task packet with response `Approved`.
- [x] (2026-08-09) Scout verified the nine-field order, repeated orchestration surfaces, compatibility APIs, and no schema/provider requirement.
- [x] (2026-08-09) Planner recorded this implementation-ready packet and plan.
- [ ] Implement the neutral typed immutable registry and compatibility projections.
- [ ] Add focused behavioral-equivalence tests.
- [ ] Run independent verification, review, documentation, and integration gates.

## Surprises & Discoveries

- Candidate persistence is already generic through `CANDIDATE_PERSISTENCE_SPECS`; the remaining duplication is shadow-service wiring and extraction-plan IDs. The safe boundary imports existing persistence specs rather than moving extractor functions, preserving monkeypatch seams.
- M07R-F is a different deferred one-parse slice and is explicitly excluded.

## Decision Log

- Decision: use a neutral application registry composed from existing frozen persistence specs and shadow observers.
  Rationale: this creates one ordered orchestration source without relocating field behavior or creating a mutable plugin system.
- Decision: retain named `ExtractionService` runner parameters, public persistence wrappers, and `CANDIDATE_PERSISTENCE_SPECS` as compatibility surfaces, with equality tests against registry projections.
  Rationale: existing tests and callers use these seams.
- Decision: validate exact order, uniqueness, identity agreement, and non-empty fields deterministically.
  Rationale: ordering affects telemetry/component rows and must not drift silently.

## Context and Orientation

`core/extraction_service.py` runs Gemini first, then manually invokes nine shadow observers. `core/application/candidate_persistence.py` owns `FieldExtractorSpec`, nine specs, generic persistence, compatibility wrappers, and the ordered compatibility tuple. `core/application/extraction_jobs.py` loops persistence specs and writes value-free caller-owned telemetry. `core/application/extraction_plan_shadow.py` repeats deterministic extractor IDs. The new `core/application/scalar_field_registry.py` becomes the only authoritative ordering source while importing existing specs and observer functions. It must not call providers or persist data.

## Plan of Work

Create the registry and pure validation. Derive immutable projections. Refactor `ExtractionService` to pair existing injected runners to ordered registrations and loop with a separate containment boundary for each entry. Point extraction-job persistence and extraction-plan identity selection at projections. Retain compatibility aliases and wrappers. Add focused tests before broader suites. Update Progress and Validation with exact results.

## Validation and Acceptance

Run the commands in `.agent/task_packets/scalar_field_registry_refactor.md`. Acceptance requires exact nine-field order, duplicate/mismatch validation, identical named injection behavior and arguments, independent exception containment, compatibility tuple equality, extraction-plan identity equality, disabled/baseline behavior, green focused and full deterministic Chromium suites, and no unresolved blocker/high review finding.

## Database, Security, Performance, and Authority

There is no schema, migration, storage, PII, authorization, provider, cache, or external-call change. The loop invokes the same functions sequentially, so expected provider/token/cost and algorithmic work are unchanged. Measure or review call-count/order equivalence. Gemini remains the sole authoritative baseline and all relevant modes keep their current defaults.

## Rollback

Revert the milestone PR. No migration, data repair, flag rollback, or provider change is required. Disabling the existing shadow flags continues to bypass all registry-driven work.

## Outcomes & Retrospective

Pending implementation and independent gates.
