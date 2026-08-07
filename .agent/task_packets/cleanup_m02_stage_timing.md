# Implementation Task Packet — cleanup-m02-stage-timing

Status: **APPROVED for implementation** (user authorized recommended path: merge Packet 3 → NEP, then Packet 4; 2026-08-07).

## Task identity

- Milestone: NEP-cleanup-replan (Phase-1 / M02 leftover — Packet 4)
- Task: Pass per-step `duration_ms` into extraction-run `steps_json` via `_record_run_step` → `record_pipeline_step`, without logging PII/source text; add focused tests; update cleanup ExecPlan Progress.
- Repository: `lutfikeskin/coi-app-tni`
- Base branch: `new-extraction-pipeline` (includes Packet 3 at `3f11938`)
- Milestone branch: `extract/cleanup-m02-stage-timing`
- Authority effect: `none`
- Checklist coverage required: schema | security | cost/latency | docs/ExecPlan | authority/flags | rollback | merge evidence

## Required reading

1. `AGENTS.md`
2. Active ExecPlan: `docs/execplans/insurance_document_intelligence_nep_cleanup_and_replan.md` (Packet 4)
3. `modules/extraction/pipeline.py` — `_record_run_step` (~L298–304) and call sites
4. `core/application/extraction_runs.py` — `record_pipeline_step` already accepts `duration_ms` (~L157–182)
5. Tests: `tests/test_extraction_runs.py`, `tests/test_pipeline_parse_error.py` (patterns)

## Verified current behavior

- `ExtractionRunService.record_pipeline_step(..., duration_ms=None)` already writes `entry["duration_ms"]` when provided
- `GeminiExtractionPipeline._record_run_step` never passes `duration_ms`, so steps in `steps_json` lack timing
- Pipeline already uses `time.perf_counter()` for overall `started_at`

## Objective

> Every successful call path through `_record_run_step` that persists a step should include a non-negative integer `duration_ms` on the step entry (interval since previous step mark, or since mark init), forwarded to `record_pipeline_step`. Metadata allowlist unchanged (no new PII). Focused tests prove a recorded step has `duration_ms`. Defaults/authority unchanged.

## Implementation steps (for Luna Worker)

1. Branch `extract/cleanup-m02-stage-timing` from latest `origin/new-extraction-pipeline`.
2. In `modules/extraction/pipeline.py`:
   - Extend `_record_run_step` to accept optional `duration_ms: int | None = None`.
   - Maintain `ctx._pipeline_step_mark` (perf_counter). On each record: if `duration_ms` is None and mark exists, set `duration_ms = max(0, int((now - mark) * 1000))`; always refresh mark to `now`.
   - Initialize the mark when the extraction run is created / at the start of timed work (e.g. right after `started_at = time.perf_counter()` or on first `_record_run_step` with `duration_ms=0` / omit for first step). Prefer: set mark at `started_at` assignment so the first recorded step after that gets elapsed since start.
   - Forward `duration_ms` into `self.run_service.record_pipeline_step(..., duration_ms=duration_ms)`.
3. Do **not** expand metadata keys beyond the existing allowlist in `record_pipeline_step`.
4. Do **not** redesign cache policy, model env config (Packet 3 done), or routing.
5. Add/extend focused tests:
   - Unit-level: either test `_record_run_step` via a thin pipeline/run_service fixture, or extend `tests/test_extraction_runs.py` / pipeline tests so a recorded step includes `duration_ms` ≥ 0 when using the new mark behavior.
   - Prefer the smallest test that fails before the change and passes after (e.g. mock/spy `record_pipeline_step` or inspect `steps_json` after a minimal pipeline step record helper).
6. Update cleanup ExecPlan: check Packet 4 Progress; note D-CLEAN-4 applied for stage-timing; Outcomes note Phase-1 cleanup packets 1–4 complete when this merges.
7. Optionally one line in deviation record §6/§9 marking stage-timing done on branch.
8. Run focused tests + deterministic suite; report pre-existing e2e reds honestly (REV-004). Commit only Packet 4 files. Stop for Tester/Reviewer.

## Scope

Allowed:

- `modules/extraction/pipeline.py`
- `tests/test_extraction_runs.py` and/or new/extended pipeline-focused test file under `tests/`
- `docs/execplans/insurance_document_intelligence_nep_cleanup_and_replan.md`
- `docs/architecture/insurance_document_intelligence_nep_deviation_record.md` (status lines only)
- `.agent/task_packets/cleanup_m02_stage_timing.md` (+ approval if committing)

## Non-goals

- Cache TTL/path redesign; model env changes; routing changes; DI flags/authority; Alembic; logging PDF text/PII; fixing REV-004 e2e; M07d; M01 corpus.

## Architecture invariants

- No secrets/PII in step metadata (keep allowlist).
- Gemini baseline remains authoritative.
- Missing evidence not invented.
- No schema migration required (`steps_json` already JSON).

## Database impact

- None (uses existing `steps_json` shape).

## Feature flags and authority

- None. Authority effect `none`.

## Telemetry

- Step `duration_ms` only; no prompt/response/document text.

## Test matrix

| Case | Expected |
|---|---|
| Step recorded after mark init | `duration_ms` int ≥ 0 present |
| Explicit `duration_ms` override | forwarded unchanged |
| Metadata allowlist | still strips unknown keys |
| Flag/authority | unchanged |

## Verification commands

```text
.venv/bin/pytest tests/test_extraction_runs.py -v
.venv/bin/pytest tests/test_pipeline_parse_error.py -v
# plus any new focused test file added
.venv/bin/pytest tests/ -v --ignore=tests/test_accuracy.py
```

## Acceptance criteria

- [ ] `_record_run_step` forwards `duration_ms` into `record_pipeline_step`
- [ ] Automatic mark-based timing produces `duration_ms` on persisted steps in the normal pipeline path
- [ ] Focused tests cover presence of `duration_ms`
- [ ] No new metadata keys that could carry PII
- [ ] Cleanup ExecPlan Packet 4 Progress updated
- [ ] Deterministic suite outcomes reported honestly
- [ ] Baseline Gemini / no DI authority change

## Stop conditions

Stop if timing requires holding DB transactions across provider calls; if PII would be logged; if scope expands into cache redesign or e2e fixes.

## Rollback

Revert Packet 4 commit(s). Steps lose `duration_ms` again. No migrations.

## Approval gate

User approved recommended option 1 (merge Packet 3, then Packet 4) on 2026-08-07. Implementation authorized for this exact packet only.
