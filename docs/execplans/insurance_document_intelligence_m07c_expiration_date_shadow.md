# M07c — policy.expiration_date in-memory shadow

Authority effect: `shadow`. Gemini baseline unchanged.

## Purpose

Mirror M07a for `policy.expiration_date`: deterministic in-memory extract/validate/resolve + value-free telemetry behind existing `CANDIDATE_GENERATION_MODE`. Persistence deferred to M07d.

## Progress

- [x] Task packet approved (2026-08-07) — Decision Log D-M07C-1 through D-M07C-9
- [x] Branch `extract/07c-expiration-date-shadow` from NEP tip `e7fb31f`
- [x] `modules/extraction/expiration_date_candidates.py` extractor/normalizer/validator/resolver
- [x] `core/application/expiration_date_shadow.py` contained orchestration + allowlisted telemetry
- [x] `ExtractionService` third-runner hook inside existing `CANDIDATE_GENERATION_MODE=shadow` gate
- [x] Focused tests in `tests/test_expiration_date_shadow.py`; one multi-runner evolution in `test_effective_date_shadow.py`; docs/`EXTRACTION.md` + `.env.example` comments
- [x] Independent Tester verification (PASS — 1115 passed / 14 skipped)
- [x] Independent Reviewer approval (ready — LOW only: ExecPlan bookkeeping)
- [x] Commit + merge decision on `new-extraction-pipeline` (FF-merged at `ea78084`, 2026-08-07)

## Approval record

- Packet: `.agent/task_packets/m07c_expiration_date_shadow.md`
- Approved by: user
- Approved at: 2026-08-07
- Scope approved: Decision Log D-M07C-1 through D-M07C-9; authority=shadow; branch `extract/07c-expiration-date-shadow` from `e7fb31f`
- Authority effect: `shadow` (telemetry only)
- Implementation authorized: yes

## Surprises & Discoveries

- (planning) M07b already generalized `CANDIDATE_PERSISTENCE_SPECS`, so M07d can remain a thin persist-only slice after this shadow lands.
- (planning) `expiration_date` is already in `_DATE_FIELDS` / accuracy critical fields — normalization and baseline path are proven; only the extractor/shadow surface is new.
- (planning) Up to four local parses with all shadows on (D-M07C-4) is the accepted cost until M08 representation sharing.

## Decision Log

See packet D-M07C-1 through D-M07C-9 (proposed for approval).

## Validation

```text
pytest tests/test_expiration_date_shadow.py -v
pytest tests/test_effective_date_shadow.py -v
pytest tests/test_policy_number_shadow.py -v
pytest tests/test_document_core_shadow.py -v
pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
git diff --check
```

## Rollback

- Runtime: set `CANDIDATE_GENERATION_MODE=disabled` (disables all field shadows)
- Code: revert milestone branch commits; no schema/data cleanup
- Baseline: untouched throughout

## Outcomes & Retrospective

(Complete at closure after Tester/Reviewer. M07d — expiration-date candidate persistence — requires a separate approved packet.)
