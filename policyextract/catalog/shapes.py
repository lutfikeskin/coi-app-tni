"""Named limit shapes of the catalog.

Each shape transcribes one (limit_structure, allowed_limit_structures,
allowed_limits) combination of today's registry, term order included, because
``allowed_limits`` is dumped as an ordered list into prompts. The quirks stay:
COMP/COLL are deductible-only but allow a per-occurrence limit, MED_PAY is split
with only a per-person term, PIP is CSL and also allows per-person.
"""

from __future__ import annotations

from policyextract.catalog.types import LimitShape, LimitStructure, LimitTerm, LimitTermKind

COMBINED_SINGLE_TERM = LimitTerm(
    kind=LimitTermKind.COMBINED_SINGLE, legacy_key="combined_single_limit"
)
PER_OCCURRENCE_TERM = LimitTerm(kind=LimitTermKind.PER_OCCURRENCE, legacy_key="per_occurrence")
AGGREGATE_TERM = LimitTerm(kind=LimitTermKind.AGGREGATE, legacy_key="aggregate")
PER_PERSON_TERM = LimitTerm(kind=LimitTermKind.PER_PERSON, legacy_key="per_person")
PER_ACCIDENT_TERM = LimitTerm(kind=LimitTermKind.PER_ACCIDENT, legacy_key="per_accident")

# Non-trucking, bobtail and unladen liability: per occurrence, CSL accepted too.
NON_TRUCKING_OCCURRENCE = LimitShape(
    name="non_trucking_occurrence",
    legacy_structure=LimitStructure.PER_OCCURRENCE,
    legacy_allowed_structures=(LimitStructure.PER_OCCURRENCE, LimitStructure.CSL),
    optional=(COMBINED_SINGLE_TERM, PER_OCCURRENCE_TERM, AGGREGATE_TERM),
)
CSL = LimitShape(
    name="csl",
    legacy_structure=LimitStructure.CSL,
    optional=(COMBINED_SINGLE_TERM,),
)
SPLIT_BI = LimitShape(
    name="split_bi",
    legacy_structure=LimitStructure.SPLIT,
    optional=(PER_PERSON_TERM, PER_ACCIDENT_TERM),
)
OCCURRENCE = LimitShape(
    name="occurrence",
    legacy_structure=LimitStructure.PER_OCCURRENCE,
    optional=(PER_OCCURRENCE_TERM,),
)
OCCURRENCE_OR_ACCIDENT = LimitShape(
    name="occurrence_or_accident",
    legacy_structure=LimitStructure.PER_OCCURRENCE,
    optional=(PER_OCCURRENCE_TERM, PER_ACCIDENT_TERM),
)
# Quirk kept: deductible-only, yet a per-occurrence limit is allowed.
DEDUCTIBLE_ONLY = LimitShape(
    name="deductible_only",
    legacy_structure=LimitStructure.DEDUCTIBLE_ONLY,
    optional=(PER_OCCURRENCE_TERM,),
    deductible_required=True,
)
# Quirk kept: split structure with a single per-person term (MED_PAY).
SPLIT_PER_PERSON = LimitShape(
    name="split_per_person",
    legacy_structure=LimitStructure.SPLIT,
    optional=(PER_PERSON_TERM,),
)
# Quirk kept: CSL structure that also allows per-person (PIP).
CSL_OR_PER_PERSON = LimitShape(
    name="csl_or_per_person",
    legacy_structure=LimitStructure.CSL,
    optional=(COMBINED_SINGLE_TERM, PER_PERSON_TERM),
)
CSL_OR_OCCURRENCE = LimitShape(
    name="csl_or_occurrence",
    legacy_structure=LimitStructure.CSL,
    optional=(COMBINED_SINGLE_TERM, PER_OCCURRENCE_TERM),
)
AGGREGATE = LimitShape(
    name="aggregate",
    legacy_structure=LimitStructure.AGGREGATE,
    optional=(AGGREGATE_TERM,),
)
