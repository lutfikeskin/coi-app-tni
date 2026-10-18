# Gemini caching and PDF transport evaluation

The recommendation is to retain `EXTRACTION_GEMINI_CACHE_MODE=off` as the default: legacy Files API delivery, Google's automatic caching, and the existing application result cache. The opt-in `implicit` path inlines PDFs up to 10 MiB while preserving document-first ordering, removing upload/delete round trips. Larger PDFs use the Files API. The inline path is faster in this cohort, but the strict requirement of no quality or cost regression was not established, so it is not recommended for rollout by default.

## Measured result

The same 25 private PDFs (82 pages) were run twice per variant, with alternating paired order: 50 legacy and 50 optimized pipeline runs. Application result caching was bypassed with `force_refresh=True`. No tests were running during the final latency measurement. Gemini 3.1 Flash-Lite, minimal thinking, temperature zero, and the same schemas/prompts/validators/one-verifier limit were used in both variants. Frozen measurement source cache version: `v_auto_86322d56`. Defaults and the separately verified non-extractable result-cache fix were adjusted after this measurement; the historical comparison is not relabeled as a run of later source.

| Metric | Legacy Files API | Opt-in inline path |
| --- | ---: | ---: |
| Successful pipeline runs | 50/50 | 50/50 |
| Median latency | 8.050s | 4.796s |
| p95 latency | 17.621s | 10.935s |
| Estimated total cost | $0.1331123 | $0.1341724 |
| Same reported tokens priced without cache discounts | $0.1505340 | $0.1500525 |
| Cached input share | 29.56% | 26.93% |
| Provider call failures | 0 | 0 |

Median latency improved by 40.41%; estimated cost changed by 0.80% (negative means cheaper). Both first and repeat labels are paired pass labels: vendor cache warmth is unknown and the legacy baseline still receives Google's automatic caching.

45/50 paired structured outputs matched after excluding operational IDs/timestamps and verifier usage metrics; 5 PDFs had structured differences. The original unfiltered comparison recorded 43/50 equal pairs and 23 critical-field difference paths (including null-versus-absent fields). There were 0 system-review disagreements. Review counts were `{'PASS': 36, 'BLOCK': 6, 'REVIEW': 8}` for legacy and `{'PASS': 36, 'BLOCK': 6, 'REVIEW': 8}` for optimized.

Source review found one inline first-pass omission of a visible radius-of-operation value (case-008); its inline repeat matched both legacy passes. Conversely, the legacy repeat omitted a visible deductible in case-017 while both inline passes retained it. Case-013 included baseline instability and equivalent currency/deductible formatting, plus unsupported certificate-holder structure. Case-023 differed by a null optional field. Case-024 contains separate UM and UIM rows: the inline UM combined-limit representation is plausible, while zero-deductible normalization and ontology choice remain ambiguous without a reviewed golden. Most other differences were null-versus-absent fields, casing, or operational usage. Legacy first/repeat outputs varied on cases 013/017/023; inline varied on 008/024. These observations do not establish a repeatable transport-caused regression, but zero regression cannot be claimed. Redacted source notes are retained separately from raw outputs.

The separate 100 application result-cache probes all completed; 92 made zero provider calls and cost $0. Eight probes reclassified two non-extractable PDFs, costing $0.0068156 in total. Median probe latency was 127.0ms. The 24-hour result cache predates this change; the probes exposed an early-return gap for valid non-extractable classifications. That gap is addressed and verified separately, preserving the same blocked result, force-refresh bypass, model/selection scoping, and no caching of transient errors.

## Rejected prefix caching

Putting reusable instructions before the PDF would help cross-document prefix reuse. A two-PDF trial and source check found a concrete, repeated regression: combined UM/UIM wording became UIM-only, contrary to the extraction contract. There were also vehicle-description and driver-exclusion differences. Restoring document-first ordering made all four sensitive-case trial pairs match exactly. The larger cohort subsequently showed the single-pass omission described above, so the final default retains legacy delivery.

The local-only `prefix` and `explicit` modes preserve the rejected experiments for evaluation. Production startup rejects them. The explicit experiment caches only opted-in static taxonomy/rules/ontology prompts, never customer PDFs or targeted-verification prompts. Its metadata is bounded to 16 process-local entries keyed by credential/model/system/prompt digests, with a 60-second TTL, minimum-token gating, budget reservation, and one stale-cache fallback.

The static-prompt cache/schema feasibility probe succeeded on Gemini 3.1 Flash-Lite (1,855 cached tokens). The classification prompt was below the minimum and was skipped. The explicit two-PDF trial estimated $0.0105994 versus $0.0107766 for legacy across four runs each. That includes standard-input creation plus full TTL storage as a conservative upper bound; direct Gemini Developer API documentation does not explicitly establish a separate creation charge. A small cost difference does not justify the observed source-fact regression.

## Verification and limits

- Performance verdict: **VERIFIED** for this cohort and environment.
- Paired output preservation verdict: **NOT VERIFIED** for these 50 pairs.
- Observed cost verdict: **NOT VERIFIED: higher observed cost; vendor cache warmth differs**. The normalized line removes vendor cache discounts; no cache creation/storage fee is introduced by legacy or inline document-first modes.
- Universal accuracy verdict: **INCONCLUSIVE**. There are zero reviewed goldens. Matching the existing extractor is not proof that either output is correct. The set includes related policy documents and is not 25 verified independent policies.
- Cost is an estimate from reported tokens and published Standard pricing. Both candidate and thinking tokens are counted. A successful Gemini response without metrics remains durably visible as `usage_unavailable` and retains a conservative reservation estimate. Cache creation is remembered locally only after accounting succeeds.
- The frozen accuracy baseline and manifest remain unchanged. Customer PDFs and full outputs remain outside Git. Original Luna/Gemini comparison artifacts remain unchanged. No deployment or commit was performed.

Private evidence is in `/Users/lutfikeskin/Documents/coi-model-comparison-25/gemini-cache-optimization`: the complete JSON/checkpoints, private usage SQLite database, per-run metrics CSV, validation summary, mobile report preview, and redacted source quality notes. Rejected and smoke trials are retained in sibling folders.

To reproduce an authorized run with suitable credentials and private fixtures:

```bash
python scripts/run_gemini_cache_evaluation.py \
  --env-file /absolute/path/to/.env \
  --corpus /absolute/path/to/coi-model-comparison-25 \
  --output /absolute/path/to/new-private-output \
  --optimized-mode implicit --probe-local-cache --budget-usd 2.5
```

Reports refuse resume when the cohort, model settings, or source cache version differs. Output directories are owner-only. The CLI reads only the Gemini key from the env file and does not load production database settings.

Official references: [Gemini caching](https://ai.google.dev/gemini-api/docs/generate-content/caching), [pricing](https://ai.google.dev/gemini-api/docs/pricing), [PDF understanding and ordering guidance](https://ai.google.dev/gemini-api/docs/document-processing), [file input methods](https://ai.google.dev/gemini-api/docs/file-input-methods), [Firebase cache billing caveat](https://firebase.google.com/docs/ai-logic/context-caching).

## Result-cache follow-up

After the frozen 100-run measurement, valid non-extractable classifications are also saved under the existing source/model/selection-scoped result-cache key and TTL. Cache hits preserve the same blocked payload and skip provider upload, classification, extraction, product validation, and verifier mutation. Force refresh still bypasses the cache; transient/provider/parse failures remain uncached.

The two private PDFs that exposed this gap were checked in both legacy and inline modes: four fresh classifications followed by eight repeat uploads. All eight repeats preserved the blocked result, made zero provider calls, and cost $0, with median latency **129.0ms**. Fresh setup calls cost an estimated $0.0043654. Follow-up source cache version: `v_auto_3685edfe`. Evidence is in sibling private folder `gemini-result-cache-followup`; it is separate from the original performance comparison.

Cache accounting was also hardened after the measurement: once the provider confirms cache creation, malformed metadata cannot release its reservation as a failed call. Safe token/TTL fallbacks are settled, and accounting failures retain the conservative reservation, propagate, and emit sanitized telemetry.

## Final project checks

The final worktree passed **2,529 tests, with 35 skipped**, including the browser suite, in 215.57 seconds. Live-provider accuracy tests were disabled for this closure run; unit tests ran before browser tests to avoid the repository's existing Playwright/asyncio ordering issue. Ruff lint and format checks pass for all 52 changed Python files, and `git diff --check` is clean. The 25 original source hashes, cohort inputs, frozen accuracy baseline, and manifest remain unchanged. The final default is legacy Gemini delivery (`off`); the primary checkout is clean. No commit or deployment was performed.

The phone report was verified at a 390px viewport with no horizontal overflow. Its aggregate-only preview is saved alongside the private evidence.
