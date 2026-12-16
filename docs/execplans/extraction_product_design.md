# Extraction product and coverage design (Milestone 3d)

Status: proposal for review by the maintainer, 2026-11-28. This is the Phase 1 design note of Milestone 3d in `docs/execplans/extraction_library.md`. It is local-only, like every file in this folder.

Inputs:
- four research reports: the IVANS developer portal, industry models (ACORD concepts, the Guidewire product model, NAIC, ISO, open models), AMS and policy-data aggregator APIs, and our inventory at `27351174`;
- the PR #164 ("Phase 0") design digest and review. Section 1b below is built on #164's ontology, as the maintainer asked.

The full research notes are in the local-only file `docs/execplans/extraction_product_design_research.md`.

Licensing: this design borrows structure only. It does not ship ACORD element names, ACORD code lists, ACORD layouts or ISO form text. All codes and the limit vocabulary are our own literal names. External codes, where a document prints them, are kept as opaque strings.

## 1. The problem in one paragraph

Today one flat `COVERAGE_REGISTRY` (28 codes) holds every coverage. Which products may use a code is decided in three places that disagree: `POLICY_TYPE_CONSTRAINTS`, the vocabulary `policy_types` tuples, and default-allow for any unconstrained product. Aliases come from three more places. Limits are fixed to five auto/GL keys plus one deductible, and the only scope is `vehicle_vin`. About 25 shared files branch on product names. `core/coverage_ontology.py` imports from the commercial-auto module. Every product except personal auto silently gets the commercial-auto schema. The products we want next (GL, WC, property, BOP, umbrella, cargo, homeowners, inland marine) cannot be added cheaply, safely or in isolation.


## 1b. Building on PR #164 ("Phase 0")

The maintainer's own earlier work is PR #164 (`fix/phase0-extraction-correctness`), and this design builds on top of it.

**What #164 adds to the coverage model:**
- **New codes:** `MI_PPI` (family `other`), `UIM_PD`, `BOBTAIL_LIAB` and `UNLADEN_LIAB`.
- **A new family, `non_trucking_liability`,** which now holds `NTL`, `BOBTAIL_LIAB` and `UNLADEN_LIAB`.
- **`allowed_limit_structures`:** a coverage may accept CSL as well as per-occurrence plus aggregate.
- **`MED_PAY` allowed on general liability.**
- **About 25 new aliases.**
- **An ACORD 25 safeguard:** NTL never fills the Primary Auto Liability slot.
- **`register_validation_code`,** so products can add reason codes.
- **A 723-line personal auto validator.**

With #164, the inventory is 33 coverage codes in 9 families.

**What #164 teaches the design:**
1. **A family names a coverage's role, not only what it attaches to.** NTL attaches to a vehicle on an auto policy, yet it must never satisfy "has auto liability". Each definition therefore carries `family` (its role) next to `line_tag`, and summaries select by family, never by line.
2. **Family must be resolved from the code when read, not trusted from stored rows.** Moving NTL to a new family left every consumer checking `family == non_trucking or code in NON_TRUCKING_CODES`. The NTL code set is now written out four times. In the catalog, the code determines the family, and the registry is the only place that holds the mapping.
3. **"Default structure plus allowed structures" belongs in `LimitShape`.** #164's `allowed_limit_structures` becomes an alternative in the shape's terms, and `LimitShape.legacy_structure` keeps today's default.
4. **Allowance by whole family is too coarse.** #164 added the whole `other` family to both auto products to admit `MI_PPI`, so every future `other` code is admitted silently. In option C, a product lists codes through `CoverageUsage`, and a whole family is never implied.
5. **Downstream mapping needs a stable presentation key.** The ACORD 25 rules are hand-coded in about seven files. Each `CoverageDefinition` gets a `presentation_key` (for example `primary_auto_liability`, `contingent_auto_liability`, `auto_med_pay`, `gl_med_expense`), and the app's COI module maps keys to certificate sections. The catalog never names ACORD sections.
6. **One code serving two concepts is a smell.** `MED_PAY` now means both auto Medical Payments and GL Medical Expense. The proposal is a separate `GL_MED_EXPENSE` definition in the general-liability family, with the legacy `MED_PAY` usage on GL kept through a migration alias until the COI mapping moves to the presentation key (open question 10).
7. **Reason codes should be declared, not registered at import time.** `register_validation_code` is process-global, depends on import order, sorts alphabetically, and can reject saved summaries in processes that never imported the module that registered the code. Each product's `validators.py` exports `REASON_CODES = ((code, severity, priority), ...)` instead. `build_registry()` collects them, fails on collisions, and orders them explicitly.
8. **The personal auto validator should be composed, not forked.** It is about 240 lines different from a copy of the commercial validator. The shared checks (presence, policy views, dates, VIN, NAIC, coverage registry and limit structure) move to `policyextract/validation/rules.py`, and each product composes them. This also removes #164's limit-structure divergence. This was already step 2 of the folded Personal Auto plan.

**#164 must be fixed before it lands.** The review on 2026-11-28 had two skeptics per finding, and both upheld these:
- The new standalone "business auto" phrase routes umbrella, CGL, BOP and package documents as commercial auto, ahead of their own hints. It should be a co-signal only, or checked after the other lines' hints.
- The personal auto validator blocks saves the base accepted. The fix: drop `application` from the documents that require a policy number, make missing carrier, insured and expiration a `WARNING` (REVIEW), and decide how pre-1981 VINs are treated.
- NTL rows labeled with the old `auto_liability` family are now rejected. Realign the family from the registry, with an audit note.
- An NTL row with no dollar limit makes COI generation fail with an error the UI cannot clear. Make it a warning while the UI cannot set NTL.
- "deadhead" is aliased to bobtail; it should be unladen.
- The declarations block of the full-policy prompt was rewritten, which #164's description does not mention. It dropped guidance such as "Capture the entity name exactly as printed" and added a malformed `insured_zip & state` line. Revert it, or state it and measure it.

A trial merge into the #166/#168 stack shows exactly one textual conflict (`tests/test_product_profiles.py`). The replay oracle also shows #164's effect precisely:
- 7 of the 10 request digests change, all prompt or schema only;
- every result hash changes, only by the two new flat keys `has_non_trucking_liability` and `non_trucking_liability_limit`;
- usage is unchanged.

Refreezing is about an hour of mechanical work. The order is: fix #164, merge it to `main`, merge `main` into #166 and #168 and refreeze with a recorded reason, then continue Milestone 2 Batch B, so the ontology move carries #164's version.

## 2. Three design options

### Option A: flat code registry with product allowlists (today, extended)

**Structure.** One global dict of `CoverageDefinition` keyed by code. Each product package declares an allowlist (codes or families, plus forbidden codes). The registry also gains a richer limit-key set and an optional `scope` field.

**Today's inventory.** Almost a straight transcription: the 28 entries stay, and the allowlists move from `POLICY_TYPE_CONSTRAINTS` into the CA and PA packages.

**New products.** For GL, add `GL_*` codes and new limit keys to the shared dict, plus a GL allowlist. For WC, add `WC_STATUTORY` and three EL codes, plus new keys such as `each_accident`, `disease_each_employee` and `disease_policy`. Each product's keys widen the one shared limit object, so the object grows a column per product.

**Migration risk.** Low. **Cost.** About 3 to 5 days.

**Weakness.** Limit shape stays encoded in the code (CSL vs split). There is no line container for BOP or a commercial package, and attachment is a bolted-on string. Shared definitions are still edited by every product, which is the coupling we want to remove.

### Option B: Guidewire-like product -> line -> coverage pattern -> coverage term

**Structure.** A `Product` holds `PolicyLine`s. A line holds coverable types. A `CoveragePattern` is placed on coverable types and carries `CoverageTermPattern`s of type option, package or direct. Exclusions and conditions are clause kinds. Editions are effective-dated.

**Today's inventory.** It has to be re-modelled: `AUTO_LIAB_CSL` and `AUTO_LIAB_BI/PD` collapse into one liability pattern with alternative terms, and the same happens for UM/UIM.

**New products.** Clean for both tests. GL is a CGL line with a Coverage A/B/C pattern and an occurrence/aggregate term set. WC is a WC line with a statutory pattern, an EL pattern and state coverables.

**Migration risk.** High. Codes change meaning, so the replay oracle, the canonical contract, the DB `coverages` table, the COI slots and every persisted revision change together. **Cost.** About 4 to 6 weeks, plus a canonical/DB migration.

**Weakness.** It is the policy-administration scale that AGENTS.md warns against ("Do not build a generic document extraction platform"). Availability and existence rules matter for selling a policy, not for reading one.

### Option C (hybrid): shared coverage catalog plus product packages that select and constrain it

**Structure.**
- A catalog of shared families. Each family module defines `CoverageDefinition`s (code, family, display name, limit shape, aliases, text patterns) and named `LimitShape`s built from a closed `LimitTerm` vocabulary.
- Product packages hold no definitions of shared coverages. Each one ships a `ProductManifest` that lists `LineUsage`s. A line usage lists `CoverageUsage`s, each saying which catalog code is used, at which attach levels, and with which narrowed shape.
- A product may add product-only definitions in its own namespace.
- The registry is assembled from the catalog plus the enabled manifests. It refuses to load on any conflict.

**Today's inventory.** The 28 codes are transcribed verbatim into families. CA and PA become manifests, and the legacy constraint, vocabulary and alias views are generated from them (section 5).

**New products.**
- GL: a `general_liability` package with one line `cgl`. It uses `CGL_OCCURRENCE_LIABILITY` from the shared liability family (section 4.2), plus personal and advertising injury, medical expense and damage to premises rented, all attached at `line`.
- WC: a `workers_comp` package with line `wc`. It uses `WC_STATUTORY` (shape `statutory`: no amount, descriptor required) and `EMPLOYERS_LIABILITY` (shape with `each_accident`, `disease_each_employee` and `disease_policy_limit`), both at `line`. Class-code exposures are risk units at level `class_code`. Covered states are a `covered_states` array on the line, not containers of coverages; IVANS had to undo that nesting in IDM 2.0.
- `EMPLOYERS_LIABILITY` lives in the catalog, so a later umbrella or GL stop-gap endorsement can reference it without copying it.

**Migration risk.** Low to medium. The scaffold can be built with byte-identical outputs; the new semantics land later behind deliberate version bumps. **Cost.** About 2 to 3 weeks for the scaffold in 5 to 7 PRs. After that, about 1 week per product, mostly prompts, validators and evaluation.

## 3. Recommendation: Option C

1. **It matches the brief literally.** Shared families are defined once and referenced. Products are separate packages that cannot see each other. The registry is built from the modules and fails on conflict.
2. **It is the consensus shape at the right weight.** It takes Socotra's "define once, reference by name" and Microsoft CDM's `CoverageLOB` binding, plus Guidewire's placement on coverable types, and leaves out Guidewire's availability engine.
3. **It supports zero-change migration.** Today's codes, including their quirks, become catalog entries unchanged, and the old structures become generated views. Option B cannot keep results identical.
4. **It leaves room to grow.** Typed limit terms and attach levels are in the catalog from day one. The canonical and DB shapes adopt them only when a product needs them, through a new Alembic migration and a contract version bump.

## 4. The recommended design

### 4.1 Package layout

```text
policyextract/
  catalog/                      # shared, product-neutral; no product names
    __init__.py                 # CATALOG_VERSION, iter_families()
    types.py                    # CoverageDefinition, LimitShape, LimitTerm, AttachLevel, ...
    terms.py                    # closed LimitTermKind / DeductibleBasis vocabulary
    shapes.py                   # named LimitShapes (csl, split_bi, occurrence_aggregate, statutory, ...)
    families/
      auto_liability.py         # AUTO_LIAB_CSL, AUTO_LIAB_BI, AUTO_LIAB_PD, HIRED_AUTO, NON_OWNED_AUTO
      non_trucking.py           # NTL, BOBTAIL_LIAB, UNLADEN_LIAB (role: contingent auto liability; from #164)
      motorist.py               # UM_BI, UM_CSL, UM_PD, UIM_BI, UIM_CSL, UIM_PD
      physical_damage.py        # APD, COMP, COLL, GAP, TRAILER_INTERCHANGE_*, COLL_WAIVER, TOWING*, RENTAL
      medical.py                # MED_PAY, PIP
      general_liability.py      # GL_OCCURRENCE, GL_AGGREGATE, GL_PRODUCTS_COMP_OPS (+ later CGL_*)
      cargo.py                  # CARGO_LEGAL_LIAB, CARGO_REEFER (inland-marine family later)
      employers_liability.py    # later: WC_STATUTORY, EMPLOYERS_LIABILITY
      property.py               # later: BUILDING, BPP, BUSINESS_INCOME
    unmapped.py                 # UNMAPPED definition + MappingStatus
  registry/
    builder.py                  # build_registry(enabled) -> Registry; raises RegistryConflictError
    legacy_views.py             # generates COVERAGE_REGISTRY, POLICY_TYPE_CONSTRAINTS, vocabulary, alias_map
    capabilities.py             # capability flag names shared code may test
    diff.py                     # manifest/catalog diff (added/removed codes, usages, shapes)
  products/
    __init__.py                 # ENABLED_PRODUCTS discovery; no product logic
    commercial_auto/
      manifest.py  schema.py  prompts.py  routing.py
      validators.py  verification.py  evaluation.py  VERSION
    personal_auto/              # same files; validators land via the folded PA plan
    legacy_stubs/
      manifest.py               # bop, commercial_package, umbrella, motor_truck_cargo,
                                # general_liability, unknown: today's behaviour, capability flags only
tests/
  products/<product>/replay/    # per-product frozen replay cases (the M1 oracle, partitioned)
  products/<product>/test_validators.py
  catalog/test_registry_parity.py      # generated legacy views == frozen snapshot
  catalog/test_boundaries.py           # AST: no product names or products.* imports outside products/;
                                       # no products.X -> products.Y imports
```

Rules enforced by tests:

- Only `products/` may contain product ids.
- Shared code asks capabilities, never names. For example, `registry.has_capability(policy_type, "gl_flat_limit_repair")` replaces `policy_type in {"commercial_auto", "general_liability", "bop", "commercial_package"}`.
- Catalog modules import only `catalog.types`.
- A product may import `catalog` and `registry.capabilities` but never another product.

### 4.2 Core types

```python
class AttachLevel(StrEnum):      # where a coverage may sit (IVANS tree level / Guidewire coverable)
    POLICY = "policy"; LINE = "line"; STATE = "state"; VEHICLE = "vehicle"
    DRIVER = "driver"; LOCATION = "location"; BUILDING = "building"
    CLASS_CODE = "class_code"; SCHEDULED_ITEM = "scheduled_item"

class LimitTermKind(StrEnum):    # closed, our own words (IVANS appliesTo, but not free text)
    PER_PERSON = "per_person"; PER_ACCIDENT = "per_accident"; PER_OCCURRENCE = "per_occurrence"
    COMBINED_SINGLE = "combined_single_limit"; AGGREGATE = "aggregate"
    PRODUCTS_COMPLETED_OPS_AGGREGATE = "products_completed_ops_aggregate"
    EACH_ACCIDENT = "each_accident"; DISEASE_EACH_EMPLOYEE = "disease_each_employee"
    DISEASE_POLICY_LIMIT = "disease_policy_limit"; PER_LOCATION = "per_location"
    PER_BUILDING = "per_building"; PER_ITEM = "per_item"; BLANKET = "blanket"
    STATUTORY = "statutory"; RETENTION = "retention"

@dataclass(frozen=True)
class LimitTerm:
    kind: LimitTermKind
    unit: Literal["money", "percent", "days", "count"] = "money"
    legacy_key: str | None = None          # projection onto today's five limit keys

@dataclass(frozen=True)
class LimitShape:
    name: str                              # "csl", "split_bi", "occurrence_aggregate", "statutory", ...
    legacy_structure: str                  # today's LimitStructure value, kept for parity
    required: tuple[LimitTerm, ...]
    optional: tuple[LimitTerm, ...] = ()
    descriptor_allowed: bool = True        # "Statutory", "Included", "Unlimited"
    deductible_required: bool = False
    rules: tuple[str, ...] = ()            # named deterministic checks, e.g. "aggregate_gte_occurrence"

@dataclass(frozen=True)
class CoverageDefinition:
    code: str                              # immutable once released
    family: str
    display_name: str
    shape: LimitShape
    concept: str                           # groups shape variants: UM_BI and UM_CSL -> "motorist.um.bodily_injury"
    kind: Literal["coverage", "discount", "surcharge", "fee", "exclusion", "condition"] = "coverage"
    line_tag: str = ""                     # today's LineOfBusiness value, for parity
    aliases: tuple[str, ...] = ()
    text_patterns: tuple[str, ...] = ()    # regex audit / candidate patterns
    default_levels: tuple[AttachLevel, ...] = (AttachLevel.POLICY,)
    superseded_by: str | None = None       # deprecate, never delete
    presentation_key: str = ""             # stable key the app maps to COI/report sections (lesson 5 of #164)

@dataclass(frozen=True)
class CoverageUsage:                       # a product's binding to a catalog code (CDM CoverageLOB)
    code: str
    levels: tuple[AttachLevel, ...]        # must be a subset of definition.default_levels unless widened explicitly
    shape_override: LimitShape | None = None   # may narrow, never widen
    product_aliases: tuple[str, ...] = ()
    requires_limit: bool = False

@dataclass(frozen=True)
class LineUsage:
    line_id: str                           # "auto", "cgl", "wc", "property"
    lines_kind: Literal["personal", "commercial"]
    risk_units: tuple[AttachLevel, ...]
    coverages: tuple[CoverageUsage, ...]

@dataclass(frozen=True)
class ProductManifest:
    product_id: str
    version: str                           # e.g. "2026.11.28.1"
    status: Literal["enabled", "legacy_stub"]
    composition: Literal["monoline", "package", "bundle"]
    lines: tuple[LineUsage, ...]
    capabilities: frozenset[str]
    validators: tuple[Callable, ...]       # required, non-empty when status == "enabled"
    verifier: Callable | None
    evaluation: "EvaluationConfig"
    naic_toi_hint: str | None = None       # paraphrased taxonomy anchor, not the matrix

@dataclass(frozen=True)
class ExtractedCoverageRef:                # the unmapped path, on the LLM row and later in the canonical contract
    raw_label: str                         # mandatory, the document's own words
    raw_code: str | None
    raw_limit_text: str | None
    mapping_status: Literal["mapped", "alias_mapped", "unmapped", "ambiguous"]
```

`build_registry()` raises `RegistryConflictError` when:
- two families define the same code;
- an alias resolves to two codes within one product;
- a usage names an unknown code;
- a `shape_override` widens the base shape;
- an `enabled` product has no validators;
- a usage level falls outside the definition's levels;
- two products' `product_aliases` collide on a shared code with different targets.

### 4.3 Example: UM bodily injury, shared by personal and commercial auto

```python
# catalog/families/motorist.py
UM_BI = CoverageDefinition(
    code="UM_BI", family="uninsured_motorist", display_name="Uninsured Motorist BI",
    shape=shapes.SPLIT_BI,                 # required per_person + per_accident; legacy_structure "split"
    concept="motorist.um.bodily_injury",
    line_tag="auto",
    aliases=("uninsured motorist bodily injury", "um bi", "uninsured motorists - bodily injury"),
    text_patterns=(r"\buninsured\s+motorists?\b.*\bbodily\b",),
    default_levels=(AttachLevel.POLICY, AttachLevel.STATE, AttachLevel.VEHICLE),
)
UM_CSL = CoverageDefinition(code="UM_CSL", ..., shape=shapes.CSL, concept="motorist.um.bodily_injury")

# products/personal_auto/manifest.py
CoverageUsage("UM_BI", levels=(AttachLevel.POLICY, AttachLevel.VEHICLE))   # per-vehicle UM in some states

# products/commercial_auto/manifest.py
CoverageUsage("UM_BI", levels=(AttachLevel.POLICY, AttachLevel.STATE))
```

The definition, aliases and patterns exist once. Each product says where the coverage may attach. The shared `concept` lets a later contract version merge `UM_BI` and `UM_CSL` into one coverage with alternative shapes, as Guidewire does, without breaking codes now. Stacking (`is_stacked`) becomes a typed per-product coverage extension (`commercial_auto.is_stacked`), tri-state as in Canopy.

### 4.4 Example: GL coverage with per-occurrence and aggregate limits

```python
# catalog/shapes.py
OCCURRENCE_AGGREGATE = LimitShape(
    name="occurrence_aggregate", legacy_structure="per_occurrence",
    required=(LimitTerm(LimitTermKind.PER_OCCURRENCE, legacy_key="per_occurrence"),),
    optional=(LimitTerm(LimitTermKind.AGGREGATE, legacy_key="aggregate"),
              LimitTerm(LimitTermKind.PRODUCTS_COMPLETED_OPS_AGGREGATE)),
    rules=("aggregate_gte_occurrence",),   # REVIEW, never BLOCK; P/CO aggregate is independent, not nested
)

# catalog/families/general_liability.py
CGL_OCCURRENCE_LIABILITY = CoverageDefinition(
    code="CGL_BI_PD", family="general_liability",
    display_name="General Liability - Bodily Injury and Property Damage",
    shape=shapes.OCCURRENCE_AGGREGATE, concept="gl.bodily_injury_property_damage",
    aliases=("each occurrence", "general aggregate", "commercial general liability"),
    text_patterns=(r"\beach\s+occurrence\b", r"\bgeneral\s+aggregate\b"),
    default_levels=(AttachLevel.LINE, AttachLevel.LOCATION),
)
```

Occurrence and aggregate are two terms on one coverage, not two coverages; IVANS and ACORD both do it this way. The legacy `GL_OCCURRENCE`, `GL_AGGREGATE` and `GL_PRODUCTS_COMP_OPS` stay as they are for commercial auto and the COI slots. The validator rule is deterministic and only raises REVIEW, because the products-completed operations aggregate is independent and defense sits outside limits.

### 4.5 Unmapped coverage path

- The prompt allows `coverage_code: "UNMAPPED"` with a required `raw_label` and `raw_limit_text`.
- Normalization keeps the row, never re-guesses it, and sets `mapping_status="unmapped"`.
- The validator emits `UNMAPPED_COVERAGE` (REVIEW) with a static message. The raw label stays in the result and is never logged.
- A label that matches two codes gives `ambiguous` (REVIEW, reason `AMBIGUOUS_COVERAGE_ALIAS`).
- None of the aggregators documents this path. They all publish closed enums with null fallbacks; we add the path deliberately.
- This replaces today's behaviour, where an unknown code becomes `INVALID_COVERAGE_CODE` and a rejected row. It is a contract change and lands after the scaffold (section 5, step 7).

### 4.6 Versions, oracles and evaluation per product

- Each package has a `VERSION`. `extraction_contract_fingerprint()` will include `CATALOG_VERSION` plus the version and schema digest of each enabled product.
- `registry/diff.py` prints added and removed codes, usages, levels and shapes between two refs, an idea taken from IVANS's risk-profile diff. CI posts it on PRs that touch `catalog/` or `products/`.
- Replay cases move under `tests/products/<product>/replay/`. A change in one product cannot re-freeze another's hashes; a catalog change shows up in every product that uses the code, which is the point.
- Evaluation baselines are keyed by `(product_id, product_version, catalog_version)`. `evaluation.py` declares critical fields and the fixture tier per product.

## 5. Migration from today's COVERAGE_REGISTRY with zero extraction-result changes

Every step is its own commit and must pass the replay oracle (31 cases) plus a new parity test.

1. **Freeze.** Snapshot the current `COVERAGE_REGISTRY`, `POLICY_TYPE_CONSTRAINTS`, `COVERAGE_EXTRACTION_VOCABULARY`, the normalization `alias_map`, the minified prompt registry JSON per policy type, and the response schema per policy type into `tests/catalog/fixtures/legacy_snapshot.json`.
2. **Transcribe.** Add the `catalog` types and families. Copy all 28 definitions verbatim, quirks included: `COMP`/`COLL` deductible_only but allowing `per_occurrence`; `MED_PAY` split with only `per_person`; `PIP` csl allowing `per_person`; cargo tagged `auto`; the redundant `AUTO_LIAB_CSL` display name. Each shape keeps `legacy_structure` and per-term `legacy_key`. Aliases are the union of the three sources, each tagged with its source so the generated views can reproduce each source exactly, order included.
3. **Manifests.**
   - `commercial_auto` is enabled, with all eight families, GL and cargo included, as today.
   - `personal_auto` copies today's family list and forbidden cargo codes. Its status is the open question in section 7.
   - `legacy_stubs` declares bop, commercial_package, umbrella, motor_truck_cargo and unknown as "unconstrained, legacy". general_liability keeps its GL-only constraint. The stubs also carry today's vocabulary `policy_types` widening as explicit usages. Default-allow survives, but it is now a named, visible stub instead of a silent fallback.
4. **Generate the views.** `registry/legacy_views.py` builds the old dicts from the registry. `core/coverage_ontology.py`, the vocabulary and the normalization alias map become thin views over it, which also removes the core-to-commercial-auto import. Parity test: generated == snapshot, byte for byte on the minified JSON.
5. **Capabilities instead of names.** Replace each product-name branch in the 25 files with a capability flag whose holder set equals today's set, one file per commit. The flags include `auto_liability_rules`, `gl_backfill`, `gl_flat_limit_repair`, `memo_cargo_reefer`, `memo_physical_damage`, `vehicle_schedule`, `lines_kind` and `schema_family`. Today's "every non-PA type gets the CA schema" rule becomes a `schema_family="commercial_auto"` flag on the stubs.
6. **Structured reasons and guards.** `validate_coverage` returns reason codes while keeping the same message text, so the commercial-auto validator stops matching substrings. Add the boundary tests and the conflict checks. After this step the scaffold is complete with identical outputs.
7. **Deliberate changes**, each behind a contract version bump, a re-freeze using the M1 procedure and a changelog note that maps old paths to new ones, in the style of IVANS's IDM 2.0 notes:
   - personal-auto validators (the folded PA plan);
   - the unmapped path;
   - fail-closed membership for stubs as real packages replace them;
   - typed terms and attach levels in `CanonicalCoverage`;
   - a new Alembic migration for `coverages`: tenant-safe FKs, a location/line reference, and a typed extension column.

Risk to watch: the `cache_version` file list and `extraction_contract_fingerprint()` hash file paths. Moving files changes cache keys even when outputs are identical. Either pin the fingerprint inputs during steps 1 to 6, or accept one announced cache bump.

## 6. Where the ideas came from

- **IVANS** (https://api.ivans.com/docs/ivans-data-model-20.md, https://api.ivans.com/reference/risk_profiles_list.md, https://api.ivans.com/reference/get_risk_profile_diff_api_v1_risk_profiles_diff_get.md):
  - one generic coverage record at every level, with applicability set by tree position;
  - limits as amount plus applies-to, which we turn into a closed vocabulary because IVANS's free text changed spelling between versions;
  - coverage, discount and surcharge as a `kind` of coverage;
  - covered states as an array, not a container;
  - Base/Monoline/Package/Bundle, our `composition`;
  - locked versions plus a diff endpoint, our `VERSION` and `diff.py`;
  - literal names instead of ACORD codes;
  - breaking-change notes.

  The Ivans docs are public, but API calls need an IVANS Master Agreement. IVANS's coverage code lists, form field lists and Download payload format are not public and were not used.
- **Guidewire and ACORD concepts** (https://docs.guidewire.com/cloud/apd/latest/create/topics/c_glossary.html, https://docs.guidewire.com/cloud/pc/202411/cloudapibf/cloudAPI/topics/123-PCpolicies/02-coverables-and-coverages/c_overview_of_coverables.html, ACORD structure read only through the third-party viewer https://modelviewers.pilotfishtechnology.com/modelviewers/ACORD-PCS/model/Coverage.html):
  - coverables and attach levels, with the line itself as a coverable;
  - patterns placed on coverable types, our `CoverageUsage.levels`;
  - term types such as package for split limits;
  - exclusion and condition as clause kinds;
  - editions;
  - one coverage structure shared by personal and commercial lines;
  - covered-auto symbols as a per-coverage attribute, storing only the numbers the document prints.

  ACORD's own pages returned 403, and AL3 and the XML schemas are member-licensed.
- **Aggregators and AMS** (https://docs.usecanopy.com/reference/schemas-vehiclecoverage.md, https://docs.axle.insure/api-reference/policies/coverages, https://partner.hawksoft.app/v3/model.html, https://learn.microsoft.com/en-us/common-data-model/schema/core/industrycommon/financialservices/propertyandcasualtydatamodel/coveragelob, https://help.vertafore.com/AMS360/content/contextsensitive/system_admin/cssetupcoverages.htm):
  - raw carrier label beside the normalized code (Canopy);
  - a polymorphic applies-to reference with "absent means whole line" (HawkSoft, Axle);
  - the uniqueness key `(line, code, level, asset_ref)` (Axle);
  - typed limit kinds, unlimited kept separate from the amount, tri-state stacking and `is_declined` (Canopy);
  - catalog-to-line binding with versions (CDM `CoverageLOB`);
  - permanent codes, deprecated rather than deleted (AMS360).

  The explicit UNMAPPED status is our own addition; no analog documents one.
- **Taxonomy anchor:** the NAIC Uniform P&C Product Coding Matrix (https://content.naic.org/sites/default/files/property-casualty-pcm_0.pdf), used only as a paraphrased `naic_toi_hint`. It puts motor truck cargo under inland marine, which supports a separate cargo or inland-marine line later.
- **Cross-checks:** Socotra's coverage terms are defined once and referenced by name (https://docs.socotra.com/features/policy-management/coverage-terms). openIDS (https://github.com/openidl-org/openidl-data-specification) is open-licensed, but I could not confirm that it defines a coverage or limit structure, so it is not relied on.

## 7. Open questions for the maintainer

1. **Personal auto status.** Should personal auto be `enabled` only once its validators exist (the folded PA plan), which changes results, or carry an interim `legacy_stub` status? The "must have validators" rule and "zero result changes" collide here.
2. **Shape variants.** Should `UM_BI`/`UM_CSL` and `AUTO_LIAB_CSL`/`AUTO_LIAB_BI` merge into one coverage per `concept` with alternative shapes in a later contract version, or stay separate codes for good? COI slots and stored revisions depend on the codes.
3. **GL in commercial auto.** Should GL inside a commercial-auto document stay an allowed family, or move to a separate `cgl` line inside the same extracted policy? The same question applies to cargo moving to an inland-marine line.
4. **Package products.** Products may not import each other, so a BOP or commercial package cannot reuse the GL package directly. Is a shared "line kit" in the catalog (a reusable `LineUsage`) acceptable, or should the registry resolve child lines by product id?
5. **Cache fingerprint.** Pin the fingerprint inputs during the migration, or accept one announced cache bump?
6. **Canonical and DB scope.** Should typed terms, attach levels and per-coverage extensions reach `CanonicalCoverage` and the `coverages` table with the first non-auto product, or earlier? Either way it needs a new Alembic migration, which also fixes the missing `ondelete` and the tenant path.
7. **Clause kinds.** Should exclusions and conditions (named-driver exclusions, waivers of subrogation, additional insureds) be clause kinds in this catalog now, or wait for Milestone 8's endorsement work?
8. **First product order** for Milestone 7: GL first (it already has codes) or WC first (it tests the most new shapes)?
9. **Version scheme.** Date-based, like `EXTRACTION_CONTRACT_VERSION`, or semver per product?
10. **`MED_PAY` on general liability.** Keep one code for auto Medical Payments and GL Medical Expense, as #164 does, or split out `GL_MED_EXPENSE` (the proposal)?
11. **PR #164 fixes.** Resolved 2026-12-01: the six upheld fixes were applied and pushed to #164 (d0c53998..243eff98).
