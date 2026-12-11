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

    python -m pip install "policyextract-1.0.0-py3-none-any.whl[gemini]"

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

## Budgets and provider limits

The provider enforces the budget and its own request limits; the extractor's
`usage_meter` only prices tokens for the result's cost fields. Give both the same
meter:

    from policyextract import Extractor, InMemoryBudgetMeter
    from policyextract.providers.gemini import GeminiProvider
    meter = InMemoryBudgetMeter(daily_limit_usd=5.0, cost_per_call_usd=0.05)
    provider = GeminiProvider(api_key=KEY, usage_meter=meter, request_timeout_seconds=60)
    extractor = Extractor(provider, usage_meter=meter)

`ExtractorConfig` sets what the extractor applies (page cap, file-size cap, PDF
reader limits). Its `request_timeout_seconds` and `max_output_tokens` are only the
defaults of the `GeminiProvider` arguments of the same name; set them on the
provider.

## Pin a version

Pin the exact version, never a range: a new version can change prompts, schemas
and the contract fingerprint, and so the results. `CHANGELOG.md`, in the source
distribution, lists what each version changed and its contract fingerprint.

Releases are published by CI when the maintainer pushes a tag named
`policyextract-v<version>`: the release workflow checks that the tag names the
library's version, builds the wheel and sdist, checks them in a clean
environment and attaches them to a GitHub release of that tag, with their
SHA-256 sums in the release notes and in `SHA256SUMS.txt`. Nothing is published
without such a tag. Download the wheel of the
release you want (for example with `gh release download policyextract-v1.0.0
--repo <owner>/<repo> --pattern "*.whl"`), check its SHA-256 (`python -m pip hash
<wheel>`) against the release notes, keep it where your build can reach it, and
pin it by file name in your requirements:

    policyextract[gemini] @ https://<your-artifact-host>/policyextract-1.0.0-py3-none-any.whl

Do not add `--hash` to that one line: a single hash puts pip in hash-checking
mode for the whole install, which then refuses every dependency that is not also
pinned with `==` and hashed. To check hashes on install, lock the whole
environment with hashes (`uv pip compile --generate-hashes` or `pip-compile
--generate-hashes`, with the line above in the input file).

The wheel declares only lower bounds for its dependencies (`pypdf`, `filelock`,
and `google-genai` with the `gemini` extra), so your project resolves their
versions: lock them in your project too. The library's CI checks the versions
locked in its repository and, in a second job, the newest versions those bounds
allow.

`policyextract.__version__` and `result.contract` tell you at run time which
version produced a result.

## What the library does and does not do

- The library's own code reads no environment variables. Keys, limits and
  switches are arguments (`GeminiProvider(api_key=...)`, `ExtractorConfig`). The
  `google-genai` SDK inside `GeminiProvider` reads its own: for example
  `GOOGLE_GENAI_USE_VERTEXAI=true` sends the requests to Vertex AI instead of the
  Gemini API, and proxy settings apply.
- It opens no network connection itself. The document goes only to the provider
  object you pass in (with `GeminiProvider`, to the endpoint its SDK is set up for).
- It writes nothing to disk except through a cache you pass (`FileResultCache`)
  and one temporary file: `GeminiProvider` writes the PDF to the system temp
  folder for its upload and deletes it afterwards.
- PDFs are read in a child process with a page cap and a wall-clock deadline. On
  Linux the reader also has a memory cap, and on Linux and macOS a CPU limit; on
  Windows the deadline is the only bound.
- It opens no database and imports no web framework or task queue. Usage, budgets,
  run records and caching go through hooks you may implement (`UsageMeter`,
  `RunObserver`, `ResultCache`).
- It configures no logging and attaches no handler. Its lines go to the standard
  `policyextract` logger, and structured events pass through the library's
  redaction first. In a program that configures no logging, Python prints the
  library's warnings and errors (a response that does not parse, a refused PDF, a
  budget refusal) to stderr; configure the `policyextract` logger to route or
  silence them. The library does not log document text, policy numbers, VINs,
  names or addresses: `tests/library/test_data_handling.py` runs the shipped
  fixtures with sentinel values and finds none of them in any log record or
  observer event. The same tests run each fixture with network connections
  refused, and check that a run without a cache leaves no file in the working,
  home or temporary directory.
