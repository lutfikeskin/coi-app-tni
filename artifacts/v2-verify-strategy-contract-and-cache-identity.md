# Worker — V2 verify strategy contract and cache identity

Node: `v2-verify-strategy-contr`
Thread: `thr_h4igf55au2`
Branch: `pipeline-migration-m12-extraction-strategy`
Base: `b198aa30df0c23bd974d3b91bc6df06ef7c5a274` (M11)

## Outcome

The provider-free `ONE_SHOT` strategy contract is verified. Semantic extraction fingerprint is unchanged. Derived cache identity rotated because `strategy.py` is now part of the assembly hash. M11 one-pass verifier behavior is unchanged. No TARGETED mapping pass and no extra provider call.

## Contract checks

| Check | Result |
| --- | --- |
| Explicit types `ONE_SHOT` / `TARGETED` | Pass |
| Every current route defaults to `ONE_SHOT` | Pass |
| `TARGETED` is reserved and never selected | Pass |
| Selection ignores product, document type, and model confidence | Pass |
| Mapping pass flags stay `false` / `0` | Pass |
| No extra provider call on the default path | Pass (`generate_structured` not used for strategy) |
| Strategy module has no provider / Gemini SDK imports | Pass |
| Gemini SDK remains confined to the adapter | Pass |
| Bounded metadata keys only; page text not persisted | Pass |
| Pipeline-step metadata allowlist strips prompt-like keys | Pass |
| M11 verifier remains max one batched call | Pass |

## Semantic contract vs derived cache identity

Recorded separately, as required. Semantic fingerprint is not cache version.

| Identity | M11 baseline (`b198aa3`) | This tree after ONE_SHOT contract |
| --- | --- | --- |
| `extraction_contract_fingerprint()` | `a73b6bd90a2505d8` | `a73b6bd90a2505d8` (unchanged) |
| Assembly content hash | `96487427` | `f8348c34` |
| `CACHE_VERSION` | `v_auto_f54b2ea2` | `v_auto_8b747e88` |

Cause of rotation: `modules/extraction/strategy.py` is listed in `_ASSEMBLY_HASH_FILES`. Prompt/schema/model semantic constants were not changed.

`tests/test_cache_version.py::test_m12_strategy_rotates_only_derived_cache_identity` locks the M11 values as the prior identity (`CACHE_VERSION != v_auto_f54b2ea2`, assembly `!= 96487427`) without pinning the new digest, matching the M8/M9 pattern.

## Verification command

Interpreter: `/Users/lutfikeskin/Documents/GitHub/coi-app-tni/.venv/bin/python` (this worktree has no local `.venv`).

```text
python -m pytest -v --tb=short
  tests/test_extraction_strategy.py
  tests/test_cache_version.py
  tests/test_extraction_validation_pipeline.py
  tests/test_pipeline_parse_error.py
  tests/test_targeted_verification.py
  tests/test_architecture_boundaries.py
  tests/test_extraction_runs.py
  tests/test_document_routing.py
```

Result: **88 passed** in 6.62s.

M11 one-pass cases in `tests/test_targeted_verification.py` still pass, including `test_pipeline_makes_one_batched_call_and_validates_once_after_it`.

## Not done (later DAG nodes)

- M11 measurable-value evidence gate on Evaluation Corpus V2.
- TARGETED mapping pass / extra provider call.
- Live cache compatibility against stored extraction results (local derived identity only).
