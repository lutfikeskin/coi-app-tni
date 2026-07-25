# Thermo-nuclear code quality review — 2026-06-26

> **Historical archive:** This document is retained as evidence and is not current policy. Use [`../README.md`](../README.md) from archive indexes or [`docs/README.md`](../../README.md) for current guidance.

| Field | Value |
|-------|-------|
| **Date** | 2026-06-26 |
| **Branch** | `codex/google-oauth-gmail-drafts-latest` |
| **Reviewed at commit** | [`355a7ba`](https://github.com/lutfikeskin/coi-app-tni/commit/355a7ba235c227c22a9c45d300d9d2fcb3c53d59) — `docs: Expand Phase 1 backfill checklist and refresh handoff` |
| **Base comparison** | `origin/main...HEAD` (~91 files, +13k / −1.7k lines) |
| **Verdict** | **Do not approve** — behavior looks solid and tests are green, but the branch preserves and amplifies structural debt. VIN/NAIC centralization is directionally right; surrounding codebase organization is not. |

---

## Scope

This review applies the thermo-nuclear code quality bar to the full branch diff vs `main`, with emphasis on the 2026-06 VIN/NAIC normalization work and the largest touched modules.

---

## 1. Structural regressions (presumptive blockers)

### `views/create_coi.py` is 2,378 lines

This file crossed 1k long ago and the branch added ~2,700 more. It now holds Gmail OAuth, holder registry, bulk batch state, PDF generation, validation, telemetry, audit, insured/coverage form state, and the main page orchestrator — **60+ top-level functions in one module**.

This is the single biggest maintainability problem on the branch. The `views/coi/policy_picker.py` split shows the right instinct; Gmail, bulk generation, holder forms, and preview/actions should follow the same pattern:

```text
views/coi/gmail.py
views/coi/bulk.py
views/coi/holder_form.py
views/coi/preview.py
views/coi/validation.py
```

Until that happens, every COI feature will keep adding special-case branches to an already unreadable file.

### `core/services.py` is 1,859 lines — god service keeps growing

`PolicyService` owns search, save, re-extraction, manual edit, dashboard metrics, carrier profiling, audit, telemetry, COI payload building, coverage reconciliation, and Gemini calls. The branch added audit wiring, coverage helpers, and NAIC normalization call sites without decomposing the class.

There are **12+ inline imports** inside methods (`coverage_backfill`, `history_service`, `genai`, etc.), which signals circular-dependency band-aids rather than clean layer boundaries. Workspace rule says imports belong at the top unless circular deps are documented — they're not documented here.

### `views/process_policies.py` is 1,619 lines

Same pattern: review UI, batch upload, confidence labels, premium audit display, and save flows in one file. Not introduced entirely by this branch, but the branch keeps extending it instead of extracting review submodules.

---

## 2. Missed code-judo opportunities

### NAIC centralization is good — but the boundary is still split

Moving `normalize_policy_naic_fields` / `resolve_review_naic` into `utils/naic_utils.py` was the right move. However, call sites still use **three different entry points**:

| Entry point | Used by |
|-------------|---------|
| `normalize_policy_naic_fields` | `PolicyService` save/preview/edit |
| `resolve_review_naic` | `process_policies` review UI |
| `resolve_naic_number` | `create_coi`, `coi_payload` |

`create_coi` resolves NAIC independently for widget defaults via `resolve_naic_number(...)`.

**Code-judo move:** one public function for "display/save NAIC for a policy-shaped dict" that both review UI and COI form call. Right now the resolver is centralized but the *usage model* still has parallel paths.

### `PolicyService._norm_vin` is a pass-through wrapper

```python
@staticmethod
def _norm_vin(v):
    return norm_vin(v)
```

This adds indirection without clarity. Call `norm_vin` directly and delete the wrapper.

### `_vehicle_value` is duplicated verbatim

Same helper exists in both `utils/vehicle_utils.py` and `utils/vehicle_display.py`. One canonical home (probably `vehicle_display` or a tiny `vehicle_record.py`) would eliminate drift risk.

---

## 3. Backfill script contradicts the VIN contract

`scripts/normalize_vehicle_records.py` runs `normalize_vehicle_record()` (which **does** produce a normalized `vin`) but then **ignores VIN changes** — `vin` is excluded from the `changed` field set and not persisted on apply.

The Phase 1 TODO calls out VIN re-normalization as a backfill step. The migration tooling doesn't enforce the contract the application code now assumes.

**Fix:** include `vin` in the changed-field set and persist `normalized["vin"]`.

---

## 4. NAIC fuzzy matching is a latent correctness bug

In `utils/naic_utils.py`, bidirectional substring matching (`k_norm in c_norm or c_norm in k_norm`) will eventually mis-resolve carriers. Longest-first sorting reduces but doesn't eliminate false positives.

**Prefer:** exact match → prefix/suffix rules with minimum length threshold → token overlap scoring. Or require underwriter match before fuzzy brand fallback.

Also: `get_naic_for_carrier` returns `""` on miss while `resolve_naic_number` returns `None` — two null semantics for the same concept.

---

## 5. `refine_vehicle_type` — 160 lines of keyword branching

Domain complexity is real, but the implementation is a **rules engine as nested elif + string contains**. Every new carrier/body type adds another special case.

A code-judo path would be chassis/body detection as small predicate tables or a single dispatcher over named detectors. The `extracted_type += f" {n_body_class}"` line mutates composed text mid-function, which makes control flow harder to trace.

---

## 6. Branch granularity

This branch bundles Gmail OAuth, COI draft operations, audit logging, coverage persistence, policy search, VIN contract, NAIC contract, and docs — **~30 commits, 13k lines**.

Each of those is an independently reviewable unit. Merged together, structural issues in `create_coi.py` and `services.py` get rubber-stamped because the normalization work is good.

---

## What actually improved

| Change | Assessment |
|--------|------------|
| `normalize_policy_naic_fields` extracted from `PolicyService` | Correct decomposition |
| `utils/vehicle_display.py` split from `vehicle_utils` | Right direction |
| `normalize_vin` / `_vin_for_storage` contract | Clean, testable boundary |
| `tests/test_naic_utils.py` | Good coverage of precedence and edge cases |
| `core/coverage_persistence.py` + `coi_payload` | Canonical layer for limits — reuse, not duplication |
| Precomputed `_NORMALIZED_NAIC_MAPPINGS` | Sensible perf move |

The normalization commits are **good local engineering**. They're embedded in a branch that otherwise makes the codebase harder to maintain.

---

## Recommended actions (priority order)

1. **Decompose `views/create_coi.py`** before any more COI features — target <400 lines in the page orchestrator.
2. **Fix `normalize_vehicle_records.py`** to persist VIN under the 2026-06 contract.
3. **Tighten NAIC fuzzy matching** or gate it behind explicit "no exact match" fallback with logging.
4. **Unify NAIC call sites** — one display resolver, one save normalizer; COI form shouldn't hand-roll `resolve_naic_number`.
5. **Extract `_vehicle_value`** to a single module; delete `PolicyService._norm_vin`.
6. **Start splitting `PolicyService`** — at minimum: `PolicySearchService`, `PolicyPersistenceService`, `PolicyExtractionService`.
7. **Split the branch** for review — normalization work shouldn't ride with 2,378-line COI UI growth.

---

## Approval bar

| Criterion | Pass? |
|-----------|-------|
| No structural regression | **No** — 3 files >1.5k lines |
| Obvious simplification path taken | **Partial** — NAIC yes, COI/services no |
| No unjustified file-size explosion | **No** |
| No spaghetti branching growth | **No** — `refine_vehicle_type`, `create_coi` |
| Canonical helpers reused | **Mostly yes** for NAIC/coverage |
| Logic in right layer | **Mixed** — UI still resolves NAIC directly |

**Do not merge as-is from a code-quality standpoint.** Merge the normalization utilities and tests; block or follow immediately with decomposition PRs for `create_coi.py` and `PolicyService`.

---

*Generated from thermo-nuclear code quality review (Cursor session). Re-run against a newer commit when structural fixes land.*
