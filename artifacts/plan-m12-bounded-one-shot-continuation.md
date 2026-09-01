# Plan — M12 bounded ONE_SHOT-only continuation

Plan: `acf9cdea`
Branch: `pipeline-migration-m12-extraction-strategy`

## Decision boundary

M11 empirical activation is **DEFERRED**, not PASS: the minimum cohort has zero `INVALID_VIN` / `INVALID_NAIC` eligible cases. Corpus-count targets remain release-readiness goals, not migration blockers.

M12 therefore ships only the provider-free strategy contract:

- `ONE_SHOT` is the only selected strategy;
- `TARGETED` remains a reserved enum value;
- no mapping pass or additional provider call is authorized;
- the M11 one-pass verifier remains unchanged and may run only for its existing allowlist;
- no allowlist expansion, live provider call, schema change, or private-corpus copy is allowed.

## DAG

### Worker — enforce deferred TARGETED guard

One outcome: prove the final tree cannot select `TARGETED` or issue a mapping call while evidence is DEFERRED.

Acceptance:

1. Inspect current M12 changes and M11 gate artifacts.
2. Add only minimal provider-free guards/tests if an observable gap exists.
3. Keep semantic extraction fingerprint unchanged; record derived cache identity separately.
4. Run focused strategy, cache, pipeline, routing, validation, and M11 verifier tests.
5. Run `git diff --check`.
6. Write a redacted worker artifact.
7. Do not call Gemini or access raw private payload values.

### Critic — independent bounded review

Depends on Worker. One outcome: `APPROVE`, `REWORK`, or `BLOCK`.

Review architecture boundaries, provider-call count, strategy authority, privacy, cache identity, regression coverage, ExecPlan claim wording, and whether DEFERRED is represented honestly. Reject any claim that TARGETED demonstrated value or shipped active.

### Promote — publish bounded result

Depends on Critic approval. One outcome: report what changed, why it matters, architecture impact, verification, deferred risks, and the next ExecPlan milestone. M12 is described as `ONE_SHOT-only`; empirical TARGETED activation remains deferred.

## Explicit non-goals

- Waiting for 20/40 fixtures before migration progress
- Enabling TARGETED mapping without evidence
- Live provider evaluation
- Widening verifier eligibility
- Adding OCR, candidate/evidence graphs, another provider, or schema migrations
- Committing private policy documents or PII-bearing paths
