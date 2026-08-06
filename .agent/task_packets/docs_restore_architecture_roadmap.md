# Task Packet — Docs Restore Architecture Roadmap

Status: **APPROVED FOR IMPLEMENTATION (2026-08-07)** — includes D-DOCS-1 (ADR clash handling)

## Task identity

- Milestone: Docs hygiene for M07+ (adjacent to M07a)
- Task: Restore insurance document-intelligence architecture roadmap + diagram assets onto NEP; fix AGENTS.md dangling pointer; resolve ADR-0001 naming clash without overwriting M06b ADR
- Repository: `lutfikeskin/coi-app-tni`
- Base branch: `new-extraction-pipeline` (tip `3922bc4`)
- Milestone branch: `extract/07-docs-architecture-roadmap-restore`
- Authority effect: `none`
- Checklist coverage required: docs/ExecPlan | rollback | merge evidence

## Objective

> Restore canonical architecture roadmap and PNG diagrams under `docs/architecture/`, fix `AGENTS.md` to link a real path, update architecture README to match NEP reality, and restore M00 control-plane ADR under `docs/architecture/decisions/` without touching M06b save-time ADR.

## Scope

Allowed:

- `git checkout extract/00-governance --` for:
  - `docs/architecture/insurance_document_intelligence_architecture_roadmap.md`
  - `docs/architecture/README.md`
  - `docs/architecture/assets/` (three PNGs only)
- `git show e922344:...` restore of:
  - `docs/architecture/insurance_document_intelligence_program_roadmap.md`
  - `docs/architecture/decisions/ADR-0001-insurance-document-intelligence-control-plane.md`
  - `docs/architecture/decisions/README.md` (from governance tip or e922344; update links)
- `AGENTS.md` — fix Target extraction architecture row to path `docs/architecture/insurance_document_intelligence_architecture_roadmap.md`
- Update `docs/architecture/README.md` after restore so it accurately indexes NEP files (M02–M06c progress note; clarify two ADR-0001 artifacts)
- Optional: `docs/execplans/insurance_document_intelligence_m00_governance.md` from e922344 if present and useful
- This packet + ExecPlan + README index row

## Non-goals

- Runtime, schema, flags, authority, M07 extractor implementation
- Reopening M00 as implementation
- Restoring `assets/PolicyParse/**`
- Root duplicate roadmap file
- Merging entire `extract/00-governance`
- Deleting or overwriting `docs/architecture/adr-0001-document-identity-at-save-time.md`

## Decision Log

- **D-DOCS-1:** Restore M00 control-plane ADR under `docs/architecture/decisions/ADR-0001-insurance-document-intelligence-control-plane.md`. Keep M06b `docs/architecture/adr-0001-document-identity-at-save-time.md` unchanged. README must state they are different ADRs; renumbering M06b to ADR-0002 is deferred.
- **D-DOCS-2:** Prefer `git checkout` / `git show` restore over rewriting roadmap from memory.
- **D-DOCS-3:** Strongly recommended program roadmap restored from `e922344`.

## Verification

```text
test -f docs/architecture/insurance_document_intelligence_architecture_roadmap.md
test -f docs/architecture/assets/current-vs-target.png
test -f docs/architecture/assets/gated-roadmap.png
test -f docs/architecture/assets/target-runtime-architecture.png
rg -n "docs/architecture/insurance_document_intelligence_architecture_roadmap.md" AGENTS.md
test -f docs/architecture/adr-0001-document-identity-at-save-time.md
test -f docs/architecture/decisions/ADR-0001-insurance-document-intelligence-control-plane.md
pytest tests/test_documentation_contracts.py -v
git diff --check
```

## Rollback

Revert docs commits; no migration/runtime rollback.

## Acceptance

- AGENTS.md link resolves
- Three PNGs present; relative links from roadmap work
- README accurate; M06b ADR untouched
- No runtime/authority change
