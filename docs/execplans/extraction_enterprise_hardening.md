# Extraction enterprise hardening

This ExecPlan is a living document. Maintain it according to `.agent/PLANS.md`.

## Purpose / Big Picture

Commercial and personal auto extraction remains one Gemini extraction call, but each attempt is now traceable through routing, local repair, review, and save. Applications cannot become active policies without explicit bound-evidence confirmation, and future products have a defined extension point.

## Progress

- [x] (2026-07-09) Added SQLite/PostgreSQL-compatible `ExtractionRun` persistence, run-linked extracted fields, no-token local evidence, and focused tests. Per-run usage now aggregates every routed provider call.
- [x] (2026-07-09) Added Pending application enforcement and audited promotion flow.
- [x] (2026-07-09) Added versioned cache contract inputs, atomic locked cache/index writes, and layout fingerprints.
- [x] (2026-07-09) Added evaluation manifest/readiness runner, scheduled CI scaffold, and auto product profiles.
- [x] (2026-07-09) Applied migration `d0e1f2a3b4c5`, passed the full deterministic suite, smoke-started Streamlit, and completed a provider-backed sanitized accounting check.
- [ ] Populate the approved forty-fixture sanitized release corpus and twenty-five protected holdouts, then record two live baselines.

## Surprises & Discoveries

- Observation: Five current provider-backed fixtures are not enough for a release gate.
  Evidence: `tests/accuracy_manifest.json` records five fixtures and reports release readiness as false.

- Observation: The historical Alembic chain is not a blank-database bootstrap because older revisions expect legacy tables. The new revision itself upgrades correctly from the previous project head.
  Evidence: a minimal schema stamped at `b6c7d8e9f0a1` upgraded to `c9f0a1b2d3e4` and gained `extracted_fields.extraction_run_id`.

- Observation: Local SQLite schema bootstrap can create ORM tables before an older Alembic version is advanced. The extraction-run migration therefore detects a pre-created compatible table, completes missing indexes/foreign keys, and stamps the revision safely.
  Evidence: the local database contained `extraction_runs` while Alembic was at `a5b6c7d8e9f0`; the first upgrade attempt stopped before any c9 DDL.

## Decision Log

- Decision: Correction deltas, rather than model confidence, are the only source of quality learning.
  Rationale: An unchanged save is not verified ground truth.
  Date/Author: 2026-07-09 / Product decision

- Decision: Provider-backed evaluation remains nightly/release-only.
  Rationale: This preserves the one-shot production token profile.
  Date/Author: 2026-07-09 / Product decision

## Outcomes & Retrospective

Implementation established durable run/provenance and safety foundations. SQLite migration `d0e1f2a3b4c5` was applied after a local backup was created; its initial table-precreation edge case is now covered by a regression test. The remaining operational prerequisite is supplying approved fixture corpora; no private document was fabricated or committed.

The live accounting smoke passed one current sanitized fixture: 3,675 total tokens, $0.002 estimated cost, and 18.1 s duration. This validates the one-shot extraction plus optional routing accounting path but is not a release baseline; the manifest remains at 5 / 40 sanitized fixtures and has no protected holdout mount.

## Context and Orientation

`modules/extraction/pipeline.py` controls the single Gemini extraction path. `ExtractionRun` stores the non-sensitive operational history of one attempt. `Document` identifies the source PDF and `ExtractedField` retains document-scoped values and evidence. `PolicyReviewService` sends original and reviewed payloads to persistence so correction records represent real reviewer changes.

## Validation and Acceptance

Run from the repository root:

    .\.venv\Scripts\python.exe -m pytest tests/ -v --ignore=tests/test_accuracy.py
    .\.venv\Scripts\python.exe scripts\run_extraction_evaluation.py

The deterministic suite must pass. The readiness report must remain false until the explicitly required fixture corpus is supplied; that prevents accidental paid release evaluation from presenting weak evidence as enterprise quality.

## Idempotence and Recovery

The Alembic migration is additive. Cache and layout JSON are disposable operational state and can be recreated after stopping workers. Existing extracted fields remain valid with null run links.

## Interfaces and Dependencies

`ExtractionRunService` starts, records, finishes, fails, and links pipeline runs. `PolicyReviewService.promote_application_to_active(policy_id, evidence_type)` is the only active-promotion path for application-sourced policies. `ExtractionProductProfile` defines the minimum module surface for future insurance products.

Revised 2026-07-09: recorded migration deployment, deterministic validation, and the provider-backed accounting smoke. Fixture population remains deferred because representative private documents are intentionally not stored in the repository.
