# Promote — M12 bounded ONE_SHOT result

Node: `acf9cdea-promote`
Branch: `pipeline-migration-m12-extraction-strategy`
Critic verdict: **APPROVE**

## Promotion decision

Promote the reviewed result only as a bounded, provider-free M12 strategy contract:

- `ONE_SHOT` is the sole selectable strategy.
- `TARGETED` remains a reserved enum value and is inactive.
- No M12 mapping pass or additional provider call exists.
- The existing M11 verifier remains a separate maximum-one-pass path.
- The M11 measurable-value gate is **DEFERRED** because the evaluated cohort contained zero eligible `INVALID_VIN` / `INVALID_NAIC` cases.
- Neither the M11 nor M12 empirical exit gate is complete.

## What changed

- Added fail-closed enforcement for deferred `TARGETED` and mapping behavior.
- Restricted strategy reason and document-kind metadata to static allowlists so arbitrary policy/customer strings cannot cross the telemetry boundary.
- Added tests proving reserved `TARGETED` and mapping decisions fail before provider upload, generation, or `extraction_started` emission.
- Preserved separation between the semantic extraction fingerprint and derived cache identity.
- Kept the current zero-eligible cohort observation in evidence artifacts rather than freezing it as a CI invariant.

## Why it matters

The migration can retain an explicit strategy contract without spending on or implying evidence for a second extraction-style pass. Any accidental `TARGETED` activation now fails closed before provider or event behavior, while future activation remains conditional on an eligible cohort and authorized measurement.

## Architecture impact

- The extraction runtime remains small and provider-neutral at the strategy boundary.
- No Gemini SDK type, second provider, OCR system, document graph, repeated verification loop, schema change, or eligibility widening was introduced.
- `bounded_strategy_metadata()` is the single production enforcement boundary immediately after strategy selection.
- Cache-sensitive strategy changes rotate the derived cache identity without changing the semantic extraction contract fingerprint.

## Verification communicated

Independent Critic verification:

- Focused strategy/cache/pipeline/verifier/routing suite: **94 passed**.
- Identity probe: semantic `a73b6bd90a2505d8`; assembly `535a2b92`; cache `v_auto_84896740`.
- `git diff --check`: clean.
- Project closure suite: **1343 passed, 24 skipped, 19 failed**. The failures were classified as unrelated/pre-existing UI/CSP and documentation-contract failures. The full suite is explicitly **not green**.

Evidence:

- [Critic approval](critic-m12-bounded-one-shot.md)
- [Worker result](worker-m12-enforce-deferred-one-shot.md)
- [M11 measurable-value gate](v2-complete-m11-measurable-value-evidence-gate.md)
- [Strategy/cache verification](v2-verify-strategy-contract-and-cache-identity.md)

## Remaining risks and deferred work

- There is no empirical evidence yet that M11 verification or M12 `TARGETED` mapping improves accuracy, cost, or latency.
- Do not activate mapping, widen verifier eligibility, or claim the M11/M12 exit gates until eligible cases exist and a live evaluation is explicitly authorized.
- The reviewed correction files are still uncommitted in the working tree; no push or PR was performed.
- The unrelated 19 closure-suite failures remain outside this bounded result and should not be hidden by the focused green suite.

## Audience and required action

| Audience | Message / action |
| --- | --- |
| Parent operator / milestone owner | Accept only the bounded ONE_SHOT contract; retain M11 as DEFERRED and M12 empirical completion as open. Review and commit the final correction tree if accepted. |
| Future extraction-strategy implementer | Do not select `TARGETED` or add a mapping provider call without eligible-cohort evidence and explicit authorization. |
| Reviewer / merger | Treat 94 focused passes as scoped evidence; do not describe the full project suite as green. Confirm uncommitted corrections are included before merge. |

## Next milestone

Do **not** start M13 automatically. The next authorized action should be chosen by the parent operator. M11/M12 empirical activation remains open pending an eligible cohort and authorized live measurement; M13 Legacy Repair Rationalization is only the subsequent ExecPlan milestone, not work started by this promotion.
