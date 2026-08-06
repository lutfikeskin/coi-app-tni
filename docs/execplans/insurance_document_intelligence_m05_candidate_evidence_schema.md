# Add M05 candidate and evidence schema

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). M05 has authority effect `none`: Gemini remains the sole authoritative extraction baseline. No candidate or evidence schema may affect a canonical policy save, policy revision, extraction run semantics, or UI response.

## Purpose / Big Picture

M05 adds the durable candidate and evidence schema required by the M06 walking skeleton: `extraction_candidates`, `extraction_candidate_evidence`, and a minimal nullable resolution-metadata extension of `extracted_fields`. It is schema-only: no writer, reader, resolver, provider call, feature flag, or canonical-save change.

## Progress

- [x] Task packet approved (2026-08-06) — see Approval record below.
- [x] Milestone branch `extract/05-candidate-evidence-schema` created from `new-extraction-pipeline` tip `cc1752a`.
- [x] One additive migration `p2q3r4s5t6u7` (`down_revision = o1p2q3r4s5t6`) for candidates, evidence, and extracted-field resolution columns.
- [x] ORM models `ExtractionCandidate`, `ExtractionCandidateEvidence`, seven nullable `ExtractedField` columns, and SQLite `init_db()` additive column parity.
- [x] Focused migration-shape test `tests/test_candidate_evidence_schema.py`.
- [x] Deterministic suite green; isolated PostgreSQL upgrade → downgrade → re-upgrade evidence recorded (Validation below).
- [x] Independent Tester verification (PASS — 1014 passed / 14 skipped; PG cycle re-verified).
- [x] Independent Reviewer approval (ready — no BLOCKER/HIGH; LOW: uncommitted WT).
- [x] Commit + merge to `new-extraction-pipeline` (human; FF-merged at `45c0777`, 2026-08-06).

## Approval record

- **Packet:** `.agent/task_packets/m05_candidate_evidence_schema.md`
- **Approved by:** user (explicit chat approval)
- **Approved at:** 2026-08-06
- **Scope approved:** schema-only M05 including Decision Log D1–D9 as written
- **Authority effect:** `none`
- **Implementation authorized:** yes (Worker may proceed on milestone branch)

## Surprises & Discoveries

- Observation: `extracted_fields` has no `tenant_id` column, so the `selected_candidate_id` link cannot use the composite tenant FK pattern.
  Evidence: `core/database.py` `ExtractedField` and `alembic/versions/f4a5b6c7d8e9_add_document_provenance.py`.

## Decision Log

- Decision (D1): Candidate lineage through `component_run_id`, no direct `extraction_run_id`.
  Rationale: `pipeline_component_runs.extraction_run_id` is already NOT NULL; a second direct FK would create dual-lineage drift risk. Mirrors `document_regions` in M03.
- Decision (D2): Column name `field_name`, not `field_path`.
  Rationale: Matches `extracted_fields.field_name`, `FieldCandidate.field_name`, and `TRACKED_POLICY_FIELDS`.
- Decision (D3): Validation result as two nullable columns on the candidate row, not a separate table.
  Rationale: `CandidateValidation` is one verdict + reason per candidate; a validation table would be speculative before M06.
- Decision (D4): Defer `entity_type` / `entity_key`.
  Rationale: M06 walking skeleton is scalar `policy.policy_number`; collection identity arrives later.
- Decision (D5): No snippet/text column on evidence.
  Rationale: `document_regions` shipped text-free; SECURITY restricts source text at rest. `page_number` is the only denormalized hint.
- Decision (D6): `region_id` NOT NULL on evidence.
  Rationale: Authoritative evidence resolves through candidate-to-region relationships. Consequence: M06 needs Path B region persistence first.
- Decision (D7): `selected_candidate_id` is a plain (non-composite) FK.
  Rationale: `extracted_fields` has no `tenant_id`; adding one is out of M05 scope. Application-level tenant/document check belongs in M06.
- Decision (D8): `extracted_fields` remains the resolved-field record; no competing resolution table.
- Rationale: AGENTS “Resolved field ownership.”
- Decision (D9): No feature flags in M05.
  Rationale: Dormant schema requires none; candidate flags are M06+ deliverables.

## Outcomes & Retrospective

(Complete at closure. M05 remains schema-only; candidate writers, validators, resolvers, and flags are M06 scope and require separate approval.)

## Validation and Acceptance

Focused test verifies tables, composite RESTRICT FKs, tenant uniqueness pairs, no source-text columns, nullable extracted-field extensions, and clean downgrade. Closing gates: focused test, deterministic suite (`pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e`), and isolated PostgreSQL upgrade → downgrade → re-upgrade, following the M03 closure pattern.

Worker verification evidence (2026-08-06):

| Command | Outcome |
|---|---|
| `.venv/bin/pytest tests/test_candidate_evidence_schema.py -v` | `1 passed` |
| `.venv/bin/pytest tests/test_stamp_alembic_head.py -v` | `3 passed` (head assertion updated to `p2q3r4s5t6u7`) |
| `.venv/bin/pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e` | `1014 passed, 14 skipped` |
| `git diff --check` | clean |
| Isolated PostgreSQL `coi_app_m05_candidate_schema` via `DATABASE_URL=postgresql+psycopg2://lutfikeskin@localhost/coi_app_m05_candidate_schema`: `alembic upgrade head` → `downgrade o1p2q3r4s5t6` → `upgrade head` | all exit 0; head `p2q3r4s5t6u7`; both candidate tables present; seven nullable resolution columns present; no `entity_type`/`entity_key`; candidate/evidence/`selected_candidate_id` FKs `RESTRICT` (`confdeltype=r`). DB dropped after verification. |

Live accuracy / provider / E2E intentionally skipped: authority effect `none`; no extraction behavior change.

## Rollback

`alembic downgrade -1` (to `o1p2q3r4s5t6`) drops both new tables and the added `extracted_fields` columns; no backfill exists, no runtime path reads the schema, and the Gemini baseline is untouched. Code rollback is a normal revert of the milestone commits.
