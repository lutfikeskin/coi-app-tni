# Architecture decisions

This directory is the canonical index for numbered architecture decision records (ADRs) under `docs/architecture/decisions/`. An ADR is an explicit, reviewable decision about boundaries or direction; it does not replace current code, tests, configuration, ORM declarations, or Alembic history.

## Decision status

- **Accepted** means the record has explicit approval evidence. The evidence must include the exact submitted artifact, saved path, date, and any decision-owner or identity fields actually supplied by the approval event; no identifier or owner may be invented.
- **Proposed** or **Pending** means the record is not an authorization to implement.
- The canonical target roadmap remains `Proposed`. Its embedded `AD-01` through `AD-15` labels are labels from that source document, not independently accepted repository decisions. The control-plane ADR-0001 below is accepted only for bounded M00 governance; those embedded labels do not authorize production or promotion.
- **Superseded** means a later accepted ADR replaces the decision and links to it.

## Index (this directory)

| ADR | Status | Scope |
|---|---|---|
| [`ADR-0001-insurance-document-intelligence-control-plane.md`](ADR-0001-insurance-document-intelligence-control-plane.md) | Accepted for bounded M00 governance only | Insurance document-intelligence control-plane ownership, provider boundaries, incremental migration, authority protection, evaluation, and rollback. Not production or promotion authority. |

## Related ADR outside this directory

| Artifact | Status | Scope |
|---|---|---|
| [`../adr-0001-document-identity-at-save-time.md`](../adr-0001-document-identity-at-save-time.md) | Accepted with M06b (2026-08-06) | Document identity established at save time for document-core / candidate persistence. **Different decision** from the M00 control-plane ADR-0001 above; filename numbering clash is deferred (do not overwrite). |

The detailed target architecture is [`../insurance_document_intelligence_architecture_roadmap.md`](../insurance_document_intelligence_architecture_roadmap.md), and the M00–M11 program sequence is [`../insurance_document_intelligence_program_roadmap.md`](../insurance_document_intelligence_program_roadmap.md). Target-state material remains distinct from current runtime and schema truth.
