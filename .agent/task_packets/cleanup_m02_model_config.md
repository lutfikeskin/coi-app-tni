# Implementation Task Packet — cleanup-m02-model-config

Status: **APPROVED for implementation** (user authorized Packet 3 on 2026-08-07 in BB thread `thr_naruhdcjqe`).

## Task identity

- Milestone: NEP-cleanup-replan (Phase-1 / M02 leftover — Packet 3)
- Task: Make routing/extraction model names and thinking budget env-overridable while preserving current defaults; keep `extraction_contract_fingerprint()` and extraction cache version inputs aligned with the resolved values; add focused unit tests.
- Repository: `lutfikeskin/coi-app-tni`
- Base branch: `new-extraction-pipeline` (tip at planning includes Packet 1–2)
- Milestone branch: `extract/cleanup-m02-model-config`
- Authority effect: `none` (baseline Gemini config plumbing only; no DI authority / no new-runtime promotion)
- Checklist coverage required: schema | security | cost/latency | docs/ExecPlan | authority/flags | rollback | merge evidence

## Required reading

1. `AGENTS.md`
2. Active ExecPlan: `docs/execplans/insurance_document_intelligence_nep_cleanup_and_replan.md` (D-CLEAN-4 Packet 3)
3. Deviation record §8–§9 (model-config debt)
4. Implementation files:
   - `core/extraction_contract.py` — `ROUTING_MODEL`, `EXTRACTION_MODEL`, `THINKING_BUDGET`, `extraction_contract_fingerprint`
   - `modules/extraction/cache_version.py` — includes model/budget in `CACHE_VERSION`
   - `modules/extraction/extraction_contract.py` — re-exports
   - Consumers already import the constants (do not rewrite call sites unless required)
5. Tests: add `tests/test_extraction_contract.py` (new); do not weaken existing suites

## Verified current behavior

- `ROUTING_MODEL` / `EXTRACTION_MODEL` hardcoded to `"gemini-3.1-flash-lite"`; `THINKING_BUDGET = 0` in `core/extraction_contract.py`
- `extraction_contract_fingerprint()` hashes version + both models + thinking budget + carrier hints digest
- `modules/extraction/cache_version.py` injects the same three values into `CACHE_VERSION` at import time
- No dedicated unit tests for contract env override today

## Objective

> When env vars are unset, behavior and fingerprint/cache inputs match today’s defaults. When `COI_ROUTING_MODEL`, `COI_EXTRACTION_MODEL`, and/or `COI_THINKING_BUDGET` are set to valid values, module-level `ROUTING_MODEL` / `EXTRACTION_MODEL` / `THINKING_BUDGET` resolve to those values and both `extraction_contract_fingerprint()` and cache-version inputs reflect them. Invalid thinking-budget strings fall back to default `0`. No secrets or prompt text in new logs.

## Implementation steps (for Luna Worker)

1. Create branch `extract/cleanup-m02-model-config` from latest `origin/new-extraction-pipeline`.
2. In `core/extraction_contract.py`:
   - Define default constants (keep current string/int defaults).
   - Resolve `ROUTING_MODEL`, `EXTRACTION_MODEL` from env `COI_ROUTING_MODEL` / `COI_EXTRACTION_MODEL` (strip; empty → default).
   - Resolve `THINKING_BUDGET` from `COI_THINKING_BUDGET` (int parse; invalid/empty → `0`).
   - Keep public names `ROUTING_MODEL`, `EXTRACTION_MODEL`, `THINKING_BUDGET` so existing imports keep working.
   - Keep `extraction_contract_fingerprint()` using those resolved module values.
   - Prefer a small pure helper (e.g. `_resolve_thinking_budget(raw)`) for testability.
3. Do **not** change Gemini transport/prompt logic beyond consuming the same constants.
4. Do **not** redesign cache policy (TTL, paths, provider caches) — only ensure cache version still incorporates the resolved model/budget values (already true if constants update before `cache_version` import / or document import-order; if needed, have `cache_version` read from `core.extraction_contract` attributes at compute time — it already imports them).
5. Add `tests/test_extraction_contract.py`:
   - Defaults: with env cleared for the three keys, values equal current defaults; fingerprint stable.
   - Override: monkeypatch env then reload `core.extraction_contract` (or call a resolve helper if you expose one) so models/budget change and fingerprint changes when model changes.
   - Invalid `COI_THINKING_BUDGET=not-a-number` → budget `0`.
6. Update cleanup ExecPlan Progress for Packet 3 + Decision Log note (D-CLEAN-4 applied for model-config). Optionally one line in deviation record §9 debt map marking model-config in progress/done.
7. Run focused tests then deterministic suite (report pre-existing failures accurately; do not expand scope to fix REV-004 docs/e2e).
8. Commit only Packet 3 files; stop for Tester/Reviewer. Do not merge Packets 4 / M07d.

## Scope

Allowed files/modules:

- `core/extraction_contract.py`
- `tests/test_extraction_contract.py` (new)
- `docs/execplans/insurance_document_intelligence_nep_cleanup_and_replan.md` (Progress/Decision Log only)
- `docs/architecture/insurance_document_intelligence_nep_deviation_record.md` (debt-map status line only, optional)
- `.agent/task_packets/cleanup_m02_model_config.md` (+ approval if not already committed)

Expected additions:

- Env-backed resolution with documented names: `COI_ROUTING_MODEL`, `COI_EXTRACTION_MODEL`, `COI_THINKING_BUDGET`
- Unit tests for default / override / invalid budget

## Non-goals

Do not:

- change default model IDs or default thinking budget values;
- redesign `CACHE_VERSION` policy, local cache directories, or Gemini context-cache TTL;
- add stage `duration_ms` (Packet 4);
- touch routing document-type logic (Packet 1 done);
- rename DI tables or execute 31-table SQL;
- grant new-runtime authority or change DI feature flags;
- change canonical save behavior;
- expand into M07d.

## Architecture invariants

- Provider outputs map into provider-neutral contracts.
- Missing evidence does not become invented data.
- New DI behavior defaults to disabled or shadow mode (unchanged).
- Previous extraction and policy history remains immutable.
- External calls do not occur inside DB transactions.
- Tenant boundaries remain enforceable.
- Old Alembic revisions are immutable.
- Model names are configuration, not domain ontology.

## Database impact

- New migration required: **no**

## Feature flags and authority

- None added. Gemini remains baseline. Authority effect `none`.

## Telemetry

- Do not log API keys, full prompts, or document text.
- Existing model name in step metadata may continue to use `EXTRACTION_MODEL` (resolved).

## Test matrix

| Case | Expected |
|---|---|
| Env unset | defaults `gemini-3.1-flash-lite` / `gemini-3.1-flash-lite` / `0` |
| Env override models | fingerprint differs from default fingerprint |
| Invalid thinking budget | `0` |
| Import re-exports | `modules.extraction.extraction_contract` still exposes names |

## Verification commands

```text
.venv/bin/pytest tests/test_extraction_contract.py -v
.venv/bin/pytest tests/ -v --ignore=tests/test_accuracy.py
```

## Acceptance criteria

- [ ] Defaults unchanged when env unset
- [ ] Overrides via `COI_*` env vars work; fingerprint changes when model changes
- [ ] Invalid thinking budget falls back to `0`
- [ ] Existing importers of `ROUTING_MODEL` / `EXTRACTION_MODEL` / `THINKING_BUDGET` keep working
- [ ] Focused tests pass; deterministic suite outcomes reported honestly
- [ ] Cleanup ExecPlan Progress updated for Packet 3
- [ ] Baseline Gemini path remains available; no DI authority change

## Stop conditions

Stop if fingerprint/cache invalidation cannot stay aligned without a large redesign; if secrets would be logged; if scope expands into Packet 4 or cache-policy rewrite.

## Rollback

Revert Packet 3 commit(s). Restores hardcoded constants. No migrations.

## Approval gate

User approved Packet 3 (“Yes” to continue with Packet 3) on 2026-08-07. Implementation authorized for this exact packet only.
