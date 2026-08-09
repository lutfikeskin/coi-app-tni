# NEP plan deviation record

Authority effect: `none`. Explanatory/historical documentation staple only. This record does not own current integration or milestone merge status; use the sole documentation authority, the [NEP milestone status ledger](nep_status_ledger.md).

This record explains how `new-extraction-pipeline` (NEP) diverged from the M00 governance staples created on `extract/00-governance`, what was actually implemented, what was missed, and what remains for later milestones. It does **not** authorize runtime, schema, or promotion changes.

## 1. Authority hierarchy (after staple repair)

| Layer | Role |
|---|---|
| Code, Alembic, tests, config | Strongest evidence of current runtime and schema |
| Root guides (`EXTRACTION.md`, `DATABASE.md`, …) | Current-system operating docs |
| Per-milestone ExecPlans under `docs/execplans/insurance_document_intelligence_m*` | Living implementation records for NEP slices |
| This deviation record | Explicit map of NEP vs M00 target architecture/SQL |
| Architecture + program roadmaps + diagrams | Target intent and gated M00–M11 sequence |
| `docs/database/coi_platform_core_31_tables.sql` | Design-only target schema (never execute) |
| `docs/execplans/insurance_document_intelligence_m00_governance.md` | Accepted M00 governance ExecPlan (restored; do not reopen) |
| `docs/execplans/historical/new_extraction_pipeline_execplan.md` | Superseded monolithic plan (audit only) |

Gemini remains the sole authoritative extraction baseline and rollback path until an explicit M11 promotion decision.

## 2. Where the docs tree broke

```text
2026-08-01  e922344 — M00 staples created on extract/00-governance
            (architecture, program map, ADR, docs/database/ 31-table SQL, M00 ExecPlan)

            NEP implements M02–M07c without merging those staples
            (merge-base with governance never contained docs/database/)

2026-08-07  docs restore — roadmap + diagrams + ADR onto NEP
            D-DOCS-4 skipped M00 ExecPlan; docs/database/ never restored
            → dangling links from AGENTS.md / ADR / program roadmap
```

The incomplete restore is the break that made staples look “removed” on NEP. They lived only on `extract/00-governance` until the 2026-08-07 staple-repair packet restored them.

Restored SQL SHA-256 (exact governance bytes):

`9847e7143ec8a39d0f0cec8b71bfb0c5106acf3cf68d71c5cf20887b4a830e6a`

## 3. Architecture deviations (diagrams / roadmap vs NEP)

Frozen historical snapshot: 2026-08-09 at c7de828. Current status only: [NEP milestone status ledger](nep_status_ledger.md).

| Target (diagrams / architecture roadmap) | NEP reality |
|---|---|
| Phase 2: full document core + selective OCR | **M04** shipped page-count shadow only; OCR / enriched path deferred (`ocr_fallback`, M08+) |
| Intake → represent → extract → persist pages | **Path B:** durable pages/candidates at **save time** (ADR: document identity at save time); M06b/M06c |
| Pages/regions carry native/OCR text | **Geometry-only** persistence (no source text columns) — security/PII posture |
| Preferred native processor bake-off (monolithic plan: pdf-inspector) | **PyMuPDF** is the current adapter; [Firecrawl pdf-inspector](https://github.com/firecrawl/pdf-inspector) deferred to **M08** insurance-fixture bake-off |
| Phase 1: config, routing, telemetry fixes | Cleanup Packets 1–4 **closed** routing default, environment model configuration, and stage timing; cache-policy verification/split remains optional future work. |
| Planner / fast vs enriched / quality gate | **M08a merged** as extraction-plan shadow; M08b+ planner selection, quality gate, OCR, and bake-off remain deferred. |
| One living monolithic ExecPlan | Replaced by **per-milestone** ExecPlans + task packets |

End-state target (LLM-assisted control plane, Gemini as adapter until promotion) remains the same. Execution path is narrower and save-time oriented.

## 4. Database deviations (31-table SQL vs Alembic)

**Design-only target:** [`../database/coi_platform_core_31_tables.sql`](../database/coi_platform_core_31_tables.sql)

**Current truth:** [`../../core/database.py`](../../core/database.py) + [`../../alembic/versions/`](../../alembic/versions/)

### Shipped on NEP (additive DI slices)

- `pipeline_component_runs` (not `document_processor_runs`)
- `document_pages` / `document_regions` (geometry-focused; no native/OCR text columns)
- `extraction_candidates` / `extraction_candidate_evidence`
- Nullable resolved-field extensions on `extracted_fields` (no competing `extraction_resolutions` table)
- Candidate field identity uses **`field_name`** (not `field_path`); M07R-C ships nullable `entity_type` / `entity_key` / `ordinal` on `extraction_candidates` (VIN wired; form_number still NULL until M07R-C2). `ordinal` is a NEP extension vs roadmap §8 DDL omission (alignment sequence binding).
- M07R-D merged via PR #24 and adds required `extracted_fields.tenant_id`, backfilled from `documents.tenant_id`, and replaces M05 D7's plain selected-candidate FK / M05 R2 application-only tenant check with the shipped-pattern three-column `RESTRICT` FK `(tenant_id, document_id, selected_candidate_id) → extraction_candidates(tenant_id, document_id, id)`. The reserved link remains unwritten; M08d owns runtime resolution writes.

### Target SQL / roadmap naming not shipped as drawn

- Architecture roadmap §8 sketches: `document_processor_runs`, `extraction_attempts` naming tension (NEP kept `extraction_runs`), text-heavy pages/regions, candidate `field_path`, separate `extraction_resolutions`, planner catalogs
- The **31-table** design SQL is core-platform only; it does **not** define the DI extension tables above. Do not treat missing DI tables in that file as an implementation gap in the staple.

Do **not** execute the 31-table SQL against NEP databases. Future slices remain additive Alembic migrations.

**Dual map (shipped ↔ roadmap §8):** [`nep_shipped_di_schema_map.md`](nep_shipped_di_schema_map.md) (cleanup Packet 2).

## 5. Frozen implemented inventory (NEP)

Frozen historical snapshot: 2026-08-09 at c7de828. Current status only: [NEP milestone status ledger](nep_status_ledger.md).

Authority for all new DI behavior remains `disabled` / `shadow` only unless noted. Gemini is authoritative.

| Slice | ExecPlan | Notes |
|---|---|---|
| M02 | `insurance_document_intelligence_m02_provider_neutral_contracts.md` | Contracts + unused baseline adapter; routing/config/telemetry fixes not in scope |
| M03 | `insurance_document_intelligence_m03_document_core_schema.md` | Additive schema only |
| M04 | `insurance_document_intelligence_m04_document_core_shadow.md` | Page-count shadow; thinner than full Phase 2 |
| M05 | `insurance_document_intelligence_m05_candidate_evidence_schema.md` | Candidates/evidence schema |
| M06a | `insurance_document_intelligence_m06_policy_number_walking_skeleton.md` | In-memory policy_number shadow |
| M06b | `insurance_document_intelligence_m06b_document_core_persistence.md` | Save-time geometry persistence |
| M06c | `insurance_document_intelligence_m06c_candidate_evidence_persistence.md` | Save-time policy_number candidates/evidence |
| M07a/b | effective_date shadow + persistence ExecPlans | Merged |
| M07c | expiration_date shadow ExecPlan | Merged |
| M07d | expiration_date persistence | Merged to NEP (`66b4b0a`); current merge authority is the status ledger. |
| M07R-A–E | cardinality resolution, immutable representation history, candidate identity, selected-candidate integrity, and component telemetry | Merged through PRs #19–#21 and #24–#25. M07R-D is schema-only and its runtime writes remain deferred; M07R-F remains deferred. Current merge authority is the status ledger. |
| Docs restore | `insurance_document_intelligence_docs_architecture_roadmap_restore.md` | Incomplete vs staples; gap closed by staple repair |
| Local gold labeler | `tools/gold_labeler/` | Accuracy fixture authoring aid; not DI authority |

Concrete flags in use include `DOCUMENT_CORE_MODE`, `DOCUMENT_CORE_PERSISTENCE_MODE`, `CANDIDATE_GENERATION_MODE`, `SHADOW_FIELD_COMPARISON_MODE`, `CANDIDATE_PERSISTENCE_MODE` (`disabled` \| `shadow`).

## 6. Missed vs future

| Item | Status |
|---|---|
| M01 evaluation corpus / holdouts / live baselines as promotion gate | Still required before authority; living ExecPlan **PROPOSED** — [`../execplans/insurance_document_intelligence_m01_evaluation_baseline.md`](../execplans/insurance_document_intelligence_m01_evaluation_baseline.md). Alignment map: [`nep_architecture_alignment.md`](nep_architecture_alignment.md). |
| M02 immediate fixes (unsafe routing default, model config, cache policy, stage telemetry) | Routing default **closed** on NEP (`cleanup-m02-routing-default`, 2026-08-07). Model config **closed** (`3f11938`, Packet 3). Stage timing **closed** on NEP (`df24f87`, Packet 4). Cache policy still verify/split (optional later). Phase-1 Packets 1–4 complete. |
| Full preflight / text-poor detection / selective OCR | Future (`ocr_fallback`, M08+) |
| Planner, fast/enriched paths, quality gate | **M08a merged** as extraction-plan shadow; M08b and later planner/quality-gate slices are deferred. |
| pdf-inspector vs PyMuPDF bake-off | Deferred to a later approved M08 slice; it was not part of merged M08a. |
| Review evidence UI | **M09** |
| Forms/tables/carrier specialization | **M10** |
| Controlled promotion | **M11** only |

## 7. What we keep doing

1. Treat restored M00 architecture + `docs/database/` SQL as **staples** (intent and design), not executable schema.
2. Implement only via approved milestone branches and living ExecPlans.
3. Keep Gemini authoritative until M11 gates pass.
4. Treat Path B / geometry-only / PyMuPDF / shipped naming as **current NEP practice** until an approved packet or ADR revises them (see §8 — open to planner revision).
5. Stop navigating from the superseded monolithic ExecPlan except as historical context.

## 8. Triage (confirmed 2026-08-07)

Explorer + Migration Planner (Grok 4.5 High) confirmed the seed. **No Revisit wave** in cleanup. Living plan: [`../execplans/insurance_document_intelligence_nep_cleanup_and_replan.md`](../execplans/insurance_document_intelligence_nep_cleanup_and_replan.md).

| Class | Item | Status |
|---|---|---|
| KEEP | Path B save-time document identity | Confirmed (ADR-0001 / M06b) |
| KEEP | Geometry-only `document_pages` / `document_regions` | Confirmed (PII posture) |
| KEEP | PyMuPDF as current `DocumentProcessor` | Confirmed; pdf-inspector bake-off stays M08 |
| KEEP | Naming: `pipeline_component_runs`, `extraction_runs`, candidate `field_name` | Confirmed; dual-map docs via Packet 2 — not live renames |
| KEEP | Shadow / disabled DI flags; Gemini authority until M11 | Confirmed |
| FIX (closed) | Unsafe routing default invents `declarations_page` | **Done** — Packet 1: pinned + no hint → `unknown` |
| FIX (docs) | Roadmap §8 / 31-table scope vs shipped DI schema | **Packet 2** — [`nep_shipped_di_schema_map.md`](nep_shipped_di_schema_map.md) |
| FIX (closed) | Stage timing (+ cache verify still open) | Packet 3 NEP `3f11938`; Packet 4 NEP `df24f87` (`duration_ms` in `steps_json`); cache policy verify/split remains optional |
| DEFER | OCR / preflight / enriched path; planner/quality gate; review UI; forms; promotion; table renames / text-at-rest | M08–M11 or explicit Revisit |

Historical briefing entrypoint: [`SOL_CLEANUP_AND_ROADMAP_REPLAN_BRIEF.md`](SOL_CLEANUP_AND_ROADMAP_REPLAN_BRIEF.md).

## 9. Concrete debt map

Docs-only pointers for verification (not an implementation mandate). Suggested packet IDs are placeholders Sol may rename.

| Debt | Location | Suggested packet id |
|---|---|---|
| ~~Routing default invents `declarations_page`~~ | Closed by `cleanup-m02-routing-default` on NEP | — |
| ~~Extraction / routing model names hardcoded~~ | **Done** on `extract/cleanup-m02-model-config` — env `COI_ROUTING_MODEL` / `COI_EXTRACTION_MODEL` / `COI_THINKING_BUDGET` with preserved defaults | `cleanup-m02-model-config` |
| ~~Stage telemetry missing `duration_ms`~~ / cache policy | Stage timing **closed** on NEP (`df24f87`) — `_record_run_step` → `steps_json.duration_ms`. Cache policy still verify/split. | cache split only if needed later |
| Design SQL / roadmap §8 naming vs shipped DI tables | `docs/database/README.md`, [`nep_shipped_di_schema_map.md`](nep_shipped_di_schema_map.md), architecture roadmap §8.1 note, this record §4 | `cleanup-docs-sql-annotation` |
| M04 thinner than Phase 2 (page-count shadow only) | `docs/execplans/insurance_document_intelligence_m04_document_core_shadow.md`; flags `DOCUMENT_CORE_*` | future M08+ / enriched-path packets |
| Gold labeler / golden `_meta.document_type` contracts | `tools/gold_labeler/`, `tools/gold_labeler/README.md`, labeling notes in `docs/DEVELOPMENT.md` / `docs/EXTRACTION.md` | only if taxonomy or golden shape changes |

## 10. Sol decision rights and deliverables

Sol (or any planner using the briefing) **may** conclude that NEP foundations should remain, adjust, or be revisited. Required output shape, then **hard stop for user approval** before any Worker implementation:

1. Sol’s own Keep / Fix / Defer / **Revisit** table (may differ from §8).
2. For each Revisit: options, evidence (paths/symbols/ADRs), blast radius, recommended sequence.
3. Ordered cleanup / adjustment task packets (smallest coherent units).
4. Replanned future ExecPlan roadmap (M01, remaining M07, M08–M11) mapped to original diagram phases (preflight, enriched path, planner, OCR, quality gate, promotion).
5. Gold-labeler impact note: none / docs only / small UI or golden-contract change.
6. Verification commands and stop conditions per packet.
7. Explicit ask for user approval before implementation.

**Safety rails (not architecture verdicts):** do not execute the 31-table SQL; do not grant new-runtime authority; prefer additive Alembic over rewriting immutable migrations; prefer small packets over a single M03–M07 rewrite PR.

## Related paths

- Sol briefing entrypoint: [`SOL_CLEANUP_AND_ROADMAP_REPLAN_BRIEF.md`](SOL_CLEANUP_AND_ROADMAP_REPLAN_BRIEF.md)
- Architecture index: [`README.md`](README.md)
- Program sequence: [`insurance_document_intelligence_program_roadmap.md`](insurance_document_intelligence_program_roadmap.md)
- Database design index: [`../database/README.md`](../database/README.md)
- M00 ExecPlan: [`../execplans/insurance_document_intelligence_m00_governance.md`](../execplans/insurance_document_intelligence_m00_governance.md)
- Historical monolithic plan: [`../execplans/historical/new_extraction_pipeline_execplan.md`](../execplans/historical/new_extraction_pipeline_execplan.md)
- Save-time identity ADR: [`adr-0001-document-identity-at-save-time.md`](adr-0001-document-identity-at-save-time.md)
- Control-plane ADR: [`decisions/ADR-0001-insurance-document-intelligence-control-plane.md`](decisions/ADR-0001-insurance-document-intelligence-control-plane.md)
- Local gold labeler: [`../../tools/gold_labeler/README.md`](../../tools/gold_labeler/README.md)
