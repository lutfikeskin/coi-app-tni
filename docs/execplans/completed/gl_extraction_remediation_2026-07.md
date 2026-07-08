# GL Extraction Remediation (2026-07)

This ExecPlan is a living document. Maintain per [`.agent/PLANS.md`](../../.agent/PLANS.md). Extends [`uncommitted_work_remediation_2026-06-30.md`](uncommitted_work_remediation_2026-06-30.md) and commit `0c787c0` (memorandum GL aggregate fix).

## Purpose / Big Picture

Thermos reviews of `0c787c0` found the memorandum GL fix correct but scattered COI orchestration across `extraction_assembly.py` and a multi-policy edge case where GL limits could land on top-level `policy` while save reads per-row `coi_summary.policies[].limits`.

After remediation, `apply_gl_flat_repairs()` in `gl_flat_limits.py` owns extract-and-apply; ambiguous multi-policy COI documents skip all GL writes with an auditable event; review UI shows `gl_*` fields and accurate `has_general_liability` for empty `coverages[]` paths.

## Progress

- [x] (2026-07-08) M0 — Baseline: 17 GL-related tests passed.
- [x] (2026-07-08) M1 — `GL_FLAT_REPAIR_FIELDS`, `derive_legacy_gl_flat_fields`, `has_general_liability_from_flat`, `overlay_coi_policy_row` in `core/policy_limits.py`; `policy_normalization` delegates.
- [x] (2026-07-08) M2 — `apply_gl_flat_repairs()` in `gl_flat_limits.py` with skip-all ambiguous behavior and warning log.
- [x] (2026-07-08) M3 — `extraction_assembly.py` reduced to one-liner `apply_gl_flat_repairs()` call.
- [x] (2026-07-08) M4 — Dual audit schema documented in `EXTRACTION.md`.
- [x] (2026-07-08) M5 — COI row picker uses `overlay_coi_policy_row`; flat-field `has_general_liability` caption fix.
- [x] (2026-07-08) M6 — Shared fixture `tests/fixtures/memo_cgl_collapsed_text.py`; ambiguous + policy-number match tests; `test_policy_limits_gl.py`.
- [x] (2026-07-08) M7 — `EXTRACTION.md`, `AGENTS.md` blast-radius rows updated.

## Surprises & Discoveries

- Observation: `tests.fixtures` import failed until `tests/conftest.py` added the tests directory to `sys.path`.
  Evidence: `ModuleNotFoundError: No module named 'tests.fixtures'`; fixed with `sys.path.insert(0, os.path.dirname(__file__))`.

## Decision Log

- Decision: Ambiguous multi-policy COI skips all GL writes (audit only).
  Rationale: User confirmation; prevents save-path data loss from top-level policy bleed-over.
  Date/Author: 2026-07-08 / user + implementation agent.

- Decision: Promote `derive_legacy_gl_flat_fields` to `core/policy_limits.py`.
  Rationale: Keeps `modules/extraction` from importing `core/application`.
  Date/Author: 2026-07-08 / implementation agent.

## Outcomes & Retrospective

GL repair application consolidated into `gl_flat_limits.py`; assembly shed ~54 lines of COI helpers. Multi-policy ambiguity is tested and safe. Full non-accuracy suite: **515 passed**, 3 skipped (`--ignore=test_accuracy.py`). Deferred: multi-page CGL continuation, `_money_display` dedup, `pdf_text_utils` extraction.

## Validation

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_gl_flat_limits.py tests/test_extraction_assembly.py tests/test_policy_limits_gl.py -v
.\.venv\Scripts\python.exe -m pytest tests/ -q --ignore=tests/test_accuracy.py
# 515 passed, 3 skipped (2026-07-08)
```
