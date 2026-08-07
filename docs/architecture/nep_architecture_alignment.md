# NEP architecture alignment map

Authority effect: `none`. Documentation only. Does not authorize promotion, schema execution, or new-runtime authority.

This map aligns **what shipped on `new-extraction-pipeline` (NEP)** with the **original architecture / program roadmap phases** after Phase-1 cleanup Packets 1–4 (2026-08-07). Use it with the [deviation record](insurance_document_intelligence_nep_deviation_record.md), [shipped DI schema map](nep_shipped_di_schema_map.md), and [program roadmap](insurance_document_intelligence_program_roadmap.md).

## Authority rails (unchanged)

- Gemini `GeminiExtractionPipeline` remains the sole authoritative extraction baseline and rollback path until an explicit M11 promotion decision.
- New DI capabilities stay `disabled` / `shadow` / `review_suggestion` until promotion gates pass.
- Design SQL [`../database/coi_platform_core_31_tables.sql`](../database/coi_platform_core_31_tables.sql) is never executed against NEP databases.

## Diagram / program phase → NEP status

| Original phase (architecture / program) | NEP status | Notes |
|---|---|---|
| M00 governance staples | **Restored on NEP** | Architecture roadmap, program map, control-plane ADR, M00 ExecPlan, `docs/database/` |
| Phase 1 / M02 contracts + immediate corrections | **Contracts shipped; Phase-1 leftovers closed** | M02 contracts + unused baseline adapter. Cleanup Packets 1–4 closed routing default, SQL/roadmap annotation, env model config, stage `duration_ms`. Cache-policy deep redesign still optional later. |
| Phase 2 document core + selective OCR | **Partial** | M03 schema; M04 page-count shadow; M06b geometry-only save-time pages/regions. Full text-at-rest pages, text-poor detection, selective OCR → **M08+** (`ocr_fallback`) |
| Intake-time document identity (diagrams) | **Path B (KEEP)** | Save-time identity ADR; durable DI rows at canonical save |
| Phase 3 candidates / evidence / scalars | **In progress** | **M07 scalars complete** on NEP (shadow+persist): policy_number, effective/expiration dates, insured_name, carrier_name, underwriter_name, naic_number, endorsement_form_number, vehicles[].vin. Next Phase-3-adjacent: M01 evaluation / M08 planner.
| Planner / fast vs enriched / quality gate | **In progress** | **M08a** merged (shared parse + in-memory `ExtractionPlan` shadow via `EXTRACTION_PLAN_MODE`). Remaining: M08b–h (selection, resolution writes, quality gate, OCR, bake-off, cross-field). |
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

## Recommended next sequence (post Phase-1 cleanup)

```text
1. M07 scalars **complete**; M08a foundation **merged** — next: M08b / M01
2. M08b — plan-driven field registry / selective extractor invocation
3. M01  — evaluation corpus / holdouts / live baseline protocol (parallel OK)
4. M08c–h — save-time shared index, resolution columns, quality gate, OCR, bake-off, cross-field
5. M09  — review evidence UI
6. M10  — forms/tables specialization
7. M11  — controlled promotion only
```

M07d–M07p merged to NEP (through 2026-08-08); **M07 scalar sequence complete**. **M08a** merged (shared parse + `EXTRACTION_PLAN_MODE` shadow). Next: M08b / M01.

Separate track (does not block DI sequencing): **REV-004** NEP tip e2e chromium failures — remediate or waive under Integration, not inside DI field packets.

## Related living plans

- Cleanup (Phase-1 leftovers): [`../execplans/insurance_document_intelligence_nep_cleanup_and_replan.md`](../execplans/insurance_document_intelligence_nep_cleanup_and_replan.md) — **COMPLETE**; milestone branches cleaned after FF merge to NEP
- M07d: [`../execplans/insurance_document_intelligence_m07d_expiration_date_persistence.md`](../execplans/insurance_document_intelligence_m07d_expiration_date_persistence.md) — merged (`66b4b0a`); branch deleted
- M01: [`../execplans/insurance_document_intelligence_m01_evaluation_baseline.md`](../execplans/insurance_document_intelligence_m01_evaluation_baseline.md) (PROPOSED)
