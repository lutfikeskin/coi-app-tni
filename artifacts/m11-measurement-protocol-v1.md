# M11 measurement protocol v1

Status: **frozen** for this worktree (2026-09-01).
Protocol id: `m11_measurable_value_v1`
Protocol version: `1`
Provider: none in this node. Live verifier spend requires a later explicit authorization.

This protocol measures **targeted verification** (M11), not M12 TARGETED extraction/mapping.

## Allowlist (do not widen)

Eligible reason codes:

- `INVALID_VIN`
- `INVALID_NAIC`

Selection is `eligible_verification_targets()` in `modules/extraction/products/commercial_auto/verification.py`. Coverage VIN paths, missing/nullish identifiers, and all other M9 codes are out of scope.

## Cohort (minimum evidence, not release readiness)

Release 20/40 fixture counts remain release-readiness goals. They are not a migration blocker for this protocol.

Minimum evidence cohort:

1. Committed sanitized fixtures in `tests/accuracy_manifest.json` (five cases). Case ids are public fixture ids.
2. Real private cases under `$EXTRACTION_PRIVATE_ACCURACY_ROOT` if set, else `~/Documents/coi-private-evaluation-corpus`. Private case ids are `private:` plus SHA-256 of the relative path without suffix, truncated to 12 hex chars (same digest as `scripts/run_extraction_evaluation.py`).

Private files must stay outside git. Reports may use hashed ids, reason-code tallies, and boolean/count telemetry only. Do not write PDFs, names, policy numbers, VINs, addresses, PII-bearing filenames, or payload values into the repo, artifacts, or logs.

## Stored initial payload

For each case, the **initial extracted payload** is the stored assembled JSON:

- sanitized: committed golden object (minus `_meta`), with manifest classification if missing
- private: stored extraction result objects (`policy` + `vehicles`, typically with `validation` / `verification` metadata)

Do not call a provider to obtain this payload.

## Provider-free eligibility pass (required before any live spend)

For each stored payload:

1. Run `validate_commercial_auto`.
2. Run `eligible_verification_targets`.
3. Record only: case id (hashed if private), eligible target count, eligible code counts, stored `verification.status` / `call_count` when present.

Decision:

- If eligible case count is **0**: empirical M11 activation is **DEFERRED**. Do not call a provider.
- If eligible case count is **≥ 1**: stop and obtain explicit live-provider/cost authorization before any verifier call.

## Live gate (not authorized by this freeze)

Run only after written authorization. Scope is **eligible cases only**.

Per eligible case, at most **one** `targeted_verification` `generate_structured` call, then one deterministic revalidation. No verify/validate loop. Do not add a mapping pass.

Measure:

| Dimension | Definition |
| --- | --- |
| Before quality | M9 reason-code counts and golden compare on allowlisted field paths before verifier apply |
| After quality | Same after one apply + revalidation |
| False correction | Verifier `CORRECTED` that increases golden mismatch on that path, or changes a path that already matched golden |
| Incremental cost | `verification.usage.cost` (same token prices as `scripts/run_extraction_evaluation.py` `_estimate_cost`) |
| Incremental latency | `verification.usage.latency_ms` |
| Max-one-call | `verification.call_count <= 1` and a single batched request |

Pass requires: no false corrections, max-one-call, and a pre-agreed incremental cost cap. Quality improvement on eligible paths is required to claim measurable value. Inconclusive or no-eligible remains DEFERRED, not PASS.

Do not reuse `m07_live_gate` as the M11 scorer. M7 is one-shot extraction parity on the five sanitized fixtures.

## M12 interaction

`ONE_SHOT` stays the default strategy. M12 `TARGETED` mapping stays unselected until this protocol records a live PASS on an eligible cohort. DEFERRED does not authorize a mapping provider call.
