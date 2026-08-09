# NEP architecture alignment map

Authority effect: `none`. Explanatory/historical documentation only. This map does not own current integration or milestone merge status and does not authorize promotion, schema execution, or new-runtime authority. Current merge status is owned solely by the [NEP milestone status ledger](nep_status_ledger.md).

This map explains how implementation on `new-extraction-pipeline` (NEP) aligned with the **original architecture / program roadmap phases** after Phase-1 cleanup Packets 1–4 (2026-08-07). Use it with the [deviation record](insurance_document_intelligence_nep_deviation_record.md), [shipped DI schema map](nep_shipped_di_schema_map.md), and [program roadmap](insurance_document_intelligence_program_roadmap.md).

## Authority rails (unchanged)

- Gemini `GeminiExtractionPipeline` remains the sole authoritative extraction baseline and rollback path until an explicit M11 promotion decision.
- New DI capabilities stay `disabled` / `shadow` / `review_suggestion` until promotion gates pass.
- Design SQL [`../database/coi_platform_core_31_tables.sql`](../database/coi_platform_core_31_tables.sql) is never executed against NEP databases.

## Diagram / program phase → frozen NEP snapshot

Frozen historical snapshot: 2026-08-09 at c7de828. Current status only: [NEP milestone status ledger](nep_status_ledger.md).

Its labels must not be used as live status.

| Original phase (architecture / program) | Historical outcome | Notes |
|---|---|---|
| M00 governance staples | **Restored on NEP** | Architecture roadmap, program map, control-plane ADR, M00 ExecPlan, `docs/database/` |
| Phase 1 / M02 contracts + immediate corrections | **Contracts shipped; Phase-1 leftovers closed** | M02 contracts + unused baseline adapter. Cleanup Packets 1–4 closed routing default, SQL/roadmap annotation, env model config, stage `duration_ms`. Cache-policy deep redesign still optional later. |
| Phase 2 document core + selective OCR | **Partial** | M03 schema; M04 page-count shadow; M06b geometry-only save-time pages/regions. Full text-at-rest pages, text-poor detection, selective OCR → **M08+** (`ocr_fallback`) |
| Intake-time document identity (diagrams) | **Path B (KEEP)** | Save-time identity ADR; durable DI rows at canonical save |
| Phase 3 candidates / evidence / scalars | **In progress** | **M07 scalars complete** on NEP (shadow+persist): policy_number, effective/expiration dates, insured_name, carrier_name, underwriter_name, naic_number, endorsement_form_number, vehicles[].vin. Next Phase-3-adjacent: M01 evaluation and deferred M08b+ planner work. |
| Planner / fast vs enriched / quality gate | **In progress** | **M08a** merged. **M07R-A/B/C** merged (PRs #19–#21). **M07R-D** schema-only tenant/document integrity merged through PR #24 (`c9db5d1`), and **M07R-E** merged through PR #25 (`c5f1fc5`); **M07R-F remains deferred**. M08b and later planner/quality-gate slices remain deferred. |
| Review evidence UI | **Not started** | **M09** |
| Forms / tables / carrier specialization | **Not started** | **M10** |
| Controlled promotion | **Not started** | **M11** only |
| Evaluation corpus / holdouts / live baselines | **Open gate** | **M01** — required before claiming promotion readiness; does not freeze shadow foundation work |

## Foundations confirmed KEEP (cleanup D-CLEAN-1)

- Path B save-time document identity
- Geometry-only `document_pages` / `document_regions` (no source text at rest)
- PyMuPDF as current native adapter (pdf-inspector bake-off deferred to M08)
- Shipped naming: `pipeline_component_runs`, `extraction_runs`, candidate `field_name` (dual-map vs roadmap §8; no live renames)
- Shadow / disabled DI flags; Gemini authoritative until M11

## Historical sequence note and current route

The Phase-1 cleanup and M07 scalar sequence are closed historical work. M07d–M07p, M08a, and M07R-A through M07R-E subsequently merged; M07R-D is schema-only and its runtime writes remain deferred, while M07R-F is deferred. The earlier recommendation to proceed from pending M07d or an unstarted planner is therefore stale.

For the reconciled Git evidence, exact current states, and next bounded M01-a step, use only the [NEP milestone status ledger](nep_status_ledger.md). REV-004 Chromium stabilization (PR #23) is a separate platform-test track and not an NEP milestone.

Frozen historical snapshot: 2026-08-09 at c7de828. Current status only: [NEP milestone status ledger](nep_status_ledger.md).

## Related living plans

These pointers explain the frozen snapshot and do not establish current merge status.

- Cleanup (Phase-1 leftovers): [`../execplans/insurance_document_intelligence_nep_cleanup_and_replan.md`](../execplans/insurance_document_intelligence_nep_cleanup_and_replan.md) — **COMPLETE**; milestone branches cleaned after FF merge to NEP
- M07d: [`../execplans/insurance_document_intelligence_m07d_expiration_date_persistence.md`](../execplans/insurance_document_intelligence_m07d_expiration_date_persistence.md) — merged (`66b4b0a`); branch deleted
- M01: [`../execplans/insurance_document_intelligence_m01_evaluation_baseline.md`](../execplans/insurance_document_intelligence_m01_evaluation_baseline.md) (PROPOSED)
- M07R-D: [`../execplans/insurance_document_intelligence_m07rd_selected_candidate_composite_fk.md`](../execplans/insurance_document_intelligence_m07rd_selected_candidate_composite_fk.md) (schema-only; **MERGED** to NEP through GitHub PR #24 at integration commit `c9db5d1`)
