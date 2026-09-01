# Worker — V2 complete M11 measurable-value evidence gate

Node: `v2-complete-m11-measurab`
Thread: `thr_ed6cg623wg` (child: `thr_t6wpf33zw2`)
Branch: `pipeline-migration-m12-extraction-strategy`
Date: 2026-09-01

## Verdict

**DEFERRED** (empirical M11 activation). Not PASS. Not a live-provider authorization.

The DAG node is **not** marked Done.

Allowlist unchanged: `INVALID_VIN`, `INVALID_NAIC` only. No Gemini/provider call and no spend. M12 `ONE_SHOT` default is unchanged; `TARGETED` mapping is not activated.

Frozen protocol: [artifacts/m11-measurement-protocol-v1.md](m11-measurement-protocol-v1.md) (`m11_measurable_value_v1`).

Operator decision recorded: 20/40 corpus-size targets remain **release-readiness** goals, not migration blockers. This gate used the minimum evidence cohort below.

## Minimum evidence cohort

| Slice | Count | Identity |
| --- | --- | --- |
| Committed sanitized fixtures | 5 | `tests/accuracy_manifest.json`, fingerprint `67178f5926b73a80` |
| Private real cases (operator labels: CoverWhale, Geico) | 2 unique stored-extraction signatures | root `~/Documents/coi-private-evaluation-corpus` (outside git) |

Private root exists and is **outside** this git worktree. `git ls-files` has **0** paths matching the private root or CoverWhale path tokens. Private case ids in this report are `private:` + SHA-256(relative path without suffix)[:12]. No filenames, PDFs, or payload values are copied into the repo.

Observed private inventory (aggregates only):

- files: 16 (`.json` 12, `.pdf` 4)
- PDF+JSON sibling pairs: 4 (two unique validation signatures, two copies each)
- stored assembled extraction payloads (`policy`+`vehicles`+`validation`): 8 (same two signatures duplicated)
- other JSON (not assembled payloads): 4, excluded from eligibility

## Provider-free eligibility (current M11 rules)

Scanner: `validate_commercial_auto` then `eligible_verification_targets`. No provider.

### Sanitized goldens (5)

| Case id | Eligible targets | Eligible codes |
| --- | --- | --- |
| `progressive-commercial-standard` | 0 | — |
| `progressive-commercial-variant-a` | 0 | — |
| `generic-coi-seed` | 0 | — |
| `geico-coi` | 0 | — |
| `geico-kimpho-memo` | 0 | — |

Non-allowlisted findings observed on goldens: `LIMIT_STRUCTURE_MISMATCH` (4 findings across 2 cases). Not verifier-eligible.

### Private stored initial extraction payloads (8 objects / 2 unique signatures)

All stored `verification.status` values: `not_eligible`. All stored `call_count`: 0.

Fresh eligibility on those payloads:

| Unique signature | Copies | Stored reason codes | Fresh eligible targets |
| --- | --- | --- | --- |
| A | 4 | none | 0 |
| B | 4 | `PRODUCT_MISMATCH` × 1 | 0 |

Hashed private ids in this scan (no paths): `private:654435526864`, `private:75d5f60a11fd`, `private:a09cf34c1620`, `private:819a35e1d869`, `private:6b0dd361e8a6`, `private:81cca7a697d5`, `private:0157692eae2a`, `private:38dd5fe1ba90`.

### Cohort totals

- Eligible cases: **0**
- Eligible target counts by code: `INVALID_VIN` **0**, `INVALID_NAIC` **0**
- Allowlisted codes were not expanded

Because eligible case count is 0, **no live-gate command is armed** and no cost/call estimate for verifier spend is issued.

## Protocol freeze vs M7

M7 (`m07_live_gate` + `tests/accuracy_baseline.json`) remains the one-shot extraction baseline (five sanitized cases, quality/cost/latency). It does not score verifier false corrections or incremental verifier usage.

`m11_measurable_value_v1` is the M11 scorer: eligibility first; live verifier only on eligible cases after explicit authorization; before/after quality, false corrections, incremental cost/latency, max-one-call.

Provider-free contract tests in `tests/test_targeted_verification.py` still prove max-one-call on synthetic payloads. That is not corpus measurable value.

The current zero-eligibility observation is retained in this artifact only; no CI test freezes fixture count, corpus IDs, or the temporary absence of eligible cases.

## M12 without activating TARGETED

M11 code may remain in the pipeline. On this cohort it does not issue a verifier provider call (`not_eligible`, `call_count` 0).

M12 can continue as **ONE_SHOT-only**:

- Keep `ExtractionStrategy.ONE_SHOT` as the only selected strategy.
- Leave `TARGETED` reserved and unselected.
- Do **not** add the cheap mapping provider call on DAG node `v2-implement-evidence-ga` while this gate is DEFERRED.
- Treat M12 exit (“TARGETED improves accuracy, cost, or latency for documents routed into it”) as **not in scope** until `m11_measurable_value_v1` has eligible cases and an authorized live PASS.
- Critic/Promote may accept a bounded M12 that ships the strategy contract without enabling a second extraction-style pass.

Empirical M11 “measurable value on the evaluation corpus” stays open. DEFERRED is not a claim that verification helps or that it should be removed.

## Actions taken / not taken

Taken:

- Read AGENTS.md, ExecPlan M11/M12, prior M11/M12 artifacts, current verification/evaluation code
- Redacted private-root inventory and git leakage check
- Eligibility scan of sanitized goldens and private stored extraction payloads
- Frozen protocol artifact
- Provider-free sanitized eligibility test
- This updated gate artifact

Not taken:

- No live Gemini/provider call, no M7/M11 live gate, no spend
- No allowlist widening
- No TARGETED mapping implementation
- No copy of private files into the repo
- No `harness_complete_node` / start of the next DAG node
