# OpenAI Decisions API: insurance PDF extraction evaluation

Evaluated: 2026-10-07. Repository base: `03563eeb` (`main`).
Branch: `codex/decisions-extraction-evaluation`.

**Decision: reject Decisions as a complete replacement for the Gemini extractor.**
The endpoint cannot produce the extraction contract this application requires.
This is a capability mismatch, independent of accuracy, speed, or price.
That initial Decisions assessment changed documentation only and made no live
provider requests. A later, separately authorized Responses implementation and
25-PDF benchmark are documented in [Luna extraction comparison](LUNA_EXTRACTION_COMPARISON.md).

## API findings

Decisions returns predicates, selections from caller-supplied choices, or scores
against discrete rubric levels. It does not generate arbitrary policy objects.
The guide explicitly directs custom-schema field extraction to Responses with
Structured Outputs. As reviewed, Decisions is in public beta and supports only
`gpt-6-luna`. Its advertised approximately 10x speedup compares with Responses;
it is not a measurement against this project's Gemini pipeline. Published
Decisions pricing is $0.10 per million input tokens, with no cache or output
charges, subject to regional and long-context adjustments. Those rates do not
establish the cost of a functionally equivalent extraction system.
[Source: Decisions guide](https://developers.openai.com/api/docs/guides/decisions).

The endpoint accepts text and inline image data URLs, with at most 128 images.
PDF/file inputs and file IDs are unsupported. Rendering PDF pages first could
address input compatibility, but would not address the missing output capability.
[Source: Decisions API reference](https://developers.openai.com/api/reference/resources/decisions/methods/create).

## Project compatibility

| Existing requirement | Decisions suitability |
| --- | --- |
| Read uploaded insurance PDFs, including scanned pages | Needs an additional text/rendering step; no direct PDF input |
| Extract arbitrary policy numbers, names, dates, addresses, VINs and monetary values | Cannot generate these values as extracted fields |
| Return variable-length vehicles, drivers, coverages and additional interests | Cannot generate the required nested objects and lists |
| Return evidence and targeted corrections for deterministic validation | Cannot generate the required extraction/verification payloads |
| Classify a document or product from a known taxonomy | Potential narrow use, subject to evaluation |

The neutral provider boundary requires a `response_schema` and JSON text result
([provider.py](../modules/extraction/provider.py), lines 78–108). At the reviewed repository base, production
composition selected `GeminiTransport`
([entry.py](../modules/extraction/entry.py), lines 9–35). Actual extraction schemas
contain arbitrary strings and nested collections
([schemas.py](../modules/extraction/schemas.py) and
[Commercial Auto schema](../modules/extraction/products/commercial_auto/schema.py)).
A fixed-choice answer is not a substitute for those generated values. Selecting
among candidates would first require another extractor to discover the
candidates, so it would not replace the extraction pipeline.

Any future provider change must preserve user-selected routing, product schemas,
PDF sandbox limits, evidence and normalization, deterministic PASS/REVIEW/BLOCK
review authority, at most one targeted verifier pass, accounting and budget
controls, cleanup, cache isolation, and canonical persistence behavior. See
[the current extraction contract](EXTRACTION.md). Model probability must not
become save/review authority.

## Cost, latency and accuracy evidence

The provider-free readiness command completed successfully with live execution
explicitly disabled. It found **0 sanitized fixtures**, against 40 required for
release; the private corpus was deliberately not configured for this check.
The committed [manifest](../tests/accuracy_manifest.json) has an empty fixture
list. Exit status 0 confirms readiness reporting ran, not that extraction passed.

The [historical baseline](../tests/accuracy_baseline.json) records five cases:

| Metric | Historical result |
| --- | --- |
| Documents passed | 4/5 |
| Fields correct | 136/140 (97.14%) |
| Critical scalar fields correct | 48/49 (97.96%) |
| Critical errors | 1 |
| Coverage precision / recall | 90% / 100% |
| Estimated provider cost | $0.014114 total; approximately $0.002823 per case |
| p95 extraction duration | 17.304 seconds |

These are historical aggregate results, not fresh measurements. The baseline
uses an older contract and a different cohort fingerprint; the current readiness
report flags semantic and cache identity changes. No present-day cost, latency,
or accuracy parity can be inferred. During that initial assessment, no live benchmark or closure suite was run;
the later authorized implementation and benchmark are reported separately above.

## Alternative identified in the initial assessment

For OpenAI-based extraction, the relevant candidate is **Responses with PDF input
and Structured Outputs**, implemented through the existing provider boundary.
Vision-capable Responses models consume extracted PDF text and page images.
[Source: file inputs](https://developers.openai.com/api/docs/guides/file-inputs).

The schema adapter would need to preserve null semantics while translating the
current uppercase types and `nullable` fields to the supported strict JSON Schema
subset. Structured Outputs requires required properties and closed objects;
schema conformance still does not guarantee factual accuracy.
[Source: Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs).

A separate comparison would need an approved fixed cohort, fresh Gemini and
candidate runs on identical cases, critical-field and collection-content checks,
coverage precision/recall, failure/retry behavior, and total cost and end-to-end
latency including routing and verification. An absolute target for “near instant”
would also need to be defined. The old baseline's 17.304 seconds is not a current
service-level target. Decisions may later be evaluated for classification alone
if it measurably improves the existing deterministic-first routing path.
