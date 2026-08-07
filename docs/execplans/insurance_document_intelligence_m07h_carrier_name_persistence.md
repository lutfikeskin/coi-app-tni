# Insurance Document Intelligence — M07h Carrier-Name Candidate Persistence

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). **State: IMPLEMENTED (awaiting Tester + Reviewer).** Authority effect: `shadow` (persistence-only observation). Gemini remains the sole authoritative extraction baseline. Nothing reads persisted candidate rows; no resolution columns; canonical save unchanged.

## Purpose / Big Picture

Complete the M07g scalar through the persistence leg: at save time, when document-core rows were just persisted, durably write `policy.carrier_name` candidates, validation results, and region-linked evidence as the fifth `CANDIDATE_PERSISTENCE_SPECS` entry — under existing `CANDIDATE_PERSISTENCE_MODE`, with zero changes to the save hook if still generic. Underwriter remains a later slice (M07i).

## Progress

- [x] (2026-08-07) Explorer + Migration Planner (`wfr_7b9f3bae`) produced packet `.agent/task_packets/m07h_carrier_name_persistence.md`
- [x] (2026-08-07) Explicit user approval recorded below
- [x] (2026-08-07) Branch `extract/07h-carrier-name-persistence` from `extract/07g-carrier-name-shadow` tip `9e7417b` (not bare NEP); tip includes approval commit `5bdfa6e`
- [x] (2026-08-07) `CARRIER_NAME_SPEC` append + focused tests (4→5 evolutions) + docs
- [x] (2026-08-07) Independent Tester (`wfr_6d236fde` Verify) — assessment pass; 49 / 133 / 1215+14 skipped
- [x] (2026-08-07) Reviewer (`wfr_6d236fde`) — blocked only on REV-001 uncommitted tip
- [x] (2026-08-07) Commit allowlisted M07h implementation (clears REV-001)
- [x] (2026-08-07) Re-Reviewer on committed diff (`86630b6`) — verdict `ready` (REV-001 fixed)
- [ ] Human merge sequencing (HOLD: land M07 slices one-by-one after the series)

## Approval record

- **Packet:** `.agent/task_packets/m07h_carrier_name_persistence.md`
- **Approved by:** user (chat: "Approve")
- **Approved at:** 2026-08-07
- **Scope approved:** M07h carrier_name persistence packet as written; base = M07g tip; underwriter deferred; NEP merge held
- **Authority effect:** `shadow` (persistence-only)
- **Implementation authorized:** yes
- **Approval evidence:** plan workflow `wfr_7b9f3bae`; user reply Approve in parent thread

## Surprises & Discoveries

- (planning) Held stack tip is M07g `@ 9e7417b`; NEP lacks M07e–M07g. Worker must cut from M07g tip.
- (planning) Exactly three existing assertion evolutions expected (field counts 4→5), mirroring M07f’s 3→4.
- (planning) Underwriter labels stay out of scope; M07g extractor exclusions must not be reopened.
- (implementation) Save hook remained field-generic; `extraction_jobs.py` and `telemetry.py` diffs stayed empty as required.

## Decision Log

- **D-M07H-1 — Pure spec append; zero hook changes.** Required `extraction_jobs.py` diff is a stop condition.
- **D-M07H-2 — Reuse `CANDIDATE_PERSISTENCE_MODE`; hard dependency on same-save `persisted` core outcome.** No new flags.
- **D-M07H-3 — Append order: carrier_name fifth**, after policy number, effective date, expiration date, insured name.
- **D-M07H-4 — Call-time global-lookup wrappers** so monkeypatches of module attributes work.
- **D-M07H-5 — One event per field including gated skips → five events per shadowed save.**
- **D-M07H-6 — Zero changes to `_delete_document_core_rows`.** Unfiltered deletes already cover a fifth field.
- **D-M07H-7 — Extend `tests/test_candidate_persistence.py`; exactly three documented 4→5 evolutions; add new five-field idempotency test; leave four-field idempotency unmodified.**
- **D-M07H-8 — No per-field rollback lever.** Disabling the flag disables all five fields.
- **D-M07H-9 — Value-free persistence telemetry without `SENSITIVE_KEYS` change.** `core/telemetry.py` remains zero-diff.
- **D-M07H-10 — Branch base is M07g tip under HOLD.** Worker does not merge any branch to NEP.
- **D-M07H-11 — Underwriter remains out of scope.**

## Outcomes & Retrospective

Worker append-only persistence for `policy.carrier_name` landed on `extract/07h-carrier-name-persistence`. Awaiting independent Tester and Reviewer before any merge decision.

## Validation and Acceptance

See packet verification commands and acceptance criteria. Worker ran focused persistence suite plus related shadow/core suites and the deterministic suite (excluding accuracy/e2e).

## Rollback

Runtime: `CANDIDATE_PERSISTENCE_MODE=disabled`. Code: revert milestone branch. Gemini untouched. No migration to reverse.

## Related

- Packet: [`.agent/task_packets/m07h_carrier_name_persistence.md`](../../.agent/task_packets/m07h_carrier_name_persistence.md)
- Prior shadow: [`insurance_document_intelligence_m07g_carrier_name_shadow.md`](insurance_document_intelligence_m07g_carrier_name_shadow.md)
- Follow-on: M07i underwriter_name shadow (not authorized here)
