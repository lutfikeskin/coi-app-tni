# Evaluation Corpus contract

| Field | Value |
|---|---|
| Contract ID | `PC-12` |
| Surface type | Admin evaluation intake, job, and review pages |
| Route or entry point | `/admin/evaluation-corpus` |
| Roles | Admin with `TELEMETRY_READ`; upload/save additionally require `EVALUATION_CORPUS_WRITE` |
| Current state | Available when durable extraction is enabled and the private corpus root is configured |
| Backend sources | `web/routes/evaluation_corpus.py`, `web/presenters/evaluation_corpus.py`, `core/application/extraction_jobs.py` |

## Goal and boundaries

Upload deidentified PDF holdouts with intake metadata, run isolated extraction jobs, review extracted JSON against expected JSON, and save a corpus case. The workflow never writes a Policy. Private corpus files and expected values stay outside normal policy data and logs.

## Current behavior

- The intake page reports whether durable extraction and the private corpus root are configured, accepts bounded PDF batches, and lists recent corpus jobs.
- Upload requires the private tier, intake metadata, a client idempotency key, and at most the configured file count and byte limit. Each file becomes its own extraction job.
- Job pages expose status and the source document. Successful jobs open the review page.
- Review editors update expected scalar and collection values; an HTMX request refreshes the expected JSON pane without leaving the page. Save can replace an existing case when explicitly requested.

## Routes and interactions

| Trigger | Route | Result | Failure behavior |
|---|---|---|---|
| Open intake | `GET /admin/evaluation-corpus` | Upload form and queue | Disabled feature or missing private root keeps upload unavailable |
| Refresh queue | `GET /admin/evaluation-corpus/queue` | Queue fragment | Current queue remains usable on transient failure |
| Upload PDFs | `POST /admin/evaluation-corpus/uploads` | Redirect back with accepted/rejected counts | Invalid metadata, tier, file type, size, or duplicate reports validation errors |
| Open job | `GET /admin/evaluation-corpus/jobs/{job_uuid}` | Status page or review when complete | Unknown job returns not found |
| View source | `GET /admin/evaluation-corpus/jobs/{job_uuid}/document` | Private inline source document | Missing source returns not found |
| Recalculate expected JSON | `POST /admin/evaluation-corpus/jobs/{job_uuid}/expected` | JSON pane fragment | Invalid field or collection input returns validation feedback |
| Save case | `POST /admin/evaluation-corpus/jobs/{job_uuid}/save` | Redirect to reviewed job | Write capability, validation, or duplicate conflict prevents save |

## Data, security, and accessibility

Admin capability checks are enforced on every route; write routes require the dedicated corpus capability. Uploads are bounded and PDF magic/type checked. Idempotency is per file. Source documents and corpus metadata are private and excluded from policy persistence. Use explicit labels for intake questions and expected fields, announce queue/job changes, provide text status alongside any progress styling, and keep the review usable when the PDF and JSON panes stack on narrow screens.

## Dependencies

Uses the durable extraction job service and the configured private evaluation root. The workflow is separate from Process Policies and does not use policy save, policy history, or document issuance.
