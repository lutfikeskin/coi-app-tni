# Handoff: Restore architecture roadmap + diagrams (docs hygiene for M07+)

**For:** Migration Planner (or any agent planning M07 / docs closeout)  
**From:** Operator request after discovering dangling `AGENTS.md` pointer  
**Branch context:** Active integration is `new-extraction-pipeline`. Source of deleted materials is unmerged `extract/00-governance`.  
**Authority effect:** `none` — documentation restore only. Do not change extraction runtime, flags, or canonical save behavior.  
**Do not block M07 scalar-extractor scope** on this; include as an explicit adjacent docs milestone / packet slice if convenient, or a tiny follow-up packet.

> **Follow-up (2026-08-07):** D-DOCS-4 left `docs/database/` and `insurance_document_intelligence_m00_governance.md` unrestored. That gap is closed by the staple-repair work on `extract/00-docs-staple-repair` (restore SQL + M00 ExecPlan, deviation record, historical monolithic plan archive). See [`../architecture/insurance_document_intelligence_nep_deviation_record.md`](../architecture/insurance_document_intelligence_nep_deviation_record.md).

---

## Objective

Bring the insurance document-intelligence **target architecture roadmap** and its **diagram assets** back onto `new-extraction-pipeline`, and fix `AGENTS.md` so it links to a real path instead of a nameless dangling reference.

Preferred organization (operator decision already made):

- Keep the **detailed roadmap as a file under `docs/architecture/`** (not inlined into `AGENTS.md`).
- Keep `AGENTS.md` as agent operating law with a **short pointer** to that file.
- Restore explanatory **PNG diagrams** under `docs/architecture/assets/`.

---

## Why this is missing on NEP (evidence)

| Claim | Evidence |
|---|---|
| Roadmap never landed on NEP | `e922344` (“Add M00 document-intelligence governance ADR”) is on `extract/00-governance` only; **not** an ancestor of `new-extraction-pipeline`. |
| Partial deletes on governance branch | `f156b5b` (2026-08-04) deleted program roadmap + control-plane ADR + root duplicate; kept canonical roadmap + PNGs on that branch tip. |
| NEP kept migrating without the file | Milestones M02–M06c use per-milestone ExecPlans; architecture rules largely live in root `AGENTS.md`. |
| Stale AGENTS pointer | `AGENTS.md` authoritative-docs table still lists “insurance document intelligence architecture roadmap” with **no path** and no file on NEP. |
| Current `docs/architecture/` on NEP | Only `adr-0001-document-identity-at-save-time.md` (M06b save-time identity). No README, assets, or architecture roadmap. |

---

## Restore inventory (copy from `extract/00-governance`)

### Must restore

| Path on source branch | Role |
|---|---|
| `docs/architecture/insurance_document_intelligence_architecture_roadmap.md` | Canonical detailed target architecture + gated migration narrative (~76KB). Embeds figures pointing at `assets/*.png`. |
| `docs/architecture/assets/current-vs-target.png` | Figure 1 |
| `docs/architecture/assets/gated-roadmap.png` | Figure 3 |
| `docs/architecture/assets/target-runtime-architecture.png` | Figure 2 |
| `docs/architecture/README.md` | Index for this directory (update links after restore; see ADR clash below). |

### Strongly recommended restore

| Path | Role |
|---|---|
| `docs/architecture/insurance_document_intelligence_program_roadmap.md` | M00–M11 program map (deleted in `f156b5b`; still recoverable from `e922344`). |
| `docs/architecture/decisions/README.md` | ADR index. |
| `docs/execplans/insurance_document_intelligence_m00_governance.md` | Historical M00 ExecPlan (optional; do not reopen M00 implementation). |

### Recover commands (read-only until approved Worker task)

```bash
# Tip that still has roadmap + PNGs + README
git show extract/00-governance:docs/architecture/insurance_document_intelligence_architecture_roadmap.md
git show extract/00-governance:docs/architecture/README.md
git checkout extract/00-governance -- \
  docs/architecture/insurance_document_intelligence_architecture_roadmap.md \
  docs/architecture/README.md \
  docs/architecture/assets/

# Program roadmap + M00 control-plane ADR (pre-delete snapshot)
git show e922344:docs/architecture/insurance_document_intelligence_program_roadmap.md
git show e922344:docs/architecture/decisions/ADR-0001-insurance-document-intelligence-control-plane.md
```

### Do **not** restore as canonical

- Root duplicate `insurance_document_intelligence_architecture_roadmap.md` — historically marked **noncanonical**; keep only `docs/architecture/…`.
- `assets/PolicyParse/**` (`index.html`, JSX mocks) — HTMX/UI prototype, **not** the architecture-diagram set. Out of scope unless a separate UI-docs task asks for it.

**Note on “HTML files”:** Under `docs/architecture/` there were **no HTML diagrams** — only the three PNGs above, referenced from the markdown roadmap. If someone remembers HTML, they likely mean `assets/PolicyParse/`, which is unrelated.

---

## `AGENTS.md` link fix (required with restore)

Update the authoritative-documents table row from a bare name to a real path, e.g.:

| Work area | Required context |
|---|---|
| Target extraction architecture | `docs/architecture/insurance_document_intelligence_architecture_roadmap.md` |

Optional one-liner nearby: diagrams live under `docs/architecture/assets/`; current runtime truth remains `docs/EXTRACTION.md` / code / tests.

Do **not** paste the full roadmap into `AGENTS.md`.

---

## ADR-0001 naming clash (must handle in the plan)

Two different “ADR-0001” concepts exist:

| Artifact | Meaning | Location today |
|---|---|---|
| M00 control-plane ADR | Insurance document-intelligence control plane (governance) | Only on `extract/00-governance` / `e922344` under `docs/architecture/decisions/ADR-0001-insurance-document-intelligence-control-plane.md` |
| M06b document-identity ADR | Document identity established at save time | On NEP: `docs/architecture/adr-0001-document-identity-at-save-time.md` |

**Planner must pick one approach** (recommend in task packet, do not silently overwrite):

1. **Preferred:** Restore M00 ADR under `docs/architecture/decisions/` with its original filename, and treat M06b’s file as a **separately numbered** ADR going forward (e.g. rename/reindex M06b to ADR-0002 in a follow-up, or keep path but clarify in README that NEP “adr-0001-document-identity…” is save-time identity, not the M00 control-plane ADR).  
2. **Minimal:** Restore roadmap + assets + README only; leave M00 ADR unrestored until numbering is decided; still fix the `AGENTS.md` link.

Do not delete or overwrite `docs/architecture/adr-0001-document-identity-at-save-time.md` while restoring M00 materials.

---

## Suggested packet shape (for the M07 planner)

Treat as a **docs-only** bounded objective, either:

- a short preamble / non-goal-adjacent item inside the M07 packet (“restore architecture docs before or beside scalar work”), or  
- a tiny standalone packet: `docs-restore-architecture-roadmap`.

**In scope**

- Restore roadmap + PNG assets + architecture README from `extract/00-governance` / `e922344`.
- Fix `AGENTS.md` path link.
- Resolve or explicitly defer ADR-0001 clash in Decision Log.
- Optionally restore program roadmap + decisions index.
- Update `docs/architecture/README.md` so links match what actually exists on NEP (M02–M06c progress, current ADR layout).

**Out of scope**

- Runtime, schema, feature flags, authority, M07 extractor implementation.
- Reopening M00 as an implementation milestone.
- Restoring PolicyParse HTML mocks.
- Merging entire `extract/00-governance` branch.

**Acceptance**

- Linked path from `AGENTS.md` resolves.
- Three PNGs render from the restored roadmap (`assets/…` relative links work).
- `docs/architecture/README.md` accurately indexes present files.
- No change to Gemini baseline authority.

**Rollback**

- Revert the docs commit; no migration or runtime rollback needed.

---

## Next recommended action for the receiving planner

1. Fold the above into the M07 (or adjacent) task packet as an explicit docs slice or separate tiny packet.  
2. Stop for operator approval before any Worker checkout/restore.  
3. Prefer `git checkout <source> -- <paths>` of the listed files over rewriting the roadmap from memory.
