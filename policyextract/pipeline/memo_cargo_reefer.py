"""Deterministic cargo / reefer flat-limit repairs from memorandum PDF text."""

from __future__ import annotations

import re
from typing import Any

from policyextract.ontology.normalization import coerce_limit_int, parse_slash_limits
from policyextract.registry.capabilities import MEMO_CARGO_REEFER, has_capability

from .coverage_text_candidates import _money_display, _page_lines
from .memo_text import normalize_memo_collapsed_text

_CARGO_SECTION_RE = re.compile(
    r"cargo\s+coverage|motor\s+truck\s+cargo",
    flags=re.IGNORECASE,
)
_REEFER_MARK_RE = re.compile(
    r"with\s+refrigeration|reefer\s+breakdown|refrigeration\s+breakdown",
    flags=re.IGNORECASE,
)
_SLASH_PAIR_RE = re.compile(
    r"\$?\s*([0-9][0-9,]*(?:\.\d{2})?\s*[kKmM]?)\s*/\s*"
    r"\$?\s*([0-9][0-9,]*(?:\.\d{2})?\s*[kKmM]?)",
)


def _first_slash_pair(text: str) -> tuple[int | None, int | None]:
    match = _SLASH_PAIR_RE.search(text or "")
    if not match:
        return None, None
    return coerce_limit_int(match.group(1)), coerce_limit_int(match.group(2))


def extract_memo_cargo_reefer_limits(processor) -> dict[str, Any]:
    """Parse Motor Truck Cargo + With Refrigeration slash limits from memo text."""
    out: dict[str, Any] = {}
    audit: list[dict[str, Any]] = []

    for page_index, lines in _page_lines(processor):
        for line_index, raw in enumerate(lines):
            text = normalize_memo_collapsed_text(raw)
            if not _CARGO_SECTION_RE.search(text):
                continue

            # PDF text extraction may put labels and amounts on separate lines.
            for following in lines[line_index + 1 : line_index + 5]:
                if len(_SLASH_PAIR_RE.findall(text)) >= 2:
                    break
                following = normalize_memo_collapsed_text(following)
                if not (
                    _CARGO_SECTION_RE.search(following)
                    or _REEFER_MARK_RE.search(following)
                    or _SLASH_PAIR_RE.fullmatch(following.removesuffix(" deductible"))
                ):
                    break
                text += " " + following

            cargo_amt = cargo_ded = None
            reefer_amt = reefer_ded = None
            reefer_pair_index: int | None = None
            reefer_pair_strategy: str | None = None
            pairs = list(_SLASH_PAIR_RE.finditer(text))
            if pairs:
                cargo_amt = coerce_limit_int(pairs[0].group(1))
                cargo_ded = coerce_limit_int(pairs[0].group(2))
            if cargo_amt is None and cargo_ded is None:
                cargo_amt, cargo_ded = parse_slash_limits(text)

            if cargo_amt is not None and "cargo_limit" not in out:
                out["cargo_limit"] = _money_display(cargo_amt)
                audit.append(
                    {
                        "field": "cargo_limit",
                        "page_index": page_index,
                        "matched_text": text[:240],
                        "slash_pair_index": 0,
                    }
                )
            if cargo_ded is not None and "cargo_deductible" not in out:
                out["cargo_deductible"] = _money_display(cargo_ded)
                audit.append(
                    {
                        "field": "cargo_deductible",
                        "page_index": page_index,
                        "matched_text": text[:240],
                        "slash_pair_index": 0,
                    }
                )

            reefer_match = _REEFER_MARK_RE.search(text)
            # Require an explicit reefer cue before assigning a second slash pair.
            if reefer_match and len(pairs) >= 2:
                # GEICO memo layout: first slash pair is cargo, second is reefer.
                reefer_amt = coerce_limit_int(pairs[1].group(1))
                reefer_ded = coerce_limit_int(pairs[1].group(2))
                reefer_pair_index = 1
                reefer_pair_strategy = "second_slash_pair_after_reefer_mark"
            elif reefer_match:
                after = text[reefer_match.end() :]
                reefer_amt, reefer_ded = _first_slash_pair(after)
                reefer_pair_strategy = "first_slash_pair_after_reefer_mark"

            if reefer_amt is not None and "reefer_limit" not in out:
                out["reefer_limit"] = _money_display(reefer_amt)
                audit.append(
                    {
                        "field": "reefer_limit",
                        "page_index": page_index,
                        "matched_text": text[reefer_match.start() : reefer_match.start() + 240],
                        "slash_pair_index": reefer_pair_index,
                        "pair_strategy": reefer_pair_strategy,
                    }
                )
            if reefer_ded is not None and "reefer_deductible" not in out:
                out["reefer_deductible"] = _money_display(reefer_ded)
                audit.append(
                    {
                        "field": "reefer_deductible",
                        "page_index": page_index,
                        "matched_text": text[reefer_match.start() : reefer_match.start() + 240],
                        "slash_pair_index": reefer_pair_index,
                        "pair_strategy": reefer_pair_strategy,
                    }
                )

    if audit:
        out["_audit"] = audit
    return out


def _apply_flat_if_empty(target: dict, repairs: dict, keys: tuple[str, ...]) -> bool:
    changed = False
    for key in keys:
        value = repairs.get(key)
        if value and not target.get(key):
            target[key] = value
            changed = True
    return changed


def _coi_policy_rows(final: dict) -> list[dict]:
    summary = final.get("coi_summary")
    if not isinstance(summary, dict) or not isinstance(summary.get("policies"), list):
        return []
    return [row for row in summary["policies"] if isinstance(row, dict)]


def _resolve_coi_target_rows(final: dict) -> list[dict]:
    policies = _coi_policy_rows(final)
    if not policies:
        return []
    policy = final.get("policy") or {}
    policy_number = str(policy.get("policy_number") or "").strip().lower()
    if policy_number:
        matched = [
            row
            for row in policies
            if str(row.get("policy_number") or "").strip().lower() == policy_number
        ]
        if len(matched) == 1:
            return matched
        if matched:
            return []
    if len(policies) == 1:
        return [policies[0]]
    return []


def _record_coi_skip(final: dict, reason: str) -> None:
    final.setdefault("extraction_audit", {}).setdefault("memo_cargo_reefer", []).append(
        {
            "field": "coi_summary_policy_limits",
            "status": "skipped",
            "reason": reason,
            "policy_row_count": len(_coi_policy_rows(final)),
        }
    )


def apply_memo_cargo_reefer_repairs(
    final: dict,
    processor,
    *,
    policy_data_source: str,
    policy_type: str | None = None,
    document_type: str | None = None,
    target_rows: list[dict] | None = None,
) -> None:
    """Fill memo cargo/reefer fields only on the bounded memo COI route."""
    if not has_capability(policy_type, MEMO_CARGO_REEFER) or (
        document_type,
        policy_data_source,
    ) != ("memorandum", "coi_summary"):
        return

    repairs = extract_memo_cargo_reefer_limits(processor)
    audit = repairs.pop("_audit", None)
    if audit:
        final.setdefault("extraction_audit", {})["memo_cargo_reefer"] = audit
    if not repairs:
        return

    keys = ("cargo_limit", "cargo_deductible", "reefer_limit", "reefer_deductible")
    policy = final.setdefault("policy", {})
    rows = _resolve_coi_target_rows(final) if target_rows is None else target_rows
    if not rows:
        _record_coi_skip(
            final,
            "ambiguous_policy_rows"
            if len(_coi_policy_rows(final)) > 1
            else "missing_policy_target",
        )
        return

    _apply_flat_if_empty(policy, repairs, keys)
    for row in rows:
        limits = row.get("limits")
        if not isinstance(limits, dict):
            limits = {}
            row["limits"] = limits
        _apply_flat_if_empty(limits, repairs, keys)
