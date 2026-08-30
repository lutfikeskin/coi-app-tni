# Plan — M12 Simple vs Targeted Extraction Strategy

Thread: `thr_ed6cg623wg`
Branch: `pipeline-migration-m12-extraction-strategy`
Base: `b198aa3`

## Objective

Introduce an explicit provider-free strategy contract with `ONE_SHOT` as the behavior-preserving default, then block any TARGETED mapping provider call until M11/evaluation evidence proves a bounded large/complex cohort and measurable benefit.

## DAG

```mermaid
flowchart TD
  n1[Implement provider-free ONE_SHOT strategy contract]
  n2[Verify strategy contract and cache identity]
  n3[Complete M11 measurable-value evidence gate]
  n4[Implement evidence-gated TARGETED mapping pass]
  n5[Critique M12 implementation and evidence]
  n6[Promote M12 milestone result]
  n1 --> n2 --> n3 --> n4 --> n5 --> n6
```

## Node outcomes

1. **Implement provider-free ONE_SHOT strategy contract**
   - Add `ExtractionStrategy.ONE_SHOT` / `TARGETED` neutral types.
   - Default every current route to ONE_SHOT.
   - Add only minimal deterministic preflight signal data already available (page count, native-text availability/size where existing utilities safely expose it).
   - Persist bounded strategy metadata without changing provider call count.
   - Do not enable TARGETED and do not add a mapping call.

2. **Verify strategy contract and cache identity**
   - Provider-free focused tests for defaulting, deterministic selection, no extra provider call, metadata privacy, and unchanged M11 one-pass behavior.
   - Assert semantic fingerprint remains unchanged.
   - Record expected derived cache rotation separately.

3. **Complete M11 measurable-value evidence gate**
   - Depends on reviewed Evaluation Corpus V2 fixtures and explicit live-provider/cost authorization.
   - Measure eligible verifier value and establish reproducible cohort identity.
   - BLOCK if no eligible cases or no measurable benefit; never widen allowlist to manufacture success.

4. **Implement evidence-gated TARGETED mapping pass**
   - Only after node 3 passes.
   - Define deterministic large/complex cohort from proven signals.
   - Add at most one cheap mapping pass for that cohort.
   - Keep ONE_SHOT default and preserve M11 max-one-verifier rule.

5. **Critique M12 implementation and evidence**
   - Independent scope, architecture, cost/latency, cache, transaction, privacy, and test review.
   - Return to Worker for one bounded correction if needed.

6. **Promote M12 milestone result**
   - Report what changed, evidence, limits, remaining risks, and next milestone.

## Stop conditions

- No reviewed reproducible Evaluation Corpus V2 / eligible cohort.
- M11 measurable-value gate fails or is inconclusive.
- Strategy selection requires model confidence as authority.
- Provider call would occur inside an open transaction.
- More than one verifier pass or an unbounded mapping loop.
- Need for OCR/page graphs/candidate graphs/provider registry/second provider.
- Semantic extraction contract drift not explicitly approved.

## First Worker node

Only node 1 is initially executable. It is provider-free and behavior-preserving. It must not begin node 2 or any live evaluation work.
