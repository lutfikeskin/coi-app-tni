# ADR-0001: Document identity is established at save time

- Status: Accepted (with M06b packet approval, 2026-08-06)
- Date: 2026-08-06

## Context

The document-intelligence tables (`pipeline_component_runs`, `document_pages`, `document_regions`, `extraction_candidates`, `extraction_candidate_evidence`) all key on `documents.id`, and `extraction_candidate_evidence.region_id` is NOT NULL. Today a `Document` row exists only after an operator saves a reviewed extraction (`DocumentProvenanceService.persist_extraction_document`), which also links `extraction_runs.document_id`. Uploads that are discarded, failed, or never reviewed produce no `Document`, and their transient PDF artifacts are disposed at the terminal review decision.

Two options existed for giving the new runtime durable pages/regions:

- **Path A — extraction-time identity:** create `Document` rows when extraction runs, before any save.
- **Path B — save-time identity:** keep `Document` creation at save and persist document-core rows there, re-parsing the still-retained source artifact.

## Decision

Adopt **Path B (save-time identity)** for the walking skeleton and until a future ADR supersedes it.

Reasons:

1. The source artifact is verifiably available at save time: disposal happens only after a successful terminal disposition, and the retry path already reads bytes back from the artifact store.
2. The M03 schema itself encodes save-time identity: `pipeline_component_runs` cannot be inserted until `extraction_runs.document_id` is set, which happens during save.
3. Extraction-time `Document` rows would create canonical-looking identities for uploads that are never saved, changing provenance, disposal, retention, and audit semantics — a much larger, authority-adjacent change with no current consumer.
4. Save-time rows are sufficient for M06c: candidates and NOT-NULL evidence region links only need to exist for saved documents, which is where review evidence is consumed.

## Consequences

- Document-core persistence (M06b) and candidate/evidence persistence (M06c) hook into the job-mediated save flow.
- Documents saved through the legacy Streamlit direct path receive no document-core rows (no bytes available there); this is an accepted gap during the Streamlit → HTMX migration.
- Shadow observation of never-saved uploads remains in-memory/telemetry-only (M04, M06a).
- If a future milestone needs durable pages/regions before save (e.g. pre-save review evidence), it must supersede this ADR explicitly and address retention, disposal, and audit semantics for unsaved documents.
