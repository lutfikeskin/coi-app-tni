# Restore architecture roadmap docs for M07+

Authority effect: `none`. Documentation restore only.

## Purpose

Restore the target architecture roadmap and diagram assets onto `new-extraction-pipeline`, fix the dangling AGENTS.md pointer, and clarify ADR-0001 naming without overwriting the M06b save-time ADR.

## Progress

- [x] Task packet approved (2026-08-07) including D-DOCS-1
- [x] Branch `extract/07-docs-architecture-roadmap-restore` (from NEP `3922bc4`)
- [x] Restore roadmap + assets + README from `extract/00-governance`
- [x] Restore program roadmap + M00 ADR + decisions index from `e922344`
- [x] Fix AGENTS.md path link
- [x] README clarifies ADR clash and NEP M02–M06c progress
- [x] Independent Tester PASS; Reviewer changes_required→fixed staging
- [x] Commit + merge to `new-extraction-pipeline` (FF-merged, 2026-08-07)

## Approval record

- Packet: `.agent/task_packets/docs_restore_architecture_roadmap.md`
- Approved by: user (2026-08-07)
- Scope: docs restore + D-DOCS-1..3; M07a separately approved
- Implementation authorized: yes

## Decision Log

- D-DOCS-1: M00 ADR under decisions/; M06b adr-0001-document-identity untouched
- D-DOCS-2: checkout/show restore, not rewrite
- D-DOCS-3: restore program roadmap from e922344
- D-DOCS-4: Skip restoring historical `docs/execplans/insurance_document_intelligence_m00_governance.md` in this packet (optional); architecture README no longer depends on that path. Do not reopen M00 implementation.
- D-DOCS-5 (2026-08-07 staple repair): Restored `docs/database/*`, M00 ExecPlan, archived monolithic plan, and added [`../architecture/insurance_document_intelligence_nep_deviation_record.md`](../architecture/insurance_document_intelligence_nep_deviation_record.md). Closes the D-DOCS-4 gap.

## Surprises & Discoveries

- Governance tip README still claimed M00 `CHANGES_REQUIRED`/`BLOCKED` and M01 unauthorized; rewritten for NEP tip where M02–M06c already merged in shadow.
- No root-level roadmap duplicate exists on NEP; README canonical-path rule updated to forbid restoring one.

## Rollback

Revert docs commits only.

## Validation

```text
test -f docs/architecture/insurance_document_intelligence_architecture_roadmap.md
test -f docs/architecture/assets/current-vs-target.png
test -f docs/architecture/assets/gated-roadmap.png
test -f docs/architecture/assets/target-runtime-architecture.png
rg -n "docs/architecture/insurance_document_intelligence_architecture_roadmap.md" AGENTS.md
test -f docs/architecture/adr-0001-document-identity-at-save-time.md
test -f docs/architecture/decisions/ADR-0001-insurance-document-intelligence-control-plane.md
.venv/bin/pytest tests/test_documentation_contracts.py -v
git diff --check
```
