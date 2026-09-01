# Critic — M12 bounded ONE_SHOT continuation

Node: `acf9cdea-critic`
Branch: `pipeline-migration-m12-extraction-strategy`
Verdict: **APPROVE**

## Scope of approval

Approve the bounded provider-free contract only:

- `ONE_SHOT` is the sole selected strategy.
- `TARGETED` remains reserved and cannot reach provider behavior.
- No M12 mapping pass or extra provider call is active.
- The existing M11 verifier remains a separate maximum-one-pass path.
- The M11 measurable-value gate remains **DEFERRED**, not PASS.

This is **not** approval of the M11 or M12 empirical exit gates and must not be promoted as completed TARGETED capability.

## Correction closure

| Prior finding | Final-tree evidence |
| --- | --- |
| Stale derived cache evidence | Independent final-tree probe matches the refreshed record: semantic `a73b6bd90a2505d8`, assembly `535a2b92`, cache `v_auto_84896740`. |
| CI froze the current five-fixture/zero-eligible observation | `tests/test_m11_eligibility_cohort.py` is absent; no equivalent cohort-count, corpus-id, or zero-eligibility invariant is tracked in tests. The observation remains in artifacts only. |
| Duplicate adjacent ONE_SHOT enforcement | The pipeline selects once and immediately calls `bounded_strategy_metadata()`. That function owns the sole production fail-closed check before event/provider behavior. |
| Arbitrary metadata strings weakened the privacy boundary | Strategy reason and document-kind values are checked against static allowlists; rejected values are not echoed by exceptions. Runtime coverage proves rejection before provider upload/generation and before `extraction_started`. |

## Architecture review

The implementation stays within the intended small runtime:

- strategy selection and preflight are deterministic and provider-free;
- no Gemini SDK type leaks into the strategy module;
- no second selector, mapping implementation, repeated verification loop, OCR system, document graph, schema migration, or eligibility widening was added;
- strategy source changes rotate the derived cache identity while leaving the semantic extraction fingerprint unchanged;
- current cohort absence is evidence, not product behavior.

No further wrapper or abstraction is justified for the bounded result.

## Independent verification

Focused suite:

```text
../coi-app-tni/.venv/bin/python -m pytest -q \
  tests/test_extraction_strategy.py \
  tests/test_cache_version.py \
  tests/test_extraction_validation_pipeline.py \
  tests/test_pipeline_parse_error.py \
  tests/test_targeted_verification.py \
  tests/test_architecture_boundaries.py \
  tests/test_extraction_runs.py \
  tests/test_document_routing.py
```

Result: **94 passed in 14.72s**.

Identity probe:

```text
semantic a73b6bd90a2505d8
assembly 535a2b92
cache v_auto_84896740
```

`git diff --check`: clean.

Project closure suite:

```text
../coi-app-tni/.venv/bin/python -m pytest tests/ -q --ignore=tests/test_accuracy.py
```

Result: **1343 passed, 24 skipped, 19 failed in 123.18s**. The failures are out-of-scope UI/CSP and documentation-contract failures; none exercise the M12 strategy, cache, pipeline, extraction-run, routing, or M11 verifier changes. The full suite is not green and must not be reported as green.

## Remaining boundary

Do not activate TARGETED mapping, widen verifier eligibility, claim measurable value, or close M11/M12 empirical exit gates until an eligible cohort and authorized live measurement exist.
