# NEP milestone status ledger

This ledger is the **sole documentation authority** for integration and milestone merge status on `new-extraction-pipeline` (NEP). Runtime and schema truth still comes from code, configuration, tests, and Alembic migrations. Architecture roadmaps, alignment/deviation maps, ExecPlans, branch names, and handoffs remain intent, explanation, or implementation history; they do not establish that a milestone merged.

Authority effect: `none`. This ledger does not authorize runtime, schema, provider, feature-flag, canonical-save, or extraction-authority changes.

## Evidence policy

`MERGED` is an ancestry claim. A milestone may be marked `MERGED` only when its accepted implementation commit is an ancestor of the reconciled NEP tip, normally evidenced by the GitHub PR merge commit on that ancestry path. An open or deleted branch, an approved packet, an ExecPlan statement, a cherry-pick claim, or a milestone's code merely existing elsewhere is not merge evidence.

Reconcile with Git (for example, `git merge-base --is-ancestor <accepted-commit> <nep-tip>`) and record the immutable NEP tip plus the relevant PR merge commit. `PROPOSED`, `DEFERRED`, and `NOT STARTED` are planning states and must not be read as implementation or promotion authority.

**Last reconciliation:** 2026-08-09 at NEP commit `dca4e8c` (`Merge pull request #28`), after inspection of the ancestry containing PRs #22–#28. PRs #22 (`fe5368e`) and #23 (`74d4414`) are platform-test fixes, not NEP milestones; PR #24 (`c9db5d1`) merged M07R-D, PR #25 (`c5f1fc5`) merged M07R-E, PR #26 (`c7de828`) closed out its documentation, PR #27 (`ebe8142`) added this status ledger, and PR #28 (`dca4e8c`) merged the scalar field registry refactor.

## Reconciled milestone status

| Milestone / slice | Status | Git-ancestry evidence or next action |
|---|---|---|
| M00 governance | **MERGED** | Accepted implementation commit `76e905c` was ancestry-tested against `c7de828`; M00 remains documentation-only and is not reopened. |
| M01 evaluation baseline | **PROPOSED** | Next bounded slice: **M01-a evaluation protocol**. No merge or authority claim. |
| M02 provider-neutral contracts | **MERGED** | Integration commit `6439b00` is an ancestor of `c7de828`. |
| M03 document-core schema | **MERGED** | Integration commit `2aa7a7f` is an ancestor of `c7de828`. |
| M04 document-core shadow | **MERGED** | Accepted implementation commit `f60112c` was ancestry-tested against `c7de828`. |
| M05 candidate/evidence schema | **MERGED** | Accepted implementation commit `45c0777` was ancestry-tested against `c7de828`. |
| M06a policy-number walking skeleton | **MERGED** | Accepted implementation commit `ac2f386` was ancestry-tested against `c7de828`. |
| M06b document-core persistence | **MERGED** | Accepted implementation commit `c60b7f6` was ancestry-tested against `c7de828`. |
| M06c candidate/evidence persistence | **MERGED** | Accepted implementation commit `079b128` was ancestry-tested against `c7de828`. |
| M07a effective-date shadow | **MERGED** | Accepted implementation commit `ad56cf4` was ancestry-tested against `c7de828`. |
| M07b effective-date persistence | **MERGED** | Accepted implementation commit `7bd5ecb` was ancestry-tested against `c7de828`. |
| M07c expiration-date shadow | **MERGED** | Accepted implementation commit `ea78084` was ancestry-tested against `c7de828`. |
| M07d expiration-date persistence | **MERGED** | Accepted implementation commit `66b4b0a` was ancestry-tested against `c7de828`. |
| M07e insured-name shadow | **MERGED** | Accepted implementation commit `45f5aef` was ancestry-tested against `c7de828`. |
| M07f insured-name persistence | **MERGED** | Accepted implementation commit `a4d9aa0` was ancestry-tested against `c7de828`. |
| M07g carrier-name shadow | **MERGED** | Accepted implementation commit `9e7417b` was ancestry-tested against `c7de828`. |
| M07h carrier-name persistence | **MERGED** | Accepted implementation commit `86630b6` was ancestry-tested against `c7de828`. |
| M07i underwriter-name shadow | **MERGED** | Accepted implementation commit `6557d8e` was ancestry-tested against `c7de828`. |
| M07j underwriter-name persistence | **MERGED** | Accepted implementation commit `c44ecd8` was ancestry-tested against `c7de828`. |
| M07k NAIC shadow | **MERGED** | Accepted implementation commit `aa4a19a` was ancestry-tested against `c7de828`. |
| M07l NAIC persistence | **MERGED** | Accepted implementation commit `f888765` was ancestry-tested against `c7de828`. |
| M07m form-number shadow | **MERGED** | Accepted implementation commit `cc0db85` was ancestry-tested against `c7de828`. |
| M07n form-number persistence | **MERGED** | Accepted implementation commit `10d6c85` was ancestry-tested against `c7de828`. |
| M07o VIN shadow | **MERGED** | Accepted implementation commit `9231c54` was ancestry-tested against `c7de828`. |
| M07p VIN persistence | **MERGED** | Accepted implementation commit `ac0c0a3` was ancestry-tested against `c7de828`. |
| M08a extraction-plan shadow | **MERGED** | Accepted implementation commit `407463f` was ancestry-tested against `c7de828`; this is not planner authority or promotion. |
| M07R-A | **MERGED** | PR #19 merge commit `b88b33d`. |
| M07R-B | **MERGED** | PR #20 merge commit `aa8c686`. |
| M07R-C | **MERGED** | PR #21 merge commit `99212d0`. |
| M07R-D | **MERGED** | PR #24 merge commit `c9db5d1`; schema-only, with runtime writes still deferred. |
| M07R-E | **MERGED** | PR #25 merge commit `c5f1fc5`; PR #26 (`c7de828`) is documentation closeout. |
| Scalar field registry refactor | **MERGED** | Accepted implementation commit `19a1403` and final branch commit `2d865cf` were ancestry-tested against `dca4e8c`; GitHub PR #28 merge commit `dca4e8c`. No authority change. |
| M07R-F | **DEFERRED** | Save-time/job one-parse follow-up is not scheduled by this ledger. |
| M08b and later M08 slices | **DEFERRED** | Planner selection, quality gate, OCR, and bake-off remain future approved packets. |
| M09 review evidence UI | **NOT STARTED** | Requires its own approved milestone. |
| M10 structured schedules / known forms | **NOT STARTED** | Requires its own approved milestone. |
| M11 controlled promotion | **NOT STARTED** | Requires explicit promotion gates and approval. |

## Authority and rollback rails

- `GeminiExtractionPipeline` remains the **sole authoritative extraction baseline** and operational rollback path.
- All new document-intelligence behavior remains disabled, shadow-only, or a review suggestion; it must not write authoritative canonical policy values or auto-accept new-runtime output.
- No status in this ledger constitutes a promotion decision. New-runtime authority remains disabled until an explicit M11 decision passes evaluation, security, migration, operator, cost/latency, and rollback gates.
- Prior extraction runs, evidence, and policy revisions remain immutable.
- Documentation rollback for this ledger change is a revert of its single documentation commit; operational rollback remains the Gemini baseline.
