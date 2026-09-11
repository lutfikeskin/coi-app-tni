# Identifier protection experiment

Status: experimental, published only on `feat/identifier-protection-before-gemini`.
The implementation has no PR and is not merged into `main`. All behavior,
settings, file paths, and commands below refer to that branch. They do not
describe the current production release. Live provider runs require explicit
authorization.

Policy numbers, VINs, driver license numbers, and SSNs must not reach Gemini.
This pass redacts them in the PDF and in every prompt, then restores the real
values locally after the model replies.

Names, addresses, and other fields are not in this pass. They still go to the
provider.

## How it works

Extraction already had this shape:

```text
preflight → route → product module → AI provider → validate → optional verifier
```

Protection sits in front of the provider:

```text
preflight
→ protect identifiers
→ route
→ product module
→ AI provider
→ validate
→ optional verifier
```

`protect_document` rewrites the PDF with PyMuPDF. Detected values become tokens
such as `POL-01H` or `VIN-02Q`. A per-run in-memory vault remembers the mapping.
`ProtectedProvider` wraps the Gemini adapter so every outbound prompt is
tokenized and every response is restored before the rest of the pipeline sees
it. The vault is never written to disk.

Detection is local and deterministic: labels, format patterns, a sweep of values
already found, then a recall-favoring pass on driver schedules. There is no
extra Gemini call for detection. Scanned pages can use local CPU OCR
(`rapidocr-onnxruntime`) only to find identifiers. Those values are still
restored, but the review is flagged.

If the PDF cannot be protected (unreadable, mostly scanned with OCR off, or a
leak check after redaction still finds a protected value), the run stops
before upload. The operator sees a plain-language reason.

Main files:

| Piece | File |
|---|---|
| Detection | `modules/extraction/identifier_detection.py` |
| OCR (scanned pages only) | `modules/extraction/identifier_ocr.py` |
| Redact, vault, provider wrap | `modules/extraction/identifier_protection.py` |
| Pipeline hook | `modules/extraction/pipeline.py` |
| Tests | `tests/test_identifier_protection.py` |

## How to run the tests

From the repo root, with the project venv:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_identifier_protection.py -v
```

That file builds synthetic PDFs (native text, scanned images, mixed pages,
fillable fields). It checks that originals are gone from the protected bytes,
tokens restore to the same values, a mangled token becomes empty, and a
blocked document never calls `upload_document`.

The tests never call Gemini. If `rapidocr-onnxruntime` is installed, one test
covers the scanned OCR path; otherwise that test is skipped.

After changing detection or the pipeline, also run the usual extraction
closure:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
```

Do not print vault contents, policy numbers, VINs, or license numbers in
tests, logs, or terminals.

## Adding new document variants

The detectors do not train or tune themselves when you add PDFs. They are
ordinary code. New carrier layouts get better coverage when someone adds
fixtures, measures misses, and changes `identifier_detection.py` if a real
gap shows up.

That is enough to grow the set (10 more variants, or 50). There is no
separate "improvement engine."

Keep real carrier PDFs **outside this repository**. Sanitized synthetic PDFs
and layout tests live in `tests/test_identifier_protection.py`. Real holdouts
belong in the private corpus directory pointed at by
`EXTRACTION_PRIVATE_ACCURACY_ROOT` (same place extraction accuracy uses).
Do not commit customer documents, and do not send them to Gemini just to
test redaction.

### 1. Add the fixture

For each variant you need a PDF plus the identifiers that should be found:

- `policy.policy_number`
- each `vehicles[].vin`
- each driver license number, if the document has one

The private evaluation goldens already store those fields. Reuse them. A
one-page memo and a 90-page declarations file are different layouts even if
the carrier name is the same, so treat them as separate cases.

### 2. Run protection only (no Gemini)

Call `protect_document` on the file bytes. Report only counts, not values:

- status (`protected` or `blocked`) and reason code
- token counts by kind (POL / VIN / DL / SSN)
- whether each golden identifier was vaulted (yes/no)
- whether the leak check still found a protected value in the redacted PDF
- duration, OCR pages, withheld pages

A miss is "the golden VIN was in the text, but not in the vault." A leak is
"the value is still readable after redaction." Either one is a defect.
Over-redaction (a date or a dollar amount tokenized as `ID`) is also a
defect. It is just a different one.

Do this on the **old** cases as well as the new ones, or a detector tweak
for carrier B will quietly break carrier A.

### 3. Turn a miss into a locked test, then change detection

If a layout is new (label on the line above, column under "Policy #", OCR
gluing "01Page" onto the number), copy that **shape** into
`tests/test_identifier_protection.py` with synthetic values. Then change
`identifier_detection.py` until that test passes. Re-run the private
corpus check and `pytest tests/test_identifier_protection.py -v`.

Prefer a label, pattern, or sweep rule that will work on the next similar
form. Do not add `if carrier == ...` in the core pipeline.

### 4. Optional live extraction

Only after protection looks clean, upload through Process Policies if you
need to see Gemini plus restore. Force refresh. On review, the policy
number and VIN should match the document, and the protection notice should
list the identifiers that were replaced. That checks extraction quality, not
whether redaction worked. Redaction was already decided in step 2.

### What "improved" means

The system got better when:

- the new variants vault every golden POL / VIN / DL
- the leak check is clean
- the old variants still pass
- a synthetic test now covers the layout so it cannot regress unnoticed

It did not get better just because ten more PDFs exist in a folder.

1. Copy `.env.example` to `.env` if you do not already have one. You need
   `GEMINI_API_KEY`, `APP_PASSWORD`, and `WEB_EXTRACTION_JOBS_INLINE=true`
   for a local one-process run.
2. Leave protection on (this is the default):

   ```text
   IDENTIFIER_PROTECTION=enforce
   IDENTIFIER_PROTECTION_SCANNED=ocr
   ```

3. Start the app:

   ```powershell
   .\.venv\Scripts\python.exe -m uvicorn web.app:create_app --factory --host 127.0.0.1 --port 8080 --env-file .env
   ```

4. Open http://127.0.0.1:8080, log in with `APP_PASSWORD`, go to Process
   Policies, and upload a PDF (10 pages max). Check **Force refresh** if you
   are re-uploading a file you already processed.

The terminal should show a cache miss, then an `identifier_protection` step,
then "Uploading document to extraction provider". If protection blocks the
document, Gemini is not called.

## How to view the results

**Review screen.** After extraction, the review page has an "Identifier
protection" notice. Typical text:

- how many policy numbers, VINs, licenses, and SSNs were replaced
- that a scanned page used OCR (verify those identifiers by eye)
- that a page was withheld
- that a token in the model reply could not be matched (that field is empty)

The PDF viewer still shows the original file. That is expected. Only the copy
sent to Gemini is redacted. Compare the extracted policy number and VIN on the
form against the original document. They should match the document, not look
like `POL-01H`.

**System review badge.** OCR, withheld pages, or unresolved tokens force
`REVIEW` (codes `PROTECTION_OCR_USED`, `PROTECTION_PAGES_WITHHELD`,
`PROTECTION_TOKEN_UNRESOLVED`). A blocked document is `BLOCK` and is not
extractable.

**Extraction run record.** Open the run linked from the job. You should see a
step named `identifier_protection` with status `protected` or `blocked`. The
step metadata is intentionally small (no identifier values).

**Local cache (developers only).** A successful live run writes JSON under
`%TEMP%\coi-extraction-cache` (Windows) keyed by cache version and file hash.
That payload includes an `identifier_protection` object with token counts and
notes, and the restored `policy.policy_number` / vehicle VINs. Read counts and
shapes only. Do not dump the file into logs or tickets.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `IDENTIFIER_PROTECTION` | `enforce` | `enforce` always redacts. `off` sends the original PDF (development escape hatch only). |
| `IDENTIFIER_PROTECTION_SCANNED` | `ocr` | `ocr` locates identifiers on image pages. `withhold` blanks those pages instead and blocks a mostly scanned file. |

Production startup refuses anything other than `IDENTIFIER_PROTECTION=enforce`.

OCR adds a few seconds per scanned page. Native-text PDFs usually finish
protection in well under a second.

## If it did not work

- No "Identifier protection" notice, and no `identifier_protection` step:
  the run may be an old cache from before this code. Force refresh.
- Status `blocked` with `PROTECTION_NO_TEXT_LAYER`: scanned file and OCR was
  off or unavailable. Install `rapidocr-onnxruntime` or upload a digital PDF.
- Extracted field still looks like `VIN-01H`: restore failed. That is a bug.
- Extracted value does not match the document: detection missed it, or OCR
  misread a scan. The review flag exists so a person checks those pages.

Do not send the same unprotected PDF to another cloud OCR or AI service as a
workaround.
