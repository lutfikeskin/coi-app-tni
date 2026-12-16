# Roadmap

Decision-oriented view of current direction for the TNI COI deployment copy. Verify status in code, tests, and living ExecPlans before treating any item as complete. The production product is FastAPI / Jinja / HTMX on `main`, hosted on Railway today; the company plans to self-host it on its own private servers later. Streamlit (`legacy/streamlit`) is retired and unused. SQLite is only for temporary local development. Larger product work still lands in the main InsuranceProject repository first and ports here selectively.

## Current state

**Production** runs FastAPI / Jinja / HTMX on `main` against PostgreSQL on Railway. The Streamlit app is retired and no longer used; there is no remaining SQLite production data.

**Data contracts (Phase 1)** are largely settled: coverage limits persist as integer-backed rows, VIN/NHTSA normalization and vehicle display rules are active, NAIC resolution is centralized, and legacy production rows were backfilled on a verified backup copy before the next platform phase. Re-run backfill scripts only after Settings backup imports that restore pre-migration strings.

**Architecture migration** (now on `main`; historically `pipeline-migration`) has implemented the M0–M15 architecture. Railway PostgreSQL received the M5 revision backfill (551 `policy_revisions` on the Sep 2 converted corpus). M11’s bounded single verifier pass is implemented but its measurable-value gate is pending. M12 keeps `ONE_SHOT` as the active authority; `TARGETED` remains inactive. Canonical v1 content changes flow through `CanonicalPolicyDraft` and `CanonicalPolicyWriter` into immutable `PolicyRevision` history plus the current operational `Policy` projection. Terms with revisions read history only from `PolicyRevision` / `PolicyRevisionChange`; legacy `PolicyHistory` is a bounded fallback for zero-revision terms. M16 still requires separate authorization and selection of one product.

**Presentation** on `main` is FastAPI/Jinja/HTMX through `AppRuntime`. Waves 0–5 are implemented in code (auth, shell, database, Bitrix admin, Process Policies, Create COI, admin settings). Streamlit `views/` and `app.py` are removed from this branch. HTMX 4 is vendored and migrated (#60). Page-contract status is still `Approved`, not `Implemented`: recorded operator evidence remains open. Per-workflow production feature flags do not exist.

**Identity after cutover:** commercial policies may have `account_id` and null `customer_id`. That is expected (no invented servicing person), not a failed backfill. The Database assignment queue is optional contact work.

**Bitrix premium import** MVP is operational in FastAPI (`/admin/bitrix-premiums`). Ranked multi-signal matching and memorandum upload automation remain future work. Policies now show the Bitrix deal contact email, sales manager and agent (#71).

**Recently shipped (Sep 2026):** Google sign-in with Gmail draft access (#69) and Gmail drafts from Create COI (#62); redesigned Policies, Customers and Reports workspaces (#72); best-match-first search ranking (#73); Ruff with pre-commit and a CI lint check (#65); `docs/CONFIGURATION.md` self-hosting reference (#67).

**Railway check (2026-09-24):** web, worker, scheduler, Postgres and Redis are online. Extraction and scheduled jobs run on the Celery worker (`jobs.execute`, `jobs.reconcile`, `jobs.cleanup_artifacts`); one scheduler; artifact cleanup against object storage succeeds. The worker runs two pool processes, not the single child recorded in July. Celery logs arrive in Railway as `error` severity. The worker cannot write `.cache` (variant tracker warnings).

## Near-term outcomes

The M0–M15 implementation is present on `main`. Open extraction gates are M11 value, M12 `TARGETED`, and M16 product choice. Pre-M16 Cleanup is documentation and verification only: it does not add a product, activate `TARGETED`, call a live provider, change schema/Alembic, or reopen M15 history authority.

The next presentation step is recorded operator evidence, not another UI rewrite.

- Record operator evidence for Process Policies and Create COI on FastAPI.
- Rehearse Railway backup/restore, object-storage recovery, and soak. Malware scanning is still allow-all.
- Decide whether worker concurrency 2 is intended; fix Celery log severity and the worker `.cache` permission warning.
- Build the extraction evaluation corpus required for protected accuracy baselines.
- Treat commercial `customer_id IS NULL` with `account_id` set as optional contact work, not missing policies.
