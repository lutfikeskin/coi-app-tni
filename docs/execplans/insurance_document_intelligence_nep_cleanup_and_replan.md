# NEP cleanup and roadmap replan

This ExecPlan is a living document. Maintain `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` per `.agent/PLANS.md`.

Authority effect: `none` for cleanup Packets 1–4 (baseline / docs only). Gemini remains the authoritative extraction baseline until an explicit M11 promotion decision. Do not execute `docs/database/coi_platform_core_31_tables.sql`. Do not rename live DI tables in this plan.

## Purpose / Big Picture

Close unfinished Phase-1 / M02 debt on `new-extraction-pipeline` (NEP) without unwinding accepted foundations: fix the unsafe user-pinned routing default, annotate NEP vs target-DDL naming, externalize model/thinking config, and record stage timing. Preserve Gemini as the sole authoritative extractor until M11. Keep Path B save-time identity, geometry-only pages/regions, PyMuPDF as the current native adapter, and shipped DI naming (`pipeline_component_runs`, `extraction_runs`, candidate `field_name`).

**Status (2026-08-07): COMPLETE** for Packets 1–4 + architecture-alignment closeout. M07d merged separately. M01 remains PROPOSED (promotion gate, not cleanup debt).

After Packet 1, a user-pinned policy upload with no early-page document-type hint is labeled `unknown` instead of inventing `declarations_page`.

## Progress

- [x] (2026-08-07) Explorer scout `thr_hecpt5n7a9` verified Keep/Fix/Defer seed and routing debt
- [x] (2026-08-07) Migration Planner `thr_w9bggaa2gr` (Grok 4.5 High) produced triage + Packet 1
- [x] (2026-08-07) User approved Packet 1; `extraction-milestone-implement` `wfr_9d3f7e72-43c1-43d3-adf9-d5bddd8e0525` ran Worker → Tester → Reviewer
- [x] (2026-08-07) Packet 1 code + tests on `extract/cleanup-m02-routing-default`; Reviewer `changes_required` for process (REV-001/002), code `accept_with_risks`
- [x] (2026-08-07) Address Reviewer findings: commit allowed deliverables only; exclude `docs/database/`; assert log `source=unknown` (REV-003)
- [x] (2026-08-07) Merge Packet 1 to NEP (`cf23708`); REV-004 suite red remains a separate waiver/remediation track
- [x] (2026-08-07) Fast-forward `extract/00-docs-staple-repair` onto NEP (`c650e90` then Packet 1) — deviation record, Sol brief, M00 staples, design SQL on tip
- [x] (2026-08-07) Packet 2: `cleanup-docs-sql-annotation` — shipped DI dual-map + 31-table scope clarification + deviation §8 confirmed triage
- [x] (2026-08-07) Packet 3: `cleanup-m02-model-config` — env-backed `COI_ROUTING_MODEL` / `COI_EXTRACTION_MODEL` / `COI_THINKING_BUDGET`; defaults preserved; fingerprint + cache-version inputs use resolved values
- [x] (2026-08-07) Packet 4: `cleanup-m02-stage-timing` — `_record_run_step` forwards mark-based `duration_ms` into `steps_json`; metadata allowlist unchanged; focused tests in `tests/test_pipeline_stage_timing.py`
- [x] (2026-08-07) Packet 4 merged to NEP (`df24f87`) — Phase-1 cleanup Packets 1–4 **complete**
- [x] (2026-08-07) Gold-labeler impact: **none** required for Packets 1–4 (taxonomy/`unknown` already supported; no golden-contract change)
- [x] (2026-08-07) Open standalone M01 ExecPlan (PROPOSED): `insurance_document_intelligence_m01_evaluation_baseline.md`
- [x] (2026-08-07) Publish architecture alignment map: `docs/architecture/nep_architecture_alignment.md`
- [x] (2026-08-07) M07d implementation merged to NEP (`66b4b0a`) — Phase-3 expiration-date persistence
- [x] (2026-08-07) Branch hygiene: delete merged remote/local cleanup + M07d (+ other fully-contained extract/*) branches; no empty PRs (already FF-merged to NEP)
- [ ] REV-004 e2e remediation / waiver (Integration track; not a DI field packet)

## Surprises & Discoveries

- Observation: Taxonomy `unknown` is extractable with `full_policy`; Packet 1 uses `unknown` without forcing classifier or blocking extraction.
  Evidence: `core/document_taxonomy.py` DOCUMENT_TYPES; Tester/Reviewer VERIFIED

- Observation: NEP tip at Packet 1 branch cut (`8d150e2`) does not yet contain staple-repair docs (`insurance_document_intelligence_nep_deviation_record.md`, Sol brief, restored `docs/database/` design SQL). Those live on `extract/00-docs-staple-repair`.
  Evidence: `git show origin/new-extraction-pipeline:docs/architecture/insurance_document_intelligence_nep_deviation_record.md` → missing; present on staple-repair tip

- Observation: Deterministic suite is already red on clean NEP tip (5 documentation_contracts + 10 e2e); Packet 1 does not introduce those failures.
  Evidence: Tester stash repro; Reviewer REV-004

## Decision Log

- Decision: D-CLEAN-1 Keep Path B, geometry-only pages/regions, PyMuPDF adapter, shipped DI naming, and shadow/disabled DI flags; no Revisit wave.
  Rationale: Explorer evidence supports KEEP; high blast radius for renames/text-at-rest without review need. Aligns with ADR-0001 and M06b practice while target diagrams remain intent.
  Date/Author: 2026-08-07 / Migration Planner thr_w9bggaa2gr

- Decision: D-CLEAN-2 No Revisit packets in this cleanup wave.
  Rationale: Foundations work; cleanup focuses on FIX/docs debt toward original Phase-1 / diagram intent without rewriting M03–M07.
  Date/Author: 2026-08-07 / Migration Planner

- Decision: D-CLEAN-3 Packet 1 routing semantics: user-pinned + no text hint → `document_type=unknown` (not `declarations_page`); classifier remains skipped; extractability unchanged.
  Rationale: Matches historical Milestone 2 intent; taxonomy already defines `unknown` as extractable; Options B/C deferred.
  Date/Author: 2026-08-07 / Migration Planner; user approved
  Applied: 2026-08-07 / Worker + post-review fix — `resolve_routing` no-hint default is `unknown`; log source `unknown`; regression tests including caplog assert

- Decision: D-CLEAN-4 Split M02 leftovers into routing / docs / model-config / stage-timing packets.
  Rationale: Luna-sized slices; Reviewer-friendly PRs.
  Date/Author: 2026-08-07 / Migration Planner
  Applied (model-config): 2026-08-07 / Worker on `extract/cleanup-m02-model-config` — env-backed resolution with unchanged defaults; `extraction_contract_fingerprint()` and `cache_version` continue to consume resolved module values
  Applied (stage-timing): 2026-08-07 / Worker on `extract/cleanup-m02-stage-timing` — `ctx._pipeline_step_mark` initialized at `started_at`; `_record_run_step` computes/forwards `duration_ms` to `record_pipeline_step`; no new metadata keys

- Decision: D-CLEAN-5 DI naming divergence is vs architecture roadmap §8 DDL; the 31-table staple is core-platform design-only and must not be executed on NEP.
  Rationale: Contradiction C2/C3; Packet 2 annotates dual-map rather than renaming live tables.
  Date/Author: 2026-08-07 / Migration Planner

- Decision: D-CLEAN-6 M01 deferred as its own ExecPlan; M07d separate approval track.
  Update (2026-08-07): M01 ExecPlan opened PROPOSED; M07d approved for implementation as next Phase-3 slice per alignment map.
  Date/Author: 2026-08-07 / Migration Planner (update: architecture alignment remediation)

- Decision: D-CLEAN-7 Authority effect for cleanup = none; no promotion.
  Rationale: AGENTS.md authority protection until M11.
  Date/Author: 2026-08-07 / Migration Planner

- Decision: D-CLEAN-8 Post-Reviewer process: commit only Packet 1 allowed files; never stage untracked `docs/database/` on this branch; treat NEP suite red as REV-004 waiver/remediation outside Packet 1.
  Rationale: Reviewer REV-001/002/004; user directed accept-commit without ignoring findings.
  Date/Author: 2026-08-07 / parent thread after `wfr_9d3f7e72`

- Decision: D-CLEAN-5 Applied (Packet 2): publish `nep_shipped_di_schema_map.md`; clarify 31-table SQL is core-platform only; annotate architecture roadmap §8.1; update deviation record triage to confirmed KEEP/FIX status.
  Rationale: Planners must not invent conflicting migrations; alignment with original architecture intent without live renames.
  Date/Author: 2026-08-07 / Packet 2 on `extract/cleanup-docs-sql-annotation`

- Decision: D-CLEAN-9 Publish `nep_architecture_alignment.md` mapping diagram/program phases to NEP status and post-cleanup sequence (M07d → M01 protocol → M08–M11).
  Rationale: Close the “where are we vs original architecture” gap after Phase-1 Packets 1–4 without changing runtime authority.
  Date/Author: 2026-08-07 / architecture alignment remediation

## Outcomes & Retrospective

### Packet 1 (merged to NEP)

- Objective: pinned + empty early text → `document_type=unknown`; quote and hint paths preserved; focused suite 25/25; log `source=unknown` asserted.
- Merged to `new-extraction-pipeline` at `cf23708` after staple-repair FF (`c650e90`).
- Remaining risk: REV-004 deterministic suite red on NEP tip (docs-contract/e2e) — separate from Packet 1.

### Packet 2 (docs annotation)

- Dual-map shipped DI schema vs roadmap §8; 31-table staple scoped as core-platform design-only; deviation record §8 marked confirmed.

### Packet 3 (model-config)

- Env-backed `COI_ROUTING_MODEL` / `COI_EXTRACTION_MODEL` / `COI_THINKING_BUDGET`; defaults preserved; merged to NEP at `3f11938`.

### Packet 4 (stage-timing)

- Objective: per-step `duration_ms` on extraction-run `steps_json` via `_record_run_step` mark intervals; metadata allowlist unchanged; authority none.
- Merged to NEP at `df24f87`. Phase-1 cleanup Packets 1–4 **complete**.
- Remaining risk: REV-004 e2e red on NEP tip — separate Integration track.

### Phase-1 cleanup retrospective

Phase-1 / M02 leftover debt addressed without unwinding Path B, geometry-only pages, PyMuPDF, or shipped DI naming. Future work returns to the original program sequence via [`../architecture/nep_architecture_alignment.md`](../architecture/nep_architecture_alignment.md): further M07 scalars → M01 protocol → M08–M11.

### Closeout (2026-08-07)

- Cleanup Packets 1–4, staple repair, architecture alignment docs, and M07d are on `new-extraction-pipeline` tip (see git history through `2161b12`+).
- Milestone branches were FF-merged directly to NEP during the wave; opening GitHub PRs after the fact would be empty (`ahead=0`), so closeout is branch delete + docs only.
- Remote branches deleted after `merge-base --is-ancestor` check: `extract/cleanup-architecture-alignment`, `extract/07d-expiration-date-persistence`, `extract/00-docs-staple-repair`, plus other fully-contained historical extract remotes listed in the hygiene commit.
- Retained remotes with unique unmerged tips (do not delete without separate review): `extract/00-governance`, `extract/00-governance-closeout`, `extract/04-document-core-shadow`.

## Context and Orientation

NEP shipped M02–M07c in shadow with Path B save-time identity and geometry-only pages. M02 left Phase-1 routing/config/telemetry unfinished relative to the architecture/program roadmaps and the superseded monolithic ExecPlan Milestone 2. Staple-repair restores M00 architecture staples and the NEP deviation record on a docs branch that has not yet merged to NEP tip used for this Packet 1 cut.

Key references (on staple-repair / after merge to NEP):

- `docs/architecture/insurance_document_intelligence_nep_deviation_record.md`
- `docs/architecture/SOL_CLEANUP_AND_ROADMAP_REPLAN_BRIEF.md`
- `docs/architecture/insurance_document_intelligence_architecture_roadmap.md`
- `docs/architecture/insurance_document_intelligence_program_roadmap.md`
- `docs/architecture/adr-0001-document-identity-at-save-time.md`
- Design-only SQL: `docs/database/coi_platform_core_31_tables.sql` (never execute)

Packet 1 surface: `modules/extraction/document_routing.py` `resolve_routing` and `tests/test_document_routing.py`.

## Plan of Work

1. Finish Packet 1 merge to NEP with clean commit scope.
2. Land staple-repair documentation on NEP (or rebase Packet 2 onto a tip that includes it) so architecture alignment docs exist before Packet 2 annotation.
3. Packet 2: annotate shipped DI schema vs roadmap §8; clarify 31-table scope; update deviation record Progress for closed routing debt.
4. Packet 3: model/thinking config externalization with fingerprint safety.
5. Packet 4: stage `duration_ms` telemetry.
6. Then schedule M01 ExecPlan; keep M07d on its own approval; resume M08–M11 per program roadmap (preflight/OCR/planner/quality gate/review/promotion).

## Future roadmap mapping (diagram phases)

| Track | Diagram / program phase | Sequencing |
|---|---|---|
| Cleanup Packets 1–4 | Finish Phase-1 leftovers M02 promised but deferred | Before treating Phase-1 closed |
| M07d | Phase-3 scalar persistence (expiration) | Separate packet; prefer after Packet 1 |
| M01 | Evaluation corpus / holdouts / live baselines | New ExecPlan after cleanup (or parallel after Packet 1); before M11 |
| M08 | Planner, resolver, quality gate, fast/enriched, OCR, pdf-inspector bake-off | After M07 field slices + enough M01 protocol |
| M09 | Review evidence UI | After M08 shadow outputs worth reviewing |
| M10 | Forms/tables/carrier specialization | After M08/M09 |
| M11 | Controlled promotion | Gates: M01 + metrics + security + rollback |

## Concrete Steps (Packet 1)

See `.agent/task_packets/cleanup_m02_routing_default.md` and `.agent/task_packets/cleanup_m02_routing_default_approval.md`.

Allowed commit paths only:

- `modules/extraction/document_routing.py`
- `tests/test_document_routing.py`
- `docs/execplans/insurance_document_intelligence_nep_cleanup_and_replan.md`
- `docs/execplans/README.md`

Do not stage: `docs/database/`, unrelated untracked staple artifacts on this branch.

## Validation and Acceptance

```text
.venv/bin/pytest tests/test_document_routing.py -v
.venv/bin/pytest tests/ -v --ignore=tests/test_accuracy.py
```

Focused routing module must be green. Full deterministic suite may still fail on pre-existing NEP docs-contract/e2e (REV-004); report accurately; do not expand Packet 1 to fix them.

## Idempotence and Recovery

Packet 1 is a pure routing-label change plus tests and docs. Rollback: revert the Packet 1 commit(s). No migration. Restores invented `declarations_page` for pinned+no-hint (known-unsafe emergency only).

## Artifacts and Notes

- Explorer: `thr_hecpt5n7a9`
- Planner: `thr_w9bggaa2gr`
- Implement workflow: `wfr_9d3f7e72-43c1-43d3-adf9-d5bddd8e0525`
- Reviewer findings: REV-001 commit evidence; REV-002 exclude `docs/database/`; REV-003 log assert; REV-004 NEP suite waiver
- Staple-repair branch (docs not yet on NEP tip): `extract/00-docs-staple-repair`
