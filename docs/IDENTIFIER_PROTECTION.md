# Identifier protection

Runbook for the pre-upload identifier protection layer. No identifier values
ever appear in logs, findings, or this document — all examples are synthetic.

## What is protected

Nine kinds are replaced with stable per-run tokens before anything reaches an
AI provider:

| Kind | Token shape | Examples of what is detected |
| --- | --- | --- |
| `POL` | `POL-01H` | labelled policy numbers, carrier-shaped policy patterns |
| `VIN` | `VIN-02Q` | 17-char VINs (check digit validated for high confidence) |
| `DL` | `DL-03X` | labelled driver license numbers, driver-table columns |
| `SSN` | `SSN-04E` | `NNN-NN-NNNN` and labelled 9-digit values |
| `EIN` | `EIN-06U` | `NN-NNNNNNN` and FEIN/EIN/Tax ID labelled values |
| `DOB` | `DOB-07B` | dates after DOB labels and under DOB columns |
| `PHONE` | `PHONE-08J` | formatted phone numbers and labelled 10-digit values |
| `EMAIL` | `EMAIL-09R` | email addresses |
| `ID` | `ID-05M` | low-confidence fallbacks (bare 9-digit numbers, OCR heuristics) |

Each token is its kind, a per-kind counter and a check letter derived from the
counter; the shapes above are the first real token for that counter. The
notice sent to the model uses example tokens with deliberately wrong check
letters, so an example the model copies restores to nothing
(`PROTECTION_TOKEN_UNRESOLVED`) rather than to a real value.

Tokens are stable within one run (same value → same token) and restore to the
original value on the way back from the provider. Identity is per kind: the
same digits as a policy number and as an SSN get separate tokens. Email
domains match case-insensitively, but the part before `@` is case-sensitive,
so `A.B@example.test` and `a.b@example.test` get separate tokens; both are
protected and each restores to its own spelling. Names, addresses and other
PII are **not** protected — that is a deliberate scope decision.

## Pipeline position and flow

`preflight → protect identifiers → route → … → AI provider → validate`

Inside protection, per document:

1. **Open & flatten** — encrypted/unreadable files block; unreachable PDF
   objects are removed before scrubbing, forms are baked, and page rotation
   is flattened into displayed coordinates.
2. **Plan** — per page: native text rows, text-capable image regions,
   risk flags (unmapped glyph runs ≥3, Type3 fonts, outlined vector text).
3. **OCR (first pass)** — scanned pages, text-capable images, and untrusted
   text-layer pages are rendered on the calling thread and recognised on a
   worker pool (`rapidocr-onnxruntime`, one engine per worker). Repeated
   images (logos) are recognised once and reused by content digest.
   Type3 pages are rasterized in the working copy before OCR so oversized
   glyph boxes cannot erase neighboring coverage facts. Other native text
   remains available alongside OCR. Upside-down and vertical OCR fragments
   use their whole fragment bounds when character direction is uncertain.
4. **Detect** — deterministic labels, patterns, a sweep of already-known
   values, and recall-favoring heuristics. No provider calls.
5. **Redact** — values are replaced with their token in the PDF itself;
   images are pixel-redacted; pages without a usable text layer are withheld.
   Overlapping native/OCR observations of the same occurrence share one
   token placement. A geometrically matching truncated OCR email uses the
   full native value, preserving exact restoration without merging records
   at other locations.
6. **Scrub** — metadata, links, attachments, form fields, marked-content
   strings (`/ActualText`, `/Alt`, `/E`) and catalog side channels.
7. **Verify** — protected text layer + masked first-pass rows + document
   xref scan + a re-OCR of every OCR-sourced redaction clip.
8. **Withhold / block** — a leaking page is withheld with a notice;
   document-level leaks and the majority rule block the whole document.

## Configuration

| Variable | Values | Default |
| --- | --- | --- |
| `IDENTIFIER_PROTECTION` | `enforce` / `off` | `enforce` (required in production) |
| `IDENTIFIER_PROTECTION_SCANNED` | `withhold` / `ocr` | `withhold` |
| `IDENTIFIER_PROTECTION_OCR_WORKERS` | integer | `min(4, cpu count)` |

### Scanned documents and admin approval

With the default `withhold` policy, scanned pages never reach the AI
provider. In a mixed document the scanned pages are blanked and the digital
pages are extracted; a mostly scanned document is blocked. Either way the
job and review pages tell the operator to upload the digitally generated
PDF or ask an admin to approve OCR.

An admin (capability `extraction.approve_ocr`) can choose **Approve OCR and
re-run** on that job. This creates a new job for the original uploader from
the same stored PDF, with OCR for that job only, and records
`extraction.ocr_approved` in the audit log with the approving admin. Each
document can be approved once; OCR must be installed. The re-run carries the
OCR limits below and is flagged `PROTECTION_OCR_USED` for review.

## Fail policy and reason codes

Blocking (`ProtectionResult.status == "blocked"`, document is never sent):

| Reason | Meaning | Reviewer action |
| --- | --- | --- |
| `PROTECTION_UNREADABLE` | PDF cannot be opened or is encrypted | re-export or remove the password |
| `PROTECTION_NO_TEXT_LAYER` | every page is raster and OCR is unavailable | upload a digitally generated copy |
| `PROTECTION_MOSTLY_WITHHELD` | more than half the pages had to be withheld | review withheld pages manually |
| `PROTECTION_VERIFY_FAILED` | a residual identifier survived redaction | enter data manually; report the document |
| `PROTECTION_FAILED` | unexpected failure; protection failed closed | retry with a different export |

Withholding is per page: a page that cannot be protected or verified is
blanked with a notice (`no_text_layer`, `untrusted_text`, `ocr_unreadable`,
`unverified`) and
the rest of the document proceeds.
An empty OCR result on a scanned page is not proof that the page is safe.

Validation/review finding codes (never block, surface in review):

| Code | Meaning | Reviewer action |
| --- | --- | --- |
| `PROTECTION_PAGES_WITHHELD` | pages were withheld before AI processing | check those pages manually |
| `PROTECTION_OCR_USED` | identifiers were located via OCR | verify token fields against the document |
| `PROTECTION_IMAGES_WITHHELD` | embedded images on text pages were blanked because OCR was not used | check those images against the source document |
| `PROTECTION_TOKEN_UNRESOLVED` | the AI response cited an unknown token | affected fields were left empty; verify |
| `PROTECTION_UNPROTECTED_VALUE_RETURNED` | the response contained an unprotected identifier shape | verify identifiers against the document |

## Performance characteristics

- Native text pages: ~20–50 ms/page end to end.
- Scanned pages: ~2 s/page first-pass OCR, parallelised across
  `IDENTIFIER_PROTECTION_OCR_WORKERS` workers (rendering stays on the
  calling thread; only recognition is pooled).
- Repeated images (per-page logos) are recognised once per run and reused
  via content digest — a logo on every page costs one OCR call.
- Post-redaction verification re-OCRs only redaction clips, not whole pages.
- `get_cdrawings` risk scan: ~4 ms/page.

## Known limitations

- Names, addresses and other non-identifier PII are not protected by design.
- OCR recall is not complete. On a scanned page, detection runs over the
  text OCR reads, but a value OCR does not read at all (faint, stamped,
  handwritten) reaches the provider. Clip verification re-reads only
  redacted spots, and a second pass of the same engine would miss the same
  text. This is why the default policy is `withhold` and OCR runs only on
  an admin's approval for one document.
- On native text pages, policy numbers, license numbers and dates of birth
  are protected when labeled, when they match a known shape (SSN, EIN, VIN,
  phone, email), or when they repeat a value found anywhere in the document.
  The recall-favoring pass for other identifier-like tokens runs only on
  driver schedules and OCR text. An unlabeled value of another shape that
  appears nowhere else in the document is not protected. The pass is not run
  on every native page because it would also tokenize form, class and
  reference numbers the extraction reads; widen it only with evaluation
  evidence.
- OCR misreads are restored as read, except VIN confusables (I/O/Q → 1/0/0)
  which are repaired only when the VIN check digit validates.
- Blank-image redaction (withhold mode) trusts MuPDF pixel redaction and is
  not re-checked; OCR-sourced redactions are always clip-verified.
- Letter-spaced values merge only for runs of ≥ 4 characters.
- OCR clip verification covers the padded redaction rect, not the whole
  fragment; residual text outside a clip would not be re-checked.

## Local verification

```bash
.venv/bin/python -m pytest tests/test_identifier_protection.py -v
.venv/bin/python -m pytest tests/test_identifier_collection_regressions.py -v
```

Protection-only check on a real PDF (prints counts only, never values):

```bash
.venv/bin/python - /absolute/document.pdf <<'PY'
import sys
from modules.extraction import identifier_protection as ip
result = ip.protect_document(open(sys.argv[1], "rb").read())
print(result.status, result.reason_code, result.vault.kind_counts())
PY
```

## Private development collections

Use the existing `EXTRACTION_PRIVATE_ACCURACY_ROOT` outside the repository.
Batch intake rejects temporary destinations and never falls back to one.
`--env-file` reads only that setting; it does not load provider credentials.

```bash
.venv/bin/python scripts/import_evaluation_collection.py /absolute/batch \
  --collection batch_name --env-file /absolute/local.env
.venv/bin/python scripts/run_identifier_evaluation.py --collection batch_name \
  --env-file /absolute/local.env --prepare
.venv/bin/python scripts/run_identifier_evaluation.py --collection batch_name \
  --env-file /absolute/local.env --run-label baseline
.venv/bin/python scripts/run_identifier_evaluation.py --collection batch_name \
  --env-file /absolute/local.env --readiness
```

Re-import with the same command: SHA-256 matches reuse original bytes and
existing sidecars. All inputs, including duplicate copies and unsupported
files, are recorded in the private collection manifest. A new run label is
required for each protection check so earlier evidence is preserved.
Protected PDFs and source previews live under `_collections/<name>/`, away
from originals. Case metadata, PII labels and extraction drafts use separate
`.case.json`, `.pii.json` and `.draft.json` files.

PII suggestions are not a complete oracle. Record independently checked
occurrences, page/category coverage and reviewer status in the PII sidecar.
Never infer an empty page/category from an empty annotation list. The local
runner reports vault matches, exact restoration, source-location token
checks, text residuals, withholding and timing separately. Pixel removal
still requires rendered source-location inspection; repeated OCR is not
independent proof. The runner never persists the vault.

`write_corpus_case()` defaults to a pending draft. Only explicit reviewed
authoring writes a golden. Shared private fixture discovery excludes drafts,
PII sidecars, metadata, collection reports and protected derivatives. New
collection cases require human-verified golden and case metadata before
scoring, and development cases do not satisfy the held-out gate. Existing
legacy goldens and held-out membership are preserved; preservation does not
establish a new human review. Any overlap with development material must be
disclosed when interpreting an evaluation.

The collection source group conservatively keeps the whole batch together
until related exports, renewals and templates have been reviewed. Intake
does not authorize provider evaluation or training. See
[the collection handoff](PRIVATE_COLLECTION_HANDOFF.md) for measured results
and remaining review work.
