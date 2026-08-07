# Insurance Document Intelligence — M07R-A Cardinality VIN/form Resolution

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). **State: MERGED to `new-extraction-pipeline` via PR #19.** Authority effect: `none` (shadow telemetry vocabulary only). Gemini remains the sole authoritative extraction baseline. No new-runtime authority.

## Purpose / Big Picture

Remediate false multi-value conflicts for `vehicles[].vin` and `endorsement.endorsement_form_number`: introduce minimal `FieldCardinality` ontology and treat multiple distinct valid values as collection success (`resolution.multiple_expected`) instead of `conflicting_candidates`. Supersedes D-M07O-10 conflict-on-multi for these two resolvers only. No Alembic; no M08b; no persistence changes.

## Progress

- [x] (2026-08-08) Explorer + Migration Planner (`wfr_dbeb6e07`) produced packet `.agent/task_packets/m07ra_cardinality_vin_form_resolution.md`
- [x] (2026-08-08) Explicit user approval recorded below
- [x] (2026-08-08) Branch `extract/07ra-cardinality-vin-form-resolution` from `new-extraction-pipeline` (tip includes `746eb63` + approval commit)
- [x] (2026-08-08) FieldCardinality + VIN/form resolver + shadow status (Worker)
- [x] (2026-08-08) Focused tests + docs (Worker)
- [x] (2026-08-08) Independent Tester pass (`wfr_6241a6fc` / M07R-A-tester-001); Reviewer `ready` (M07R-A-reviewer-001)
- [x] (2026-08-08) Human merge to NEP via GitHub PR #19 (`b88b33d`)

## Approval record

- **Packet:** `.agent/task_packets/m07ra_cardinality_vin_form_resolution.md`
- **Approval record:** `.agent/task_packets/m07ra_cardinality_vin_form_resolution_approval.md`
- **Approved by:** user (BB thread `thr_pbj83f8yz2`)
- **Approved at:** 2026-08-08
- **Scope approved:** M07R-A packet as written
- **Authority effect:** `none` / shadow vocabulary only
- **Implementation authorized:** yes
- **Approval evidence:** plan workflow `wfr_dbeb6e07`; user reply "Approved"

## Decision Log

- **D-M07RA-1 — New `core/field_cardinality.py` ontology** (SCALAR|COLLECTION).
- **D-M07RA-2 — Both `vehicles[].vin` and `endorsement.endorsement_form_number` are COLLECTION.**
- **D-M07RA-3 — Keep M02 `FieldResolution` scalar-shaped; multi-success = selected=None + `resolution.multiple_expected`.**
- **D-M07RA-4 — Reserve `resolution.conflicting_scalar` for SCALAR helper; seven production scalars keep legacy `conflicting_candidates`.**
- **D-M07RA-5 — Shadow `resolution_status` gains `multiple_expected`; field_comparison stays scalar-first.**
- **D-M07RA-6 — Supersede D-M07O-10 conflict-on-multi for VIN/form resolution only.** Telemetry dashboards must treat `multiple_expected` as collection success for these two fields.
- **D-M07RA-7 — No CONFIGURATION_FINGERPRINT bump.**
- **D-M07RA-8 — No Alembic, no M08b, no persistence, no authority promotion.**

## Validation

```text
.venv/bin/pytest tests/test_field_cardinality.py tests/test_vin_shadow.py tests/test_form_number_shadow.py tests/test_candidate_persistence.py -v
.venv/bin/pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
```

## Rollback

Revert milestone branch. No migration. No new flags. Restores VIN/form multi-distinct → `conflicting_candidates`.

## Related

- Packet: [`.agent/task_packets/m07ra_cardinality_vin_form_resolution.md`](../../.agent/task_packets/m07ra_cardinality_vin_form_resolution.md)
- Approval: [`.agent/task_packets/m07ra_cardinality_vin_form_resolution_approval.md`](../../.agent/task_packets/m07ra_cardinality_vin_form_resolution_approval.md)
- Prior: M07o/M07m (superseded conflict semantics for these two fields); M08a merged
- Follow-on: M07R-B scalar rename; collection field_comparison
