"""Unit tests for gold labeler sanitize/merge helpers."""

from __future__ import annotations

from tools.gold_labeler.golden import (
    merge_form_edits,
    merge_json_editor,
    sanitize_draft,
)


def test_sanitize_draft_strips_runtime_keys_and_stamps_meta():
    draft = {
        "_extraction_run_id": 99,
        "_source_document_sha256": "abc",
        "document_type": "declarations_page",
        "policy": {
            "policy_number": "PN-1",
            "effective_date": "2025-01-01",
            "expiration_date": "2026-01-01",
            "carrier_name": "Progressive",
        },
        "coverages": [{"coverage_code": "COMP", "limits": {"deductible": 500}}],
        "classification": {
            "document_type": "declarations_page",
            "policy_type": "commercial_auto",
        },
    }
    golden = sanitize_draft(
        draft,
        usage={"model": "gemini-test"},
        requested_policy_type="commercial_auto",
        labeled_at="2026-08-07T00:00:00Z",
    )
    assert "_extraction_run_id" not in golden
    assert "_source_document_sha256" not in golden
    assert golden["policy"]["policy_number"] == "PN-1"
    assert golden["coverages"][0]["coverage_code"] == "COMP"
    meta = golden["_meta"]
    assert meta["label_source"] == "gemini_draft_human_reviewed"
    assert meta["labeled_at"] == "2026-08-07T00:00:00Z"
    assert meta["draft_model"] == "gemini-test"
    assert meta["carrier"] == "progressive"
    assert meta["document_type"] == "declarations_page"
    assert meta["document_type_display"] == "Declarations Page"
    assert meta["policy_type"] == "commercial_auto"
    assert meta["compare_mode"] == "structured"


def test_sanitize_draft_flat_compare_without_coverages():
    golden = sanitize_draft(
        {"policy": {"policy_number": "X", "carrier_name": "GEICO"}},
        labeled_at="2026-08-07T00:00:00Z",
    )
    assert golden["_meta"]["compare_mode"] == "flat"
    assert golden["_meta"]["carrier"] == "geico"


def test_merge_form_edits_updates_policy_and_meta():
    base = sanitize_draft(
        {"policy": {"policy_number": "OLD", "carrier_name": "A", "has_cargo": False}},
        labeled_at="2026-08-07T00:00:00Z",
    )
    merged = merge_form_edits(
        base,
        policy_overrides={
            "policy_number": "NEW",
            "effective_date": "2024-06-01",
            "has_cargo": "true",
        },
        meta_overrides={"carrier": "Geico", "compare_mode": "flat"},
        section_overrides={
            "coverages": [{"coverage_code": "BI"}],
            "vehicles": [{"vin": "1"}],
        },
    )
    assert merged["policy"]["policy_number"] == "NEW"
    assert merged["policy"]["effective_date"] == "2024-06-01"
    assert merged["policy"]["has_cargo"] is True
    assert merged["_meta"]["carrier"] == "geico"
    assert merged["_meta"]["compare_mode"] == "flat"
    assert merged["coverages"][0]["coverage_code"] == "BI"
    assert merged["vehicles"][0]["vin"] == "1"


def test_list_section_tables_and_other_editors():
    from tools.gold_labeler.golden import (
        compute_edit_diff,
        list_section_tables,
        other_section_editors,
        policy_fields_for,
    )

    golden = sanitize_draft(
        {
            "policy": {"policy_number": "P", "cargo_limit": "$1"},
            "coverages": [{"coverage_code": "COMP", "deductible": 500}],
            "vehicles": [],
            "drivers": [{"full_name": "A"}],
            "classification": {"document_type": "memorandum"},
            "field_evidence": {"policy_number": {"page": 1}},
            "coi_summary": {"policies": []},
        },
        labeled_at="2026-08-07T00:00:00Z",
    )
    fields = policy_fields_for(golden)
    assert fields[0] == "policy_number"
    assert "cargo_limit" in fields
    tables = list_section_tables(golden)
    by_name = {t["name"]: t for t in tables}
    assert by_name["coverages"]["count"] == 1
    assert by_name["coverages"]["rows"][0]["coverage_code"] == "COMP"
    assert by_name["drivers"]["count"] == 1
    others = other_section_editors(golden)
    names = [o["name"] for o in others]
    assert names[0] == "classification"
    assert "field_evidence" in names
    coi_label = next(o["label"] for o in others if o["name"] == "coi_summary")
    assert "memorandum" in coi_label.casefold()
    reviewed = merge_form_edits(
        golden,
        policy_overrides={"policy_number": "EDITED"},
    )
    diff = compute_edit_diff(golden, reviewed)
    assert "policy.policy_number" in diff["changed_paths"]
    assert diff["changed_count"] >= 1


def test_merge_json_editor_re_sanitizes():
    base = sanitize_draft(
        {"policy": {"policy_number": "A"}},
        labeled_at="2026-08-07T00:00:00Z",
    )
    edited = {
        "_extraction_run_id": 1,
        "policy": {"policy_number": "B", "carrier_name": "Test"},
        "coverages": [],
    }
    merged = merge_json_editor(base, edited)
    assert "_extraction_run_id" not in merged
    assert merged["policy"]["policy_number"] == "B"
    assert merged["_meta"]["label_source"] == "gemini_draft_human_reviewed"
