# Identifier protection

Identifier protection is not part of the current `main` extraction pipeline.

The current production composition is:

```text
PDF validation → routing → Gemini upload/context → structured extraction
→ deterministic validation → review/save
```

The repository does not currently contain an enabled identifier-redaction adapter, `IDENTIFIER_PROTECTION` settings, protection step metadata, or protection test suite. `policyextract/providers/gemini.py` (used through the application shim `modules/extraction/gemini_transport.py`) uploads the validated PDF to Gemini. The application does not log raw policy documents or provider responses, but policy identifiers in the uploaded document are currently provider-visible.

This file is retained as a status and boundary note so it is not mistaken for an enabled privacy control. Do not use protection-specific commands, environment variables, reason codes, or UI expectations from older planning material with the current checkout. Do not send customer documents to another OCR or AI service as a workaround or test path without explicit authorization.

If identifier protection is reintroduced, it must be implemented at the provider boundary and verified before any upload. The implementation must keep the mapping in memory for the run, fail closed on an unresolved leak or token, preserve the original document for authorized local review, and add provider-free tests for native, scanned, mixed, and malformed PDFs. The design must also define how OCR, cache contents, run metadata, review evidence, and audit logs avoid retaining identifier values.

Current extraction and privacy authorities:

- [`docs/EXTRACTION.md`](EXTRACTION.md) describes the active pipeline and its provider boundary.
- [`policyextract/providers/gemini.py`](../policyextract/providers/gemini.py) (used through [`modules/extraction/gemini_transport.py`](../modules/extraction/gemini_transport.py)) performs the current upload and model calls.
- [`policyextract/pdf/ops.py`](../policyextract/pdf/ops.py) (used through [`modules/extraction/pdf_ops.py`](../modules/extraction/pdf_ops.py)) provides PDF processing and does not redact identifiers.
- [`core/logger.py`](../core/logger.py), [`core/telemetry.py`](../core/telemetry.py) (redaction helpers in [`policyextract/_redaction.py`](../policyextract/_redaction.py)), and [`docs/SECURITY.md`](SECURITY.md) define logging and telemetry boundaries.
