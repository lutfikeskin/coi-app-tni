# Harden Streamlit production after Thermos review

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds.

This document is maintained in accordance with `.agent/PLANS.md`.

## Purpose / Big Picture

After this change, an admin can open Settings on Streamlit Cloud without risking a delayed out-of-memory crash from a prepared backup zip held in browser session memory. Creating a Certificate of Insurance that includes both Motor Truck Cargo and Reefer Breakdown never ships blank Other-Policy limit cells when the PDF flatten step fails. Every policy save that links a durable extraction run uses the same conflict-safe linker. The Alembic stamp helper matches the real schema head. Memo repair modules share a public text normalizer instead of importing a private helper from the GL flat-limits module.

## Progress

- [x] (2026-07-10) Authored this ExecPlan and indexed it in `AGENTS.md`.
- [x] (2026-07-10) File-backed `BackupService.prepare_unified_backup_file` / cleanup; Settings stores path metadata only.
- [x] (2026-07-10) `OtherPolicyLimitPlan` + PyMuPDF failure fallback restoring cargo limits and reefer description line.
- [x] (2026-07-10) `ExtractionRunService.apply_run_entity_links(commit=False)` used by document provenance.
- [x] (2026-07-10) Stamp helper head `d0e1f2a3b4c5` + `extraction_runs`; public `memo_text.normalize_memo_collapsed_text`; reefer pair audit fields; no forced review-form split (helpers already present).
- [x] (2026-07-10) Full deterministic pytest gate: `578 passed, 3 skipped`; Streamlit smoke on port 8512 returned HTTP 200.

## Surprises & Discoveries

- Observation: Streamlit `st.download_button` still requires bytes at render time when Settings is open after Prepare; file-backed prepare still wins because other pages no longer carry zip bytes in session state.
  Evidence: `views/settings_backup.py` reads via `read_prepared_backup_bytes` only while the prepared UI is shown.

- Observation: Monkeypatching `sys.modules["fitz"]` for COI fallback tests must restore the real module before PDF inspection helpers run.
  Evidence: `tests/test_bulk_logic.py::test_cargo_reefer_fitz_failure_restores_cargo_limit_field`.

## Decision Log

- Decision: Prepared backups are written under `.cache/backups/` and session state holds only path metadata, never zip bytes.
  Rationale: Streamlit Cloud segfaulted when Settings built or retained a full DB zip in memory; file-backed prepare is reusable by future HTMX routes via `BackupService`.
  Date/Author: 2026-07-10 / Engineering

- Decision: Default prepared-backup size ceiling is 200 MiB.
  Rationale: Streamlit Cloud free-tier memory is constrained; refuse oversized downloads with a clear error rather than OOM.
  Date/Author: 2026-07-10 / Engineering

- Decision: `apply_run_entity_links` conflict checks apply without committing when called from mid-transaction provenance; `link_saved_entities` still commits for the noop path.
  Rationale: Provenance persists document and fields in one transaction; a mid-flight commit would split the unit of work.
  Date/Author: 2026-07-10 / Engineering

- Decision: Do not force a sub-400-line review-form orchestrator; existing helpers already cover clear seams.
  Rationale: Longer cohesive review workflows are acceptable; line-count chasing scatters product rules.
  Date/Author: 2026-07-10 / Engineering

- Decision: GEICO slash-pair reefer assignment requires an existing reefer cue and records `slash_pair_index` / `pair_strategy` in repair audit.
  Rationale: Silent mis-assignment on non-GEICO layouts is a known risk; multi-carrier parsers need goldens first.
  Date/Author: 2026-07-10 / Engineering

## Outcomes & Retrospective

Implementation is complete for the Thermos production-hardening scope. Settings prepare is file-backed; cargo+reefer COIs fall back to form fields when PyMuPDF fails; ExtractionRun linking is unified; the Alembic stamp helper matches head `d0e1f2a3b4c5`; memo text normalization is public. Deterministic suite: `578 passed, 3 skipped`. Streamlit started on `http://127.0.0.1:8512` with HTTP 200 and was stopped after smoke. Remaining optional polish (tempfile streaming without re-reading bytes into download_button while Settings is open) is not required for the Cloud OOM class of failure.

## Context and Orientation

The production CCM app is Streamlit plus SQLite. Settings lives in `app.py` as an `st.dialog` that calls `views/settings_backup.py`. Backup bytes are built by `core.application.backup_service.BackupService` via `core.backup_bundle.build_backup_bundle`, which already strips `gmail_oauth_credentials` from a temporary DB copy.

COI PDFs are generated in `modules/coi/generator.py`. When both cargo and reefer are present, form field `Cargo_Limit` is cleared and limits are drawn with PyMuPDF `insert_text`. If that path fails, the generator now refills the pypdf form with cargo restored and a reefer line in the holder description.

Durable extraction runs are `ExtractionRun` rows. `ExtractionRunService.apply_run_entity_links` refuses silent reassignment. `DocumentProvenanceService.persist_extraction_document` calls that helper with `commit=False`.

Memo deterministic repairs live in `modules/extraction/gl_flat_limits.py`, `memo_cargo_reefer.py`, and `memo_physical_damage.py`. Collapsed-text normalization is public in `modules/extraction/memo_text.py`.

An extraction run is a durable record of one pipeline attempt. A prepared backup is a zip file ready for download. Other-Policy is the ACORD COI box used for cargo, reefer, or Comp/Coll deductibles.

## Plan of Work

Milestone B added `prepare_unified_backup_file` and `cleanup_prepared_backup` on `BackupService`, with a size ceiling. Settings stores metadata keys only and deletes the file on download or discard.

Milestone C added `_build_other_policy_limit_plan` in the COI generator. On PyMuPDF failure when split layout was requested, regenerate the form-filled PDF with cargo restored into `Cargo_Limit` and a short reefer line in the description.

Milestone D extracted a non-committing guarded apply used by provenance; `link_saved_entities` keeps commit for noop callers.

Milestone E updated `scripts/stamp_alembic_head_if_current.py` to head `d0e1f2a3b4c5` and includes `extraction_runs`. Promoted memo text normalization to `modules/extraction/memo_text.py` and hashed it in `cache_version.py`. Tightened reefer pair audit. Left the review form as a cohesive orchestrator with existing helpers.

## Concrete Steps

Working directory: repository root.

    .\.venv\Scripts\python.exe -m pytest tests/test_stamp_alembic_head.py tests/test_extraction_runs.py tests/test_memo_coverage_repairs.py tests/test_bulk_logic.py -q
    .\.venv\Scripts\python.exe -m pytest tests/ -q --ignore=tests/test_accuracy.py

Observed 2026-07-10: `578 passed, 3 skipped`.

## Validation and Acceptance

Settings: Prepare creates a file under `.cache/backups/`; session state has no zip bytes; Discard deletes the file; Download works and clears metadata.

Create COI with cargo and reefer: happy path still shows split limits; forced fitz failure still yields non-empty cargo limit text in the PDF.

Save after extraction: run links via guarded apply; reassignment to a different policy raises.

Stamp dry-run reports head `d0e1f2a3b4c5` when schema matches.

Deterministic suite all green excluding live accuracy.

## Idempotence and Recovery

Prepare overwrites or replaces prior prepared files for the same session key. Cleanup is safe if the file is already gone. Stamp helper remains dry-run capable. No Alembic revision files are edited.

## Interfaces and Dependencies

In `core/application/backup_service.py`:

    @dataclass
    class PreparedBackup:
        path: Path
        filename: str
        size_bytes: int
        created_at: str

    def prepare_unified_backup_file(self, *, max_bytes: int | None = ...) -> PreparedBackup
    def cleanup_prepared_backup(self, path: str | Path | None) -> None
    def read_prepared_backup_bytes(self, path: str | Path) -> bytes

In `core/application/extraction_runs.py`:

    def apply_run_entity_links(self, run_id, document_id, policy_id, *, commit: bool = True) -> bool

In `modules/extraction/memo_text.py`:

    def normalize_memo_collapsed_text(line: str) -> str

In `modules/coi/generator.py`:

    @dataclass
    class OtherPolicyLimitPlan: ...
    def _build_other_policy_limit_plan(...) -> OtherPolicyLimitPlan

## Artifacts and Notes

Thermos findings that drove this plan: Settings session zip retention (High); cargo+reefer blank limits on fitz failure (Medium); stamp helper stale head (Medium); dual ExtractionRun link paths (Low/integrity); private memo helper coupling (maintainability).
