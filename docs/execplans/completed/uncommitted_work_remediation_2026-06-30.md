# Uncommitted Work Remediation (2026-06-30)

Living document for thermo-nuclear review remediation on branch `wip/extraction-pipeline-decompose`. Follow `.agent/PLANS.md`. Extends [backend_domain_platform.md](backend_domain_platform.md).

## Purpose / Big Picture

GL limit hardening and Bitrix premium import MVP are implemented with cleaner boundaries: canonical slash-limit parsing, focused `gl_flat_limits` module, minimal Process Policies limits extraction, and Bitrix wiring through `AppRuntime` with explicit-fetch UX and atomic batch apply.

## Progress

- [x] M0 — Restored `logs/app.log`; work organized for separate GL vs Bitrix commits.
- [x] M1 — `parse_slash_limits` / `is_slash_limit_value` in `core/coverage_normalization.py`; backfill wired.
- [x] M2 — `modules/extraction/gl_flat_limits.py`; removed GL repair from `coverage_text_candidates.py`.
- [x] M3 — Canonical `gl_*` save keys; legacy `general_liability_limit` derived in `policy_normalization.py`.
- [x] M4 — `views/process_policy_limit_fields.py` with confidence labels restored (flat module; avoids `process_policies` package shadowing `process_policies.py`).
- [x] M5 — `core/platform/bitrix_config.py`; `AppRuntime.bitrix_client(session_override)`; `views/bitrix_premiums_support.py`.
- [x] M6 — Explicit fetch only; single-transaction `apply_auto_matches` with rollback test.
- [x] M7 — `docs/EXTRACTION.md`, `docs/ROADMAP.md` §9, `AGENTS.md` blast-radius rows.
- [x] M8 — Full non-accuracy pytest validation.

## Decision Log

- Split GL limits and Bitrix into separate commit/PR tracks (Phase 1 vs Phase 5).
- Defer `IntegrationJob` table; MVP uses single-transaction batch apply.
- Minimal `process_policies` extraction only (views transitional per HTMX roadmap).
- LLM schema does not add GL aggregate fields; text repair + backfill own them.

## Validation

```powershell
.\.venv\Scripts\python.exe -m pytest tests/ -v --ignore=tests/test_accuracy.py
streamlit run app.py
```

Manual: Process Policies GL columns on Progressive package PDF; Admin → Bitrix Premiums → explicit Fetch → import changed auto-matches.

## Outcomes & Retrospective

Remediation closes thermo-nuclear blockers: triplicate slash parsers, wrong-layer GL extraction, view/provider coupling for Bitrix, non-atomic apply, and accidental log commit. Deferred: `IntegrationJob` records, ranked multi-signal Bitrix matching, full `process_policies` decomposition.

## Surprises & Discoveries

- Observation: A `views/process_policies/` package shadows `views/process_policies.py` and breaks `page_process_policies` imports.
  Evidence: `import views.process_policies` resolved to empty `__init__.py`; fixed by using flat module `views/process_policy_limit_fields.py` instead.
