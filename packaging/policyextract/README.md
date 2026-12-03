# policyextract

The company's insurance document extraction library. It reads a PDF of an
insurance document (a declarations page, a certificate of insurance, an
endorsement), asks the configured AI provider for structured data, checks the
answer with deterministic rules and returns a typed result with a `PASS`,
`REVIEW` or `BLOCK` disposition, the findings behind it, token usage and the
exact contract identity.

It is an internal library, not a product. The license is a placeholder; see
`LICENSE`.

## Install

Python 3.11 or newer. Install a wheel into your project's virtual environment:

    python -m pip install "policyextract-0.1.0-py3-none-any.whl[gemini]"

The `gemini` extra installs `google-genai`, which the Gemini provider needs. Without
it the library still imports and the testing helpers below still run.

## See it work, without a key

    python -c "from policyextract.testing import demo_extraction; print(demo_extraction())"

prints

    disposition=PASS product=commercial_auto document_type=declarations_page coverages=3 provider_calls=1

The demo runs a synthetic Commercial Auto declarations page through the real
pipeline with a recorded provider response. It needs no API key, opens no
network connection and writes nothing to disk.

## Extract a real PDF

With a Gemini API key, in three lines:

    from policyextract import Extractor
    from policyextract.providers.gemini import GeminiProvider
    result = Extractor(GeminiProvider(api_key=KEY)).extract(open("dec.pdf", "rb").read(), product="commercial_auto")

`result.disposition` is `PASS`, `REVIEW` or `BLOCK`; `result.findings` says why;
`result.payload` is the extracted data; `result.to_dict()` is the JSON form, whose
shape `policyextract.result_json_schema()` describes. Leave out `product` to let
the classifier choose it. A failed extraction raises a subclass of
`policyextract.ExtractionError`.

For your own tests, `policyextract.testing` ships `ReplayProvider` (replays
recorded responses with no network), `build_text_pdf` (a one-page PDF with known
text) and three synthetic fixtures.

## Pin a version

Pin the exact version, never a range: a new version can change prompts, schemas
and the contract fingerprint, and so the results.

Wheels are built in CI by `scripts/build_library.py` and attached to a GitHub
release tagged `policyextract-v<version>`. Download the wheel of the release you
want (for example with `gh release download policyextract-v0.1.0 --repo
<owner>/<repo> --pattern "*.whl"`), keep it where your build can reach it, and
pin it by file name and hash in your requirements:

    policyextract[gemini] @ https://<your-artifact-host>/policyextract-0.1.0-py3-none-any.whl --hash=sha256:<hash of that wheel>

`policyextract.__version__` and `result.contract` tell you at run time which
version produced a result.

## What the library never does

- It never reads environment variables. Keys, limits and switches are arguments
  (`GeminiProvider(api_key=...)`, `ExtractorConfig`).
- It opens no network connection itself. The document goes only to the provider
  object you pass in.
- It writes nothing to disk unless you pass a cache (`FileResultCache`). PDFs are
  read in a child process with a page cap, a deadline and a memory cap.
- It opens no database and imports no web framework or task queue. Usage, budgets,
  run records and caching go through hooks you may implement (`UsageMeter`,
  `RunObserver`, `ResultCache`).
- It configures no logging. Its lines go to the standard `policyextract` logger,
  and structured events pass through the library's redaction first. It is written
  not to log document text, policy numbers, VINs, names or addresses; tests that
  prove this with sentinel values come in a later version.
