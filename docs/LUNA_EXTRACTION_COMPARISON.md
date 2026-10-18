# Luna extraction comparison

Completed 2026-10-07 on `codex/decisions-extraction-evaluation`, based on remote `main` commit `03563eeba873e130061bfbd7aae13c28bb8b8a9f`.

GPT-6 Luna replaces Gemini as the default extraction provider in this worktree. Classification, extraction and the single optional targeted verifier share the selected configuration. Product prompts/schemas, deterministic validation, canonicalization and the in-app agent remain governed by the existing application boundaries. The Gemini adapter is available for explicit baseline selection.

## Measured result

All 50 fresh pipeline runs completed and produced outputs, with zero failed provider calls or charged-response errors. Completion and deterministic review are separate from factual accuracy.

| Model | Runs | Median end-to-end | p95 end-to-end | Total estimated USD |
| --- | ---: | ---: | ---: | ---: |
| Gemini 3.1 Flash-Lite | 25 | 8.41s | 11.29s | $0.075280 |
| GPT-6 Luna | 25 | 9.47s | 16.07s | $0.017604 |

Luna cost 76.6% less; its median latency changed by +12.6% versus Gemini. These are one paired run per document, not a stable service-level guarantee. Near-instant processing and universal non-regression are not established.

System review counts: Gemini `{"BLOCK": 3, "PASS": 18, "REVIEW": 4}`; Luna `{"BLOCK": 3, "PASS": 18, "REVIEW": 4}`. PASS means the deterministic checks found no registered issue; it does not establish source accuracy.

## Review workspace and inputs

Open [the private local viewer](http://127.0.0.1:8766). It shows every source page, both full structured pipeline outputs, cost, end-to-end speed, tokens, retries, system review, field differences and personal review notes. The viewer supports the app's narrow panel, phone widths and a desktop comparison layout. Notes stay in local browser storage and can be exported.

The private folder is `/Users/lutfikeskin/Documents/coi-model-comparison-25`. Its `inputs/` holds 25 byte-distinct original PDFs (82 pages; 20 native, 1 mixed, 4 scanned), selected for diversity within the application's 10-page cap. Source files and hashes are preserved. The set spans 8 carrier buckets and 7 document categories. It contains one three-document related-policy cluster, 18 known policy-number groups and 5 unresolved documents, so it must not be described as 25 verified independent policies.

`comparison/comparison.json` contains all outputs and call-level accounting. `comparison/outputs/gemini/` and `comparison/outputs/luna/` contain one structured JSON file per PDF. `comparison/results.csv` contains per-run metrics. PDFs, outputs, SQLite diagnostics and previews remain outside Git. Original corpus consent flags are preserved; this run's separate authorization records the user's explicit instruction for these two providers and this comparison.

There are zero reviewed goldens. Existing model outputs are unreviewed references. Critical policy fields, VINs, drivers, limits, deductibles, additional interests, omissions and invented facts require source-based adjudication before claiming an accuracy winner. The frozen repository accuracy manifest has zero available sanitized fixtures; the provider-free readiness check reports semantic/cache changes and no comparable fresh accuracy metrics. The historical five-case baseline is preserved.

## Frozen setup

Gemini: `gemini-3.1-flash-lite`, minimal thinking. Luna: `gpt-6-luna`, reasoning `none`, low text verbosity, PDF detail `auto` (high-detail PDF input for this model), Responses strict Structured Outputs, inline PDF bytes, `store=false`, Standard service tier. Both retain the existing 32,768 output-token cap, budget accounting, bounded retries, one-shot extraction and at most one targeted verifier pass.

A preliminary single-document trial reduced Luna from 15.4s/$0.001607 at low reasoning to 9.6s/$0.001179 at none. Canonical fields and collection counts matched; classification signals and equivalent summary formatting varied. This trial informed setup, not an accuracy conclusion. Trial results remain in separate private folders and are excluded from the table above.

The first 25-document attempt exposed three rejected Luna verifier requests: OpenAI strict Structured Outputs requires a root object, while the existing verifier contract returns an array. The adapter now wraps that array under `results` for the API and unwraps it before returning to the application. Both scalar and coverage-group verifier schemas passed synthetic live API checks. The first attempt is preserved in `comparison-initial-verifier-errors/`; the table above comes from a complete rerun of both models using the fixed adapter. Repeated inputs may receive provider prompt-cache benefits, so these figures are observed warm/cold mixtures rather than a cold-cache benchmark.

Both candidates use the real composition root, identical PDF bytes and automatic routing inputs. Local extraction caches are bypassed. Provider order alternates by document. Every result is checkpointed; accounting includes classifier, extraction and verifier calls. Provider prompt-cache discounts are included when reported. End-to-end latency includes preflight, routing, validation, cleanup and persistence. The local closure suite ran concurrently during the first part of the benchmark; local contention, schema cold-start and network variation can affect individual samples. These timings are exploratory, not an isolated service benchmark.

Cache sensitivity: repricing the same measured tokens at uncached input rates gives Gemini $0.075621 and Luna $0.053135. Reported cached-input tokens were 1,516 and 394,796, respectively. This is a pricing calculation, not a separate cold-cache execution or latency result.

Contract: `2026.10.07.1`. Configuration fingerprints: `{"gemini": "8b398e819334d1d7", "luna": "30111fe92c4d7d42"}`. Extraction cache/source version: `v_auto_ab3f5c2f`. All reported token totals reconcile, and Luna inputs remain below the short-context pricing threshold. Costs use API-reported tokens and published Standard rates, not invoices: [Luna model/pricing](https://developers.openai.com/api/docs/models/gpt-6-luna), [Gemini pricing](https://ai.google.dev/gemini-api/docs/pricing). Implementation references: [PDF input](https://developers.openai.com/api/docs/guides/file-inputs), [Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs), [latency](https://developers.openai.com/api/docs/guides/latency-optimization).

## Verification and operation

Full closure coverage: **2487 passed, 35 skipped, 18447 warnings in 217.11s (0:03:37)**. Unit tests ran before browser tests because the repository's default mixed ordering leaves synchronous Playwright's event loop active for later `asyncio.run()` tests. Focused provider, configuration, routing, targeted-verifier, accounting, cache, startup and legacy Gemini tests pass. Ruff lint/format checks pass for all changed Python files; JavaScript syntax and desktop/phone/narrow-panel browser checks pass. Temporary browser QA notes were removed.

Restart the local viewer from this worktree:

```bash
.venv/bin/python scripts/run_model_comparison.py serve --output /Users/lutfikeskin/Documents/coi-model-comparison-25/comparison
```

Use `EXTRACTION_PROVIDER=openai`, `EXTRACTION_MODEL=gpt-6-luna`, `EXTRACTION_ROUTING_MODEL=gpt-6-luna`, `EXTRACTION_REASONING_EFFORT=none`, `EXTRACTION_PDF_DETAIL=auto` and `OPENAI_API_KEY` on extraction-capable roles. For the Gemini baseline, select `gemini`, set both model variables to `gemini-3.1-flash-lite`, use `minimal`, and provide `GEMINI_API_KEY`. Production startup validates the selected key. Unpriced OpenAI models are rejected before a PDF is sent.

## Per-document results

| Case | Gemini seconds | Luna seconds | Gemini USD | Luna USD | System review Gemini / Luna |
| --- | ---: | ---: | ---: | ---: | --- |
| case-001 | 7.23 | 8.92 | $0.002575 | $0.000770 | PASS / PASS |
| case-002 | 8.62 | 9.38 | $0.003201 | $0.000567 | PASS / PASS |
| case-003 | 10.03 | 16.07 | $0.004076 | $0.001273 | BLOCK / PASS |
| case-004 | 8.31 | 12.98 | $0.003433 | $0.001094 | PASS / BLOCK |
| case-005 | 8.69 | 9.47 | $0.003235 | $0.000567 | PASS / PASS |
| case-006 | 7.70 | 7.23 | $0.002170 | $0.000608 | REVIEW / REVIEW |
| case-007 | 8.52 | 9.69 | $0.002590 | $0.000865 | REVIEW / REVIEW |
| case-008 | 6.86 | 7.33 | $0.001697 | $0.000636 | REVIEW / REVIEW |
| case-009 | 19.53 | 17.88 | $0.005798 | $0.000777 | PASS / PASS |
| case-010 | 8.95 | 11.38 | $0.003961 | $0.000664 | PASS / PASS |
| case-011 | 7.38 | 6.93 | $0.002599 | $0.000538 | REVIEW / REVIEW |
| case-012 | 7.91 | 11.70 | $0.003068 | $0.001003 | PASS / PASS |
| case-013 | 11.29 | 12.73 | $0.003997 | $0.001249 | PASS / PASS |
| case-014 | 5.84 | 3.71 | $0.001331 | $0.000230 | BLOCK / BLOCK |
| case-015 | 7.43 | 5.77 | $0.002096 | $0.000352 | PASS / PASS |
| case-016 | 8.00 | 8.55 | $0.002665 | $0.000422 | PASS / PASS |
| case-017 | 8.84 | 10.12 | $0.003642 | $0.000784 | PASS / PASS |
| case-018 | 9.95 | 10.09 | $0.004326 | $0.000915 | PASS / PASS |
| case-019 | 9.64 | 9.39 | $0.002488 | $0.000579 | PASS / PASS |
| case-020 | 5.02 | 3.45 | $0.001331 | $0.000231 | BLOCK / BLOCK |
| case-021 | 8.62 | 12.69 | $0.002887 | $0.000858 | PASS / PASS |
| case-022 | 7.49 | 4.83 | $0.002355 | $0.000155 | PASS / PASS |
| case-023 | 8.41 | 10.32 | $0.002979 | $0.000797 | PASS / PASS |
| case-024 | 10.13 | 11.80 | $0.004166 | $0.000888 | PASS / PASS |
| case-025 | 7.34 | 8.74 | $0.002615 | $0.000780 | PASS / PASS |
