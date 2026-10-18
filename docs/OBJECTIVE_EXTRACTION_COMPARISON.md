# Objective extraction comparison — 2026-10-07

Completed in the `codex/decisions-extraction-evaluation` worktree. Gemini 3.1 Flash-Lite used minimal thinking; GPT-6 Luna used none reasoning. Production defaults were not changed.

Luna recovered more source information in the existing application and cost less. Gemini completed the application flow faster. The controlled extraction scores were close. Neither candidate establishes a replacement with no regression across quality, latency and cost.

## Results

Quality covers 23 extractable documents. The other two documents are quotes: both providers correctly rejected both in the application run. Percentages below are recovery of reviewed source checks, not certified policy accuracy.

| Controlled extraction: same task and schema | Gemini | Luna |
| --- | ---: | ---: |
| Correct source checks / 1,063 | 969 (91.2%) | 962 (90.5%) |
| Missing / wrong source checks | 63 / 31 | 61 / 40 |
| Correct critical checks / 601 | 567 (94.3%) | 574 (95.5%) |
| Critical missing / wrong | 19 / 15 | 16 / 11 |
| Unmatched extra records in exhaustive scopes | 10 | 12 |
| Mean document recovery | 89.3% | 88.8% |
| Median / p95 wall-clock seconds | 9.32 / 12.52 | 8.45 / 15.00 |
| Actual provider calls | 23 | 23 |
| Estimated total USD | 0.07221 | 0.03085 |

On paired critical missing/wrong checks, Gemini was better on 3 documents, Luna on 8, and 12 tied. This is a small, related-document sample, not a significance claim.

| Existing application flow | Gemini | Luna |
| --- | ---: | ---: |
| Correct source checks / 1,071 | 939 (87.7%) | 972 (90.8%) |
| Missing / wrong source checks | 96 / 36 | 59 / 40 |
| Correct critical checks / 601 | 548 (91.2%) | 572 (95.2%) |
| Critical missing / wrong | 39 / 14 | 17 / 12 |
| Unmatched extra records in exhaustive scopes | 13 | 11 |
| Mean document recovery | 84.4% | 88.2% |
| Median / p95 seconds, all 25 documents | 8.33 / 12.43 | 10.74 / 17.96 |
| Median / p95 seconds, 23 extractable documents | 8.40 / 12.43 | 10.98 / 17.96 |
| Actual provider calls, all documents | 42 | 41 |
| Estimated total USD, all documents | 0.07547 | 0.04968 |

Application calls include 17 classification requests per provider, extraction, and 2 Gemini / 1 Luna targeted verifier calls. No provider calls failed and no retries were recorded. Both application runs produced 18 PASS, 4 REVIEW and 3 BLOCK dispositions, including the two expected quote blocks. PASS is deterministic acceptance, not a source-accuracy label.

On paired critical missing/wrong checks in the application run, Gemini was better on 4 documents, Luna on 6, and 13 tied. Luna cost approximately 34% less; its median application latency was approximately 29% higher and its p95 approximately 45% higher. Neither implementation was near instant in this run.

## Controls and scoring

The frozen corpus contains 25 distinct PDFs / 82 pages: 20 native, 1 mixed and 4 scanned. Cases 004, 015 and 022 are related; these are not 25 independent policies. The extraction subset contains 18 native, 1 mixed and 4 scanned documents.

The controlled run used the same PDF bytes, source-selected product/document inputs, prompt, system instruction and equivalent strict wire schema. All 23 request pairs passed hash parity checks. It used full-policy extraction except the shared endorsement-summary contract for endorsements, a 32,768-token output cap and no targeted verifier. Provider PDF transport/tokenization and reasoning/temperature controls remain different and are recorded in the original protocol.

The separate application run used automatic routing and the existing provider adapters and verifier rules. Its prompts and contracts can differ after routing; it measures application behavior rather than byte-identical model inputs. Contract exclusions and COI-specific roots are reported separately, so the two stages have different denominators and should only compare providers within the same stage.

Source references were authored without model outputs and cross-checked against the PDFs. They are AI-source-checked, not approved by a human insurance expert. Initial scoring exposed reference transcription defects and an overly strict shared-coverage comparison. Original references, scores and raw provider results were retained. Version 2 records the blind source errata explicitly and reuses the unchanged provider results; no requests were selectively rerun. The exact scoring code snapshot and reference/output hashes are retained privately.

V2 permits a shared coverage row to satisfy repeated vehicle rows only when all source vehicles have identical source facts and the model's own VIN set matches the complete source VIN set. Wrong limits remain wrong. Partial-vehicle coverages remain scoped. Case016's undocumented VIN suffix and related associations are excluded symmetrically. Ambiguous and ontology-unrepresentable facts are excluded explicitly. No facts are filled into application data by this evaluation transform.

Checks include source leaf facts and collection presence. Critical checks include identifiers, insured identity, dates, coverage identity, limits, deductibles and associations. Failed cases remain in the expected denominator. Lists are matched by identity, not index. Blank placeholders receive no reward. Unmatched extras are reported separately; they are not automatically adjudicated as hallucinations.

Application result caches were bypassed; explicit Gemini provider caching was disabled. Automatic provider cache hits were preserved in token accounting. Costs include all logged calls and are estimates using published Standard token prices, not invoices. Total estimated spend across both stages and both models was USD 0.22820, below the USD 2.50 guard. Pricing sources: [Gemini](https://ai.google.dev/gemini-api/docs/pricing), [GPT-6 Luna](https://developers.openai.com/api/docs/models/gpt-6-luna).

## Verification and decision

The 33 focused objective evaluation tests pass. Ruff lint and formatting pass. Formatting-only changes were rescored and produced identical metrics; frozen provider-output hashes still match. The tracked accuracy baseline and manifest were not modified. No configured human-reviewed sanitized/release baseline was available, so this is not a release-gate certification.

The full closure suite is not green: 80 failures were reproduced with both new objective test modules excluded, with exactly the same 80 failure IDs as the full run. Most involve existing asyncio event-loop behavior; two involve request-body limits. This establishes that removing the new objective tests does not remove those failures, but does not certify the whole evaluation branch regression-free. Logs are private and no unrelated fixes were attempted.

Keep the current production provider while these trade-offs are reviewed. Luna remains a credible quality/cost candidate for this application; the previous blanket conclusion that it performs worse is unsupported. An unconditional replacement with no latency regression is not supported. Human review of critical reference facts and repeated latency measurements are needed for a production switching decision.

Private artifacts remain under the external corpus directory, outside Git, with restricted permissions. The phone report shows aggregates and opaque case IDs through the existing authenticated, expiring LAN viewer.
