# TODO — Insurance Document Platform

Tracked work items for the broader InsuranceProject roadmap. This deployment copy (`TNI COI App`) stays Streamlit-focused; larger items below are expected to land in the main repository first, then be ported here when production-ready.

**Status key:** `[ ]` not started · `[~]` in progress · `[x]` done

---

## 1. HTMX + Jinja + Flask migration

- [ ] Replace Streamlit UI with Flask + Jinja templates + HTMX for partial-page updates
- [ ] Preserve existing workflows: policy upload/review, COI creation, customer database, settings/backup, telemetry
- [ ] Share business logic from `core/` and `modules/`; only the presentation layer moves
- [ ] Define routing, auth, and deployment model (replacing Streamlit Cloud assumptions)
- [ ] Parity checklist against current `views/*.py` flows before Streamlit deprecation

**Context:** `README.md` notes the future HTMX/Jinja frontend continues in the main `InsuranceProject` repository.

---

## 2. Database — PostgreSQL enterprise schema

- [ ] Move from SQLite (`insurance_data.db`) to PostgreSQL for production
- [ ] Design enterprise-ready schema: constraints, indexes, FK integrity, audit columns, soft-delete where appropriate
- [ ] Replace SQLite-only `init_db` column-patching with proper Alembic migrations only
- [ ] Connection/config via environment (not hardcoded local file path)
- [ ] Data migration path from existing SQLite deployments
- [ ] Update `core/services.py` save flows, exporters, and backup/import (`core/backup_bundle.py`, `core/db_import.py`) for Postgres

**Touchpoints:** `core/database.py`, `alembic/`, `core/services.py`, `docs/DATABASE.md` (main repo)

---

## 3. Coverage and vehicle info normalization

- [ ] Standardize vehicle fields end-to-end: `year`, `make`, `model`, `vin`, `type`, `chassis`, `body`, `gvw`
- [ ] Normalize coverage ontology codes and families consistently across extraction, DB, COI output, and exports
- [ ] Single canonical shape in extraction schemas → services save → UI display → COI PDF
- [ ] Backfill / migrate existing records with inconsistent or legacy string values

**Touchpoints:** `modules/extraction/schemas.py`, `core/database.py` (`Vehicle`, `Coverage`), `utils/vehicle_utils.py`, `utils/exporter.py`

---

## 4. NAIC — global carrier identifier

- [ ] Treat NAIC as a first-class, globally consistent field (not ad hoc per workflow)
- [ ] Centralize carrier → NAIC resolution (today: `utils/naic_utils.py` mapping + `Policy.naic_number`)
- [ ] Ensure NAIC flows through: extraction → database → COI PDF (`data/pdf_fields.txt` insurer fields) → exports
- [ ] Expand carrier registry beyond Progressive/GEICO hardcoded map; support lookup table or external source
- [ ] Validate NAIC format (5-digit) on save; surface missing NAIC in review UI before COI issuance
- [ ] Align COI insurer letter codes (A–F) with resolved NAIC per carrier slot

**Touchpoints:** `utils/naic_utils.py`, `core/database.py`, `views/create_coi.py`, `modules/coi/`

---

## 5. VIN + NHTSA — vehicle make, model, and type

- [ ] Harden VIN validation (17-char, excluded letters) before NHTSA lookup
- [ ] Fix/enhance NHTSA vPIC decode path (`utils/vehicle_utils.py` → `decode_vin_nhtsa`)
- [ ] When extraction omits make/model, backfill from NHTSA decode and persist to DB
- [ ] Unify vehicle `type` classification: NHTSA body class + GVWR + keyword fallback (`refine_vehicle_type`)
- [ ] Cache NHTSA responses to reduce API calls and handle rate limits / offline gracefully
- [ ] COI vehicle descriptions should use normalized make/model from DB or NHTSA, not raw extraction strings

**Touchpoints:** `utils/vehicle_utils.py`, `views/create_coi.py`, `tests/test_coi_vehicle_description.py`

---

## 6. Coverage limits — normalized storage, formatted display

- [ ] Store all limit amounts as integers in minor units or whole dollars (consistent convention — pick one and document)
- [ ] DB columns already use `Integer` (`per_person`, `per_accident`, `combined_single_limit`, `aggregate`, etc.) — enforce on ingest, not just at rest
- [ ] Reject or coerce string limits from extraction (`"$1,000,000"`, `"1.000.000"`, `"1M"`) at save time
- [ ] Display layer formats for humans: `$1,000,000` on COIs and review UI
- [ ] COI PDF field population uses formatted strings; database and exports use normalized integers
- [ ] Golden tests and accuracy fixtures assert normalized values, not display strings

**Touchpoints:** `core/database.py` (`Coverage`), `core/services.py`, `views/create_coi.py`, `modules/extraction/schemas.py`

---

## 7. Audit categorization

- [ ] Standardize audit event taxonomy across extraction, premium checks, batch upload, COI, and admin actions
- [ ] Extend `AppEvent.category` beyond current loose values (`admin`, `coi`, `batch`, `test`) with a defined enum/registry
- [ ] Categorize extraction audit payloads (`extraction_audit`, `audits.premium`, rejected coverages) consistently
- [ ] Telemetry dashboard (`views/telemetry.py`) filters and groups by category
- [ ] Document category definitions and when each fires

**Touchpoints:** `core/telemetry.py`, `views/telemetry.py`, `views/process_policies.py`, `utils/premium_audit.py`

---

## 8. Preparation for production / enterprise

- [ ] Authentication and role-based access (admin vs operator)
- [ ] Environment-based secrets and config (no committed `.streamlit/secrets.toml`)
- [ ] Observability: structured logging, retention policies (telemetry purge already exists — extend as needed)
- [ ] Backup/restore runbook for Postgres + file assets
- [ ] CI/CD pipeline: pytest gate, migration apply, deploy to staging/production
- [ ] API boundaries if HTMX frontend and future integrations need shared endpoints
- [ ] Complete Phase 15 documentation (`docs/PROMPTS.md`, `docs/DATABASE.md`, roadmaps) in main repo

**Context:** See `docs/ENTERPRISE_ROADMAP.md` in the main InsuranceProject repository (decision doc).

---

## Dependency order (suggested)

```mermaid
flowchart TD
    A[Coverage + vehicle normalization] --> B[NAIC global]
    A --> C[VIN + NHTSA]
    A --> D[Coverage limits integers]
    E[PostgreSQL enterprise schema] --> F[Preparation for production]
  B --> F
  C --> F
  D --> F
  G[Audit categorization] --> F
  F --> H[HTMX + Jinja + Flask migration]
```

Normalization and Postgres schema should precede or run in parallel with the UI migration so the new frontend targets stable data contracts.

---

## Out of scope for this file

- Day-to-day production hotfixes in the Streamlit deployment copy (see `README.md` maintenance policy)
- Accuracy golden updates unless a TODO item above changes extraction schemas or prompts
