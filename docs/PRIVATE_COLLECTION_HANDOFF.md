# Private collection handoff

Work is on `codex/private-corpus-protection`, based on `ab4d0d4`, the inspected
head of `feat/identifier-protection-before-gemini`. The worktree was initially
clean. No merge, deployment, provider call or model training was performed.
The contextual document's synthetic-corpus generator remains deferred; the
new synthetic fixtures are only focused regressions for observed failures.

## Intake and review authority

- All **41 supplied PDFs** are accounted for, as confirmed by the user.
- **38 unique originals**, **422 unique pages**; running duplicate inputs as
  supplied covers **468 pages**. The longest original has **78 pages**.
- First import: **35 imported, 6 duplicate inputs, 0 blocked**. Duplicates are
  three existing-corpus matches plus three repeated copies within the batch.
- Re-import: **0 imported, 41 duplicates, 0 blocked**. All 38 original hashes
  verified; **169 original/annotation/draft/golden artifacts stayed identical**.
- Basic inventory: **31 native, 5 scanned, 2 mixed**. These are text-availability
  observations, not assurances of a reliable text layer. Ten product types
  and eleven document types remain uncertain. No encrypted/unreadable input
  was found in this batch; unsupported/encrypted/unreadable intake is tested.
- Originals retain their exact bytes in the configured persistent private
  root. Filenames, hashes, provenance, detailed reports and previews remain
  private. Protected derivatives are separate and linked by safe case ID/hash.
- Every case has separate PII and extraction artifacts/statuses. The whole
  collection is conservatively grouped as `development_regression`; related
  exports and renewals cannot be split by the intake operation.
- Existing golden answers and held-out membership are preserved. Three
  incoming originals already had legacy golden pairs; this overlap means
  those cases are not independent holdouts for these protection changes.

## Meaningful changes

| Files | Change |
| --- | --- |
| `core/application/evaluation_collection.py`, `scripts/import_evaluation_collection.py` | Hash-based, locked, idempotent batch intake using the existing private corpus layout. Atomic original/sidecar creation; explicit uncertain and unsupported statuses. |
| `core/application/evaluation_corpus.py` | Unreviewed writes produce pending drafts. Shared fixture discovery excludes drafts, PII/metadata sidecars and derivatives; newly authored answers need explicit review. |
| `core/application/extraction_jobs.py`, `scripts/promote_evaluation_fixture.py` | Existing operator review save and attested sanitized promotion explicitly identify reviewed writes. Batch intake never takes this path. |
| `modules/extraction/evaluation/live_runner.py`, `tests/accuracy_harness.py` | Live case selection and provider-free readiness share the same discovery/review boundary. Development cases do not inflate held-out readiness. |
| `modules/extraction/identifier_detection.py` | Detect bare parenthesized phone formats; prevent OCR repair from turning all-letter coverage headings into VINs; preserve compact policy-period dates and currency amounts joined to coverage words. Protect an overlong optical VIN field in full as a reviewable fallback ID, instead of leaving its suffix. |
| `modules/extraction/identifier_ocr.py` | Preserve reading orientation: vertical/180-degree OCR uses whole fragment bounds where character direction is unreliable. Uses the existing RapidOCR angle classifier. |
| `modules/extraction/identifier_redaction.py` | Rasterize Type3 working pages whose native glyph boxes erase unrelated content; place vertical tokens; reconcile native/OCR observations at the same location and merge overlapping token placements. |
| `modules/extraction/identifier_protection.py` | Clean unreachable malformed PDF objects before scrubbing, normalize rotation, and explicitly withhold required scanned content when OCR reads nothing. Existing provider boundary, per-session vault and fail-closed checks remain. |
| `scripts/run_identifier_evaluation.py` | Provider-free collection preparation, complete-input protection runs, hash verification, separate annotation checks, source-location restoration checks, private previews and readiness counts. |
| `tests/test_identifier_collection_regressions.py`, `tests/test_evaluation_collection.py`, `tests/test_evaluation_corpus.py` | Minimal synthetic failure reproductions, repeated-intake preservation, unsupported cases and authoritative-golden boundaries. |
| `docs/IDENTIFIER_PROTECTION.md` | Updated fail policy and private collection runbook. |

All changed identifier modules already participate in extraction cache
identity. No dependency/framework or database migration was added.

## Protection measurement

The untouched baseline and final run execute the same ordered 41 inputs.
Reports record code hashes, OCR configuration, original-selection hashes and
annotation hashes. The oracle remains the same partial, independently
source-checked annotation set. No baseline or golden was refreshed.

| Measure | Untouched baseline | Final (`final_source_checked`) |
| --- | ---: | ---: |
| Input runs / source pages | 41 / 468 | 41 / 468 |
| Runtime protected status | 39 | 41 |
| Blocked documents | 2 | 0 |
| Withheld pages in returned documents | 0 | 1 |
| Checked values with exact vault restoration | 116 / 117 | 116 / 117 |
| Checked values left in protected text | 0 | 0 |
| Checked values unavailable because document blocked | 7 | 0 |
| Ordered vault self-check failures | 0 / 356 | 0 / 335 |
| Exact token restoration at annotated source location | Not measured | 115 / 117 |
| Source-location boundary discrepancies | Not measured | 2 |
| Source locations with multiple same-kind token values | Not measured | 2 |
| Whole-run elapsed time | 120.258 s | 103.705 s |
| Sum of protection processing durations | 118.701 s | 101.917 s |

Selection and annotation hashes match between runs. Baseline runtime page
telemetry omitted four pages when an exception returned page_count=0; the
source inventory confirms all 468 pages were submitted. Baseline telemetry
also did not retain withheld-page details for blocked documents. The table
therefore does not claim zero withholding inside those blocked documents.
Timings are single local observations, not a controlled speed benchmark.

These are bounded local checks, not established exhaustive detection recall.
A vault value match can succeed because the value appeared elsewhere in the
same document. Source-location checks therefore verify the visible token and
its restoration separately. Vault self-checks preserve ordered synthetic
record associations; they do not establish real extraction relationships.
Text residual checks alone do not establish image safety.

Review coverage is **109 agent-checked occurrences on 65 of 422 unique pages**
(**117 occurrences** when duplicate inputs are rerun). Categories: 25 POL,
33 VIN, 2 DL, 1 DOB, 30 PHONE and 18 EMAIL. **Zero human-verified labels** and
**zero pages certified exhaustive**. SSN, EIN, fallback ID, remaining pages,
other occurrences and false-positive rates remain unmeasured/unknown. One
additional OCR policy suggestion remains unapproved. Names and full addresses
remain outside the documented protection scope.

Rendered spot checks covered seven source pages across six cases, including
Type3/rotated text, native/OCR token overlays, a low-resolution screenshot,
closely spaced phone rows and a policy boundary. Private previews confirm
that the selected identifiers were removed at their source locations and
that the repaired coverage headings, monetary amounts and policy-period
example remain visible. Synthetic tests also compare image pixels outside
redaction regions and verify exact ordered restoration.

The single withheld page (`case_afccefc7335d11122e39`, page 6) appears nearly
blank on visual inspection; it remains conservatively withheld because OCR
returned nothing. It is not counted as usable protection. The two multiple-
token geometry flags arise from neighboring phone rows within padded check
regions in `case_120ba9ca7063e620e4d0` and `case_c72f5f8004e25f994ece`; rendered
inspection shows separate tokens on their respective rows. These checks do
not certify every vehicle/driver relationship.

`case_120ba9ca7063e620e4d0` also has an overlong optical VIN-like field. The
final code protects its complete reading as a fallback ID, including the
previously visible suffix. It does not claim that reading is a valid VIN.
The old annotation covers a shorter span, so this is a source-boundary review
discrepancy, not an exact-reference pass. Both annotation artifacts were kept
unchanged for the before/after comparison. Some OCR-glued date/time text and
form headings on this low-resolution source remain over-tokenized; utility
is not fully certified. No all-document usability or universal PII claim is
made from the runtime protected status.

The cover-page policy boundary in `case_13c615449d51c4be681a` includes an
ambiguous trailing digit. Its token differs from the selected expected span,
while the shorter policy value is also present elsewhere. This needs source
review; the detector was not taught to guess whether the digit belongs to
the identifier. The source-location discrepancy is reported separately from
exact vault round-trip success.

## Extraction readiness

**Three existing legacy golden cases** remain discoverable; **zero newly
human-reviewed extraction cases** were created. There are **38 pending draft
sidecars**, of which **25 contain partial source-backed policy-number fields**
and 13 remain empty. This includes separate pending work for the three
legacy-golden cases; their existing answers were not overwritten.

Drafts explicitly leave unread or unreviewed policy, vehicle, driver and
coverage relationships unknown. No empty arrays were invented to imply that
records are absent. All pending drafts are excluded from accuracy scoring.
Training and provider use remain unauthorized in collection metadata. No
improvement in live extraction accuracy or critical-field accuracy is claimed.

## Repeatable commands

Run from the working repository. `--env-file` reads only the private-root
setting. Change the source directory and collection slug to import another
batch. Use a fresh run label to preserve earlier measurements.

```bash
cd /Users/lutfikeskin/.codex/worktrees/6372/coi-app-tni
PY=/Users/lutfikeskin/Documents/GitHub/coi-app-tni/.venv/bin/python
ENV_FILE=/Users/lutfikeskin/Documents/GitHub/coi-app-tni/.env

# Import or re-import this batch; for another batch change source and slug.
"$PY" scripts/import_evaluation_collection.py \
  '/Users/lutfikeskin/Downloads/Evaluation Corpus' \
  --collection supplied_20260920 --env-file "$ENV_FILE"

# Prepare private source text/location snapshots and automatic suggestions.
"$PY" scripts/run_identifier_evaluation.py \
  --collection supplied_20260920 --env-file "$ENV_FILE" --prepare

# Complete local PII run. Change recheck_01 on subsequent runs.
"$PY" scripts/run_identifier_evaluation.py \
  --collection supplied_20260920 --env-file "$ENV_FILE" --run-label recheck_01

# Provider-free corpus readiness and original-hash verification.
"$PY" scripts/run_identifier_evaluation.py \
  --collection supplied_20260920 --env-file "$ENV_FILE" --readiness

# Focused checks and required closure.
"$PY" -m pytest tests/test_identifier_protection.py \
  tests/test_identifier_collection_regressions.py tests/test_evaluation_corpus.py \
  tests/test_evaluation_collection.py tests/test_accuracy_harness.py \
  tests/test_extraction_evaluation_script.py tests/test_web_evaluation_corpus.py \
  tests/test_promote_evaluation_fixture.py -q
"$PY" -m pytest tests/ -v --ignore=tests/test_accuracy.py
```

## Verification and remaining gates

- Focused identifier suites: **60 passed** (including 10 synthetic structural
  regressions). The synthetic regression file was checked again after making
  its policy dates distinct from the private source.
- Corpus intake/discovery/writer and integration suites: **131 passed**.
- Final required closure command: **1,699 passed, 25 skipped, 22 warnings**
  in 135.97 seconds using the available Python 3.10.20 environment.
  PostgreSQL-only tests without configured databases and
  opt-in tests remained skipped; no migration verification is claimed.
- Initial sandbox closure: 1,640 passed, 25 skipped, 57 browser setup errors
  caused by denied local socket binding. The permitted rerun had one holder-
  search response timeout; that test passed in isolation and in the final
  full closure. No unrelated UI code was changed.
- Provider-free collection readiness: **38/38 original hashes verified**, 3
  legacy scoreable pairs, 38 pending drafts. No drafts counted as passes.
- Existing extraction readiness CLI: **exit 2, release not ready**. This
  checkout has 0 available sanitized release fixtures, and 5 legacy private
  holdouts against the required 25. No provider call was attempted. Its
  comparison with `tests/accuracy_baseline.json` reports changed contract/
  cache identity and no new accuracy metric deltas. The frozen baseline is
  unchanged; critical-field accuracy was not remeasured.
- Python compilation and `git diff --check` passed.

Remaining review is explicit: complete the PII oracle and visual coverage,
resolve the policy/VIN boundaries, remaining OCR utility issues and uncertain inventory classifications, review
all extraction drafts and entity relationships, and assess the disclosed
legacy holdout overlap. These tasks were not converted into successful
accuracy evaluations. Live provider evaluation requires separate authorization.

## Manual review UI

The existing admin corpus screen now links registered private collections at
`/admin/evaluation-corpus/collections/<collection>`. Registration is reused:
original PDFs are not uploaded into a second corpus, and duplicate filenames
point to one case. Pages render locally from the original and selected protected
PDF, behind the existing admin authorization and with `private, no-store` headers.

Review one page at a time. Confirm or reject existing expected occurrences, add
missed values with their page/location, select the categories actually checked,
and save notes and a page quality result. PII annotation completeness and
protection quality are separate: only exhaustive category/page coverage with
reviewed labels produces a human-verified annotation set. Quality results record
the protection run; withheld pages cannot pass usable-protection review. Opening
a page does not change review status. Names and full addresses remain out of scope.

Use the extraction section to explicitly authorize one protected provider run.
The normal provider boundary and document limits apply. Choose product/document
classification rather than assuming uncertain inventory classifications are
correct. The current 10-page application limit leaves 8 of the supplied unique
originals pending for extraction, while all 422 pages remain available for PII
review. No pages are silently truncated or split.

The existing extraction editor preserves vehicle, driver and coverage editors.
For registered cases, **Save draft** updates only the private draft. **Approve
reference answer** requires an explicit source-review confirmation; replacing an
existing reference requires another explicit replacement control. Source hashes
and optimistic versions guard writes. Registered originals remain unchanged;
reviewed development cases remain excluded from held-out evaluation discovery.
A repeated start form reuses the existing extraction job unless a rerun is chosen.

After changing PII annotations, use a new run label with the local identifier
check command above. Historical metrics stay attached to their original run;
the UI flags a report whose annotation hash differs from the current sidecar.
No live extraction score or human review is implied by UI availability.

Manual-review verification: 10 new synthetic service/HTTP tests cover permission
checks, CSRF, stale edits, draft/golden separation, original preservation,
provider confirmation and duplicate job reuse. The closure run passed 1,709 tests
with 25 skips. A separate synthetic Playwright check at 1440×1000 and 390×844
verified collection navigation, both rendered page images, page switching,
partial review persistence, no horizontal mobile overflow and no console errors.
The Browser plugin was not available; the installed Playwright runtime was used.
Real collection readiness remained 38 verified hashes, 38 pending drafts and
zero human-verified PII labels/pages. Existing local PostgreSQL schema revisions
do not match this branch; no migration or existing database modification was
performed to start the manual review app.
A provider-disabled, read-only route check also opened all 38 real case pages
and rendered original/protected last-page previews for every case (76 images).
All 511 existing PDF/JSON artifacts remained byte-identical after that check.
