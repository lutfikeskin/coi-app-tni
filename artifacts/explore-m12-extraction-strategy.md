# Explore — M12 Simple vs Targeted Extraction Strategy

Thread: `thr_ed6cg623wg`
Branch: `pipeline-migration-m12-extraction-strategy`
Base: `b198aa30df0c23bd974d3b91bc6df06ef7c5a274` (approved M11 implementation)
Phase: Explore only. No M12 implementation performed.

## ExecPlan scope

M12 introduces:

1. `ONE_SHOT` and `TARGETED`, with `ONE_SHOT` remaining the default and only minimal preflight signals.
2. A cheap AI mapping pass only for a large/complex cohort where evaluation proves measurable benefit.

Exit gate: TARGETED improves accuracy, cost, or latency for documents routed into it.

## Current implementation

- No extraction-strategy enum or explicit ONE_SHOT/TARGETED routing contract exists.
- The normal pipeline remains a one-shot structured extraction path.
- M11 targeted verification exists, but it is a post-extraction verifier for allowlisted `INVALID_VIN` / `INVALID_NAIC` findings. It is not M12 TARGETED extraction and must not be reused as strategy authority.
- Current cheap deterministic signals already available without new infrastructure:
  - file validity/size limits in upload/preflight;
  - `PdfProcessor.get_page_count()`;
  - basic native text availability via `PdfProcessor.extract_text*`;
  - existing product/document routing and user-selected product pin.
- No generic document graph, OCR subsystem, page-region graph, candidate graph, or evidence graph is needed or permitted.
- `pipeline.py` is assembly-hashed, so an M12 strategy integration will rotate `CACHE_VERSION`; semantic contract constants must remain separately controlled.

## Blocking dependency

M11's code is approved, but its ExecPlan exit gate is not complete:

> Verification demonstrates measurable value on the evaluation corpus.

The committed five-case sanitized cohort has one known critical mismatch (`policy.um_uim_limit`) and does not establish eligible `INVALID_VIN` / `INVALID_NAIC` verifier benefit. Running M12 before completing this evidence gate would stack a new AI pass on top of an unproven verifier and make cost/latency/accuracy attribution ambiguous.

A separate Harness plan (`cae7a0fb`, owned by thread `thr_rgsaveyxew`) implemented an Evaluation Corpus Builder in the original shared checkout. Its six worker nodes are marked done, but the work is uncommitted and has not completed an isolated Critic/Promote cycle. That dirty checkout is intentionally preserved and excluded from this clean M12 worktree.

## Real sequencing constraint

Before an M12 worker may add a mapping pass:

1. Evaluation Corpus V2 / eligible sanitized fixtures must be reviewed and made reproducible.
2. M11 measurable-value gate must run with explicit provider/cost authorization.
3. Results must show whether targeted verification helps eligible documents without regressions.
4. M12 must define its own large/complex cohort and success threshold before adding a mapping call.

## Safe independent work

The strategy contract itself can be designed and tested provider-free before the live evidence gate, provided it is behavior-preserving:

- define `ExtractionStrategy.ONE_SHOT` and `ExtractionStrategy.TARGETED`;
- default every current route to ONE_SHOT;
- define a minimal deterministic preflight signal record without changing provider call count;
- persist/telemeter selected strategy in bounded metadata;
- do not enable TARGETED or add the AI mapping pass until evidence dependency is satisfied.

## Public contracts and authority boundaries

- User-selected product remains strongest routing signal.
- Product type and document type stay separate.
- Strategy selection is deterministic system authority; model confidence must not choose it.
- Gemini SDK types remain inside the M8 adapter.
- Provider calls remain outside open DB transactions.
- M9 validation and M10 disposition remain final deterministic authority.
- M11 remains max one verifier pass; M12 must not create a repeated loop.
- Cache identity changes must be recorded separately from semantic contract changes.

## Tests already relevant

- `tests/test_targeted_verification.py`
- `tests/test_pipeline_parse_error.py`
- `tests/test_document_routing.py`
- `tests/test_cache_version.py`
- `tests/test_extraction_evaluation_script.py`
- `tests/test_accuracy_harness.py`

## Risks

1. **BLOCK:** implementing the mapping call before a frozen large/complex evaluation cohort exists.
2. **BLOCK:** conflating M11 targeted verification with M12 TARGETED extraction strategy.
3. **RISK:** changing cache identity without an explicit compatibility test.
4. **RISK:** adding a model-based classifier for strategy selection, making confidence an authority signal.
5. **RISK:** mixing the uncommitted Evaluation Corpus Builder workspace into M12.
6. **RISK:** adding page graphs/OCR/general document-intelligence infrastructure outside the ExecPlan.

## Explore conclusion

Proceed to Plan with a DAG that separates:

- a provider-free strategy-contract node;
- an explicit M11/corpus evidence gate;
- TARGETED mapping implementation blocked on that gate;
- focused verification, Critic, and Promote.

No Worker subthread should start until the Plan phase creates and approves that DAG. The first Worker node may implement only the provider-free ONE_SHOT-default contract; it must not enable a new provider call.
