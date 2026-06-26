# TODO — Insurance Document Platform

Tracked work items for the broader InsuranceProject roadmap. This deployment copy (`TNI COI App`) stays Streamlit-focused; larger items below are expected to land in the main repository first, then be ported here when production-ready.

**Status key:** `[ ]` not started · `[~]` in progress · `[x]` done

---

## How to read this doc

Sections are ordered by **recommended execution sequence**, not by topic importance. Each phase builds on the last. The section numbers (1–8) now match that order.

### One-line summary

```
Data contracts → Postgres → Production prep → HTMX UI
     (1–4)           (5)          (7)            (8)
              Audit categorization (6) rides alongside 5 and 7
```

### Phased roadmap

| Phase | Sections | Goal |
|-------|----------|------|
| **1 — Data contracts** | 1 → 2 → 3 → 4 | Agree on canonical shapes for vehicles, coverages, limits, and NAIC before freezing schema or UI |
| **2 — Platform** | 5, 6 | Persist contracts in PostgreSQL; standardize audit/telemetry categories |
| **3 — Ops** | 7 | Auth, CI/CD, backup runbooks — make the stack deployable |
| **4 — UI** | 8 | HTMX + Jinja + Flask only after backend and data contracts are stable |

### What can run in parallel

- **§2 and §3** (limits + VIN/NHTSA) can overlap once §1’s field list is fixed.
- **§4** (NAIC) can run in parallel with §3 after the policy/insurer model is defined in §1.
- **§6** (audit categorization) is low-risk and can start early, but is cleaner once normalized audit payloads exist (after §1–2).

### Main mistake to avoid

Do **not** start **§8 (HTMX)** or **§5 (Postgres)** before **§1–4 (normalization)**. You would migrate data twice and rebuild COI/limit/NAIC formatting in both Streamlit and Flask.

### Where to work first

Phase 1 can be done in the current Streamlit + SQLite stack. The payoff is agreeing on **what** gets stored; **where** (Postgres) comes in Phase 2.

---

## Dependency diagram

```mermaid
flowchart TD
    subgraph phase1 [Phase 1 - Data contracts]
        S1[1 Coverage + vehicle normalization]
        S2[2 Coverage limits integers]
        S3[3 VIN + NHTSA]
        S4[4 NAIC global]
        S1 --> S2
        S1 --> S3
        S1 --> S4
    end

    subgraph phase2 [Phase 2 - Platform]
        S5[5 PostgreSQL enterprise schema]
        S6[6 Audit categorization]
    end

    subgraph phase3 [Phase 3 - Ops]
        S7[7 Production / enterprise prep]
    end

    subgraph phase4 [Phase 4 - UI]
        S8[8 HTMX + Jinja + Flask]
    end

    phase1 --> S5
    phase1 --> S6
    S5 --> S7
    S6 --> S7
    S7 --> S8
```

---

## Phase 1 — Data contracts

*Define canonical data shapes before schema freeze or UI rewrite.*

### 1. Coverage and vehicle info normalization

- [~] Standardize vehicle fields end-to-end: `year`, `make`, `model`, `vin`, `type`, `chassis`, `body`, `gvw` — VIN/NHTSA storage, lookup, and display contract is complete; legacy backfill/export audit remains
- [~] Normalize coverage ontology codes and families consistently across extraction, DB, COI output, and exports — canonical coverage rows and integer limits are enforced; remaining work is broader ontology/export audit
- [~] Single canonical shape in extraction schemas → services save → UI display → COI PDF — coverage limits, VIN normalization, and NAIC resolution are complete; legacy record cleanup remains
- [ ] Backfill / migrate existing records with inconsistent or legacy string values (**blocks Phase 2**)

  New saves already normalize; ~282 production policies may still hold pre-contract values. Run on a backup copy first; see `docs/DATABASE.md` deploy order.

  - [ ] Export production SQLite backup from Settings
  - [ ] Dry-run + apply `scripts/migrate_policy_limits_to_coverages.py` (legacy flat `$1M`/`500K` strings → integer `coverages` rows; fixes `CARGO` → `CARGO_LEGAL_LIAB` aliases)
  - [ ] Dry-run + apply `scripts/normalize_vehicle_records.py` (make/model/type/chassis/body/GVW; use `--skip-nhtsa` to avoid vPIC rate limits)
  - [ ] Add + run policy NAIC backfill script (`normalize_policy_naic_fields` over existing `policies` rows — script not yet written)
  - [ ] Re-normalize stored `vehicles.vin` under the 2026-06 VIN contract (`normalize_vin` / `_vin_for_storage`)
  - [ ] `alembic upgrade head` after coverage migration (drops legacy `policies.*_limit` columns)
  - [ ] Re-run scripts after Settings backup imports that restore pre-migration strings

**Why first:** Every other item assumes a stable contract for vehicles and coverages. NAIC, limits, NHTSA backfill, and Postgres column design all hang off this.

**Touchpoints:** `scripts/migrate_policy_limits_to_coverages.py`, `scripts/normalize_vehicle_records.py`, `utils/naic_utils.py`, `utils/vehicle_utils.py`, `core/database.py` (`Vehicle`, `Coverage`, `Policy`), `utils/exporter.py`, `docs/DATABASE.md`

---

### 2. Coverage limits — normalized storage, formatted display

- [x] Store all limit amounts as integers in whole dollars (`core/coverage_persistence.py`, `coerce_limit_int`)
- [x] DB columns use `Integer` (`per_person`, `per_accident`, `combined_single_limit`, `aggregate`, etc.) — enforced on ingest via save helpers
- [x] Coerce string limits from extraction (`"$1,000,000"`, `"1M"`, `"500K"`) and legacy policy columns at save/migration time
- [x] Display layer formats for humans: `$1M` / `$500K` shorthand and full amounts in `core/display_format.py`
- [x] COI PDF field population uses formatted strings via `core/coi_payload` + `core/policy_limits`; database stores integers
- [x] Golden tests and accuracy fixtures assert normalized values, not display strings

**Why here:** Part of the same data contract as §1. Decide integer convention before PostgreSQL migration so limit columns are not redesigned later.

**Touchpoints:** `core/database.py` (`Coverage`), `core/services.py`, `views/create_coi.py`, `modules/extraction/schemas.py`

---

### 3. VIN + NHTSA — vehicle make, model, and type

- [x] Harden VIN validation (17-char, excluded letters) before NHTSA lookup
- [x] Fix/enhance NHTSA vPIC decode path (`utils/vehicle_utils.py` → `decode_vin_nhtsa`)
- [x] When extraction omits make/model, backfill from NHTSA decode and persist to DB
- [x] Unify vehicle `type` classification: NHTSA body class + GVWR + keyword fallback (`refine_vehicle_type`)
- [x] Cache NHTSA responses to reduce API calls and handle rate limits / offline gracefully
- [x] COI vehicle descriptions should use normalized make/model from DB or NHTSA, not raw extraction strings

**Why here:** Vehicle sub-work under §1. Can run in parallel with §2 and §4 once the vehicle field list is fixed.

**Touchpoints:** `utils/vehicle_utils.py`, `views/create_coi.py`, `tests/test_coi_vehicle_description.py`

**Completion note:** §3 is complete across the existing implementation plus the 2026-06 VIN contract cleanup: strict `normalize_vin()` gates NHTSA and coverage identity keys; `_vin_for_storage` preserves invalid visible text for operator review; `refine_vehicle_type()` owns the persisted `vin` output.

---

### 4. NAIC — global carrier identifier

- [x] Treat NAIC as a first-class, globally consistent field (not ad hoc per workflow)
- [x] Centralize carrier → NAIC resolution (today: `utils/naic_utils.py` mapping + `Policy.naic_number`)
- [x] Ensure NAIC flows through: extraction → database → COI PDF (`data/pdf_fields.txt` insurer fields) → exports
- [~] Expand carrier registry beyond Progressive/GEICO hardcoded map; resolver supports deterministic local registry, broader carrier data additions remain
- [x] Validate NAIC format (5-digit) on save; surface missing NAIC in review UI before COI issuance
- [~] Align COI insurer letter codes (A–F) with resolved NAIC per carrier slot — current single-policy slot A is aligned; multi-insurer A–F expansion remains out of scope for this pass

**Why here:** Depends on a stable policy/insurer model from §1. Can run in parallel with §3.

**Touchpoints:** `utils/naic_utils.py`, `core/database.py`, `views/create_coi.py`, `modules/coi/`

**Completion note:** §4 resolver logic is fully centralized in `utils/naic_utils.py` (`normalize_naic`, `resolve_naic_number`, `normalize_policy_naic_fields`, `resolve_review_naic`); `PolicyService` and review UI no longer duplicate NAIC normalization.

---

## Phase 2 — Platform

*Persist the contracts in a production-grade database; standardize observability.*

### 5. Database — PostgreSQL enterprise schema

- [ ] Move from SQLite (`insurance_data.db`) to PostgreSQL for production
- [ ] Design enterprise-ready schema: constraints, indexes, FK integrity, audit columns, soft-delete where appropriate
- [x] Serialize SQLite `init_db` across workers (`get_db_engine()` cache + exclusive bootstrap lock — see `docs/DATABASE.md`)
- [ ] Replace SQLite-only `init_db` column-patching with proper Alembic migrations only
- [ ] Connection/config via environment (not hardcoded local file path)
- [ ] Data migration path from existing SQLite deployments
- [ ] Update `core/services.py` save flows, exporters, and backup/import (`core/backup_bundle.py`, `core/db_import.py`) for Postgres

**Why here:** Migrate once, with final column types and constraints for normalized vehicles, coverages, limits, and NAIC. Doing this before §1–4 forces a second migration.

**Touchpoints:** `core/database.py`, `alembic/`, `core/services.py`, `docs/DATABASE.md` (main repo)

---

### 6. Audit categorization

- [ ] Standardize audit event taxonomy across extraction, premium checks, batch upload, COI, and admin actions
- [ ] Extend `AppEvent.category` beyond current loose values (`admin`, `coi`, `batch`, `test`) with a defined enum/registry
- [ ] Categorize extraction audit payloads (`extraction_audit`, `audits.premium`, rejected coverages) consistently
- [ ] Telemetry dashboard (`views/telemetry.py`) filters and groups by category
- [ ] Document category definitions and when each fires

**Why here:** Low-risk and mostly additive. Can start early for visibility, but payload shapes are cleaner after §1–2. Runs alongside §5.

**Touchpoints:** `core/telemetry.py`, `views/telemetry.py`, `views/process_policies.py`, `utils/premium_audit.py`

---

## Phase 3 — Ops

*Make the stack deployable and operable.*

### 7. Preparation for production / enterprise

- [ ] Authentication and role-based access (admin vs operator)
- [ ] Environment-based secrets and config (no committed `.streamlit/secrets.toml`)
- [ ] Observability: structured logging, retention policies (telemetry purge already exists — extend as needed)
- [ ] Backup/restore runbook for Postgres + file assets
- [ ] CI/CD pipeline: pytest gate, migration apply, deploy to staging/production
- [ ] API boundaries if HTMX frontend and future integrations need shared endpoints
- [ ] Complete Phase 15 documentation (`docs/PROMPTS.md`, `docs/DATABASE.md`, roadmaps) in main repo

**Why here:** Needs a real database (§5) and stable services. Auth and deploy assumptions must be settled before the UI rewrite.

**Context:** See `docs/ENTERPRISE_ROADMAP.md` in the main InsuranceProject repository (decision doc).

---

## Phase 4 — UI

*Rebuild presentation last, on stable backend contracts.*

### 8. HTMX + Jinja + Flask migration

- [ ] Replace Streamlit UI with Flask + Jinja templates + HTMX for partial-page updates
- [ ] Preserve existing workflows: policy upload/review, COI creation, customer database, settings/backup, telemetry
- [ ] Share business logic from `core/` and `modules/`; only the presentation layer moves
- [ ] Define routing, auth, and deployment model (replacing Streamlit Cloud assumptions)
- [ ] Parity checklist against current `views/*.py` flows before Streamlit deprecation

**Why last:** The new frontend should target stable APIs, stable schema, and stable formatting rules (limits, NAIC, vehicle display). Otherwise every data-contract change requires rework in both Streamlit and Flask.

**Context:** `README.md` notes the future HTMX/Jinja frontend continues in the main `InsuranceProject` repository.

---

## Quick reference — old section numbers

If comparing to an earlier version of this doc:

| Old # | Topic | New # |
|-------|-------|-------|
| 3 | Coverage + vehicle normalization | **1** |
| 6 | Coverage limits integers | **2** |
| 5 | VIN + NHTSA | **3** |
| 4 | NAIC global | **4** |
| 2 | PostgreSQL schema | **5** |
| 7 | Audit categorization | **6** |
| 8 | Production prep | **7** |
| 1 | HTMX migration | **8** |

---

## Out of scope for this file

- Day-to-day production hotfixes in the Streamlit deployment copy (see `README.md` maintenance policy)
- Accuracy golden updates unless a TODO item above changes extraction schemas or prompts
