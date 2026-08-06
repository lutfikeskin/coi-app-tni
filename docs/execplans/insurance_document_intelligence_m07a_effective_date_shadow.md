# M07a — policy.effective_date in-memory shadow

Authority effect: `shadow`. Gemini baseline unchanged.

## Purpose

Mirror M06a for `policy.effective_date`: deterministic in-memory extract/validate/resolve + value-free telemetry behind existing CANDIDATE_GENERATION_MODE.

## Progress

- [x] Task packet approved (2026-08-07)
- [x] Branch `extract/07a-effective-date-shadow` from NEP tip (includes docs restore)
- [x] `modules/extraction/effective_date_candidates.py` extractor/normalizer/validator/resolver
- [x] `core/application/effective_date_shadow.py` contained orchestration + allowlisted telemetry
- [x] `ExtractionService` second-runner hook inside existing `CANDIDATE_GENERATION_MODE=shadow` gate
- [x] Focused tests in `tests/test_effective_date_shadow.py`; docs/`EXTRACTION.md` + `.env.example` comments
- [x] Independent Tester verification (PASS — 1079 passed / 14 skipped)
- [x] Independent Reviewer approval (ready — LOW only)
- [x] Commit + merge decision on `new-extraction-pipeline` (FF-merged at `ad56cf4`, 2026-08-07)

## Approval record

- Packet: `.agent/task_packets/m07a_effective_date_shadow.md`
- Approved by: user (2026-08-07) together with docs restore
- Authority: shadow
- Implementation authorized: yes (docs restore already merged to NEP)

## Decision Log

See approved packet D-M07-1 through D-M07-8.

## Validation

```text
pytest tests/test_effective_date_shadow.py -v
pytest tests/test_policy_number_shadow.py -v
pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
git diff --check
```

## Rollback

- Runtime: set `CANDIDATE_GENERATION_MODE=disabled` (disables both field shadows)
- Code: revert milestone branch commits; no schema/data cleanup
- Baseline: untouched throughout

## Outcomes & Retrospective

(Complete at closure after Tester/Reviewer. M07b — effective-date candidate persistence — requires a separate approved packet.)
