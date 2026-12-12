# Changelog

`policyextract` follows semantic versioning:

- **Major:** a breaking change to the public API (the names in `policyextract.__all__`, `policyextract.providers` and `policyextract.testing`) or to the result schema.
- **Minor:** new products, document types or providers.
- **Patch:** fixes.

A change to the contract fingerprint means results may differ. Products have their own versions, recorded with each result.

## 1.0.0 (2026-12-11)

The first release for other company projects to pin. Install it from the GitHub release of the tag `policyextract-v1.0.0`, and check the wheel's SHA-256 against `SHA256SUMS.txt`.

### What it does

- **Public API:**
  - `Extractor(provider, *, config, usage_meter, observer, cache).extract(pdf_bytes, ...)` returns an `ExtractionResult`: payload, typed policy content, findings, disposition (`PASS`, `REVIEW` or `BLOCK`), routing, usage and contract identity.
  - `to_dict()` follows `policyextract/resources/result.schema.json`.
  - The extractor is stateless and safe to share across threads.
- **Products:** Commercial Auto and Personal Auto, each a self-contained package under `policyextract/products/` (version 1.0.0 each). Coverage families are defined once in a shared catalog (version 1.0.0). `scripts/new_product.py` in the repository scaffolds a new, disabled product.
- **Provider:** Gemini through `policyextract.providers.gemini.GeminiProvider`, with the optional `gemini` extra (`google-genai`). Budget and usage go through a `UsageMeter` hook.
- **Host hooks:** `UsageMeter`, `RunObserver` and `ResultCache` (with `FileResultCache`). The library opens no database and reads no environment variables.
- **PDF reading:** in a child process, with a page cap and a deadline everywhere, a memory cap on Linux, and a CPU limit on Linux and macOS.
- **Testing helpers:** `policyextract.testing` ships `ReplayProvider`, `build_text_pdf`, three synthetic replay fixtures and `demo_extraction()`. The demo needs no key and no network.

### What is checked

- **Data handling:** with every socket refused, runs need no network except the provider. Sentinel policy numbers, a VIN, a name and an address reach the result, but no log record or observer event. A run without a cache leaves no file behind (`tests/library/test_data_handling.py`).
- **Boundary:** the library never imports the application (`tests/library/test_import_boundary.py`).
- **Frozen behavior:** replay and row oracles freeze the results, provider requests, usage and run rows, per product.
- **The wheel:** built and installed in a clean environment, with its tests and the demo run there. Pull requests that change the library check this on Linux and Windows. The weekly CI runs Python 3.11, 3.12 and 3.13, plus the newest allowed dependency versions.
- **Dependencies:** `pip-audit` checks every pin in the repository lock.

### Contract identity

| Value | 1.0.0 |
|---|---|
| Contract fingerprint | `9afdc9c7db474d76` |
| `CACHE_VERSION` | `v_auto_6d51e86f` |
| Commercial Auto | `1.0.0 v_a9f37efc` |
| Personal Auto | `1.0.0 v_2de2e038` |

### Not included

- Identifier redaction before the provider call.
- OCR for scanned pages.
- Providers other than Gemini.
- Products beyond the two auto lines.
- Document types beyond declarations pages, certificates and endorsements.
