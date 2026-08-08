# M07R-D tenant-safe selected-candidate foreign key

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). M07R-D is a schema-only slice with authority effect `none`: Gemini remains the sole authoritative extraction baseline, candidate persistence remains observational, and no resolution metadata is written.

## Purpose / Big Picture

The `extracted_fields` table records the values saved from a source document, while `extraction_candidates` records provider-neutral observations made by shadow extractors. The nullable `selected_candidate_id` column is reserved for a later resolver, but its old one-column foreign key could point at a candidate belonging to another tenant or document. This slice adds the field row's tenant, backfills it from `documents`, and makes the reserved link require the same tenant and document as the candidate when a future writer supplies a non-NULL value.

The change is observable through the schema test: the new Alembic head contains a NOT NULL `extracted_fields.tenant_id`, a named three-column `RESTRICT` foreign key, and tenant-pair uniqueness. Existing provenance saves continue to create `ExtractedField` rows with `selected_candidate_id` and all resolution columns NULL.

## Progress

- [x] (2026-08-08 17:22Z) Confirmed the approved packet, approval record, milestone branch, and base commit `b0a25fc879a6bace6aa3560ff0307528987d671d`.
- [x] (2026-08-08 17:25Z) Added migration `s5t6u7v8w9x0` with document-tenant backfill, composite foreign key, unique constraint, and downgrade.
- [x] (2026-08-08 17:25Z) Updated the `ExtractedField` ORM model, SQLite compatibility column path, and both provenance insert sites.
- [x] (2026-08-08 17:25Z) Updated focused schema/head tests and preserved persistence assertions that resolution columns remain NULL.
- [x] (2026-08-08 17:27Z) Ran focused migration, head-stamp, and candidate-persistence validation.
- [x] (2026-08-08 17:31Z) Deterministic non-browser suite passed: 1426 passed, 14 skipped. The packet's broader command also exercised e2e and had 10 existing Chromium failures.
- [x] (2026-08-08 17:34Z) Isolated PostgreSQL database completed upgrade → downgrade to `r4s5t6u7v8w9` → upgrade; final head and constraint/index names verified, then the isolated database was dropped.
- [x] (2026-08-08 17:35Z) Completed diff/authority review and prepared the Worker handoff; no merge or self-approval performed.

## Surprises & Discoveries

- Observation: the packet's requested `pytest ... -k "selected_candidate or resolution"` expression selects no tests because the existing persistence assertions are inside broader test names.
  Evidence: the command exited 5 with `82 deselected, 0 selected`; the named tests `test_persist_policy_number_candidates_success`, `test_shadow_save_persists_candidates_and_evidence`, `test_flag_disabled_skips_candidate_writes`, and `test_baseline_save_unchanged_with_candidate_flag` passed when run explicitly.
- Observation: the exact deterministic command includes browser e2e tests and exposed ten Chromium failures unrelated to this schema slice.
  Evidence: `.venv/bin/pytest tests/ -v --ignore=tests/test_accuracy.py` reported `1458 passed, 14 skipped, 10 failed`; the repository's non-browser deterministic command with `--ignore=tests/e2e` reported `1426 passed, 14 skipped`.
- Observation: PostgreSQL accepted the correlated tenant backfill migration and restored the requested composite constraint after a downgrade/re-upgrade cycle.
  Evidence: isolated database `coi_app_m07rd_selected_fk` ended at `s5t6u7v8w9x0`; `pg_get_constraintdef` showed the three-column `RESTRICT` foreign key, and the selected-candidate index and tenant unique constraint were present before cleanup.

## Decision Log

- **D-M07RD-1 — Schema-only slice.** No selected-candidate or resolution-column writes are added. Rationale: M07R-D supplies database integrity only; resolver writes are deferred to M08d.
- **D-M07RD-2 — Three-column composite foreign key.** `(tenant_id, document_id, selected_candidate_id)` references `(tenant_id, document_id, id)` on `extraction_candidates` with `ON DELETE RESTRICT`. Rationale: this matches the shipped candidate/evidence lineage pattern and enforces both tenant and document co-location; the roadmap's two-column sketch is drift for this slice.
- **D-M07RD-3 — Required field tenant.** Add `extracted_fields.tenant_id`, backfill it from `documents.tenant_id`, then enforce NOT NULL. Rationale: a composite selected-candidate link cannot be tenant-safe without the field row's tenant.
- **D-M07RD-4 — Tenant-pair uniqueness only.** Add `uq_extracted_fields_tenant_id` on `(tenant_id, id)`. Rationale: the parent already provides `(tenant_id, document_id, id)` uniqueness, so no extra three-column unique constraint is needed.
- **D-M07RD-5 — Preserve the document foreign key.** Keep `document_id → documents.id` unchanged. Rationale: selected-candidate integrity is additive and must not alter document deletion behavior.
- **D-M07RD-6 — Provenance supplies the tenant.** Both `DocumentProvenanceService` `ExtractedField` constructors pass `document.tenant_id`. Rationale: the source document is the existing authority for the row's tenant; do not infer it from a global default.
- **D-M07RD-7 — NULL remains valid.** Leave the composite foreign key at PostgreSQL's default MATCH SIMPLE behavior. Rationale: all-null `selected_candidate_id` rows remain valid while resolution is unwritten.
- **D-M07RD-8 — Revision identity.** Use `s5t6u7v8w9x0`, down revision `r4s5t6u7v8w9`, and the packet-specified filename. Rationale: this is the next additive revision and old migrations are immutable.
- **D-M07RD-9 — Defer writes.** M07R-C follow-on wording about “FK writes” is superseded for this packet; resolution-column writes remain the M08d follow-on named by M08a D-M08A-8. Rationale: adding writes would broaden authority and persistence scope.
- **D-M07RD-10 — No flags or authority change.** Reuse existing disabled/shadow modes without adding flags. Rationale: a schema-only change does not alter routing, extraction, canonical save, or promotion behavior.
- **D-M07RD-11 — ORM/SQLite parity.** Add the model constraint shape and add `tenant_id INTEGER NOT NULL DEFAULT 1` for legacy SQLite tables when missing. Rationale: SQLite `init_db()` is a compatibility bootstrap; PostgreSQL Alembic remains authoritative for the full foreign-key shape.
- **D-M07RD-12 — Documentation and rollback are part of the slice.** Record the superseded M05 D7/R2 posture and the branch's schema posture in the living plan and architecture docs. Rationale: future packets must not revive the plain, tenant-unsafe link or assume runtime writers exist.

## Outcomes & Retrospective

The additive, reversible schema change is implemented and verified. The migration backfills only `tenant_id`; it does not populate selected-candidate data or change runtime authority. The non-browser deterministic suite is green. The broader repository command remains blocked by ten existing Chromium e2e failures, so this milestone is ready for independent Tester and Reviewer attention but is not self-approved.

## Context and Orientation

Alembic revisions in `alembic/versions/` are the PostgreSQL schema history. Revision `p2q3r4s5t6u7` originally added the nullable resolution columns and a plain foreign key from `extracted_fields.selected_candidate_id` to `extraction_candidates.id`; revision `r4s5t6u7v8w9` is the current branch base. `core/database.py` mirrors the schema for SQLAlchemy and fresh/legacy SQLite initialization. `core/application/document_provenance.py` is the canonical-save provenance writer for `ExtractedField` rows. Candidate persistence in `core/application/candidate_persistence.py` deliberately does not write the resolution columns.

The migration first adds `tenant_id` as nullable, updates it from the matching document, and aborts if any row cannot be backfilled. It then makes the column required, replaces the one-column foreign key with the three-column `RESTRICT` foreign key, and adds tenant-pair uniqueness. Downgrade removes those additions and restores the exact plain foreign key and index from M05.

## Plan of Work

Create `alembic/versions/s5t6u7v8w9x0_extracted_fields_selected_candidate_composite_fk.py` without editing earlier revisions. Use a correlated document lookup for the backfill so the SQL works on PostgreSQL and SQLite, explicitly count remaining NULL tenants, and fail before constraints are tightened if any remain. Use Alembic batch operations so the same migration can be inspected by the repository's SQLite migration test. The downgrade must remove the composite constraint and tenant uniqueness before dropping the tenant column, then recreate the old single-column constraint and index.

Update `ExtractedField` in `core/database.py` with `tenant_id`, the composite constraint, and `uq_extracted_fields_tenant_id`. Extend only `_apply_sqlite_compatibility_upgrades` for the missing legacy column, using the packet-required integer default. Pass `document.tenant_id` at both existing provenance construction sites and leave every resolution field, including `selected_candidate_id`, untouched.

Extend `tests/test_candidate_evidence_schema.py` to run the new revision after M07R-C, verify the backfilled tenant, NOT NULL metadata, composite constraint, unique constraint, index, and NULL selected candidate, then verify downgrade restores the plain constraint. Update the hardcoded head assertion in `tests/test_stamp_alembic_head.py`. Existing candidate-persistence tests remain the proof that disabled/shadow saves and canonical baseline behavior do not write resolution metadata.

Update `docs/DATABASE.md`, `docs/EXTRACTION.md`, `docs/architecture/nep_architecture_alignment.md`, `docs/architecture/nep_shipped_di_schema_map.md`, and `docs/architecture/insurance_document_intelligence_nep_deviation_record.md` to describe the schema posture accurately: M05 D7/R2 are superseded for the selected link, M07R-D is schema-only, and M08d still owns future writes.

## Concrete Steps

Run from the repository root `/Users/lutfikeskin/Documents/GitHub/coi-app-tni`:

    .venv/bin/pytest tests/test_candidate_evidence_schema.py tests/test_stamp_alembic_head.py -v
    .venv/bin/pytest tests/test_candidate_persistence.py -v -k "selected_candidate or resolution"
    .venv/bin/pytest tests/ -v --ignore=tests/test_accuracy.py
    .venv/bin/pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e

The first command must pass schema and head tests. The second expression may select no tests because the NULL assertions are embedded in broader test names; if so, run those named persistence tests explicitly and record the zero-selection exit accurately rather than weakening assertions. The full deterministic command currently includes browser e2e; in this run it reported 1458 passed, 14 skipped, and 10 Chromium failures. The non-browser deterministic command passed with 1426 passed and 14 skipped.

When an isolated PostgreSQL database is available, run with its `DATABASE_URL`:

    DATABASE_URL=postgresql+psycopg2://<local-user>@localhost/coi_app_m07rd_selected_fk .venv/bin/alembic upgrade head
    DATABASE_URL=postgresql+psycopg2://<local-user>@localhost/coi_app_m07rd_selected_fk .venv/bin/alembic downgrade r4s5t6u7v8w9
    DATABASE_URL=postgresql+psycopg2://<local-user>@localhost/coi_app_m07rd_selected_fk .venv/bin/alembic upgrade head

Observed exit code 0 for each Alembic command, final head `s5t6u7v8w9x0`, the composite foreign key, the selected-candidate index, and `uq_extracted_fields_tenant_id` after re-upgrade. The isolated database was dropped after verification. Do not use production data or credentials in this verification.

## Validation and Acceptance

Acceptance requires the new revision to be the sole next revision after `r4s5t6u7v8w9`, with no prior Alembic file changed. A legacy field row whose document has tenant 7 must have tenant 7 after upgrade; a missing document match must abort before the NOT NULL constraint. Inspector output must show `tenant_id` NOT NULL, `uq_extracted_fields_tenant_id`, the named three-column `RESTRICT` foreign key to `extraction_candidates(tenant_id, document_id, id)`, and the selected-candidate index. Downgrade must remove `tenant_id` and restore the one-column `RESTRICT` foreign key.

Focused persistence checks continue to show `selected_candidate_id`, `resolution_method`, and the other resolution columns as NULL for shadow saves and canonical saves. Gemini remains available as the baseline, and no feature flag or authority setting changes. Live provider accuracy and browser checks are intentionally skipped because this slice changes only schema and provenance row tenant metadata; browser e2e failures in the broad suite are reported rather than attributed to this change.

## Idempotence and Recovery

Alembic records the revision, so re-running `upgrade head` at the head is a no-op. The migration is additive and does not populate selected-candidate links. If a migration cycle must be reversed, run `alembic downgrade r4s5t6u7v8w9`; this drops the composite constraint, tenant uniqueness, and tenant column, then restores the M05 plain foreign key and index. Revert the milestone code/docs changes if the branch is not merged. No flags or canonical policy history require rollback.

## Artifacts and Notes

The schema test supplies a synthetic document with tenant 7 and an existing extracted-field row so the backfill is exercised without protected documents. It also checks the downgrade shape. No source text, provider response, credential, or customer artifact is added.

## Interfaces and Dependencies

The final ORM table contract includes:

    ForeignKeyConstraint(
        ["tenant_id", "document_id", "selected_candidate_id"],
        ["extraction_candidates.tenant_id", "extraction_candidates.document_id", "extraction_candidates.id"],
        name="fk_extracted_fields_selected_candidate",
        ondelete="RESTRICT",
    )
    UniqueConstraint("tenant_id", "id", name="uq_extracted_fields_tenant_id")

The provenance interface remains the existing `ExtractedField(...)` construction with one additional value: `tenant_id=document.tenant_id`. `selected_candidate_id` and all companion resolution fields remain omitted/NULL.

## Change Note

2026-08-08: Created this M07R-D living plan and recorded the binding packet decisions, including the supersession of M05 D7/R2 and the explicit deferral of runtime resolution writes to M08d.
