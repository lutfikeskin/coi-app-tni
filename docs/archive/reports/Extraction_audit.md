All five workers have reported. I've cross-checked their evidence against my own reading of `docs/EXTRACTION.md`, the pipeline, and the review/save slices. Here is the full audit.

---

# Extraction Pipeline Audit — Insurance Document Platform

> **Historical archive:** This document is retained as evidence and is not current policy. Use [`../README.md`](../README.md) from archive indexes or [`docs/README.md`](../../README.md) for current guidance.

## 1. Executive summary

**Overall assessment.** This is a disciplined, well-engineered *model-first* pipeline: raw PDF bytes go to Gemini (`gemini-3.1-flash-lite`, temperature 0, JSON-schema-constrained output) in a single extraction call, with an optional lightweight routing call before it. There is no OCR, no layout analysis, no document splitting — Gemini's PDF vision *is* the parser. The domain model (coverage ontology with integer canonical limits, ExtractionRun provenance, human-correction deltas) is genuinely enterprise-grade for its certified scope: commercial/personal auto plus GL/cargo adjacencies. Documentation-to-code fidelity is unusually high.

**Biggest risks, in order:**
1. **The deterministic repair layer is becoming the real extraction engine.** ~25 special-case Python fixups (~1,500+ lines) patch model output — GEICO memo regex stanzas, GL header collapse repair, cargo/reefer slash-pair positions, coverage backfill. Each new carrier layout quirk adds another. This layer is carrier-layout-coupled, untyped by any contract, and is where future regressions will live.
2. **Evaluation cannot currently prove accuracy.** 5 of 40 required golden fixtures exist (only 1 PDF present in this checkout), there is no per-field accuracy tracking, no breakdown by document/product type, no drift detection, and the Progressive declarations goldens historically *fail* on coverage recall. You cannot safely change prompts, models, or repairs today and know what broke.
3. **Product extensibility is aspirational, not real.** `product_profiles.py` is a stub (its `validate_and_enrich` is a no-op); adding workers' comp or home touches ~19 files across ontology, schemas, prompts, limits, persistence, COI, and UI.
4. **The correction flywheel is disconnected.** Human corrections are meticulously captured (`human_corrected` deltas, `ExtractionQualityService`) and then used for nothing — not surfaced in any UI, not fed to prompts, not gating anything. The prompt even has an `unreliable_fields` slot that is permanently empty.

**Biggest opportunities.** The building blocks for a self-improving system already exist and just need wiring: correction deltas → quality dashboard → per-carrier/field prompt hints; field evidence → reviewer-visible snippets; the manifest/evaluation harness → a real corpus. None of these require architectural upheaval.

**Highest-priority recommendations:** (1) fund the golden corpus to the declared 40/25 target before any further prompt/repair changes; (2) add per-field accuracy reporting to the evaluation script; (3) surface evidence snippets and the quality service in review UIs; (4) design the product-profile plugin for real before the first new product forces it under deadline pressure.

## 2. Current pipeline map (as observed)

```
Upload (Streamlit direct | web durable job)
  → [web only] size/magic/encryption/≤500-page gates, SHA-256, quarantine artifact, malware port
  → ExtractionRun created (durable, pre-cache)
  → Local JSON cache lookup (.cache/extraction_cache/, key = CACHE_VERSION + scope + PDF SHA-256)
  → Gemini file upload + optional 300s context cache
  → Routing: regex hints on pages 0–1 (pypdf text) → optional LLM classify → taxonomy
      document_type → extraction_goal: full_policy | coi_summary | endorsement_summary (quotes: stop)
  → ONE extraction call: composed prompt (global principles + null rules + product scope block
      + minified coverage registry + carrier hints ≤2 bullets) + JSON response schema
  → Parse → postprocess → assembly: ontology validation, ~25 deterministic repairs
      (GL flat limits, memo cargo/reefer, memo phys-damage, coverage backfill, text candidates),
      derived flat limit display, warning-only coverage signal audit, local evidence matching
  → Cache save → review UI (Streamlit side-by-side PDF, or web review workspace)
  → PolicyReviewService: duplicate detection, diff preview, noop short-circuit, save
  → Persistence: Policy + Coverage/Vehicle/Driver rows, Document + ExtractedField provenance,
      correction deltas, PolicyMaster/Term/Transaction lifecycle
```

Where the concepts you asked about live: **ontology** = `core/coverage_ontology.py` (21-code registry, validated at assembly); **hints** = two things — deterministic routing hints from early-page text, and carrier prompt bullets from `data/carrier_hints.json`; **prompts** = `modules/extraction/prompts.py` (387 lines, section-composed, ~1,100–1,800 tokens rendered); **parsing** = pypdf text for hints/repairs/evidence only, never as the extraction source; **persistence** = normalized coverage rows as the single source of limit truth, with flat `policy.*` strings derived for display.

Unclear/missing details identified: the `compare_mode` (`structured`/`flat`) golden metadata is documented and tested but `compare_extraction` never branches on it; `pdf_ops.create_slice` exists but is dead code; 4 of 5 manifest PDFs are absent from this checkout.

## 3. Strengths (preserve these)

- **Canonical limits contract.** Integer coverage rows + `limit_structure` as truth, flat display derived in one place — this is the right answer to insurance limit chaos, and it's enforced (slash-limits rejected by `coerce_limit_int`, tests fail on string-vs-int).
- **Provenance discipline.** Every attempt creates an `ExtractionRun` (model, contract version, fingerprint, tokens, cost, latency, bounded steps); `ExtractedField` keeps raw vs saved value with a correction flag; telemetry is PII-redacted by design; noop re-extraction creates zero duplicate rows.
- **Honest correction semantics.** Only canonical differences between original and saved count as corrections — model confidence and unchanged saves are explicitly never treated as verified truth. Most teams get this wrong.
- **Cache-version hashing.** `CACHE_VERSION` derives from prompts + schemas + every repair/assembly module + models + contract, so stale cache bugs after logic changes are structurally impossible.
- **Cost controls.** Daily budget gate, per-call usage/cost/latency logging, evaluation reads costs from durable runs (counting the routing call, not just the extraction call).
- **Hallucination posture.** Temp 0, schema-constrained output, "null for absent," ontology rejection of invalid coverage rows, `$0`→null cleaning, conservative fill-only-if-empty repairs.

## 4. Weaknesses and risks

**Accuracy:** confidence is entirely model-asserted with no post-hoc verification; the signal audit catches *missed* coverages but nothing systematically catches *invented* scalars (a hallucinated premium or date with "high" confidence passes untouched unless a reviewer notices); coverage backfill can amplify a wrong flat field into a wrong coverage row; known coverage-recall failures on Progressive declarations remain untriaged in the goldens.

**Modularity:** repair modules are keyed to specific carrier layouts (GEICO memo slash-pair *positions*, header-collapse patterns) — a GEICO template change silently breaks them; product logic lives in global assembly conditionals rather than the profile hook; ontology/schema enums are duplicated (`_FAMILY_ENUM` in schemas vs ontology classes).

**Scalability:** two full-document model calls possible per PDF with no page selection — a 500-page bound policy pays full token cost for data on 3 pages (`create_slice` was built for this and never wired); duplicate detection scans all policies; Streamlit extraction blocks the session.

**Data quality:** no cross-field validation (expiration > effective is unchecked); dates coerced with `errors="coerce"` (silent nulls); scanned PDFs silently lose hints, repairs, audits, and evidence — quality degrades invisibly.

**Review:** evidence `matched_text` is captured but reviewers only ever see "Found on Page N," and only on ~5 fields; no jump-to-page or highlight; batch skip-review auto-saves without human eyes.

**Maintenance:** each carrier quirk becomes a permanent regex; cache-version hashing means every repair tweak invalidates all caches (correct but costly); the 19-file product-add surface guarantees drift without a plugin boundary.

**Security/privacy:** `.cache/extraction_cache/` holds full PII-bearing extraction JSON with **no TTL or purge**; production malware scanning is a fail-closed stub (no real engine); Streamlit intake has no size/encryption/page gates (web path does); PDFs flow to Google's Files API + 300s context cache — fine if accepted, but should be an explicit documented data-processing decision.

## 5. Field extraction assessment

Handled well: policy number, carrier, dates, insured name (critical-field compare, normalization, duplicate keying); VIN/GVW (strict pattern, invalid preserved for review rather than dropped); NAIC (registry resolution from carrier/underwriter); auto liability limits (CSL/split supremacy rules, alias resolution).

Error-prone fields needing stronger anchoring:
- **GL aggregates and cargo/reefer flats** — intentionally owned by text repair rather than the model because the model gets them wrong; on scanned PDFs the repairs vanish and the weak model path is all that remains.
- **Premium** — has an audit flag (premium-vs-fleet) but no evidence anchoring; a plausible wrong number is invisible.
- **UM/UIM and rental limits** — the documented Progressive recall failures.
- **Addresses** — split fields with essentially no normalization; will be a problem for home insurance.
- **Underwriter/NAIC on review** — shown with neither confidence badge nor page evidence.

The general rule I'd apply: any field that a deterministic repair exists for is by definition a field the model is unreliable on — those (GL, cargo, reefer, comp/coll deductibles) should be first in line for evidence-required extraction or verification passes.

## 6. Ontology and schema assessment

The ontology is **appropriately structured but deliberately narrow**: registry-of-codes with family/LOB/limit-structure/allowed-limits and strict validation is the right shape, and 21 codes with strict parity checking beats a sprawling permissive taxonomy. Three concerns: it's hardcoded Python (fine at this scale; will want a data-driven registry with review workflow as products multiply); `limit_structure` is rehydrated from the registry at read time rather than persisted, so a future registry change reinterprets historical rows retroactively; `PROPERTY` and `WORKERS_COMP` LOBs exist as empty stubs — scaffolding, not support.

The canonical schema **can** support new P&C products structurally (coverage rows + `extraction_extras` overflow absorb a lot), but home (property schedules, dwelling/contents coverages, mortgagee interests) and especially life (no vehicles, no coverages in this sense, beneficiaries, cash values) do not fit the Policy/Coverage/Vehicle/Driver shape. Workers' comp (class codes, payroll, employer's liability limits, experience mods) is in between. Life insurance would be schema surgery; treat it as a separate product family, not an ontology extension.

## 7. Prompt and hint assessment

Prompts are in good shape: section-composed, product-scoped via `_get_policy_scope_block` plus a policy-type-filtered minified registry, ~1,100–1,800 tokens rendered — neither brittle monolith nor vague. Weaknesses: no few-shot document→JSON examples (the cheapest accuracy lever untried); the `unreliable_fields` prompt block is a permanently empty placeholder — the machinery to say "for GEICO memos, cargo_limit is frequently wrong; double-check it" exists and is fed nothing, even though correction data that could populate it is in the database (the repo forbids *runtime confidence* feedback, which is right, but *curated, versioned* per-carrier field warnings derived from correction analytics would honor the spirit of that rule); carrier hints are capped at 2 bullets from a static JSON with no authoring workflow.

On strategy: **schema-first one-shot is correct for this document class and should be kept as the primary pass.** The upgrade path is not multi-pass-everything; it's a *targeted second verification pass* (see §11) for low-confidence or repair-owned fields, and page-scoped extraction for huge documents. Hints should stay two-tier (deterministic routing + curated prompt context) but gain versioning and provenance.

## 8. Modularity assessment

- **New document type** (e.g., binder, loss run): moderate — taxonomy entry, classifier enums, hint signals, possibly a new prompt/schema/dispatch entry. ~5–7 files, well-trodden.
- **New product type**: hard — ~19 files (classification enums, prompts, ontology codes/constraints, vocabulary, normalization aliases, assembly, flat-limit slots, COI payload, persistence, both UIs, goldens, docs). This is the extensibility bottleneck.
- **Plugin architecture: yes, and the skeleton exists.** `ProductProfile` should be promoted from stub to the real boundary. Recommended module contract per product: response schema fragment, coverage registry subset + vocabulary, prompt scope block, deterministic validate/enrich hook (where product-specific repairs live, instead of global assembly conditionals), flat display/summarizer mapping, and fixture requirements. The certification gate ("a product must supply schema, registry, prompt scope, validation hook, fixtures before certified") is already written in the docs — enforce it in code so `extraction_assembly.py` stops accreting product `if` branches.
- **Repair modules** should move behind the same profile hook, keyed by (carrier, document type, product) with recorded provenance — which they already emit into `extraction_audit`; the missing piece is ownership/boundary, not observability.

## 9. Human review workflow assessment

What exists is better than average: side-by-side PDF, editable form, confidence badges (⚠️/◐), duplicate/relationship/customer-resolution decisions, diff preview, noop detection. Concrete upgrades, in value order:

1. **Show the captured `matched_text` snippet** in field help — the data already exists; today reviewers get only a page number, and only on ~5 fields. Extend evidence help to insured name, address, NAIC, underwriter, and all limit fields.
2. **Absence of evidence should be visible.** A field with no evidence match and low confidence is the field most likely wrong; render that state distinctly rather than identically to verified fields.
3. **Jump-to-page** in the PDF viewer from a field's evidence (both PDF viewers can do this).
4. **Prioritize reviewer attention**: order/highlight fields by (low confidence + no evidence + historically-corrected-per-carrier from `ExtractionQualityService`) instead of a fixed form order.
5. Corrections storage is already right (raw vs normalized, canonical-diff-only). The missing half is *reuse*: a quality dashboard, and a periodic curation loop feeding `unreliable_fields`/carrier hints.
6. Reconsider batch skip-review auto-save — at minimum route low-confidence or signal-warning documents to mandatory review.

## 10. Testing and evaluation plan

Current state: strong deterministic unit coverage (ontology, compare, corrections, runs — 12+ extraction test files), but the accuracy layer is scaffolding: 5/40 sanitized fixtures, 0/25 private holdouts mounted, carrier-weighted critical-field compare only, collections compared by count tolerance, failures recorded without field names, no CI accuracy gate on PRs.

Recommended plan:
- **Corpus**: fill the declared 40 sanitized + 25 private-holdout target with a coverage matrix across (document type × product × carrier × digital/scanned). Add scanned/rasterized variants of existing goldens — currently zero scanned coverage despite it being the weakest path. Add adversarial fixtures: multi-policy certificates, 100+ page bound policies, encrypted, image-only.
- **Metrics**: extend `run_extraction_evaluation.py` to emit per-field precision (correct/total per field name), rolled up by document type, product, and carrier — the compare machinery already produces field-level errors; they're just discarded into `{carrier, kind}`. Persist each evaluation run's results keyed by `contract_version`/`config_fingerprint` so drift after a model or prompt change is a diff, not a feeling.
- **Field- and document-level targets**: define release SLAs per critical field (e.g., policy number ≥99%, limits ≥97% exact-integer) and gate the nightly job on them, not just `critical_error_count > 0`.
- **Regression strategy**: keep default CI deterministic (correct — no Gemini on PRs); make the nightly live job blocking for merges to the release branch once the corpus exists; treat every deterministic-repair change as requiring a golden that covers the layout it repairs.
- **Second source of truth**: correction rates from production (`ExtractionQualityService`) should be reported alongside golden accuracy — goldens measure the lab, corrections measure the field.

## 11. Recommended target architecture

Keep the shape; formalize the boundaries. Ideal end-to-end flow:

1. **Intake service** (exists on web path): validate → quarantine → scan → SHA-256 → durable job. Unify Streamlit onto the same gates.
2. **Document analyzer** (new, cheap, deterministic): per-page text density → digital/scanned flag; page-role heuristics to find declarations/COI pages; for >N pages, produce a page slice (revive `create_slice`) so the model call is scoped. Optional splitter for multi-document packages (page-range segments each fed to the pipeline as its own logical document).
3. **Classifier**: current three-layer routing is good; add the scanned flag and page-slice metadata to the routing decision.
4. **Extractor**: one-shot schema-constrained call per logical document, prompt assembled from *product profile* + document goal + curated carrier/field hints. Keep temp 0 and JSON schema mode.
5. **Verifier (the one genuinely new stage)**: a second, cheap, tightly-scoped model call *only* for fields flagged by rules — low confidence, no local evidence, repair-owned fields, signal-audit warnings — asking "confirm or null these specific values against the document," with page-scoped context. This converts the current warning-only audit into recovered accuracy without multi-passing everything, and its trigger rate is itself a quality metric.
6. **Repair/enrich**: deterministic repairs stay, but owned by product/carrier profiles with declared applicability, versioned, each backed by a golden.
7. **Canonicalizer + persistence**: unchanged — this layer is right.
8. **Review**: evidence-first UI as in §9.
9. **Learning loop**: corrections → quality service → monthly curation → versioned hint/`unreliable_fields` updates (which auto-bump cache version) → measured against goldens. Human-curated, not auto-fed.

Data contracts to formalize: a versioned `ExtractionPayload` schema ID stamped on saved payloads (today evolution is implicit in code); a `ProductProfile` interface as described in §8; a `RepairRecord` contract (already de facto in `extraction_audit` — name it). Orchestration: the durable job/outbox/worker infrastructure from the web migration is exactly the right substrate — extraction is already routed through it; keep Gemini off the HTTP path as it is now.

## 12. Prioritized roadmap

**A. Immediate (days–weeks each, low risk):**

| # | Action | Impact / effort |
|---|--------|-----------------|
| A1 | Show evidence snippets + extend evidence/confidence to all key fields in review UIs | High / Low — data already captured |
| A2 | Per-field accuracy in `run_extraction_evaluation.py` output (stop discarding field names) | High / Low |
| A3 | TTL/purge for `.cache/extraction_cache/` (PII at rest, unbounded) | Medium / Low |
| A4 | Unify Streamlit intake onto `validate_pdf_structure` gates | Medium / Low |
| A5 | Cross-field validation: expiration > effective, term-length sanity, date-parse failure surfaced not silently nulled | Medium / Low |
| A6 | Explicit Gemini request timeout (today only string-matched "timeout" retries) | Low / Trivial |
| A7 | Surface `ExtractionQualityService.correction_summary` in an admin view | Medium / Low |
| A8 | Add 2–3 few-shot examples to the full-policy prompt; measure against goldens | Potentially high / Low — blocked on A2+B1 to measure |

**B. Next phase (weeks–months):**

| # | Action | Impact / effort |
|---|--------|-----------------|
| B1 | **Fill the golden corpus to 40/25** incl. scanned variants; make nightly live eval gating | Critical / Medium — prerequisite for everything else |
| B2 | Promote `ProductProfile` to a real plugin boundary; move product conditionals + repairs behind it | High / Medium |
| B3 | Page-scoped extraction for large PDFs (revive `create_slice` behind the analyzer) | High cost-saving / Medium |
| B4 | Curated `unreliable_fields`/carrier-hint loop driven by correction analytics (versioned, human-approved) | High / Medium |
| B5 | Evaluation result persistence + drift diffing keyed by contract fingerprint | High / Medium |
| B6 | Reviewer attention ranking (confidence × evidence × correction history) | Medium / Medium |
| B7 | Real malware scanning engine for production | Required for prod / Medium |

**C. Strategic (quarters):**

| # | Action | When justified |
|---|--------|----------------|
| C1 | **Verifier second pass** for flagged fields (§11 step 5) | After B1 proves where accuracy is lost; likely the single biggest accuracy lever |
| C2 | Multi-document package splitter + page-role classifier | When mixed packages become a real intake pattern |
| C3 | OCR/hybrid layout fallback (only if scanned-PDF accuracy measured in B1 proves inadequate — Gemini vision may suffice; don't build speculatively) | Data-driven decision |
| C4 | Data-driven ontology registry with authoring/review workflow | When product count > ~4 |
| C5 | New product families (WC → home → life) via B2 plugin, each with its own schema fragment and fixture gate; life as a separate product family, not an ontology stretch | Per product roadmap |
| C6 | Full agentic/multi-pass redesign | **Not recommended now** — the one-shot + verifier + deterministic-repair architecture is cheaper, more auditable, and better suited to regulated insurance data than an open-ended agent loop; revisit only if C1 fails to close the accuracy gap |

**Sub-agent workstreams for execution** (mirroring how this audit was run): the seven you proposed map cleanly — I ran five (parsing/intake, domain modeling, prompting, validation/QA, review+ops) whose findings are merged above; a Security/Compliance workstream was substantially covered in the earlier platform audit (its extraction-specific remainder: cache TTL A3, malware B7, Gemini data-processing documentation); a dedicated Database/Architecture workstream is only needed when B2/C4 start. For future execution, assign each roadmap item to a worker with the file lists above; keep golden authoring (B1) human-owned since it defines ground truth.

## 13. Open questions

1. **Scanned-PDF volume**: what fraction of real uploads are image-only? This decides whether C3 (OCR/hybrid) is urgent or unnecessary — currently unmeasurable because nothing tags runs with a scanned flag (cheap to add).
2. **Where are the 4 missing golden PDFs?** The manifest declares 5; only Kimpho's PDF is in this checkout. If they live only on one machine, the evaluation baseline is fragile.
3. **Multi-document packages**: is "one PDF = one document" an accepted product constraint or a gap users hit? Determines C2 priority.
4. **Gemini data-processing posture**: is sending full policy PDFs (PII) to the Gemini Files API + context cache covered by an explicit data-processing agreement/decision? Should be recorded in `docs/SECURITY.md` either way.
5. **Product roadmap order**: WC vs home first materially changes ontology design (WC fits the registry pattern; home needs property schedules). B2's plugin interface should be shaped by whichever is actually next.
6. **`compare_mode` intent**: `structured`/`flat` is documented and stored in golden `_meta` but unused by `compare_extraction` — dead metadata or unfinished feature?
7. **Batch skip-review policy**: is unreviewed auto-save an accepted risk for high-confidence documents, or should signal warnings/low confidence force review?
8. **Repair-layer ownership**: is the team content that GEICO memo accuracy depends on layout regexes that a carrier template change silently breaks — or should those documents be first in line for the C1 verifier pass?