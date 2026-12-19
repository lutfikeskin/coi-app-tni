import re

from policyextract.ontology.registry import COVERAGE_REGISTRY
from policyextract.ontology.vocabulary import (
    COVERAGE_EXTRACTION_VOCABULARY,
    candidate_patterns_for_code,
    get_coverage_vocabulary_for_policy_type,
)


def test_vocabulary_keys_exist_in_registry():
    assert COVERAGE_EXTRACTION_VOCABULARY
    assert set(COVERAGE_EXTRACTION_VOCABULARY).issubset(COVERAGE_REGISTRY)


def test_prompt_aliases_stay_compact():
    for code, entry in COVERAGE_EXTRACTION_VOCABULARY.items():
        aliases = entry.get("prompt_aliases") or []
        assert len(aliases) <= 4, f"{code} has too many prompt aliases"
        for alias in aliases:
            assert len(alias) <= 32, f"{code} alias too long: {alias!r}"


def test_policy_type_filtering_keeps_relevant_auto_codes():
    commercial_auto = get_coverage_vocabulary_for_policy_type("commercial_auto")
    assert "AUTO_LIAB_PD" in commercial_auto
    assert "UM_CSL" in commercial_auto
    assert "UIM_CSL" in commercial_auto
    assert "RENTAL" in commercial_auto
    assert "COMP" in commercial_auto
    assert "COLL" in commercial_auto

    general_liability = get_coverage_vocabulary_for_policy_type("general_liability")
    assert "GL_OCCURRENCE" in general_liability
    assert "AUTO_LIAB_PD" not in general_liability


def test_audit_patterns_compile_for_supported_codes():
    for code, entry in COVERAGE_EXTRACTION_VOCABULARY.items():
        assert code in COVERAGE_REGISTRY
        for pattern in entry.get("audit_patterns") or []:
            re.compile(pattern, flags=re.IGNORECASE)


def test_candidate_patterns_compile_for_supported_codes():
    for code, entry in COVERAGE_EXTRACTION_VOCABULARY.items():
        assert code in COVERAGE_REGISTRY
        for pattern in (entry.get("candidate_patterns") or {}).values():
            re.compile(pattern, flags=re.IGNORECASE)

    rental_patterns = candidate_patterns_for_code("RENTAL", "commercial_auto")
    assert "per_day_limit" in rental_patterns
