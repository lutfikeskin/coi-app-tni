# Worker — enforce deferred M12 strategy boundary

Node: `acf9cdea-worker`
Branch: `pipeline-migration-m12-extraction-strategy`

## Outcome

M12 remains provider-free and `ONE_SHOT`-only while the M11 measurable-value gate is `DEFERRED`. `TARGETED` remains a reserved enum value; the mapping pass is not implemented or activated.

## Critic correction closure

| Finding | Closure evidence |
| --- | --- |
| 1. Stale cache-identity evidence | Recomputed after all final code edits and recorded in `artifacts/v2-verify-strategy-contract-and-cache-identity.md`: semantic `a73b6bd90a2505d8`, assembly `535a2b92`, cache `v_auto_84896740`. |
| 2. Temporary cohort absence frozen in CI | Removed `tests/test_m11_eligibility_cohort.py`; the current cohort observation remains in the M11 evidence artifacts only. No fixture count, corpus ID, or zero-eligible assertion remains in CI. |
| 3. Duplicate adjacent enforcement | Removed the pipeline wrapper/import. `bounded_strategy_metadata()` is the sole production enforcement boundary after selector output and before strategy telemetry/provider behavior. The pipeline rejection test covers runtime reachability. |
| 4. Arbitrary metadata strings | Added explicit static allowlists for `DEFAULT_ONE_SHOT` and the four `DocumentKindHint` values. PII-like direct values are rejected by strategy contract tests. |

## Corrections implemented

- `modules/extraction/strategy.py` keeps one fail-closed enforcement call inside `bounded_strategy_metadata()` and rejects arbitrary reason/document-kind strings without including their values in error messages.
- `modules/extraction/pipeline.py` no longer wraps the selector with a second enforcement call or imports the guard directly.
- `tests/test_extraction_strategy.py` covers reserved `TARGETED`, mapping activation flags, runtime rejection before provider/event behavior, and PII-like metadata rejection.
- Deleted the temporary `tests/test_m11_eligibility_cohort.py` fixture-state test.

The existing M11 targeted verifier remains separate and unchanged; the M12 guard applies only to the deferred mapping strategy.

## Final identity separation

Values were recomputed after the final code edits using the existing imports from `tests/test_cache_version.py`:

```python
from core.extraction_contract import extraction_contract_fingerprint
from modules.extraction.cache_version import _assembly_content_hash, CACHE_VERSION
```

| Identity | Final value | Meaning |
| --- | --- | --- |
| Semantic extraction fingerprint | `a73b6bd90a2505d8` | Semantic extraction contract; unchanged |
| Assembly content hash | `535a2b92` | Derived cache-sensitive assembly identity |
| `CACHE_VERSION` | `v_auto_84896740` | Derived cache key |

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

Result: `94 passed in 15.66s`

`git diff --check`: passed.

## Deferred / not performed

No provider call, private payload access, M11 allowlist widening, schema change, OCR, or TARGETED activation was performed. The node is not marked Done and Critic was not started.
