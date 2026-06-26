# Handoff — June 2026 (COI app platform & strategy)

Summary of planning and implementation from the June 2026 Cursor sessions. Use this when picking up HTMX + Postgres work or briefing IT.

**Target branch for ongoing Gmail/COI work:** `codex/google-oauth-gmail-drafts-latest`  
**Platform scaffold branch (merge when ready):** `feat/pre-api-platform-roadmap` (`0d5abbd`)

---

## Current production reality (unchanged for CCMs)

| Item | Status |
|------|--------|
| **CCM daily use** | Streamlit on **Streamlit Cloud** (free tier) |
| **Database (production)** | **SQLite** (`insurance_data.db`) on Streamlit Cloud |
| **Scale** | ~282 policies, ~1,275 COIs (metrics shared with leadership) |
| **Gmail COI drafts** | On `codex/google-oauth-gmail-drafts-latest` — connect prompt at top, sidebar disconnect, draft matching fix, tests in `tests/test_create_coi_gmail_ui.py` |

**Do not disrupt Streamlit Cloud** while building the replacement UI.

---

## Agreed focus (as of end of session)

**Build now:**

1. **HTMX + Flask** (`webapp/`) — page-by-page migration, shared `core/services.py`
2. **PostgreSQL** — dev/staging first; import periodic backups from Streamlit for realistic data

**Defer:**

- Production hosting / real domain cutover (IT handoff later)
- Migrating Streamlit Cloud to Postgres before HTMX cutover
- EZLynx API sync (after hosted Postgres + schema 3a/3b stable)
- Full AMS-style schema rewrite

**One-line strategy:** *CCMs stay on Streamlit Cloud; you build HTMX + Flask + Postgres in parallel; cut over when Create COI + Gmail parity exists.*

---

## Pre-API platform roadmap (implemented on `feat/pre-api-platform-roadmap`)

Phases 1–5 scaffold is in the repo. **Not all are deployed** — code + docs for when hosting is ready.

| Phase | Deliverables |
|-------|----------------|
| **1 — Hosting ops** | `docs/DEPLOYMENT.md`, `deploy/docker-compose.yml`, `deploy/Dockerfile`, `scripts/run_backup.py`, `scripts/backup_nightly.ps1` |
| **2 — Postgres** | `core/db_config.py`, `core/db_export.py`, `docs/POSTGRES.md`, `scripts/migrate_sqlite_to_postgres.py`, `alembic/env.py` uses `DATABASE_URL` |
| **3a — Source / external IDs** | `core/policy_source.py`, `core/external_policy.py`, migration `b3c4d5e6f7a8`, models `ExternalPolicyLink` / `ExternalSyncRun` |
| **3b — Coverages dual-write** | `core/coverage_projection.py`, wired in `core/services.py` save + `COIService.build_generation_payload` |
| **4 — HTMX** | `webapp/` audit log preview, `webapp/PARITY_CHECKLIST.md`, `scripts/run_webapp.py` |
| **5 — EZLynx** | `integrations/ezlynx/` scaffold (client stub; enable after API access) |

**Merge recommendation:** `git merge feat/pre-api-platform-roadmap` into `codex/google-oauth-gmail-drafts-latest` before HTMX/Postgres sprint.

---

## HTMX migration order (`webapp/PARITY_CHECKLIST.md`)

1. Audit log — **done** (preview)
2. Telemetry (read-only)
3. Dashboard
4. Database browse/search
5. Process policies / extraction review
6. Settings backup (high risk)
7. **Create COI last** — Gmail OAuth, bulk batches, draft resumability

Rule: templates call `core/` services only; no forked COI or save logic.

---

## PostgreSQL while Streamlit stays on SQLite

```text
Streamlit Cloud  →  SQLite          ← CCMs (production UI)
Local / staging  →  PostgreSQL      ← HTMX development
```

- Run Postgres via Docker locally or a small managed instance for **dev only**.
- Weekly (or before big features): export backup from Streamlit → import into local Postgres (`scripts/migrate_sqlite_to_postgres.py` or Settings merge).
- **Do not** cut over Streamlit to Postgres until HTMX production host exists.

Local dev:

```bash
# Postgres (example)
export DATABASE_URL=postgresql+psycopg2://coi_app:password@localhost:5432/coi_app
alembic upgrade head

# HTMX preview
export ADMIN_EMAILS=you@agency.com
export FLASK_SECRET_KEY=change-me
export WEBAPP_ENABLED=true
python scripts/run_webapp.py
```

---

## Hosting research — truckersnational.com (for future IT handoff)

Public reconnaissance (June 2026); IT has authoritative access.

| Signal | Finding |
|--------|---------|
| **IP** | `66.228.47.105` |
| **Host** | **Linode** (Akamai) — `*.ip.linodeusercontent.com` |
| **Stack** | **Caddy** → **Apache 2.4** (Debian) → **PHP 8.3** |
| **CMS** | **WordPress** ~6.9, custom theme `truckersnational` |
| **Plugins (visible)** | Contact Form 7, Polylang (multilingual), Google Reviews widget |
| **Analytics** | Google Tag Manager `GTM-W2PCKSJ` |
| **Email** | Google Workspace MX; SendPulse in SPF |
| **DNS** | `registrar-servers.com` (likely Namecheap) |

**Implication:** Marketing site is WordPress on Linode — **not** where the COI app should live in-process. Future production: subdomain e.g. `coi.truckersnational.com` → separate **Python/Postgres** service behind Caddy (same pattern IT already uses).

**Hosting cost ballpark (HTMX app only):** ~$25–45/mo VPS all-in, or ~$30–50/mo Render/Railway if IT prefers PaaS.

---

## IT handoff checklist (when ready — not now)

Deliver to IT:

- [ ] Docker Compose (`deploy/docker-compose.yml`) — Gunicorn + Postgres (replace Streamlit CMD when HTMX is prod-ready)
- [ ] Env template: `GEMINI_API_KEY`, `FLASK_SECRET_KEY`, `DATABASE_URL`, Google + Gmail OAuth URLs, `GMAIL_TOKEN_ENCRYPTION_KEY`, `ADMIN_EMAILS`
- [ ] DNS: `coi.truckersnational.com` A record
- [ ] OAuth redirect URIs updated in Google Cloud Console
- [ ] Nightly `scripts/run_backup.py` + monthly restore drill
- [ ] Explicit note: **separate from WordPress** — do not install inside WP

Developer workflow after go-live: you keep coding in git locally; IT (or CI) deploys staging → production; secrets on server only.

---

## EZLynx / Rocky direction (context only)

- Rocky: pursue **EZLynx API first** for policy sync; IVANS fallback.
- **Cover Whale** and **Ten Four** stay **manual PDF** path (`MANUAL_ONLY_CARRIERS`).
- Sync code is scaffolded in `integrations/ezlynx/` — implement `EzLynxClient.fetch_changed_policies` after API discovery.
- Do not enable sync until: hosted Postgres + 3a/3b schema stable.

---

## Verification before merging platform branch or large HTMX PRs

```bash
pytest tests/ -v --ignore=tests/test_accuracy.py
```

Manual: Streamlit login → COI → Gmail draft; after HTMX pages, same flows on local Flask.

---

## Key files quick reference

| Area | Path |
|------|------|
| Streamlit entry | `app.py` |
| HTMX entry | `webapp/app.py`, `scripts/run_webapp.py` |
| Policy / COI logic | `core/services.py` |
| Postgres URL | `core/db_config.py` |
| Coverage dual-write | `core/coverage_projection.py` |
| Gmail UI | `views/create_coi.py` |
| Deployment docs | `docs/DEPLOYMENT.md`, `docs/POSTGRES.md` |
| EZLynx stub | `integrations/ezlynx/` |

---

## 2026-06-25 — daily sync (coverage, search, SQLite init)

Shipped on `codex/google-oauth-gmail-drafts-latest`:

- Coverage persistence consolidation (`core/coverage_persistence.py`, `core/coi_payload.py`, integer limits, K/M display)
- Shared bounded policy search (`core/policy_search.py`, `views/policy_search_ui.py`, `views/coi/policy_picker.py`)
- COI holders dataset (`data/coi_holders.json`)
- Cached DB engine + serialized `init_db()` for concurrent Streamlit workers
- Database page delete-section `NameError` fix (merged PR #2)

Docs aligned: `AGENTS.md`, `docs/DATABASE.md`, `docs/TODO.md` (§2 limits complete).

---

## 2026-06-26 — daily sync (VIN + NAIC data contracts)

**Branch:** `codex/google-oauth-gmail-drafts-latest` — **up to date with origin** (HEAD `261f957`).

| Commit | What shipped |
|--------|----------------|
| `c3e9ea1` | NAIC helpers moved to `utils/naic_utils.py` (`normalize_policy_naic_fields`, `resolve_review_naic`); expanded unit tests |
| `53a0930` | AGENTS blast radius + feature history; TODO §4 completion note |
| `355a7ba` | TODO §1 backfill sub-checklist; handoff next steps reprioritized |
| `aa33c26` | Thermo-nuclear code quality review anchored at `355a7ba` (`docs/CODE_QUALITY_REVIEW_2026-06-26.md`) |
| `261f957` | EOD handoff refresh — machine continuation steps, reprioritized §1 backfill next steps |

**Also on branch (2026-06-25, already pushed):** `b0c15be` VIN/NHTSA cache, `4d54a8e` VIN storage contract, `74e1eee` NAIC resolution.

**User-visible behavior:** Policies get canonical 5-digit NAIC on save (registry fallback when extraction is invalid); review UI warns before COI when NAIC is missing or replaced; invalid VINs no longer trigger NHTSA calls.

**Docs aligned:** `AGENTS.md`, `docs/DATABASE.md` (Policy NAIC section), `docs/TODO.md`, `docs/CODE_QUALITY_REVIEW_2026-06-26.md`, this handoff.

**Verification (2026-06-26 EOD):** 270 passed, 2 skipped — `.venv/bin/python -m pytest tests/ -v --ignore=tests/test_accuracy.py`

**Working tree:** clean except `logs/app.log` (runtime noise — do not commit)

---

## Continue on another machine

1. `git clone` or `git pull` on branch `codex/google-oauth-gmail-drafts-latest` (expect HEAD `261f957` or later).
2. Python 3.10+ venv: `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`
3. Env: `GEMINI_API_KEY` (shell or `.streamlit/secrets.toml`); Gmail OAuth secrets if testing COI drafts — see `README.md`.
4. Run: `streamlit run app.py` · Tests: `.venv/bin/python -m pytest tests/ -v --ignore=tests/test_accuracy.py`
5. Read before coding: `AGENTS.md`, `docs/TODO.md` §1 backfill checklist, `docs/CODE_QUALITY_REVIEW_2026-06-26.md` (structural debt notes on `create_coi.py` / `PolicyService`).
6. **Do not** start Phase 2 (Postgres) or HTMX until §1 legacy backfill is dry-run on a Streamlit backup copy.

Local DB (`insurance_data.db`) and `.streamlit/secrets.toml` are **not** in git — copy manually or re-export backup from Streamlit Cloud on the new machine.

---

## Open next steps

1. **[P1] Phase 1 §1 legacy backfill** — export Streamlit Cloud backup; dry-run `scripts/migrate_policy_limits_to_coverages.py` and `scripts/normalize_vehicle_records.py` on the copy (see `docs/TODO.md` §1).
2. **[P1] Add NAIC + VIN backfill scripts** — gaps called out in TODO §1 and code quality review (`normalize_vehicle_records.py` does not persist VIN today).
3. **[P2] Address code quality review blockers** before large COI/features PR — decompose `views/create_coi.py` (2,378 lines); see `docs/CODE_QUALITY_REVIEW_2026-06-26.md`.
4. **[P2] Run full suite** before any production migration apply.
5. **[P3] Merge `feat/pre-api-platform-roadmap`** when starting Phase 2 (Postgres + HTMX scaffold) — **after** §1 backfill proven on SQLite.
6. **[P3] Local Postgres Docker** + `alembic upgrade head` + import latest Streamlit backup.
7. Keep Streamlit Cloud as CCM production until Create COI HTMX parity + backup/restore on Postgres proven.

---

*Generated from Cursor session handoff request. Do not edit the plan file `pre-api_platform_roadmap_d7501874.plan.md` — use this doc for team onboarding instead.*
