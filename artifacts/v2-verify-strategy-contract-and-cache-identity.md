# Worker — V2 verify strategy contract and cache identity

Node: `v2-verify-strategy-contr`
Thread: `thr_h4igf55au2`
Branch: `pipeline-migration-m12-extraction-strategy`
Base: `b198aa30df0c23bd974d3b91bc6df06ef7c5a274` (M11)

## Outcome

The provider-free `ONE_SHOT` strategy contract remains active. `TARGETED` is reserved, no M12 mapping pass exists, and the M11 one-pass verifier remains separate and unchanged.

## Contract checks

| Check | Result |
| --- | --- |
| Explicit types `ONE_SHOT` / `TARGETED` | Pass |
| Every current route defaults to `ONE_SHOT` | Pass |
| `TARGETED` is reserved and never selected | Pass |
| Selection ignores product, document type, and model confidence | Pass |
| Mapping pass flags stay `false` / `0` | Pass |
| No M12 mapping provider call on the default path | Pass |
| Strategy module has no provider / Gemini SDK imports | Pass |
| Gemini SDK remains confined to the adapter | Pass |
| Bounded metadata keys only; page text not persisted | Pass |
| Strategy reason/document-kind strings are statically allowlisted | Pass |
| Pipeline reaches the bounded metadata guard before provider/event behavior | Pass |
| M11 verifier remains max one batched call | Pass |

## Semantic contract vs derived cache identity

The semantic extraction fingerprint is intentionally separate from the derived cache identity. Values below were recomputed after the final correction code edits using the existing imports from `tests/test_cache_version.py`:

```python
from core.extraction_contract import extraction_contract_fingerprint
from modules.extraction.cache_version import _assembly_content_hash, CACHE_VERSION
```

| Identity | Final value | Meaning |
| --- | --- | --- |
| `extraction_contract_fingerprint()` | `a73b6bd90a2505d8` | Semantic extraction contract; unchanged |
| Assembly content hash | `535a2b92` | Derived hash of cache-sensitive assembly inputs |
| `CACHE_VERSION` | `v_auto_84896740` | Derived cache key incorporating the assembly identity |

The assembly hash includes `modules/extraction/strategy.py`; therefore bounded strategy contract changes rotate derived cache identity without changing the semantic contract fingerprint.

## Critic correction closure

| Finding | Closure |
| --- | --- |
| 1. Stale cache-identity evidence | Recomputed after all final code edits and recorded the final semantic, assembly, and cache values above. |
| 2. Temporary M11 cohort absence frozen in CI | Removed `tests/test_m11_eligibility_cohort.py`. Current cohort observations remain in the M11 evidence artifact only. |
| 3. Duplicate adjacent enforcement | Removed the pipeline wrapper/import. `bounded_strategy_metadata()` is the sole production enforcement boundary and is reached immediately after selector output, before strategy telemetry or provider behavior. |
| 4. Arbitrary metadata strings | Added explicit static allowlists for the generated reason code and `DocumentKindHint` values; PII-like direct values are rejected by strategy contract tests. |

## Verification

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

Result after correction: **94 passed in 21.57s**.

`git diff --check`: passed.

## Not done (later DAG nodes)

- M11 measurable-value activation; the evidence gate remains `DEFERRED`.
- TARGETED mapping pass / extra provider call.
- Live provider evaluation or private corpus access.
