# Worker — V2 complete M11 measurable-value evidence gate

Node: `v2-complete-m11-measurab`
Thread: `thr_ed6cg623wg` (child: `thr_t6wpf33zw2`)
Branch: `pipeline-migration-m12-extraction-strategy`
HEAD: `b198aa30df0c23bd974d3b91bc6df06ef7c5a274` (`Add bounded targeted AI verification`)
Date: 2026-08-27

## Verdict

**BLOCKED.** This node is an evidence/readiness gate only. It does **not** authorize spend, a live provider call, an M7/M11 live gate, or evaluation. The DAG node is **not** complete.

M11 implementation exists at HEAD. M11 ExecPlan exit gate ("Verification demonstrates measurable value on the evaluation corpus") is **not** satisfied by evidence in this worktree.

Allowlist unchanged: `INVALID_VIN`, `INVALID_NAIC` only. No M12 implementation files were modified for this node.

## Inspection scope (provider-free)

Inspected, not executed as live evaluation:

| Source | Present in this worktree | Notes |
| --- | --- | --- |
| Committed five-case sanitized cohort | Yes | `tests/accuracy_manifest.json` at HEAD; working tree unmodified vs HEAD |
| Matching PDFs + goldens | Yes | Five PDFs and five goldens tracked at HEAD |
| Frozen M7/M1 schema-4 baseline | Yes | `tests/accuracy_baseline.json` (`live_execution: true`, `tier: sanitized`) |
| M11 provider-free tests | Yes | `tests/test_targeted_verification.py` (synthetic payloads, mocked transport) |
| M11 code at HEAD | Yes | Commercial Auto verifier + pipeline max-one-pass |
| Evaluation runner | Yes | `scripts/run_extraction_evaluation.py` protocol id `m07_live_gate` only |
| Reviewed Evaluation Corpus V2 | **No** | No corpus-v2 fixtures, review record, or fingerprint in this worktree |
| M11 measurable-value protocol / baseline | **No** | No `m11_*` protocol, no verifier quality/false-correction metrics contract |
| Live provider / cost authorization | **No** | This node forbids it; no `ACCURACY_*` / `GEMINI_*` env in the gate session |

Uncommitted M12 strategy-contract files were left untouched. They are not M11 corpus evidence.

## Committed five-case cohort identity

Authority: `accuracy_manifest`  
Path: `tests/accuracy_manifest.json`  
`schema_version`: 2  
SHA-256 prefix (`scripts/run_extraction_evaluation.py` `_manifest_fingerprint`): **`67178f5926b73a80`**  
Matches committed baseline `cohort.manifest_fingerprint`.

| Fixture id | Tier | Document type | PDF tracked |
| --- | --- | --- | --- |
| `progressive-commercial-standard` | sanitized | declarations_page | yes |
| `progressive-commercial-variant-a` | sanitized | declarations_page | yes |
| `generic-coi-seed` | sanitized | certificate_of_insurance | yes |
| `geico-coi` | sanitized | certificate_of_insurance | yes |
| `geico-kimpho-memo` | sanitized | memorandum | yes |

Readiness in committed baseline (`tests/accuracy_baseline.json`):

- `sanitized_count`: 5 / `required_release_fixture_count`: 40
- `private_holdout_count`: 0 / `required_private_holdout_count`: 25
- `sanitized_ready`: false, `release_ready`: false

This is the M1/M7 sanitized accounting cohort. It is **not** a reviewed Evaluation Corpus V2 and is **not** a 40-fixture release corpus.

## Eligible INVALID_VIN / INVALID_NAIC cases

Eligibility is defined by `eligible_verification_targets()`:

- ERROR findings only
- codes in `{INVALID_VIN, INVALID_NAIC}`
- VIN path `vehicles[n].vin` only (coverage VINs excluded)
- NAIC path `policy.naic_number` or `coi_summary.policies[n].naic_number`
- current value must be a present scalar (nullish text is not present; validators do not emit identifier errors for missing/nullish NAIC)

Provider-free proxy: run `validate_commercial_auto` + `eligible_verification_targets` on each committed golden as an assembled payload, with classification taken from the manifest. **No provider was called.**

| Fixture id | INVALID_VIN | INVALID_NAIC | Eligible targets |
| --- | --- | --- | --- |
| progressive-commercial-standard | 0 | 0 | none |
| progressive-commercial-variant-a | 0 | 0 | none |
| generic-coi-seed | 0 | 0 | none |
| geico-coi | 0 | 0 | none |
| geico-kimpho-memo | 0 | 0 | none |

Progressive goldens store `policy.naic_number` as the string `"null"`. That value is nullish under `_is_present`, so it does **not** emit `INVALID_NAIC`. Vehicle VINs on all five goldens normalize as valid 17-character VINs.

Therefore: **zero reproducible sanitized eligible INVALID_VIN / INVALID_NAIC cases** exist on this committed cohort when extraction matches golden. There is also **no recorded live M11 run** showing that the current extractor emits those findings on these PDFs.

`tests/accuracy_baseline.json` records one critical mismatch (`critical_error_count`: 1) on the five-case M7 extraction comparison. That is not a verifier-eligible identifier finding and does not measure verifier benefit.

## What existing M11 artifacts/tests do prove

`tests/test_targeted_verification.py` is provider-free. It proves **contract** behavior on synthetic assembled payloads, including:

- allowlist + ordering + cap
- max one batched `targeted_verification` transport call
- one revalidation after that call
- skip verifier when findings are ineligible
- usage/cost/latency fields on mocked TokenUsage
- unusable output does not manufacture facts

It does **not** prove measurable value on the evaluation corpus. Synthetic `bad-vin` / `bad-naic` payloads are not cohort fixtures and are not a quality/cost/latency/false-correction baseline.

HEAD commit `b198aa3` implements the bounded verifier. ExecPlan M11 exit gate still requires corpus evidence. `docs/ARCHITECTURE.md` still describes the targeted verifier as unimplemented; that doc lag is not a substitute for a live M11 gate.

## Approved baseline / protocol for verifier measurement

Required measurement dimensions for this gate:

1. verifier quality (eligible-case accuracy / disposition change vs golden)
2. incremental cost
3. incremental latency
4. false corrections (verifier changes a golden-correct or document-faithful value)
5. max-one-call on the live path

What exists:

- **M7 protocol** (`M07_PROTOCOL_ID = "m07_live_gate"`, version 1): one-shot extraction quality parity, aggregate `estimated_cost`, cold/warm `p95_duration_ms`, diagnostic stages. Frozen quality paths do **not** include verification used/call_count/corrected_count/false corrections.
- **Metrics contract** in `scripts/run_extraction_evaluation.py` / `tests/accuracy_baseline.json`: critical scalars, collections, coverage, cost, latency, golden-reference correction-burden proxy. **No verifier slice.**
- Evaluation script has **no** `m11` protocol id, no `ACCURACY_M11_*` flag, and no false-correction accounting against goldens after a verifier pass.

Therefore there is **no approved M11 baseline or protocol** in this worktree capable of measuring those five dimensions. Reusing M7 would mix one-shot extraction cost/latency with an unseparated verifier pass and cannot attribute false corrections.

## Evaluation Corpus V2

Plan node 3 depends on "reviewed Evaluation Corpus V2 fixtures and explicit live-provider/cost authorization."

This worktree contains:

- no files named or described as Evaluation Corpus V2
- no reviewed fixture list / fingerprint for a V2 corpus
- no Critic/Promote record importing V2 into this checkout

Explore note (`artifacts/explore-m12-extraction-strategy.md`): a separate Harness plan claimed an Evaluation Corpus Builder in another shared checkout; that work is **uncommitted, not isolated through Critic/Promote, and excluded from this clean M12 worktree**. That material is **not available here** and was not imported.

## Exact missing inputs

1. **Reviewed Evaluation Corpus V2** in this worktree: frozen fixture ids, PDFs, goldens, manifest fingerprint, and a review/promote record.
2. **Reproducible sanitized eligible cases**: at least one committed sanitized fixture whose initial extraction (or a reviewed, provider-free labeled assembled payload tied to that fixture) yields allowlisted `INVALID_VIN` and/or `INVALID_NAIC` targets under current eligibility rules — without widening the allowlist.
3. **Approved M11 measurement protocol**: named protocol id/version, cohort identity, success/fail thresholds for quality, incremental cost, incremental latency, false-correction definition, and max-one-call assertion on the evaluation path.
4. **Approved M11 baseline report** produced under that protocol (or an explicit first-run baseline authorization).
5. **Explicit live-provider and cost authorization** for an M11 gate (not this node; not M7 reuse by default).

Until 1–5 exist, running a provider would not be a valid M11 measurable-value gate.

## Actions taken / not taken

Taken:

- Read-only inspection of committed cohort, baseline, M11 tests, evaluation runner, ExecPlan M11/M12, and existing harness artifacts
- Provider-free golden eligibility scan
- This artifact

Not taken:

- No live Gemini/provider call
- No `ACCURACY_ALLOW_LIVE` / `ACCURACY_M07_LIVE_GATE` / evaluation runner live mode
- No allowlist expansion
- No M12 code edits
- No `harness_complete_node` / phase advance

## Next allowed work (not started)

Remain on this DAG node until missing inputs are supplied into **this** worktree and reviewed. Do not implement the TARGETED mapping pass (`v2-implement-evidence-ga`) on a BLOCKED M11 evidence gate.
