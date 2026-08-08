# NEP shipped document-intelligence schema map

Authority effect: `none`. Documentation map only. Not a migration and not executable SQL.

This file dual-maps **shipped NEP** document-intelligence tables (Alembic / `core/database.py`) to names that appear in the **target architecture roadmap §8 DDL**. It exists so planners do not invent conflicting migrations or treat design prose as current schema.

## Authority hierarchy

| Layer | Role |
|---|---|
| `core/database.py` + `alembic/versions/` | Current schema truth |
| This map + [`insurance_document_intelligence_nep_deviation_record.md`](insurance_document_intelligence_nep_deviation_record.md) §4 | Explicit NEP vs target naming |
| [`insurance_document_intelligence_architecture_roadmap.md`](insurance_document_intelligence_architecture_roadmap.md) §8 | Target intent DDL (not shipped as drawn) |
| [`../database/coi_platform_core_31_tables.sql`](../database/coi_platform_core_31_tables.sql) | Design-only **core platform** schema (31 tables). It is **not** the DI extension catalog and must never be executed against NEP databases |

## Important scope split

The restored 31-table SQL covers tenants, accounts, policies, documents, `extraction_runs`, `extracted_fields`, jobs, artifacts, and related core entities. It does **not** define NEP additive DI tables such as `document_pages`, `document_regions`, `extraction_candidates`, or `pipeline_component_runs`.

Those DI concepts appear in architecture roadmap §8 (and related diagrams). NEP implemented additive Alembic slices with the **shipped** names below. Divergence from roadmap §8 is intentional NEP practice until an approved Revisit packet says otherwise (cleanup D-CLEAN-1 / D-CLEAN-5).

## Dual map (roadmap §8 / design intent → NEP shipped)

| Target / roadmap concept | NEP shipped | Notes |
|---|---|---|
| `document_processor_runs` | `pipeline_component_runs` | Component runs for native/shadow processors; not a rename of `extraction_runs` |
| `extraction_attempts` (roadmap naming tension) | `extraction_runs` | NEP kept existing `extraction_runs`; do not introduce a second overlapping run table |
| `document_pages` (with native/OCR text columns in target DDL) | `document_pages` (geometry-focused) | No source-text columns at rest (PII posture) |
| `document_regions` (with text in target DDL) | `document_regions` (geometry / bbox) | Same geometry-only posture |
| `extraction_candidates.field_path` | `extraction_candidates.field_name` | Dotted paths may appear in values; column is `field_name`; M07R-C adds nullable `entity_type` / `entity_key` / `ordinal` (VIN wired; form_number deferred to M07R-C2) |
| `extraction_candidate_evidence` | `extraction_candidate_evidence` | Region-linked evidence rows |
| `extraction_resolutions` (separate table in some target sketches) | Nullable resolved-field columns on `extracted_fields` | No competing resolutions table on NEP. On the M07R-D milestone branch, `extracted_fields.tenant_id` is required and the reserved `selected_candidate_id` uses the named three-column tenant+document `RESTRICT` FK; runtime resolution writes remain deferred. |
| Broader catalog (`extraction_plans`, form families, …) | Not shipped | Later milestones only |

## How to use this map

1. When writing a milestone packet that touches persistence, name **shipped** tables/columns unless the packet explicitly adds a new additive migration.
2. When reading roadmap §8 DDL, treat it as **intent**; cross-check this map and current Alembic before coding.
3. Never execute the 31-table SQL to “catch up” DI tables — add approved Alembic revisions only.
4. Renaming live tables to roadmap names is **out of scope** for cleanup Packets 1–4 (high blast radius; needs Revisit + user approval).

M05's plain selected-candidate FK and application-only tenant-consistency deferral (D7/R2) are superseded by the additive M07R-D schema revision on its milestone branch. The branch backfills `extracted_fields.tenant_id` from `documents.tenant_id`, enforces `(tenant_id, document_id, selected_candidate_id)` against the corresponding candidate key, and does not populate `selected_candidate_id`.

## Related

- Deviation record: [`insurance_document_intelligence_nep_deviation_record.md`](insurance_document_intelligence_nep_deviation_record.md)
- Cleanup ExecPlan: [`../execplans/insurance_document_intelligence_nep_cleanup_and_replan.md`](../execplans/insurance_document_intelligence_nep_cleanup_and_replan.md)
- Database design index: [`../database/README.md`](../database/README.md)
- Save-time identity ADR: [`adr-0001-document-identity-at-save-time.md`](adr-0001-document-identity-at-save-time.md)
