"""Size estimation, byte-budget fitting, and shared tool-result helpers."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from datetime import date, datetime
from typing import Any, ClassVar

from pydantic import Field, field_validator, model_validator

from core import business_time
from core.application.agent.contracts import Evidence, ToolInput, ToolResult, ToolSpec
from core.application.agent.masking import mask_text

_OBSERVED_AT_SAMPLE = "2026-01-01T00:00:00+00:00"
_CONFIRMATION_NOTE = "The person confirms with the button shown by the application."
BATCH_SEARCH_LIST_LIMIT = 30


def _json_default(v: Any) -> Any:
    if isinstance(v, datetime):
        return business_time.to_eastern(v).isoformat()
    if isinstance(v, date):
        return v.isoformat()
    return list(v) if isinstance(v, (set, frozenset, tuple)) else str(v)


def json_bytes(value: Any) -> int:
    """UTF-8 JSON byte length using the executor's serialization rules."""
    return len(json.dumps(value, default=_json_default, ensure_ascii=False).encode("utf-8"))


def envelope_bytes(result: ToolResult, *, has_page: bool = False, mask_vins: bool = False) -> int:
    """Exact UTF-8 JSON byte size of ``ToolExecutor._envelope`` for ``result``."""
    np = result.page + 1 if result.has_more and has_page and result.page is not None else None
    ev = [i.as_dict() for i in result.evidence]
    env: dict[str, Any] = {
        "schema_version": 1,
        "status": result.status,
        "observed_at": _OBSERVED_AT_SAMPLE,
        "data": result.data,
        "evidence": ev,
        "has_more": result.has_more,
        "next_page": np,
    }
    if result.limitations:
        env["limitations"] = list(result.limitations)
    if (act := result.action) is not None:
        env["confirmation"] = {
            "required": True,
            "summary": act.summary,
            "expires_in_seconds": act.expires_in_seconds,
            "note": _CONFIRMATION_NOTE,
        }
    safe = json.loads(json.dumps(env, default=_json_default, ensure_ascii=False))
    safe["data"] = mask_text(safe["data"], vins=mask_vins)
    if "confirmation" in safe:
        safe["confirmation"]["summary"] = mask_text(safe["confirmation"]["summary"], vins=True)
    return len(json.dumps(safe, ensure_ascii=False).encode("utf-8"))


def fit_capped_result(
    max_cap: int,
    build: Callable[[int], ToolResult],
    byte_limit: int,
    *,
    has_page: bool = False,
    mask_vins: bool = False,
) -> tuple[ToolResult, int]:
    """Return ``(result, cap)`` with the largest ``cap`` in ``0..max_cap`` fitting ``byte_limit``."""
    kw = {"has_page": has_page, "mask_vins": mask_vins}
    full = build(max_cap)
    if max_cap <= 0 or envelope_bytes(full, **kw) <= byte_limit:
        return full, max_cap
    lo, hi, best_cap, best = 0, max_cap - 1, 0, None
    while lo <= hi:
        mid = (lo + hi) // 2
        if envelope_bytes(cand := build(mid), **kw) <= byte_limit:
            best_cap, best, lo = mid, cand, mid + 1
        else:
            hi = mid - 1
    return (build(0), 0) if best is None else (best, best_cap)


def fit_list_result[T](
    items: Sequence[T],
    build: Callable[[list[T], int], ToolResult],
    byte_limit: int,
    *,
    has_page: bool = False,
    mask_vins: bool = False,
) -> tuple[ToolResult, int]:
    """Keep the longest prefix of ``items`` fitting ``byte_limit``; return ``(result, omitted)``."""
    n = len(items)

    def fn(c):
        return build(list(items[:c]), n - c)

    res, kept = fit_capped_result(n, fn, byte_limit, has_page=has_page, mask_vins=mask_vins)
    return res, n - kept


def pick(obj: Any, attrs: str) -> dict[str, Any]:
    return {k: getattr(obj, k) for k in attrs.split(",")}


def tool(name: str, label: str, desc: str, model: type[ToolInput], fn: Any, **kw: Any) -> ToolSpec:
    return ToolSpec(name, desc, model, fn, label=label, **kw)


def omitted_note(om: int, total: int, what: str, kept: int, hint: str) -> str:
    h = hint.format(cap=f" (at most {kept})" if kept else "")
    return f"{om} of {total} {what} were left out to fit the result size limit; {h}"


def fit_paged_result(
    items: list[dict],
    key: str,
    base_data: dict,
    base_lims: list[str],
    byte_limit: int,
    ev_fn: Callable,
    more: bool,
    what_hint: tuple[str, str],
    page: int | None = None,
) -> ToolResult:
    what, hint = what_hint
    has_page = page is not None

    def _build(kept: list[dict], om: int) -> ToolResult:
        note = omitted_note(om, len(items), what, len(kept), hint) if om else ""
        lims = [*base_lims, note] if note else base_lims
        if has_page:
            tail = {"returned": len(kept), "omitted": om} if om else {}
            data = {**base_data, key: kept, **tail}
        else:
            data = {
                **base_data,
                "returned": len(kept),
                key: kept,
                **({"omitted": om} if om else {}),
            }
        return ToolResult(data, ev_fn(kept), has_more=more or bool(om), page=page, limitations=lims)

    return fit_list_result(items, _build, byte_limit, has_page=has_page)[0]


class BatchSearchInput(ToolInput):
    """Single-or-batch search input: validates exactly one of ``query`` or ``queries``."""

    _max_query_len: ClassVar[int] = 200
    query: str | None = Field(None, min_length=1, max_length=200, description="Search text.")
    queries: list[str] | None = Field(
        None, min_length=1, max_length=BATCH_SEARCH_LIST_LIMIT, description="Up to 30 terms."
    )

    @classmethod
    def _clean_term(cls, value: str) -> str:
        return " ".join(value.split())

    @field_validator("query")
    @classmethod
    def _validate_query(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = cls._clean_term(value)
        if not cleaned:
            raise ValueError("query must not be blank")
        return cleaned

    @field_validator("queries")
    @classmethod
    def _validate_queries(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        out = []
        for item in value:
            if len(item) > cls._max_query_len:
                raise ValueError(f"Each query must be at most {cls._max_query_len} characters.")
            text = cls._clean_term(item)
            if not text:
                raise ValueError("queries must not contain blank items")
            out.append(text)
        return out

    @model_validator(mode="after")
    def _validate_search(self) -> BatchSearchInput:
        if (self.query is None) == (self.queries is None):
            raise ValueError("Give exactly one of query or queries.")
        return self


class PagedSearchInput(BatchSearchInput):
    page: int = Field(1, ge=1, le=50, description="Page for a single query. Use 1 for a batch.")

    @model_validator(mode="after")
    def _validate_page(self) -> PagedSearchInput:
        if self.queries is not None and self.page != 1:
            raise ValueError(
                "Use page 1 with queries. To page through results, use a single query."
            )
        return self


def run_batch_search(
    queries: list[str],
    match_one: Callable,
    key: str,
    byte_limit: int,
    limit: int,
    *,
    scan: tuple[int, bool] = (0, False),
    qlabel: str = "queries",
    ev_spec: tuple[str, str] | None = None,
    extra_lims: Callable | None = None,
) -> ToolResult:
    """Run ``match_one`` for each query and fit results under ``byte_limit``."""
    results, entry_capped = [], False
    for term in queries:
        items, total, capped, extra = match_one(term)
        entry_capped = entry_capped or capped
        st = "found" if items else "not_found"
        results.append({"query": term, "status": st, "total_matches": total, key: items, **extra})
    n, (scan_limit, scan_capped) = len(results), scan

    def _build(kept: list[dict], om: int) -> ToolResult:
        lims = extra_lims(kept) if extra_lims else []
        if om:
            h = "look up the remaining ones in a smaller list."
            lims.append(omitted_note(om, n, qlabel, 0, h))
        if entry_capped:
            lims.append(f"At most {limit} {key} are returned per query.")
        if scan_capped:
            lims.append(
                f"Only the first {scan_limit} matching {key} were scanned; narrow broad queries or split the list."
            )
        found = sum(r["status"] == "found" for r in kept)
        ids = dict.fromkeys(x[ev_spec[1]] for r in kept for x in r[key]) if ev_spec else ()
        ev = [Evidence(ev_spec[0], u) for u in ids] if ev_spec else []
        data = {
            "requested": n,
            "returned": len(kept),
            "found": found,
            "not_found": len(kept) - found,
            "omitted": om,
            "results": kept,
        }
        more = bool(om or entry_capped or scan_capped)
        return ToolResult(data, ev, has_more=more, limitations=lims)

    return fit_list_result(results, _build, byte_limit, has_page=False)[0]
