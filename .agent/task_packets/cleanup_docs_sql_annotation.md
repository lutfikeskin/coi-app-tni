# Implementation Task Packet — cleanup-docs-sql-annotation

Status: **APPROVED for implementation** (user authorized recommended path: staple-repair → NEP, then Packet 2; 2026-08-07).

## Task identity

- Milestone: NEP-cleanup-replan (Packet 2)
- Task: Annotate NEP shipped DI schema vs architecture roadmap §8 DDL; clarify that `coi_platform_core_31_tables.sql` is core-platform design-only (not the DI extension catalog); update deviation record triage after Packet 1.
- Repository: `lutfikeskin/coi-app-tni`
- Base branch: `new-extraction-pipeline`
- Milestone branch: `extract/cleanup-docs-sql-annotation`
- Authority effect: `none`
- Checklist coverage required: schema | security | cost/latency | docs/ExecPlan | authority/flags | rollback | merge evidence

## Objective

> Docs-only: planners reading NEP tip can see the dual map (roadmap §8 names ↔ shipped Alembic names), know the 31-table SQL does not define DI extension tables, and see routing debt closed / foundations KEEP confirmed in the deviation record.

## Scope

- `docs/architecture/nep_shipped_di_schema_map.md` (new)
- `docs/database/README.md`
- `docs/architecture/README.md`
- `docs/architecture/insurance_document_intelligence_architecture_roadmap.md` (§8.1 NEP note only)
- `docs/architecture/insurance_document_intelligence_nep_deviation_record.md`
- `docs/execplans/insurance_document_intelligence_nep_cleanup_and_replan.md`
- `.agent/task_packets/cleanup_docs_sql_annotation.md` (+ approval record)

## Non-goals

- Execute or rewrite 31-table SQL; rename live tables; Alembic migrations; Packets 3–4 code; M07d; new-runtime authority.

## Verification

```text
test -f docs/architecture/nep_shipped_di_schema_map.md
rg -n "pipeline_component_runs|field_name|core-platform" docs/database/README.md docs/architecture/nep_shipped_di_schema_map.md
rg -n "NEP integration note" docs/architecture/insurance_document_intelligence_architecture_roadmap.md
.venv/bin/pytest tests/test_documentation_contracts.py -v --tb=line || true  # report pre-existing failures accurately
```

## Rollback

Revert the Packet 2 commit on NEP. Docs only.
