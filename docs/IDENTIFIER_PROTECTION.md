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
| `EIN` | `EIN-06T` | `NN-NNNNNNN` and FEIN/EIN/Tax ID labelled values |
| `DOB` | `DOB-07R` | dates after DOB labels and under DOB columns |
| `PHONE` | `PHONE-08K` | formatted phone numbers and labelled 10-digit values |
| `EMAIL` | `EMAIL-09N` | email addresses |
| `ID` | `ID-05M` | low-confidence fallbacks (bare 9-digit numbers, OCR heuristics) |

Tokens are stable within one run (same value → same token) and restore to the
original value on the way back from the provider. Names, addresses and other
PII are **not** protected — that is a deliberate scope decision.

## Pipeline position and flow

`preflight → protect identifiers → route → … → AI provider → validate`

Inside protection, per document:

1. **Open & flatten** — encrypted/unreadable files block; forms are baked.
2. **Plan** — per page: native text rows, text-capable image regions,
   risk flags (unmapped glyph runs ≥3, Type3 fonts, outlined vector text).
3. **OCR (first pass)** — scanned pages, text-capable images, and untrusted
   text-layer pages are rendered on the calling thread and recognised on a
   worker pool (`rapidocr-onnxruntime`, one engine per worker). Repeated
   images (logos) are recognised once and reused by content digest.
4. **Detect** — deterministic labels, patterns, a sweep of already-known
   values, and recall-favoring heuristics. No provider calls.
5. **Redact** — values are replaced with their token in the PDF itself;
   images are pixel-redacted; pages without a usable text layer are withheld.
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
| `IDENTIFIER_PROTECTION_SCANNED` | `ocr` / `withhold` | `ocr` |
| `IDENTIFIER_PROTECTION_OCR_WORKERS` | integer | `min(4, cpu count)` |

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
blanked with a notice (`no_text_layer`, `untrusted_text`, `unverified`) and
the rest of the document proceeds.

Validation/review finding codes (never block, surface in review):

| Code | Meaning | Reviewer action |
| --- | --- | --- |
| `PROTECTION_PAGES_WITHHELD` | pages were withheld before AI processing | check those pages manually |
| `PROTECTION_OCR_USED` | identifiers were located via OCR | verify token fields against the document |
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
```

Protection-only check on a real PDF (prints counts only, never values):

```bash
.venv/bin/python - <<'PY'
import sys
from modules.extraction import identifier_protection as ip
result = ip.protect_document(open(sys.argv[1], "rb").read())
print(result.status, result.reason_code, result.vault.kind_counts())
PY <file.pdf>
```
