"""Extraction wording metadata for canonical coverage codes.

This module is intentionally adjacent to, not part of, coverage validation.
`core.coverage_ontology` remains the canonical code/limit contract; this file
only describes compact prompt aliases and deterministic text-audit patterns.
"""

from __future__ import annotations

from policyextract.ontology.registry import COVERAGE_REGISTRY, POLICY_TYPE_CONSTRAINTS

AUTO_POLICY_TYPES = ("personal_auto", "commercial_auto")


COVERAGE_EXTRACTION_VOCABULARY: dict[str, dict] = {
    "APD": {"prompt_aliases": ["auto physical damage"]},
    "NTL": {
        "prompt_aliases": [
            "non-trucking liability",
            "non-truck liability",
            "ntl",
            "non-trucking auto liability",
        ],
        "audit_patterns": [
            r"\b(non[- ]?truck(?:ing)?(?:\s+auto)?\s+liability|ntl)\b",
        ],
        "policy_types": ("commercial_auto",),
        "requires_limit": True,
    },
    "BOBTAIL_LIAB": {
        "prompt_aliases": [
            "bobtail liability",
            "bobtail",
            "bobtail insurance",
        ],
        "audit_patterns": [
            r"\b(bobtail(?:\s+(?:liability|insurance))?)\b",
        ],
        "policy_types": ("commercial_auto",),
        "requires_limit": True,
    },
    "UNLADEN_LIAB": {
        "prompt_aliases": [
            "unladen liability",
            "unladen",
            "unladen auto liability",
            "deadhead liability",
        ],
        "audit_patterns": [
            r"\b(unladen(?:\s+(?:auto\s+)?liability)?|deadhead(?:\s+liability)?)\b",
        ],
        "policy_types": ("commercial_auto",),
        "requires_limit": True,
    },
    "MI_PPI": {
        "prompt_aliases": ["michigan ppi", "property protection"],
        "audit_patterns": [
            r"\b(property\s+protection(?:\s+insurance)?|mi\s*ppi)\b",
        ],
        "policy_types": AUTO_POLICY_TYPES,
        "requires_limit": True,
    },
    "UIM_PD": {
        "prompt_aliases": ["underinsured motorist pd", "uim pd"],
        "audit_patterns": [
            r"\bunderinsured\s+motorists?\s+(?:property\s+damage|pd)\b|\buim\s*pd\b",
        ],
        "policy_types": AUTO_POLICY_TYPES,
        "requires_limit": True,
    },
    "GAP": {"prompt_aliases": ["gap coverage"]},
    "TRAILER_INTERCHANGE_COMP": {"prompt_aliases": ["trailer interchange comp"]},
    "TRAILER_INTERCHANGE_COLL": {"prompt_aliases": ["trailer interchange collision"]},
    "COLL_WAIVER": {"prompt_aliases": ["collision deductible waiver"]},
    "TOWING_STORAGE": {"prompt_aliases": ["towing and storage"]},
    "AUTO_LIAB_CSL": {
        "prompt_aliases": ["auto liability", "combined single limit"],
        "audit_patterns": [
            r"\b(auto(?:mobile)?\s+liability|liability\s+combined\s+single\s+limit)\b",
        ],
        "policy_types": AUTO_POLICY_TYPES,
        "requires_limit": True,
    },
    "AUTO_LIAB_BI": {
        "prompt_aliases": ["bodily injury", "bi liability"],
        "audit_patterns": [
            r"\b(bodily\s+injury|bi\s+liability)\b",
        ],
        "policy_types": AUTO_POLICY_TYPES,
        "requires_limit": True,
    },
    "AUTO_LIAB_PD": {
        "prompt_aliases": ["property damage", "statutory pd", "compulsory pd"],
        "audit_patterns": [
            r"\b(property\s+damage|prop(?:erty)?\s+damage|pd\s+liability)\b",
            r"\b(statutory|compulsory|mandatory)\s+(?:property\s+damage|pd)\b",
        ],
        "policy_types": AUTO_POLICY_TYPES,
        "requires_limit": True,
    },
    "UM_CSL": {
        "prompt_aliases": ["uninsured motorist", "um"],
        "audit_patterns": [
            r"\buninsured\s+motorists?(?:\s+bodily\s+injury)?\b",
            r"\bu\s*/\s*m\b|\bum\b",
        ],
        "candidate_patterns": {
            "csl_line": r"\buninsured\s+motorists?(?:\s+bodily\s+injury)?\b.*\bcombined\s+single\s+limit\b",
        },
        "policy_types": AUTO_POLICY_TYPES,
        "requires_limit": True,
    },
    "UIM_CSL": {
        "prompt_aliases": ["underinsured motorist", "uim"],
        "audit_patterns": [
            r"\bunderinsured\s+motorists?(?:\s+bodily\s+injury)?\b",
            r"\bu\s*/\s*im\b|\buim\b",
        ],
        "candidate_patterns": {
            "csl_line": r"\bunderinsured\s+motorists?(?:\s+bodily\s+injury)?\b.*\bcombined\s+single\s+limit\b",
        },
        "policy_types": AUTO_POLICY_TYPES,
        "requires_limit": True,
    },
    "RENTAL": {
        "prompt_aliases": ["rental reimbursement", "transportation expense", "rr"],
        "audit_patterns": [
            r"\b(rental\s+reimbursement|transportation\s+expense)\b",
            r"\brr\b",
        ],
        "candidate_patterns": {
            "per_day_limit": r"\$?\s*([0-9][0-9,]*)\s*(?:per\s+day|/day|daily)\b",
            "max_amount": r"\bmax(?:imum)?\s*\$?\s*([0-9][0-9,]*)",
        },
        "policy_types": AUTO_POLICY_TYPES,
        "requires_limit": True,
    },
    "COMP": {
        "prompt_aliases": ["comprehensive", "comp/glass"],
        "audit_patterns": [
            r"\b(comprehensive|comp\s*/\s*glass)\b",
        ],
        "candidate_patterns": {
            "schedule_line": r"(?:\bcomp\s*/\s*glass\b|^(?:comp|comprehensive)$)",
        },
        "policy_types": AUTO_POLICY_TYPES,
        "requires_limit": False,
    },
    "COLL": {
        "prompt_aliases": ["collision"],
        "audit_patterns": [
            r"\b(collision|coll\s+waiver)\b",
        ],
        "candidate_patterns": {
            "schedule_line": r"(?:\bcoll\s+waiver\b|^collision$)",
        },
        "policy_types": AUTO_POLICY_TYPES,
        "requires_limit": False,
    },
    "TOWING": {
        "prompt_aliases": ["roadside assistance", "towing labor"],
        "audit_patterns": [
            r"\b(towing|towing\s+(?:and\s+)?labor)\b",
        ],
        "policy_types": AUTO_POLICY_TYPES,
        "requires_limit": True,
    },
    "MED_PAY": {
        "prompt_aliases": ["medical payments", "med pay"],
        "audit_patterns": [
            r"\b(medical\s+payments?|med\s*pay)\b",
        ],
        "policy_types": (*AUTO_POLICY_TYPES, "general_liability", "bop", "commercial_package"),
        "requires_limit": False,
    },
    "PIP": {
        "prompt_aliases": ["personal injury protection", "pip"],
        "audit_patterns": [
            r"\b(personal\s+injury\s+protection|pip)\b",
        ],
        "policy_types": AUTO_POLICY_TYPES,
        "requires_limit": False,
    },
    "CARGO_LEGAL_LIAB": {
        "prompt_aliases": ["motor truck cargo", "cargo legal liability", "cargo"],
        "audit_patterns": [
            r"\b(motor\s+truck\s+cargo|cargo\s+legal\s+liability|cargo\s+coverage)\b",
        ],
        "policy_types": ("commercial_auto", "motor_truck_cargo"),
        "requires_limit": True,
    },
    "CARGO_REEFER": {
        "prompt_aliases": ["reefer breakdown", "refrigeration breakdown", "reefer"],
        "audit_patterns": [
            r"\b(reefer\s+breakdown|refrigeration\s+breakdown|reefer\s+coverage)\b",
        ],
        "policy_types": ("commercial_auto", "motor_truck_cargo"),
        "requires_limit": False,
    },
    "GL_OCCURRENCE": {
        "prompt_aliases": ["general liability occurrence", "each occurrence"],
        "audit_patterns": [
            r"\b(each\s+occurrence|general\s+liability)\b",
        ],
        "policy_types": ("general_liability", "bop", "commercial_package"),
        "requires_limit": True,
    },
    "GL_AGGREGATE": {
        "prompt_aliases": ["general aggregate", "aggregate"],
        "audit_patterns": [
            r"\b(general\s+aggregate|aggregate\s+limit)\b",
        ],
        "policy_types": ("general_liability", "bop", "commercial_package"),
        "requires_limit": True,
    },
    "GL_PRODUCTS_COMP_OPS": {
        "prompt_aliases": ["products completed operations", "products comp ops"],
        "audit_patterns": [
            r"\b(products(?:\s*/\s*completed|\s+completed)\s+operations|products\s+comp\s+ops)\b",
        ],
        "policy_types": ("general_liability", "bop", "commercial_package"),
        "requires_limit": True,
    },
}


def _allowed_for_policy_type(coverage_code: str, policy_type: str) -> bool:
    policy_types = COVERAGE_EXTRACTION_VOCABULARY.get(coverage_code, {}).get("policy_types")
    if policy_types and policy_type in policy_types:
        return True
    constraints = POLICY_TYPE_CONSTRAINTS.get(policy_type)
    if not constraints:
        return not policy_types or policy_type in policy_types
    reg = COVERAGE_REGISTRY.get(coverage_code)
    if not reg:
        return False
    if reg["family"] not in constraints.get("allowed_families", []):
        return False
    return coverage_code not in constraints.get("forbidden_codes", [])


def get_coverage_vocabulary_for_policy_type(policy_type: str) -> dict[str, dict]:
    """Return extraction vocabulary entries relevant to one policy type."""
    policy_type = policy_type or "unknown"
    return {
        code: dict(entry)
        for code, entry in COVERAGE_EXTRACTION_VOCABULARY.items()
        if code in COVERAGE_REGISTRY and _allowed_for_policy_type(code, policy_type)
    }


def prompt_aliases_for_code(coverage_code: str, policy_type: str) -> list[str]:
    """Return compact aliases safe to include in the minified prompt registry."""
    entry = get_coverage_vocabulary_for_policy_type(policy_type).get(coverage_code) or {}
    aliases = entry.get("prompt_aliases") or []
    return [str(alias) for alias in aliases if alias]


def candidate_patterns_for_code(coverage_code: str, policy_type: str) -> dict[str, str]:
    """Return deterministic extraction patterns for local text candidates."""
    entry = get_coverage_vocabulary_for_policy_type(policy_type).get(coverage_code) or {}
    patterns = entry.get("candidate_patterns") or {}
    return {str(name): str(pattern) for name, pattern in patterns.items() if name and pattern}
