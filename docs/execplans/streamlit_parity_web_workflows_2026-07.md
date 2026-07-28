# Close the Streamlit-parity gaps in the FastAPI/Jinja/HTMX web app (COI creation, upload/extraction, review, matching, save)

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds. It must be maintained in accordance with `.agent/PLANS.md`.

This plan extends, and must stay consistent with, `docs/execplans/htmx_jinja_migration.md` (Waves 3–5). The evidence-led follow-up for the 2026-07-17 local walkthrough is tracked separately in `docs/execplans/ux_local_testing_remediation_2026-07-17.md`. All work targets the `feat/htmx-jinja-migration` branch only. Production `main` (Streamlit) is untouched.

## Purpose / Big Picture

After this plan, a CCM operator can complete both flagship daily workflows entirely in the web app, with the same behavior they have in Streamlit today: (1) create a Certificate of Insurance with a searchable policy/customer picker, editable insured and holder fields, coverage toggles with "not extracted" warnings, a live-updating PDF preview, download, and Gmail drafts; and (2) upload one or more policy PDFs by drag-and-drop, watch them progress through a durable queue, review extracted fields side-by-side with the source PDF (page navigation, zoom, jump-to-evidence, confidence badges), see how the extraction compares to any existing database record, and save as a new or updated policy with full history and audit.

Hard framing decisions, confirmed with the user on 2026-07-16:

- Target stack is the existing FastAPI + Jinja2 + HTMX migration branch. No SPA, no client state store. Minimal-JS constraint from `AGENTS.md` applies.
- Workflow/UX parity with Streamlit is the priority. Visual design is a clean, cohesive system applied on top of existing `web/templates` conventions, not a redesign workstream.
- The Gemini extraction pipeline (`modules/extraction/*`, `core/extraction_service.py`) is stable and out of scope. Section "Extraction-Pipeline Impact Assessment" concludes **zero pipeline changes are required** for baseline scope. Anything that would touch the pipeline is an approval-gated proposal, excluded from committed scope.

## Progress

- [x] (2026-07-16) Current-state analysis completed: COI gap audit, Process Policies gap audit, pipeline capabilities inventory, matching/persistence/schema inventory (findings embedded below).
- [x] (2026-07-16) Phase A: COI form parity — policy search, editable insured/holder, holder library quick-fill + add holder, Comp/Coll, reactive defaults, coverage warnings; Streamlit-matching section layout/CSS. Customer-first search deliberately removed (Streamlit uses a single policy search box).
- [x] (2026-07-16) Phase B: COI live preview — debounced HTMX regenerate, sticky Preview & deliver panel, optional PDF.js; short-lived Job/Artifact storage (10 min TTL). COI History list deliberately removed (not needed for Streamlit parity).
- [x] (2026-07-16) Phase C: Gmail drafts on web (single prepare/confirm, bulk batch, reconcile).
- [x] (2026-07-20) Phase D: bounded multi-file drag-and-drop upload, one durable job per PDF, queue persistence/polling, per-file validation, cancel/retry, and stage-based status.
- [x] (2026-07-20) Phase E baseline: PDF-left/form-right review, same-origin PDF.js, evidence page-jump, confidence filtering/badges, restore-extracted controls, flat-limit editors, endorsement presentation/save path, manual entry, and save/skip continuation.
- [x] (2026-07-20) Phase F baseline: customer confirmation/denial, duplicate outcome guidance, database-versus-review diff, explicit update-versus-create, update confirmation, and related-policy relationship actions.
- [~] Phase G: automated hardening is substantially present. Focused architecture/web/job tests passed 115 tests and the full Chromium E2E suite passed 35 tests on 2026-07-28, including Create COI auto-preview. Focused HTTP coverage proves manual-entry validation/persistence, endorsement review-save parent linkage/transaction persistence, and evidence-control rendering (24 focused Process Policies tests passed). Chromium E2E now proves evidence page-jump plus restore-extracted/autosave persistence and recovered-autosave status (8 focused Process Policies tests passed); autosave filters HTMX-internal form keys, prevents duplicate stale writes, and preserves unrelated HTMX errors during draft recovery. Still open: focused E2E coverage for manual entry and endorsement save; focused HTTP/E2E coverage for matching decisions; operator parity; long-document/performance review; staging telemetry; per-workflow feature flags; rollback evidence.

## Surprises & Discoveries

- Observation: The web branch already implements far more of the requested scope than the request assumed. Wave 3 Increments 1–7 cover secure upload → durable job → review editors → save/skip → durable autosaved drafts; Wave 4 Increments 1–6 cover COI policy search, holder selection, coverage/GL/Lienholder controls, single-PDF and bulk-ZIP generation with idempotency and audit.
  Evidence: `docs/execplans/htmx_jinja_migration.md` Progress entries dated 2026-07-15/16; routes in `web/routes/process_policies.py` and `web/routes/coi.py`; tests `tests/test_web_process_policies.py`, `tests/test_web_coi.py`.
- Observation: The pipeline produces no bounding boxes and no numeric confidence. Evidence is `{page_number, source, matched_text<=220 chars}` for a fixed set of tracked scalars (`modules/extraction/extraction_evidence.py`); confidence is a `high|medium|low` string enum on critical scalars only (`modules/extraction/schemas.py` `_CONF`). Both are already persisted (`ExtractedField.confidence`, `ExtractedField.provenance.evidence`; in-flight in the result artifact `field_evidence` / `*_confidence`).
  Consequence: page-jump + text-snippet highlight is the correct viewer strategy; the requested "confidence thresholds for high/medium/low" is a direct mapping, not a normalization problem.
- Observation: There is no durable saved-COI registry and holders live in `data/coi_holders.json`, not the DB. Web COIs are short-lived `Job` + `Artifact` rows (10 min TTL as of 2026-07-16 restyle); Streamlit COIs are in-memory bytes plus optional `COIEmailOperation.attachment_pdf`.
  Consequence: Operators download or Gmail-draft immediately; a durable registry remains approval-gated (G2, G3 below) and is out of Streamlit parity scope.
- Observation: (2026-07-16) User confirmed Create COI should match Streamlit visually and does not want customer-first search, COI History, or long-lived PDF storage.
  Evidence: Streamlit-parity restyle plan; removed `/coi/history` nav/route and customer search step; `DEFAULT_COI_ARTIFACT_TTL` / `DEFAULT_COI_PREVIEW_TTL` = 10 minutes.
- Observation: Streamlit has no per-field selective change acceptance either; the reviewer edits the form and the whole payload saves, with the diff shown informationally. "Selectively accept individual changes" is therefore a beyond-parity enhancement, not a parity gap.
  Evidence: `views/process_policies_review_form.py`, `core/history_service.py` (diff is computed on save, `PolicyHistory.changes`).
- Observation: The plan ledger lagged the merged implementation after 2026-07-20 and continued to list Phases D–F as open.
  Evidence: `web/routes/process_policies.py` accepts `list[UploadFile]` and exposes queue/cancel/retry/manual routes; `web/templates/fragments/process_policies_review.html` renders evidence, confidence, restore, diff, customer decision, update-versus-create, relationship, and endorsement states; focused and browser suites passed on 2026-07-28.

## Decision Log

- Decision: Implement everything on `feat/htmx-jinja-migration`, extending the existing wave structure; this ExecPlan supplies the detailed scope for the remaining Wave 3/4 items plus the parity additions requested on 2026-07-16.
  Rationale: User selected "extend the existing HTMX migration" and "parity-first" when asked. Repo hard constraints mandate this stack.
  Date/Author: 2026-07-16 / planning session.
- Decision: Zero extraction-pipeline changes in committed scope. All feature gaps are resolved at the web, application-service, or adapter layer.
  Rationale: The capabilities inventory shows the pipeline already yields everything the features need (structured result, enum confidence, page evidence, statuses, SHA-256 identity, noop semantics). See impact assessment.
  Date/Author: 2026-07-16 / planning session.
- Decision: Baseline keeps certificate holders in `data/coi_holders.json` (reusing `modules/coi/holders.append_coi_holder` from a web endpoint); a `certificate_holders` DB table is approval gate G2, not baseline.
  Rationale: Avoid schema changes unless necessary; the JSON library already round-trips through backup export/import and both UIs.
  Date/Author: 2026-07-16 / planning session.
- Decision: Baseline drops the web-only COI History page; generation still uses short-lived Job/Artifact rows (10 min TTL) solely for download/preview plumbing. A durable `coi_certificates` registry remains approval gate G3.
  Rationale: Streamlit has no COI registry; user explicitly declined history UI and long retention (2026-07-16 restyle).
  Date/Author: 2026-07-16 / planning + restyle session.
- Decision: Remove the customer-first Create COI search step; keep a single "Search by Policy # or Insured Name" box like Streamlit.
  Rationale: User selected Streamlit parity and explicitly asked to remove the extra customer filter.
  Date/Author: 2026-07-16 / restyle session.
- Decision: Live COI preview is server-generated via a debounced HTMX POST to a preview endpoint that reuses `CoiCompositionService` validation + `COIGenerator`, returning a fragment that swaps the embedded viewer. No client-side PDF generation.
  Rationale: The generator depends on pypdf/PyMuPDF and the ACORD template server-side; minimal-JS constraint forbids a client PDF engine; HTMX `hx-trigger="change delay:600ms"` is the sanctioned debounce mechanism.
  Date/Author: 2026-07-16 / planning session.
- Decision: Progress display is an honest stage model (queued → running → succeeded/failed, with attempt count and `ExtractionRun.steps_json` shown post-hoc on the run detail page). No percentage bar.
  Rationale: The pipeline exposes no intra-run progress to external consumers; the user prompt explicitly authorizes a stage-based model over pipeline changes.
  Date/Author: 2026-07-16 / planning session.
- Decision: Multi-file upload creates one `extraction.process_pdf` job per file (bounded batch size), never a multi-PDF pipeline invocation.
  Rationale: The pipeline contract is one PDF per `process_pdf` call; Streamlit batching is also caller-side. Preserves per-file isolation, retry, and idempotency for free.
  Date/Author: 2026-07-16 / planning session.

## Outcomes & Retrospective

- (2026-07-16) Phases A–C shipped in one session (commit `91cc349`). The COI workflow now has Streamlit parity on the web: single policy search box (customer-first search removed by user decision), editable insured/holder fields with holder-library quick-fill, Comp/Coll deductibles, reactive `coi_type` defaults, coverage "not extracted" warnings, debounced live PDF preview with a sticky deliver panel and optional locally vendored PDF.js, and Gmail single/bulk prepare-confirm-reconcile reusing `COIEmailOperation` idempotency. Short-lived Job/Artifact plumbing (10 min TTL) replaced any COI history concept.
- (2026-07-16) The same commit added the Playwright E2E scaffold (`tests/e2e/`) with auth, shell/nav, dashboard, database, COI-create, process-policies, admin, and accessibility specs — Phase G groundwork landed early.
- (2026-07-20, reconciled 2026-07-28) Phases D–F shipped on the migration line: bounded multi-file queue/cancel/retry, full review workbench controls, manual/endorsement paths, customer and duplicate decisions, update diff, explicit update-versus-create, and relationship actions.
- (2026-07-28) Verification passed 115 focused architecture/web/job tests and 35 Chromium E2E tests. The previously recorded Create COI auto-preview failure did not reproduce. Phase G remains open for missing focused scenario coverage, operator parity, long-document/performance checks, staging telemetry, per-workflow feature flags, and rollback evidence.

## Context and Orientation

This repository is an insurance document platform. Production is a Streamlit app (`app.py`, `views/*`) on `main`. A FastAPI + Jinja2 + HTMX web app (`web/*`) is being built on `feat/htmx-jinja-migration`, reusing the same application services in `core/application/*` via `AppRuntime` (`core/platform/runtime.py`). "HTMX" is a small JavaScript library (vendored in `web/static/vendor/`) that lets server-rendered HTML fragments update parts of a page over HTTP without a single-page-app framework; routes render either full pages (`web/templates/pages/*.html`) or fragments (`web/templates/fragments/*.html`).

Key subsystems this plan builds on (all already exist):

- COI generation: `core/application/coi_query.py` (page data), `coi_composition.py` (validate/generate into a `Job` + private `Artifact`), `coi_coverage_overrides.py` (GL presets, cargo/reefer rules), `coi_workflow.py` (payload + default descriptions + validation warnings), `modules/coi/generator.py` (pypdf AcroForm fill of the ACORD template, optional PyMuPDF flatten), `modules/coi/holders.py` + `data/coi_holders.json` (holder library), `core/coi_draft_operations.py` + `COIEmailOperation` (Gmail draft idempotency), `core/application/coi_delivery.py` (audit/telemetry).
- Durable jobs: `core/application/job_operations.py` (Job/JobOutbox/Artifact, idempotency via `UniqueConstraint(actor_user_id, idempotency_key)`), `job_dispatch.py` (inline or Celery), `worker/tasks.py`, `artifact_storage*.py` (private FS/S3, TTL cleanup).
- Extraction jobs and review: `core/application/extraction_jobs.py` (`extraction.process_pdf` jobs, quarantine → malware scan → promote → pipeline on worker; `save_review_for_job`, `skip_review_for_job`, `upsert_review_draft` with `expected_draft_version`), `pdf_upload.py` (magic-byte/size/structure validation), `extraction_review.py` (`ALLOWED_REVIEW_POLICY_OVERRIDE_KEYS`, collection override parsing), `policy_collection_edits.py`, `core/application/policy_review.py` (`preview`, `save_reviewed`, noop short-circuit).
- Matching and diff: `core/customer_resolver.py` (confirmed/suggested/none tiers), `core/duplicate_detection.py` (statuses `no_match`, `exact_policy_match`, `exact_number_carrier_conflict`, `possible_related_policy`, `missing_policy_number`; normalization in `utils/policy_number_utils.py`), `core/history_service.py` + `core/collection_compare.py` + `core/policy_limits.py` (scalar and collection diffs, `PolicyHistory` versioned change JSON).
- Pipeline outputs consumed as-is: assembled result dict (`policy`, `coverages`, `vehicles`, `drivers`, `classification`, `field_evidence`, `*_confidence` siblings, `_source_document_sha256`), stored per job as a private `extraction_result` artifact; `ExtractionRun` rows carry status/tokens/cost/steps.

Term definitions used below. "Fragment endpoint": a FastAPI route that returns a partial HTML template for HTMX to swap into the page. "Compose defaults": the server-computed initial values for the COI form (`CoiQueryService.build_page` → `coi_workflow` defaults). "Evidence": the `{page_number, source, matched_text}` items the pipeline attaches per tracked field. "Stage-based progress": showing the job's real lifecycle states instead of a fabricated percentage.

## Existing-System Findings (confirmed, condensed)

Confirmed DONE on web (do not rebuild): policy search with 400ms HTMX debounce (`GET /coi/create/search`), policy/holder selection, bulk mode, coverage toggles + GL presets + Custom GL + Lienholder vehicles, single PDF and bulk ZIP generation with CSRF + idempotency + owner-scoped download + audit; one-PDF secure upload with server-side validation and malware gating, durable extraction jobs with HTMX polling, review page with editable scalars (13 allowed keys) and vehicles/drivers/coverages/interests row editors, durable autosaved drafts with optimistic versioning, Confirm & Save / Discard with noop acknowledgement, ExtractionRun history list/detail.

Confirmed DONE on web after the 2026-07-20 implementation and 2026-07-28 reconciliation: bounded multi-file drag-and-drop; durable upload queue; extraction cancel/retry; PDF.js split review with evidence page-jump; confidence badges/filter; restore-extracted controls; flat-limit editors; endorsement handling; manual policy entry; customer confirm/deny; full database-versus-review diff; explicit update-versus-create; related-policy relationships; and continuation to the next pending review. Phase G evidence remains incomplete even though routes and templates exist.

Confirmed absent everywhere (not parity; approval-gated or out of scope): durable saved-COI registry; DB-backed holder library; per-field selective change acceptance; Workers Compensation as a COI checkbox; numeric confidence; bounding boxes; live extraction progress percentage; raw LLM wire-text retention.

## Extraction-Pipeline Impact Assessment

Current pipeline capabilities (factual, from `modules/extraction/*` and `core/database.py`): one PDF per invocation returning `(data, usage, error)`; assembled result with policy scalars, ontology-validated coverages, vehicles, drivers, classification, audits; enum confidence `high|medium|low` on critical scalars (`carrier_name`, `underwriter_name`, `policy_number`, `effective_date`, `expiration_date`, `premium`, `insured_name`, plus commercial `liability_limit`/`cargo_limit` and COI-row variants); page-level evidence with text snippets for tracked scalars and repair-derived coverage fields; statuses `success | cache_hit | non_extractable | failed(error_class)` plus telemetry events; LLM retries (max 2) on 429/5xx/timeout; SHA-256 content identity with local result cache and noop re-extraction semantics at the save layer; `ExtractionRun` lifecycle with tokens/cost/steps; no bounding boxes, no numeric confidence, no per-row (vehicle/driver/coverage) confidence, no intra-run progress stream, no raw LLM text retention.

Gap classification for every requested capability:

- Customer search/recents, COI form, holder authoring, coverage warnings, live preview, Gmail drafts, COI history: no pipeline involvement. Frontend + backend-application changes only.
- Multi-document upload and queue: application-layer fan-out (one job per file). No change required.
- Progress display: stage-based model. No change required (explicitly authorized by the requester).
- Source navigation from a field to the PDF: adapter maps `field_evidence[field].page_number` to a PDF.js page jump; `matched_text` drives an optional text-layer highlight; fields without evidence fall back to "no location available" with the document opened at page 1. Adapter/frontend change only. Bounding boxes would require pipeline work and are NOT proposed.
- Confidence display and thresholds: the enum maps directly to high/medium/low badges; missing confidence renders as "not scored" (Streamlit defaults missing to "high" — the web will follow Streamlit for parity). UI-only. No change required.
- Original vs edited values, restore-original: the immutable `extraction_result` artifact plus `ExtractedField.raw_value`/`human_corrected` already preserve originals; review drafts are separate artifacts. No change required.
- Raw output retention for audit: the assembled result artifact (24h TTL) plus `ExtractedField` rows are the audit record. Retaining full raw LLM text would require pipeline/transport changes — classified "Extraction-pipeline change potentially required", NOT recommended, and excluded from scope (gate G1). Evidence: no raw column on `ExtractionRun`; docs state raw model text is never stored. Alternative (sufficient): extend result-artifact TTL if longer audit windows are needed (operational setting, not pipeline).

Conclusion: every phase below is implementable with the pipeline unchanged. Gate G1 exists only as a placeholder if a future requirement (bounding boxes, per-row confidence, raw text) becomes non-negotiable; no such requirement exists in this plan.

## Plan of Work

### Phase A — COI form parity (size: M; no pipeline; no schema; no approval gate) — COMPLETE 2026-07-16

> **Superseded as written:** item 1's customer-first picker and recent-customer dropdown were deliberately dropped during implementation (user chose Streamlit parity: a single policy search box). See Decision Log 2026-07-16. Items 2–6 shipped as specified.

Scope: bring `/coi/create` to Streamlit form parity plus the requested customer-first entry point.

1. Recent defaults and customer dropdown. Add a customer picker above the policy search: a debounced HTMX search input (reuse the 400ms pattern from `create_coi_policy_search.html`) backed by a new `GET /coi/create/customers` fragment endpoint. Default (empty query) shows the 20 most recent customers ordered by latest linked-policy activity (query in `core/application/coi_query.py` or `portfolio.py`, joining `customers` to `policies` max(`created`/updated timestamps); verify available timestamp columns before coding — marked assumption). Selecting a customer filters the existing policy search to that customer's policies and, when they have exactly one recent policy, preselects it. Also restore the Streamlit "most recent policy" default when the page loads with no query and no `policy_id`. Search fields: customer full name, entity names, insured/business names on policies (same corpus `bounded_policy_search` uses). Result limit 20 with a "refine your search" hint instead of pagination. Stale-response protection is inherent to HTMX (`hx-sync="this:replace"` on the input to abort superseded requests).
2. Editable insured overlay. Mirror Streamlit `_render_insured_section`: insured name, address, city/state/zip, carrier, NAIC as editable inputs on the generate form, prefilled from compose defaults and passed through `CoiCompositionService` as overrides (the payload builder in `coi_workflow.build_generation_payload` already accepts these values; extend `_parse_coverage_form`/generate route to carry them). Overrides affect the generated PDF only, never the policy record.
3. Holder authoring. Editable holder fields (name/address/city/state/zip/email) for the current COI (ad-hoc allowed, mirroring Streamlit); an "Add holder to library" flow via `POST /coi/create/holders` calling `modules/coi/holders.append_coi_holder` (name + address fields, server-validated, audit event `coi.holder_added`). Rendered as an HTMX-toggled inline form, not a JS modal.
4. Comp/Coll deductibles. Add the two inputs to `create_coi_coverage.html`; the backend (`CoiCoverageFormInput.comp_deductible/coll_deductible`) already accepts them.
5. Reactive defaults. Changing `coi_type` (Certificate Holder / Additional Insured / Lienholder) triggers an HTMX POST to a new `GET/POST /coi/create/compose-defaults` fragment endpoint that re-renders the description textarea (unless the user has edited it — track a `description_dirty` hidden flag set by a one-line JS listener consistent with the existing dirty-leave helper), the cargo-disabled state, and Lienholder-only fields. Add the description font-size select (Streamlit `_render_desc_font_control`; backend already accepts `desc_font_size`). Add a "Reset description" button.
6. Coverage "not extracted" warnings. When a coverage toggle is on but `coverage_include_default` computed it off (i.e., the policy's extraction produced no meaningful limits/flags for that coverage), render an inline warning ("General Liability was not extracted for this policy; values below are manual entries"). Pure presenter logic from data `coi_coverage_overrides` already computes. Workers Compensation as a new checkbox is NOT parity (Streamlit lacks it) and is gate G5.

Files: `web/routes/coi.py`, `web/presenters/coi.py`, `web/templates/fragments/create_coi_*.html`, `core/application/coi_query.py`, `core/application/coi_composition.py` (override plumbing only), `modules/coi/holders.py` (no logic change; new call site), `tests/test_web_coi.py`, `tests/test_coi_holders.py`.

Acceptance: with a seeded DB, loading `/coi/create` shows 20 recent customers and a preselected most-recent policy; typing filters both lists live; switching `coi_type` to Lienholder swaps the description and disables cargo without a full reload; adding a holder persists to `data/coi_holders.json` and appears in both web and Streamlit pickers; generated PDF reflects edited insured/holder/Comp/Coll values; toggling a non-extracted coverage shows the warning; `pytest tests/test_web_coi.py -v` green.

### Phase B — Live COI preview and completion (size: M; no pipeline; no schema baseline; gate G3 optional) — COMPLETE 2026-07-16

> **Superseded as written:** item 4's `/coi/history` page was deliberately dropped (Streamlit has no COI registry; user declined history UI and long retention). Preview/PDF.js items shipped; artifact TTL is 10 minutes. See Decision Log 2026-07-16.

Scope: side-by-side compose + preview like Streamlit, and a reopenable COI history.

1. Split layout: form left, preview right (CSS grid in `create_coi.html`, stacking on narrow viewports).
2. Preview endpoint `POST /coi/create/preview`: validates + generates the PDF via the same `CoiCompositionService` path but into a short-TTL preview artifact slot on the operator's session-scoped preview job (or regenerates the existing job artifact in place — decide at implementation; the invariant is: one preview artifact per operator per policy, replaced on each regenerate, never listed as a deliverable). The form uses `hx-post` with `hx-trigger="change delay:600ms from:form"` for debounced regeneration; the response fragment swaps the viewer `<object>`/PDF.js container and shows validation warnings inline. A visible "Generating preview…" indicator uses `hx-indicator`. Failures render the prior preview with an error banner (state preserved because the form is the source of truth server-side via the posted fields).
3. Completion: keep the existing generate → job page → download/audit flow as the "final" action; label preview clearly as draft (watermark not required — Streamlit doesn't watermark). Duplicate-submission protection: existing idempotency key.
4. COI history: `GET /coi/history` page listing the operator's `coi.generate_pdf`/`coi.generate_bulk_zip` jobs (policy, holder(s), created time, artifact availability within TTL, download/reopen links) via `job_operations` queries. This is the baseline for "list and reopen previously created COIs". Durable registry beyond TTL = gate G3.
5. PDF.js: vendor locally (sanctioned by hard constraints) and use it for the preview and job pages so zoom/page nav work consistently; `<object>` fallback when JS is disabled.

Files: `web/routes/coi.py`, `web/presenters/coi.py`, `web/templates/pages/create_coi.html`, new fragments `create_coi_preview.html`, `web/static/vendor/pdfjs/*`, small startup snippet in `web/static/js/app.js`, `core/application/coi_composition.py` (preview slot), `tests/test_web_coi.py`.

Acceptance: editing any form field regenerates the preview within ~1s without a page reload and without stacking requests; a validation failure shows the message and keeps the last good preview; Generate produces the final artifact and audit event exactly once per idempotency key; `/coi/history` lists past jobs and reopens ones within TTL.

### Phase C — Gmail drafts on web (size: M; no pipeline; no schema; no approval gate) — COMPLETE 2026-07-16

Scope: the remaining Wave 4 item, specified here for completeness. Single COI: prepare → confirm flow from the job page posting to `POST /coi/create/jobs/{uuid}/gmail-draft`, reusing `COIDraftOperationService`/`COIEmailOperation` idempotency (attachment SHA-256 + `message_id_header` uniqueness) and `COIDeliveryService` audit. Bulk: batch creation with `batch_uuid` resume, mirroring `views/coi/bulk_ui.py` semantics. Surface OAuth state from the existing `/gmail/status` routes; drafts require a connected credential. Error states: not-connected, token-expired (reconnect CTA), Gmail API failure (draft marked failed, retry allowed — operation record prevents duplicates).

Files: `web/routes/coi.py` or new `web/routes/coi_gmail.py`, fragments `create_coi_gmail_*.html`, `web/presenters/coi.py`, `tests/test_web_coi.py`, `tests/test_coi_gmail_actions.py` patterns reused.

Acceptance: from a succeeded COI job, an operator with Gmail connected creates a draft that appears in Gmail with the PDF attached; repeating the action does not create a duplicate; bulk creates one draft per holder with a resumable batch; audit rows `gmail.draft_created` recorded.

### Phase D — Multi-file upload and queue (COMPLETE 2026-07-20; size: M; no pipeline; no schema; no approval gate)

Scope: parity with Streamlit's multi-file uploader on top of durable jobs.

1. Upload UI: `<input type="file" multiple>` inside a styled drop zone; drag-and-drop via a small first-party listener (drop → assign `dataTransfer.files` to the input → submit), consistent with the multipart submit helper already in `app.js`. Client-side pre-checks (extension, count ≤ 10, per-file ≤ 25 MiB) advisory only; server remains authoritative (`pdf_upload.py` already validates magic bytes, size, page count, encryption).
2. Server: `POST /policies/process/uploads` accepts multiple files, creating one `extraction.process_pdf` job per file inside one request (per-file idempotency key derived from the request key + file SHA-256), returning the queue fragment. A file that fails validation is reported per-file without blocking siblings. Duplicate handling: same SHA-256 already succeeded recently → surface "identical document processed before" with a link to the run and a force-refresh option (pipeline cache + noop semantics already make re-runs cheap and safe); no hard block.
3. Queue page: `GET /policies/process` gains a "Recent uploads" queue section listing the operator's extraction jobs (filename from job payload, status badge queued/running/succeeded/failed/cancelled, attempts, links to review). HTMX polling every 2s while any job is non-terminal (existing pattern from `process_policies_job_status.html`). Queue survives refresh/navigation because jobs are durable rows.
4. Cancel/retry: wire the existing job-operations cancel/retry (already used by report jobs) to extraction jobs: `POST /policies/process/jobs/{uuid}/cancel` and `/retry` with authorization and CSRF; retry creates a fresh attempt against the promoted source artifact. Cancellation is cooperative (queued jobs cancel immediately; running jobs finish the current pipeline call — no mid-Gemini abort, stated honestly in the UI).
5. Statuses: map job states to the requested vocabulary — queued(job queued), uploading(HTTP request in flight, client-only), processing(running), reviewing(succeeded with review pending disposition), completed(disposition saved/skipped/noop), failed, cancelled. Presenter-level mapping only.

Files: `web/routes/process_policies.py`, `web/presenters/process_policies.py`, fragments `process_policies_upload.html`, new `process_policies_queue.html`, `web/static/js/app.js` (drop-zone helper), `core/application/extraction_jobs.py` (multi-create + cancel/retry wiring), `tests/test_web_process_policies.py`, `tests/test_extraction_jobs.py`.

Acceptance: dropping 3 PDFs creates 3 jobs visible in the queue; one invalid file errors individually while the other two proceed; refresh preserves the queue; a queued job cancels; a failed job retries without duplicating `ExtractionRun` semantics; statuses transition queued → running → succeeded and the review link appears.

### Phase E — Review workbench parity (BASELINE COMPLETE 2026-07-20; size: L; no pipeline; no schema; no approval gate)

Scope: the split-screen reviewer.

1. PDF viewer: PDF.js (vendored in Phase B) rendering the promoted source artifact via an authorized `GET /policies/process/jobs/{uuid}/document` streaming route (owner-scoped, no direct storage paths). Page next/prev, page number input, zoom in/out/fit, continuous scroll; render pages lazily (PDF.js default viewport rendering) for large documents. Failure states: artifact expired → message with re-upload guidance; corrupt → viewer error panel, review form still usable.
2. Evidence adapter: a presenter-level function (in `web/presenters/process_policies.py`, sourced from the result artifact's `field_evidence`) producing per-field `{page, snippet}` view models. Each field with evidence gets a "Page N" affordance that messages the viewer to jump to that page and run a text-layer search/highlight for the snippet. Fields without evidence show no affordance (fallback per impact assessment). This is the "extraction-result adapter": it isolates templates from the pipeline's response shape; extend it, never the pipeline, when shapes evolve.
3. Confidence on editors: badges (high/medium/low, plus "not scored") next to editable fields, from the `*_confidence` siblings / `field_confidences` map, with a low/medium summary banner and a "show low-confidence only" filter (server-rendered filter param, not client state). Edited-vs-extracted distinction: the draft artifact diff against the immutable `extraction_result` marks fields as edited; a per-field "restore extracted value" button re-fills from the original (server-rendered, posts through the draft upsert).
4. Sections: keep the existing grouped layout (classification, insured/policy/carrier/dates, collections) and add: flat limits tab parity (expose the Streamlit Limits tab fields; extend `ALLOWED_REVIEW_POLICY_OVERRIDE_KEYS` and the diff-safe repair fields per `core/policy_limits.py` GL rules — coordinate with `coi_summary_save`/`gl_flat_limits` blast radius), endorsement review path (render the `endorsement` result shape and save via the endorsement flow `policy_review` already supports for Streamlit), unknown-field safety (any result keys the adapter doesn't recognize render in a read-only "Other extracted data" details block; never dropped silently).
5. Manual entry: a `GET/POST /policies/process/manual` form reusing the same override parsing and `PolicyReviewService` save path with an empty extraction payload (mirrors the Streamlit Manual Entry tab).
6. Save & Next: after save/skip, redirect to the oldest job still in "reviewing" state, if any.

Files: `web/routes/process_policies.py`, `web/presenters/process_policies.py`, `web/templates/pages/process_policies_review.html`, fragments `process_policies_review_*.html`, `web/static/js/app.js` (viewer bootstrap + page-jump messaging), `core/application/extraction_review.py` (allowed-keys extension), `core/application/extraction_jobs.py` (document streaming authorization), `tests/test_web_process_policies.py`.

Acceptance: reviewer sees PDF left / fields right; clicking "Page 3" on `policy_number` scrolls the viewer to page 3 and highlights the snippet; low-confidence fields carry visible badges and the filter shows only them; editing then "restore extracted value" round-trips correctly; flat limits edits persist through save and appear in the policy record and update diff; an endorsement document routes to the endorsement save path; manual entry creates a policy without any upload.

### Phase F — Matching and comparison UI (BASELINE COMPLETE 2026-07-20; size: L; no pipeline; no schema; no approval gate)

Scope: expose the existing matching/diff services in the web reviewer.

1. Customer match panel: render `customer_resolver` output (confirmed = auto-link notice; suggested = candidate list with Confirm/Deny posting review overrides `_review_confirm_customer_id` / owner-name; none = "new customer will be created" with the derived name, editable). All decisions flow through the draft/save path — no new persistence.
2. Duplicate/matching outcomes: a status panel mapping `duplicate_detection` statuses to the five requested outcomes (no match, exact match, possible match, existing-with-differences, duplicate). Exact-noop keeps the current acknowledged-noop disposition.
3. Full before/after diff: reuse `PolicyQueryService.preview_update_from_extraction` (scalars via `history_service`, collections via `collection_compare`, derived limits via `build_limit_field_diff_changes`) and render a three-column table (database value / extracted value / your edit) with unchanged/changed/added/removed row styling. Normalization (dates, currency, limits, policy numbers) is already inside those services — display only. The diff recomputes whenever the draft changes (HTMX refresh of the diff fragment on draft autosave success), which answers invalidation/recalculation.
4. Explicit choice: "Update existing policy" vs "Create as new policy" radio matching Streamlit semantics (create-new blocked while an exact/number-conflict match exists unless the policy number is edited; the same guidance caption). Selective per-field acceptance is beyond parity — recorded as an optional future enhancement, not scoped.
5. Relationships: port `process_policies_review_relationships.py` behavior — when `possible_related_policy`, offer save-with-relationship (renewal/rewrite/etc.) through the existing `policy_review` relationship save.

Files: `web/routes/process_policies.py`, `web/presenters/process_policies.py`, new fragments `process_policies_review_match.html`, `process_policies_review_diff.html`, `tests/test_web_process_policies.py`, service call sites only (no service changes expected; if `preview_update_from_extraction` needs a DTO wrapper for detached rendering, add it in `core/application/dto/extraction_review.py`).

Acceptance: uploading a document for an existing policy shows the exact-match panel and a field-level before/after diff including collection rows; editing a field in the form updates the diff after autosave; a suggested customer match requires an explicit Confirm before save links the customer; choosing Create-new with a conflicting number is blocked with guidance; a related policy can be saved with a relationship record (`policy_relationship_saved` audit).

### Phase G — Hardening and parity validation (IN PROGRESS; size: M; gate check only)

Scope: keyboard/focus/ARIA passes on all new fragments (live regions for preview and queue updates already have precedent in `app.js`); responsive stacking for split views; performance checks (preview debounce under load, PDF.js on 200+ page documents); telemetry events for new actions via existing application services; error-recovery review (every mutation idempotent, every poll endpoint safe); a side-by-side parity walkthrough against Streamlit for both workflows recorded in this plan's `Outcomes & Retrospective`; confirmation that `modules/extraction/*` has zero diffs.

## Approval Gates (excluded from committed scope until approved)

- G1 Extraction-pipeline changes. Proposed: none. This gate exists to formalize that bounding boxes, numeric/per-row confidence, raw LLM text retention, and intra-run progress streaming were considered and rejected — non-pipeline alternatives (page-jump + snippet, enum thresholds, result-artifact audit, stage model) are sufficient for every requested feature. Risk of approving pipeline work anyway: golden regression, cache-version churn, token cost, accuracy gates. Recommendation: keep closed.
- G2 `certificate_holders` DB table (replace `data/coi_holders.json`). Reason: multi-user concurrency and auditability of holder edits. Baseline (JSON reuse) works for current single-team usage and stays backup-compatible. Impact of postponing: none functional; blocks per-holder audit history only. Risk: low (additive migration + one-time JSON import + dual-read fallback). Rollback: keep JSON as export target. Recommendation: postpone until after Phase C.
- G3 Durable `coi_certificates` registry (COI id, policy/customer/holder snapshot, options JSON, artifact reference, version chain, issued-by/at) plus retention policy for COI artifacts beyond 24h. Reason: "list and reopen previous COIs" beyond TTL and amend/version relationships exceed Streamlit parity. Baseline: job-history page within TTL. Risk: medium (retention/storage growth, snapshot semantics). Recommendation: decide after Phase B ships and operators react to the TTL-bounded history.
- G4 Extended artifact retention windows (operational setting change for `extraction_result` / COI artifacts). Low risk; needed only if audit windows longer than 24h are required.
- G5 Workers Compensation COI checkbox. Touches the shared `modules/coi/generator.py` ACORD field mapping used by production Streamlit — gated under "changes that materially affect existing Streamlit workflows". Requires template-field mapping verification. Recommendation: separate small increment after Phase A, with Streamlit smoke test.

## Risks and Open Questions (verify during implementation)

- Assumption to verify: customer recency ordering — confirm which timestamp columns exist on `customers`/`policies` for "20 most recent" (fallback: order by id desc).
- Preview endpoint load: each debounced regenerate runs pypdf/PyMuPDF server-side (~fast, but verify p95 under concurrent editing; if slow, lengthen debounce or add an explicit "Refresh preview" affordance).
- PDF.js text-layer search for snippet highlight may miss when the PDF's text extraction differs from pipeline snippets (hyphenation, ligatures); page-jump alone is the guaranteed baseline, highlight is best-effort.
- Extending `ALLOWED_REVIEW_POLICY_OVERRIDE_KEYS` with flat limits interacts with GL derived-limit rules (`core/policy_limits.py`, `gl_flat_limits.py`)—follow the extraction and FastAPI sections in `docs/DEVELOPMENT.md` and run `tests/test_policy_limits_gl.py`.
- Endorsement web save path must reuse the exact Streamlit semantics in `views/process_policies_endorsement.py` / `policy_review`; audit `endorsement_saved`.
- Job cancel of a running extraction cannot abort the in-flight Gemini call; UI copy must not promise it.

## Validation and Acceptance (plan-wide)

Run from the repo root with the project `.venv`: `pytest tests/ -v --ignore=tests/test_accuracy.py` all green after every phase (includes AST boundary guards); `uvicorn web.app:app` (or the documented web entrypoint) starts and both workflows complete end-to-end; `streamlit run app.py` still starts and its flows are unchanged; `git diff main -- modules/extraction` shows no changes at plan completion; extraction accuracy suite untouched (no re-baseline needed since prompts/schemas/assembly are untouched). Each phase's acceptance bullets above are the ticket-level criteria.

## Idempotence and Recovery

Every mutation route uses the existing CSRF + idempotency-key pattern; preview regeneration replaces a single artifact slot and is safe to repeat; multi-file upload retries re-use per-file idempotency keys so re-submits cannot double-create jobs; draft autosave already carries `expected_draft_version` (409 on stale). No destructive migrations exist in baseline scope; G2/G3, if approved, are additive Alembic migrations with import scripts and JSON/artifact fallbacks.

## Interfaces and Dependencies

No new third-party services. New vendored asset: PDF.js under `web/static/vendor/pdfjs/` (already sanctioned by the minimal-JavaScript hard constraint). New/changed application-service surface (all in `core/application/`, consumed by `web/routes/*` and Streamlit-safe): `coi_query.list_recent_customers(limit) -> list[CustomerSummary]`, `coi_query.search_customers(q, limit)`; `coi_composition.generate_preview(...) -> PreviewResult` (single replaceable artifact slot); `extraction_jobs.create_jobs_for_uploads(files, ...) -> list[JobRef]`, `extraction_jobs.cancel_job / retry_job` (wrapping existing job_operations semantics); presenter-level evidence adapter `web/presenters/process_policies.build_field_evidence_view(result) -> dict[field, EvidenceView]`. Everything else reuses existing signatures.

---

Revision note (2026-07-16): Initial version, authored from the four-audit current-state analysis; scope confirmed with the user (extend HTMX branch, parity-first, pipeline frozen).

Revision note (2026-07-28): Reconciled Phases D–F with merged code and fresh focused/E2E verification. Kept Phase G open for scenario coverage, operator/staging evidence, feature flags, rollback, and performance checks.
