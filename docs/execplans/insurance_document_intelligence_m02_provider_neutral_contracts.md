# M02 — Provider-Neutral Contracts

This ExecPlan is a living document and follows `.agent/PLANS.md`.

## Purpose

M02 introduces the versioned, in-memory vocabulary for document intelligence and an unused adapter around the existing Gemini baseline. It has no runtime authority effect: `GeminiExtractionPipeline`, `process_pdf`, canonical saves, routing, cache behavior, and persistence remain unchanged.

## Scope

- Add immutable provider-neutral contract value objects and protocols in `core/document_intelligence_contracts.py`.
- Add `GeminiBaselineAdapter`, constructed with an injected legacy pipeline factory and returning an opaque, non-authoritative `BaselineAttempt`.
- Add focused fakes-only tests proving immutability, no provider contract imports, exact legacy call delegation, and success/error boundary preservation.

## Explicit non-goals

No production wiring, shadow execution, provider calls, E2E, runtime flags, prompts, routing/config/cache changes, ORM models, migrations, page/region persistence, candidate/evidence persistence, resolution, quality-gate execution, UI, or canonical-save changes are authorized. M03 and later milestones own those changes.

## Validation

Run focused deterministic tests and `git diff --check`. Record E2E and provider-backed validation as intentionally skipped. The adapter must have no production call sites.

## Rollback

Revert this isolated milestone only. The contracts are in-memory and the adapter is unwired, so no persisted or production state requires recovery.

## Closure Evidence

Focused deterministic validation completed on 2026-08-03:

```text
/Users/lutfikeskin/Documents/GitHub/coi-app-tni/.venv/bin/pytest \
  tests/test_document_intelligence_contracts.py \
  tests/test_gemini_baseline_adapter.py \
  tests/test_architecture_boundaries.py \
  tests/test_extraction_invoke.py -v
20 passed, 1 warning
```

`git diff --check` passed. The independent no-E2E deterministic suite recorded `985 passed, 14 skipped, 5 failed`; the five failures are pre-existing documentation-contract guards on the clean integration base (root guide parity/reference and two unindexed historic ExecPlans), not M02 changes. E2E and provider-backed checks were intentionally skipped.

Read-only review found and verified fixes for recursive immutability and enforcement tests; final review reported no P0, P1, or P2 findings. M02 is complete with authority `none`. The Gemini runtime, persistence, routing, cache, canonical saves, and UI remain unchanged. M03 requires a separate plan and explicit approval.
