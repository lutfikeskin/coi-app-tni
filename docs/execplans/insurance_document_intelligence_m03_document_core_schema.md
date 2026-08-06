# Add M03 document-core schema

This living ExecPlan follows `.agent/PLANS.md` and has authority effect `none`.

## Purpose / Big Picture

M03 persists provider-neutral document geometry and component execution metadata without storing source text or changing extraction runtime behavior.

## Progress

- [x] Added one additive migration for component runs, pages, and regions.
- [x] Added focused migration-shape coverage.

## Surprises & Discoveries

- Observation: tenant lineage needs parent composite uniqueness before composite child foreign keys.
  Evidence: migration retains document and extraction-run tenant uniqueness on downgrade.

## Decision Log

- Decision: use `pipeline_component_runs` with composite tenant/document lineage and `RESTRICT` deletion.
  Rationale: document-core records must not cross tenants or silently cascade away.
- Decision (2026-08-06): keep AGENTS.md as the extraction-specific root guide and CLAUDE.md as the platform root guide; documentation contract tests no longer require identical bodies (Option A).
  Rationale: since `724cbdc`, AGENTS.md owns insurance document-intelligence migration rules while CLAUDE.md retains platform progressive-disclosure shape; forcing body parity would either dilute extraction guidance or rewrite platform CLAUDE.md.
- Decision (2026-08-06): archive completed living ExecPlans out of the active `docs/execplans/` directory (local `docs/execplans/completed/` is gitignored) instead of leaving them unindexed.
  Rationale: `docs/execplans/README.md` says remove plans when complete; the active-index test only globs top-level `*.md`, and `/docs/execplans/completed/` is intentionally ignored so finished plans leave the tracked active set without force-adding ignored paths.

## Outcomes & Retrospective

M03 remains schema-only: no writer, reader, provider, OCR, or policy-save path is wired. M04 requires separate approval.

## Validation and Acceptance

Focused tests verify tables, composite FKs, RESTRICT behavior, geometry checks, no text/raw payload columns, and rollback table ownership. Parent tenant uniqueness intentionally remains after downgrade.

Closure evidence (2026-08-04): focused SQLite/extraction regression suite passed `10 passed`; `git diff --check` passed. Isolated PostgreSQL database `new-pipeline` completed upgrade to `o1p2q3r4s5t6`, downgrade to `n0o1p2q3r4s5`, and re-upgrade successfully. Independent Tester confirmed PostgreSQL FK/delete/text boundaries; final Reviewer reported no P0/P1/P2 findings. Provider and E2E checks were intentionally not run. M03 is complete with authority effect `none`.
