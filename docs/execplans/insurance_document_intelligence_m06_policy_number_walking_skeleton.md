# Insurance Document Intelligence — M06a Policy-Number Walking Skeleton (In-Memory Shadow)

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). M06a has authority effect `shadow` (telemetry only): Gemini remains the sole authoritative extraction baseline and rollback path. No candidate, resolution, or comparison result may affect a canonical policy save, policy revision, extraction run semantics, or returned baseline tuple.

## Purpose / Big Picture

Prove the candidate architecture end to end for one field (`policy.policy_number`) entirely in memory: deterministic extraction over the provider-neutral `DocumentRepresentation`, candidate validation, simple resolution, and flag-gated shadow comparison against the Gemini baseline value — with telemetry only, no persistence, and no authority change.

## Scope

- New pure module `modules/extraction/policy_number_candidates.py` (extractor, normalizer, validator, resolver over M02 contracts).
- New contained application function `core/application/policy_number_shadow.py` (`observe_policy_number_shadow`, event `policy_number_shadow_observed`).
- Flag-gated hook in `ExtractionService.process_pdf` after baseline success.
- Two new settings: `CANDIDATE_GENERATION_MODE`, `SHADOW_FIELD_COMPARISON_MODE` (`disabled|shadow`, default `disabled`), threaded through `RuntimeSettings`, `AppRuntime`, the job executor, and the Streamlit adapter exactly like `DOCUMENT_CORE_MODE`.
- Focused tests in `tests/test_policy_number_shadow.py`; docs updates.

## Explicit non-goals

No persistence (candidates, evidence, regions, pages, component runs), no Path B, no `Document` creation at extraction time, no second field, no OCR/provider calls, no `GeminiBaselineAdapter` wiring, no canonical save change, no authority.

## Progress

- [x] Task packet approved (2026-08-06) — see Approval record below.
- [x] Branch `extract/06-policy-number-walking-skeleton` created from `new-extraction-pipeline` (base `b6302fd`).
- [x] `policy_number_candidates.py` with extractor/validator/resolver + fingerprint
- [x] `policy_number_shadow.py` contained orchestration + allowlisted telemetry
- [x] Config resolution + threading (runtime, jobs, Streamlit adapter, `.env.example`)
- [x] `ExtractionService` hook with disabled-default behavior
- [x] Focused tests green; deterministic suite green (Worker 2026-08-06)
- [x] `docs/EXTRACTION.md` section; README index row
- [x] Independent Tester verification (PASS — 1033 passed / 14 skipped)
- [x] Independent Reviewer approval (ready — LOW only: uncommitted WT)
- [x] Commit + merge to `new-extraction-pipeline` (human; FF-merged at `ac2f386`, 2026-08-06).

## Approval record

- **Packet:** `.agent/task_packets/m06a_policy_number_shadow_skeleton.md`
- **Approved by:** user (explicit chat approval)
- **Approved at:** 2026-08-06
- **Scope approved:** M06a in-memory shadow skeleton including Decision Log D-M06-1 through D-M06-7 as written (including D-M06-2 `policy.policy_number`)
- **Authority effect:** `shadow` (telemetry only)
- **Implementation authorized:** yes (Worker may proceed on milestone branch)

## Surprises & Discoveries

- (planning) Full DB skeleton is structurally blocked: `extraction_candidate_evidence.region_id` is NOT NULL against an unwritten `document_regions`, and `document_id` exists only after save-time `DocumentProvenanceService.persist_extraction_document`. Hence the M06a/M06b split.
- (planning) Baseline JSON uses key `policy_number` under `data["policy"]`; the milestone standardizes the candidate field identifier as the dotted `policy.policy_number` (D-M06-2).

## Decision Log

- Decision (D-M06-1): Split M06 into M06a (in-memory/telemetry-only) and M06b (persistence after Path B).
  Rationale: DB evidence requires persisted regions (M05 D6); candidates require `document_id` that does not exist at extraction time.
- Decision (D-M06-2): Canonical candidate field identifier is `policy.policy_number`.
  Rationale: Matches AGENTS.md M06 naming; baseline JSON key `policy_number` remains the comparison read path only.
- Decision (D-M06-3): Two independent mode flags (`CANDIDATE_GENERATION_MODE`, `SHADOW_FIELD_COMPARISON_MODE`), both `disabled|shadow`, default disabled.
  Rationale: AGENTS.md requires candidate generation and shadow comparison to be independently controllable.
- Decision (D-M06-4): Reuse `process_document_core` for the representation; keep the M06 shadow independent of the M04 shadow module.
  Rationale: Flag independence is worth a second local parse when both shadows are enabled; unification deferred.
- Decision (D-M06-5): Conservative normalization (strip, uppercase, collapse whitespace); distinguish `match_exact` from `match_normalized`.
  Rationale: Normalization must never silently mask a real disagreement.
- Decision (D-M06-6): Baseline is the comparison target, not a candidate producer.
  Rationale: No `GeminiBaselineAdapter` wiring; the deterministic extractor is the only producer in M06a.
- Decision (D-M06-7): Hook point is `ExtractionService.process_pdf` after baseline success, parallel to the M04 hook.
  Rationale: Preserves `_baseline_succeeded` gating and the outer try/except boundary that protects the returned tuple.

## Validation and Acceptance

```text
pytest tests/test_policy_number_shadow.py -v
pytest tests/test_document_core_shadow.py -v
pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
git diff --check
```

Worker verification (2026-08-06), via `.venv/bin/pytest`:

- `tests/test_policy_number_shadow.py -v` → **19 passed**
- `tests/test_document_core_shadow.py -v` → **18 passed** (M04 unchanged)
- `tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e` → **1033 passed, 14 skipped**
- `git diff --check` → clean (exit 0)

No migration commands (no schema change). Live accuracy intentionally skipped: no provider behavior changes.

## Rollback

- Runtime: set `CANDIDATE_GENERATION_MODE=disabled` (immediate; restores exact current behavior).
- Code: revert milestone branch commits; no schema or data cleanup exists.
- Gemini baseline untouched throughout.

## Outcomes & Retrospective

(Complete at closure. M06b Path B + persistence requires a separate approved packet.)
