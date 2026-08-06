# Implementation Task Packet — M05 Candidate and Evidence Schema

## Task identity

- Milestone: M05 — Candidate and evidence schema
- Task: Add `extraction_candidates`, `extraction_candidate_evidence`, and minimal nullable `extracted_fields` resolution metadata (schema-only)
- Repository: `lutfikeskin/coi-app-tni`
- Base branch: `new-extraction-pipeline` (tip `cc1752a` at planning)
- Milestone branch: `extract/05-candidate-evidence-schema`
- Authority effect: `none`
- Checklist coverage required: schema | security | cost/latency | docs/ExecPlan | authority/flags | rollback | merge evidence
- **Status: APPROVED FOR IMPLEMENTATION (2026-08-06, explicit user approval of D1–D9 as written)**

## Required reading

1. `AGENTS.md` — Milestone 5 and “Resolved field ownership” sections
2. Accepted ADR: none specific to M05; M03 Decision Log conventions apply
3. Active ExecPlan: `docs/execplans/insurance_document_intelligence_m05_candidate_evidence_schema.md`
4. Architecture roadmap sections: candidate validation/evidence/resolution stages
5. Relevant implementation files: `core/database.py` (`ExtractedField`, `PipelineComponentRun`, `DocumentRegion`, `init_db` additive block), `alembic/versions/o1p2q3r4s5t6_add_document_core_schema.py`, `core/document_intelligence_contracts.py` (`FieldCandidate`, `CandidateValidation`, `FieldResolution`), `core/application/document_provenance.py`
6. Relevant tests: `tests/test_document_core_schema.py` (pattern to mirror)
7. Database/security docs: `docs/DATABASE.md`, `docs/SECURITY.md`

## Verified current behavior

- Entry point: none for this schema — no runtime component reads or writes the new tables in M05.
- Current authoritative path: `GeminiExtractionPipeline` via `modules/extraction/pipeline.py`; `DocumentProvenanceService.persist_extraction_document` writes `extracted_fields` rows.
- Current persistence: Alembic head `o1p2q3r4s5t6`; `pipeline_component_runs`, `document_pages`, `document_regions` exist but `document_regions` has no writer (M04 Path B deferral).
- Current feature flags: `DOCUMENT_CORE_MODE` (`disabled`/`shadow`) only; no candidate flags exist.
- Current tests: `tests/test_document_core_schema.py` is the M03 migration-shape precedent.
- Known limitations: `extracted_fields` lacks `tenant_id`; `document_regions` is empty in every environment today.

## Objective

> One additive Alembic migration (down_revision `o1p2q3r4s5t6`) plus matching ORM models and one focused migration-shape test, creating `extraction_candidates` and `extraction_candidate_evidence` with tenant-consistent RESTRICT lineage and adding seven nullable resolution-metadata columns to `extracted_fields`, with clean downgrade — and no runtime behavior change of any kind.

## Scope

Allowed files/modules:

- `alembic/versions/p2q3r4s5t6u7_add_candidate_evidence_schema.py` (new; slug/id per repo convention)
- `core/database.py` (new `ExtractionCandidate`, `ExtractionCandidateEvidence` models; nullable column additions on `ExtractedField`; additive SQLite `init_db()` column upgrades for the new `extracted_fields` columns)
- `tests/test_candidate_evidence_schema.py` (new)
- `tests/test_stamp_alembic_head.py` (update head constant if hardcoded to `o1p2q3r4s5t6`)
- `docs/execplans/insurance_document_intelligence_m05_candidate_evidence_schema.md`, `docs/execplans/README.md` index row
- `docs/DATABASE.md` — one short paragraph in “Provenance and audit boundaries” describing M05 tables (mirroring the M03 paragraph)
- `.agent/task_packets/m05_candidate_evidence_schema.md` (this packet; already materialized)

Expected additions or changes: exactly the DDL specified below; nothing else.

## Non-goals

Do not:

- add any writer, reader, service, resolver, validator, or planner for the new tables (M06);
- add any feature flag — `candidate_generation` / `candidate_persistence` / `shadow_comparison` flags belong to M06+ and none are required for dormant schema;
- add `entity_type` / `entity_key` to `extracted_fields` or candidates (deferred — Decision Log D4);
- add text snippets, source text, raw provider payloads, embeddings, or search chunks;
- add `tenant_id` to `extracted_fields` or backfill anything;
- persist regions or implement M04 Path B;
- change canonical save behavior or `DocumentProvenanceService` logic;
- remove or bypass the current Gemini baseline;
- edit any existing Alembic revision.

## Architecture invariants

- Provider outputs map into provider-neutral contracts; this schema is provider-neutral (attribution flows through `pipeline_component_runs`, never through provider-shaped columns).
- Missing evidence does not become invented data; absence of a value is the absence of a candidate row, never a null-value candidate asserting presence.
- New behavior defaults to disabled — here, absolutely: no code path touches the new tables.
- Previous extraction and policy history remain immutable; migration is purely additive.
- No external calls; no DB transactions around provider work (none exists in this milestone).
- Tenant boundaries enforced by composite FKs on both new tables.
- Old Alembic revisions are immutable; `o1p2q3r4s5t6` is referenced only as `down_revision`.

## Exact DDL decisions (approved)

### Table `extraction_candidates`

| Column | Type | Nullability / default |
|---|---|---|
| `id` | Integer | PK |
| `tenant_id` | Integer | NOT NULL, server_default `"1"` |
| `document_id` | Integer | NOT NULL |
| `component_run_id` | Integer | NOT NULL |
| `field_name` | String | NOT NULL |
| `raw_value` | JSON | nullable |
| `normalized_value` | JSON | nullable |
| `producer_confidence` | Float | nullable |
| `validation_status` | String | nullable |
| `validation_reason_code` | String | nullable |
| `created_at` | DateTime | NOT NULL, default `utcnow` |

Constraints and indexes:

- `ForeignKeyConstraint (tenant_id, document_id) → documents (tenant_id, id)`, `ondelete="RESTRICT"`
- `ForeignKeyConstraint (tenant_id, document_id, component_run_id) → pipeline_component_runs (tenant_id, document_id, id)`, `ondelete="RESTRICT"`
- `UniqueConstraint (tenant_id, id)` name `uq_extraction_candidates_tenant_id`
- `UniqueConstraint (tenant_id, document_id, id)` name `uq_extraction_candidates_tenant_document_id`
- `Index ix_extraction_candidates_document_field (document_id, field_name)`

### Table `extraction_candidate_evidence`

| Column | Type | Nullability / default |
|---|---|---|
| `id` | Integer | PK |
| `tenant_id` | Integer | NOT NULL, server_default `"1"` |
| `document_id` | Integer | NOT NULL |
| `candidate_id` | Integer | NOT NULL |
| `region_id` | Integer | NOT NULL |
| `page_number` | Integer | nullable (denormalized review-performance hint only) |
| `created_at` | DateTime | NOT NULL, default `utcnow` |

Constraints:

- `ForeignKeyConstraint (tenant_id, document_id, candidate_id) → extraction_candidates (tenant_id, document_id, id)`, `ondelete="RESTRICT"`
- `ForeignKeyConstraint (tenant_id, document_id, region_id) → document_regions (tenant_id, document_id, id)`, `ondelete="RESTRICT"`
- `UniqueConstraint (tenant_id, id)` name `uq_candidate_evidence_tenant_id`
- `UniqueConstraint (candidate_id, region_id)` name `uq_candidate_evidence_candidate_region`
- `CheckConstraint page_number IS NULL OR page_number >= 1` name `ck_candidate_evidence_page_positive`
- **No text/snippet column.**

### `extracted_fields` extensions — seven nullable columns

```text
selected_candidate_id   Integer  nullable, FK → extraction_candidates.id, ondelete=RESTRICT,
                        constraint fk_extracted_fields_selected_candidate,
                        index ix_extracted_fields_selected_candidate_id
resolution_method       String   nullable
resolver_name           String   nullable
resolver_version        String   nullable
system_confidence       Float    nullable
review_required         Boolean  nullable
reason_codes_json       JSON     nullable
```

`entity_type` and `entity_key` are deferred (D4). `DocumentProvenanceService` continues writing exactly the columns it writes today.

## Decision Log (approved D1–D9)

- **D1** — Candidate lineage through `component_run_id`, no direct `extraction_run_id`.
- **D2** — Column name `field_name`, not `field_path`.
- **D3** — Validation as two nullable columns on the candidate row.
- **D4** — Defer `entity_type`/`entity_key`.
- **D5** — No snippet/text column on evidence.
- **D6** — `region_id` NOT NULL on evidence.
- **D7** — `selected_candidate_id` is a plain (non-composite) FK.
- **D8** — `extracted_fields` remains the resolved-field record.
- **D9** — No feature flags in M05.

## Database impact

- New migration required: **yes** — one revision, `down_revision = "o1p2q3r4s5t6"`.
- Tables: `extraction_candidates`, `extraction_candidate_evidence`.
- Columns: seven nullable additions to `extracted_fields`.
- Backfill: **none**.
- Downgrade: drop evidence, then candidates, then the seven columns + FK + index.
- SQLite bootstrap parity: extend `init_db()` additive `ALTER TABLE extracted_fields ADD COLUMN ...` block; `create_all` covers the new tables.

## Feature flags and authority

- Flag: **none** (D9).
- Authority: Gemini baseline remains the only authoritative path.

## Security

- No PII, source text, snippets, provider payloads, or document bytes in any new column.
- Tenant lineage enforced by composite FKs; RESTRICT prevents cross-tenant cascade deletion.

## Cost/latency

None. No provider calls, no runtime path.

## Test matrix

| Case | Expected result |
|---|---|
| Success | both tables created; composite FKs; all FKs `RESTRICT`; unique/check constraints present |
| Invalid | no `text`/`raw_text`/`payload`/`snippet` columns on either new table |
| Duplicate/idempotent | `uq_candidate_evidence_candidate_region` exists |
| Feature flag | no candidate flag introduced |
| Tenant | composite `(tenant_id, document_id, …)` FK column tuples asserted |
| Baseline | existing provenance/extraction tests pass; new columns nullable |
| Migration | downgrade removes both tables and seven columns |

## Verification commands

```text
pytest tests/test_candidate_evidence_schema.py -v
pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
python -m alembic upgrade head
python -m alembic downgrade o1p2q3r4s5t6
python -m alembic upgrade head
git diff --check
```

Live accuracy intentionally skipped: no extraction behavior changes.

## Acceptance criteria

- [ ] One new migration with `down_revision = "o1p2q3r4s5t6"`; no existing revision edited.
- [ ] Both tables and all constraints/indexes exactly as specified.
- [ ] Seven nullable `extracted_fields` columns; `entity_type`/`entity_key` absent.
- [ ] ORM models mirror the migration; SQLite `init_db()` additive parity for the new columns.
- [ ] Focused test passes; deterministic suite passes; PostgreSQL upgrade/downgrade/re-upgrade evidence recorded in the ExecPlan.
- [ ] `docs/DATABASE.md` paragraph and ExecPlan index row added.
- [ ] Baseline remains available; canonical save behavior unchanged.
- [ ] Rollback documented.

## Stop conditions

Stop and report when:

- a candidate-like table or column already exists under another name;
- an existing migration would need editing;
- the deterministic suite fails for unrelated reasons (report; do not repair unrelated tests);
- `init_db()` parity cannot be achieved additively;
- any change would give the new schema runtime authority or a writer;
- scope pressure appears to add flags, writers, snippets, or entity columns.

## Rollback

- Schema: `python -m alembic downgrade o1p2q3r4s5t6`
- Code: revert the milestone commits; no flag cleanup needed.
- Baseline: untouched throughout.

## Known risks

- **R1:** M06 evidence writing depends on region persistence (Path B) landing first (D6).
- **R2:** `selected_candidate_id` tenant consistency is not database-enforced (D7); M06 must add application-level check.
- **R3:** `tests/test_stamp_alembic_head.py` may hardcode head revision; update if needed.
