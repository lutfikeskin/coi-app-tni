import json

from policyextract.prompting.coverage_registry_minify import get_cached_registry_json
from policyextract.prompting.prompts import get_extract_all_prompt, get_extract_coi_prompt


def test_commercial_auto_registry_includes_generated_aliases():
    registry = json.loads(get_cached_registry_json("commercial_auto"))

    assert registry["AUTO_LIAB_PD"]["a"] == [
        "property damage",
        "statutory pd",
        "compulsory pd",
    ]
    assert registry["UM_CSL"]["a"] == ["uninsured motorist", "um"]
    assert registry["UIM_CSL"]["a"] == ["underinsured motorist", "uim"]
    assert registry["RENTAL"]["a"] == [
        "rental reimbursement",
        "transportation expense",
        "rr",
    ]


def test_full_policy_prompt_uses_generated_aliases_without_inline_label_map():
    prompt = get_extract_all_prompt(
        get_cached_registry_json("commercial_auto"),
        scoped_policy_type="commercial_auto",
    )

    assert '"AUTO_LIAB_PD"' in prompt
    assert '"a":["property damage","statutory pd","compulsory pd"]' in prompt
    assert "Common labels:" not in prompt
    assert "BI/LIAB" not in prompt


def test_prompt_body_stays_compact_with_placeholder_registry():
    prompt = get_extract_all_prompt(
        "__REGISTRY__",
        scoped_policy_type="commercial_auto",
    )

    # Raised from 5650 for the Commercial Auto rules on deductibles, per-person PIP,
    # statutory UM/UIM, amount-less limit wording, coverholder carriers and NTL aggregates.
    assert len(prompt) <= 6300
    assert len(get_extract_coi_prompt()) <= 4900
