# Worker — Implement provider-free ONE_SHOT strategy contract

Node: `implement-provider-free-`
Thread: `thr_5pdeqya7wj`
Branch: `pipeline-migration-m12-extraction-strategy`

## Outcome

Added an explicit, provider-free extraction strategy contract. Current pipeline behavior remains `ONE_SHOT`. `TARGETED` exists as a reserved type and is never selected. No mapping pass and no additional provider call were added.

## Code

- `modules/extraction/strategy.py`: `ExtractionStrategy.ONE_SHOT` / `TARGETED`, minimal preflight signals from existing `PdfProcessor` utilities, deterministic `select_extraction_strategy()` always returning `ONE_SHOT`, bounded metadata helpers.
- `modules/extraction/pipeline.py`: collect signals after PDF page-count, persist strategy on usage, run step, start event, and `quality_flags`.
- `modules/extraction/extraction_outcomes.py`: include strategy codes on completion events.
- `core/application/extraction_runs.py`: allowlisted strategy keys on pipeline-step metadata.
- `modules/extraction/cache_version.py`: include `strategy.py` in the assembly hash.

## Preflight signals used

Only existing light signals: file magic/validity, `len(file_bytes)`, `get_page_count()`, sampled native-text availability via `extract_text` on at most three pages, optional `native` / `scanned` / `mixed` / `unknown` hint. Page text is not persisted.

## Authority

Strategy selection ignores user product, resolved product, document type, and model confidence. Mapping pass flags stay `false` / `0`.

## Verification run in this node

```text
.venv python -m pytest
  tests/test_extraction_strategy.py
  tests/test_cache_version.py
  tests/test_extraction_validation_pipeline.py
  tests/test_pipeline_parse_error.py
  tests/test_targeted_verification.py
  tests/test_architecture_boundaries.py
  tests/test_extraction_runs.py
  tests/test_document_routing.py
```

Result: 86 passed before the cache-version split was restored; re-run cache-version + strategy after the split.

Semantic fingerprint unchanged: `a73b6bd90a2505d8`.

Derived cache identity after this node: `v_auto_8b747e88` (assembly hash `f8348c34`). Node 2 should record this rotation separately from the semantic contract.

## Not done (later DAG nodes)

- Live cache-identity compatibility suite beyond the fingerprint assertion.
- M11 measurable-value evidence gate.
- TARGETED mapping pass / extra provider call.
