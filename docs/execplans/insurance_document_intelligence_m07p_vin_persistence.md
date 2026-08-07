# Insurance Document Intelligence — M07p VIN Persistence

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). **State: MERGED to `new-extraction-pipeline`.** Authority effect: `shadow` (persistence observation only). Gemini remains the sole authoritative extraction baseline. No new-runtime authority.

## Purpose / Big Picture

Final M07 scalar slice: at save time, durably write `vehicles[].vin` candidates/evidence as the ninth `CANDIDATE_PERSISTENCE_SPECS` entry under existing `CANDIDATE_PERSISTENCE_MODE`, cloning M07n. Completes the M07 scalar sequence (policy scalars + form + VIN).

## Progress

- [x] (2026-08-08) Explorer + Migration Planner (`wfr_d6321ba9`) produced packet `.agent/task_packets/m07p_vin_persistence.md`
- [x] (2026-08-08) Explicit user approval recorded below (standing approval for remaining M07)
- [x] (2026-08-08) Branch `extract/07p-vin-persistence` from `new-extraction-pipeline` @ `4c66c6b` (fast-forward includes docs approval commit `24e8dee`)
- [x] (2026-08-08) Ninth persistence spec + focused tests (Worker)
- [x] (2026-08-08) Independent Tester (`wfr_21526b65`) pass; Reviewer ready
- [x] (2026-08-08) Commit + FF merge to NEP under standing approval — **M07 scalar sequence complete**

## Approval record

- **Packet:** `.agent/task_packets/m07p_vin_persistence.md`
- **Approved by:** user (standing approval — merge and continue until M07 complete)
- **Approved at:** 2026-08-08
- **Scope approved:** M07p VIN persistence packet as written; closes M07 scalars
- **Authority effect:** `shadow`
- **Implementation authorized:** yes
- **Approval evidence:** plan workflow `wfr_d6321ba9`; parent standing approval

## Decision Log

- **D-M07P-1 — Pure spec append; zero hook changes.** Required `extraction_jobs.py` diff is a stop condition.
- **D-M07P-2 — Reuse `CANDIDATE_PERSISTENCE_MODE`; hard dependency on same-save `persisted` core outcome.** No new flags.
- **D-M07P-3 — Append order: VIN ninth**, after form number. Skip/event ordering follows tuple order.
- **D-M07P-4 — Call-time global-lookup wrappers** (`_vin_extract/_validate/_normalize`); normalize calls `normalize_vin_candidate`.
- **D-M07P-5 — One event per field including gated skips → nine events per shadowed save.**
- **D-M07P-6 — Zero changes to `_delete_document_core_rows`.** Unfiltered deletes already cover a ninth field.
- **D-M07P-7 — Extend `tests/test_candidate_persistence.py`; exactly three documented 8→9 evolutions; add new nine-field idempotency test; leave four-/…/eight-field idempotency tests unmodified.**
- **D-M07P-8 — No per-field rollback lever.** Disabling the flag disables all nine fields.
- **D-M07P-9 — Value-free persistence telemetry without `SENSITIVE_KEYS` change:** `core/telemetry.py` remains zero-diff (`vin` already in `SENSITIVE_KEYS`).
- **D-M07P-10 — Branch base is NEP tip `4c66c6b` (or documented fast-forward).** Milestone branch `extract/07p-vin-persistence`. Worker does not merge to NEP.
- **D-M07P-11 — Collection identity ratified: `field_name="vehicles[].vin"` without entity_key.** Completing this slice closes the M07 scalar sequence.

## Outcomes & Retrospective

- Tester pass + Reviewer ready on `wfr_21526b65`.
- FF-merged under standing approval. **M07 scalar fields complete** (shadow+persist through VIN).

## Validation

```text
pytest tests/test_candidate_persistence.py -v
pytest tests/test_vin_shadow.py tests/test_form_number_shadow.py tests/test_naic_number_shadow.py tests/test_underwriter_name_shadow.py tests/test_carrier_name_shadow.py tests/test_insured_name_shadow.py tests/test_expiration_date_shadow.py tests/test_effective_date_shadow.py tests/test_policy_number_shadow.py tests/test_document_core_persistence.py -v
pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
git diff --check
git diff -- core/application/extraction_jobs.py   # must be empty
git diff -- core/telemetry.py                     # must be empty
git diff -- modules/extraction/vin_candidates.py  # must be empty
git diff -- core/application/vin_shadow.py        # must be empty
git diff -- core/extraction_service.py            # must be empty
git diff -- utils/vehicle_utils.py                # must be empty
```

## Rollback

Runtime: `CANDIDATE_PERSISTENCE_MODE=disabled`. Code: revert milestone branch / remove ninth spec. No migration. Gemini baseline untouched.

## Related

- Packet: [`.agent/task_packets/m07p_vin_persistence.md`](../../.agent/task_packets/m07p_vin_persistence.md)
- Prior: [`insurance_document_intelligence_m07o_vin_shadow.md`](insurance_document_intelligence_m07o_vin_shadow.md)
- Follow-on: M01 / M08 (not authorized here); M07 scalar sequence complete after merge
