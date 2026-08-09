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
| Planner / fast vs enriched / quality gate | **In progress** | **M08a** merged. **M07R-A/B/C** merged (PRs #19–#21). **M07R-D** schema-only tenant/document integrity is **MERGED** to NEP through GitHub PR #24 at integration commit `c9db5d1`; **M07R-E is MERGED through GitHub PR #25 at integration commit `c5f1fc5`**; **M07R-F remains deferred** (+ M07R-C2 form identity, M01-a). M08b deferred until the M07R P1 gate. |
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
1. M07 scalars **complete**; M08a + M07R-A + M07R-B + M07R-C + M07R-D **merged**; M07R-E **MERGED** through GitHub PR #25 at integration commit `c5f1fc5`
2. M07R-D — selected_candidate FK with tenant+document integrity (**MERGED** through PR #24 at `c9db5d1`; schema-only; runtime writes deferred to M08d)
3. M07R-E — component telemetry (**MERGED** through GitHub PR #25 at integration commit `c5f1fc5`); M07R-F save-time/job one-parse remains **DEFERRED** (+ optional M07R-C2 form_number identity)
4. M01-a — evaluation protocol (parallel; required before threshold freeze)
5. M08b+ — planner/selection/QG/OCR/bake-off only after M07R P1 gate
6. M09  — review evidence UI
7. M10–M11 — schedules / controlled promotion
```

M07d–M07p complete. **M08a** merged. **M07R-A** (PR #19) + **M07R-B** (PR #20) + **M07R-C** (PR #21) merged — cardinality, append-only reps, VIN entity identity. **M07R-D** is **MERGED** to NEP through GitHub PR #24 at integration commit `c9db5d1`; it remains schema-only and its runtime writes remain deferred to M08d. **M07R-E is MERGED through GitHub PR #25 at integration commit `c5f1fc5`. M07R-F remains deferred.** Neither slice changes authority.

Separate track closure: **REV-004** Chromium gate stabilization merged through GitHub PR #23 at integration commit `74d4414`; recovery validation passed all 42 Chromium E2E tests. M07R-E is merged through GitHub PR #25 at integration commit `c5f1fc5`; M07R-F remains deferred.

## Related living plans

- Cleanup (Phase-1 leftovers): [`../execplans/insurance_document_intelligence_nep_cleanup_and_replan.md`](../execplans/insurance_document_intelligence_nep_cleanup_and_replan.md) — **COMPLETE**; milestone branches cleaned after FF merge to NEP
- M07d: [`../execplans/insurance_document_intelligence_m07d_expiration_date_persistence.md`](../execplans/insurance_document_intelligence_m07d_expiration_date_persistence.md) — merged (`66b4b0a`); branch deleted
- M01: [`../execplans/insurance_document_intelligence_m01_evaluation_baseline.md`](../execplans/insurance_document_intelligence_m01_evaluation_baseline.md) (PROPOSED)
- M07R-D: [`../execplans/insurance_document_intelligence_m07rd_selected_candidate_composite_fk.md`](../execplans/insurance_document_intelligence_m07rd_selected_candidate_composite_fk.md) (schema-only; **MERGED** to NEP through GitHub PR #24 at integration commit `c9db5d1`)
