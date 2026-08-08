# Insurance Document Intelligence — M07R-C Candidate Entity Identity + VIN Wiring

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). **State: MERGED** to `new-extraction-pipeline` via [PR #21](https://github.com/lutfikeskin/coi-app-tni/pull/21) (`99212d0`). Authority effect: `none` (shadow persistence columns + VIN emission only). Gemini remains the sole authoritative extraction baseline. No new-runtime authority.

## Purpose / Big Picture

Add nullable entity identity (`entity_type`, `entity_key`, `ordinal`) on `extraction_candidates` and emit it from the VIN extractor so multi-VIN shadow rows are distinguishable by vehicle key and emission order. Form_number identity and `selected_candidate_id` writes stay out of scope (M07R-C2 / M07R-D).

## Progress

- [x] (2026-08-08) Explorer + Migration Planner (`wfr_116270a6`) produced packet `.agent/task_packets/m07rc_candidate_entity_identity.md`
- [x] (2026-08-08) Explicit user approval recorded (`.agent/task_packets/m07rc_candidate_entity_identity_approval.md`)
- [x] Branch `extract/07rc-candidate-entity-identity` from `new-extraction-pipeline` @ `5047b74`
- [x] Alembic `r4s5t6u7v8w9` + ORM/SQLite + FieldCandidate + VIN identity emission + writer (Worker)
- [x] Focused tests + docs (Worker)
- [x] (2026-08-08) Independent Tester pass (`wfr_89d7694e`; focused 140 / suite 1426)
- [x] (2026-08-08) Reviewer: code OK; merge blocked until commit (REV-001) — resolved by milestone commit
- [x] (2026-08-08) Human merge to NEP via [PR #21](https://github.com/lutfikeskin/coi-app-tni/pull/21) (`99212d0`)

## Approval record

- **Packet:** `.agent/task_packets/m07rc_candidate_entity_identity.md`
- **Approval record:** `.agent/task_packets/m07rc_candidate_entity_identity_approval.md`
- **Approved by:** user (BB thread `thr_pbj83f8yz2`)
- **Approved at:** 2026-08-08
- **Scope approved:** M07R-C packet as written (D-M07RC-1..12)
- **Authority effect:** `none` / shadow persistence only
- **Implementation authorized:** yes
- **Approval evidence:** plan workflow `wfr_116270a6`; user reply "Approved"

## Decision Log

- **D-M07RC-1 — Ordinal IN SCOPE.** Nullable `ordinal INTEGER` on candidates + optional on `FieldCandidate`. Roadmap §8 DDL omission treated as drift; alignment sequence binding.
- **D-M07RC-2 — VIN-only wiring.** `vehicles[].vin` only; form_number identity → M07R-C2; scalars keep NULL.
- **D-M07RC-3 — DI entity_type vocabulary.** VIN uses `entity_type="vehicle"` (not `customer_entities` vocabulary). Plain string; no DB enum.
- **D-M07RC-4 — entity_key = normalized VIN when valid.** Else `None`; never invent synthetic keys for invalids.
- **D-M07RC-5 — ordinal = 1-based emission order.** Stable per extractor run; not unique across re-saves (append-only).
- **D-M07RC-6 — Extend FieldCandidate; writer copies.** Identity set in extractor; writer does not infer.
- **D-M07RC-7 — Scalar / unwired COLLECTION → NULL.** No defaulting to `""` or `0`.
- **D-M07RC-8 — Forward-only; no backfill.** Pre-existing rows remain NULL identity.
- **D-M07RC-9 — Bump VIN CONFIGURATION_FINGERPRINT.** Identity clause appended to `_CONFIG_STRING`.
- **D-M07RC-10 — Additive non-unique index** `ix_extraction_candidates_document_field_entity` on `(document_id, field_name, entity_type, entity_key)`.
- **D-M07RC-11 — Supersede deferred-entity decisions for candidates.** M05 D4 and M07p D-M07P-11 / M07o D-M07O-8 “no entity_key” superseded for `extraction_candidates` / new VIN writes.
- **D-M07RC-12 — No new flags / no authority / no M07R-D.** Reuse existing candidate persistence flags only.

## Surprises & Discoveries

- Worker left implementation uncommitted; Reviewer `changes_required` (REV-001) until milestone commit on branch.

## Validation

```text
.venv/bin/pytest tests/test_candidate_evidence_schema.py tests/test_candidate_persistence.py tests/test_vin_shadow.py tests/test_field_cardinality.py tests/test_stamp_alembic_head.py tests/test_document_core_schema.py -v
# observed (Worker + Tester): 140 passed

.venv/bin/pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
# observed (Worker + Tester): 1426 passed, 14 skipped
```

Skipped: live accuracy (not required); PostgreSQL alembic upgrade/downgrade/upgrade (no isolated PG; SQLite path covered in `test_candidate_evidence_schema`); browser e2e (not authorized).

## Rollback

1. Do not merge the milestone branch.
2. Revert commits on `extract/07rc-candidate-entity-identity` as needed.
3. If migration applied in a non-prod DB: `alembic downgrade q3r4s5t6u7v8`.
4. Restore docs/deviation notes if partially edited.
5. Flags unchanged → disabled environments never wrote identity.

## Related

- Packet / approval under `.agent/task_packets/m07rc_*`
- Prior: M07R-B merged (PR #20); M05 D4 / M07p D-M07P-11 superseded for candidates
- Follow-on: M07R-C2 form_number entity identity; M07R-D selected_candidate FK writes; M07R-S scalar rename; M08b after M07R P1 gate
