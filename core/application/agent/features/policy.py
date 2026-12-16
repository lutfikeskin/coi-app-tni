"""Policy lookup, current detail and recorded history."""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import asdict
from datetime import datetime
from typing import Any, Literal, get_args

from pydantic import Field
from sqlalchemy import case, or_
from sqlalchemy.orm import selectinload

from core.application import errors as err
from core.application.agent import contracts as c
from core.application.agent import masking, sizing
from core.application.policy_lifecycle import resolve_policy_status
from core.application.policy_query import PolicyQueryService
from core.database import Policy

Section = Literal["summary", "coverages", "vehicles", "drivers", "additional_interests", "contacts"]
SEARCH_FIELDS = (
    "policy number (dashes and spaces ignored), insured and business name, insured street, "
    "city and ZIP, a whole two-letter state, carrier, underwriter, VIN, driver name, "
    "additional interest name or type, servicing customer name and email, Bitrix contact "
    "email, sales manager, responsible agent, and an exact phone number or email of the "
    "servicing customer. It does not match policy type, DOT or MC numbers"
)
_DOT_OR_MC = re.compile(r"\b(?:us\s*)?(?:dot|mc)\b", re.IGNORECASE)
_POLICY_RESULT_LIMIT, _HISTORY_TEXT_LIMIT = 24_576, 250
_LIMIT_FIELDS = (
    "per_person,per_accident,per_occurrence,combined_single_limit,aggregate,deductible,descriptor"
)
_COMPARE_FIELDS = "policy_number,carrier_name,policy_type,status,effective_date,expiration_date,premium,insured_name,address"
_EAGER_RELS = (Policy.customer, Policy.vehicles, Policy.drivers, Policy.additional_interests)
_POLICY_EAGER = tuple(selectinload(r) for r in _EAGER_RELS)


def clean_search_text(value: str) -> str:
    """Collapse spaces. A masked VIN ("…LH1234") searches by its visible characters."""
    return " ".join(value.replace(masking.MASK, " ").split())


class PolicySearchInput(sizing.BatchSearchInput):
    query: str | None = Field(
        None,
        min_length=1,
        max_length=200,
        description="Search text; partial text is allowed.",
    )
    queries: list[str] | None = Field(
        None,
        min_length=1,
        max_length=sizing.BATCH_SEARCH_LIST_LIMIT,
        description="Up to 30 search terms (such as policy numbers or VINs) to look up together "
        "in one call.",
    )
    page: int = Field(1, ge=1, le=50)
    limit: int = Field(10, ge=1, le=25)

    @classmethod
    def _clean_term(cls, value: str) -> str:
        return clean_search_text(value)


class PolicyGetInput(c.ToolInput):
    policy_id: int = Field(gt=0, description="Application policy id from policy_search.")
    sections: list[Section] = Field(
        default_factory=lambda: ["summary"],
        min_length=1,
        max_length=len(get_args(Section)),
        description="Which parts to read. Omitted sections are not retrieved.",
    )
    page: int = Field(1, ge=1, le=50, description="Page for list sections.")
    limit: int = Field(15, ge=1, le=40, description="Rows per list section.")


class PolicyHistoryInput(c.ToolInput):
    policy_id: int = Field(gt=0)
    page: int = Field(1, ge=1, le=50)
    limit: int = Field(10, ge=1, le=25)


class PolicyCompareInput(c.ToolInput):
    policy_id: int = Field(gt=0, description="The newer policy (for example the renewal).")
    other_policy_id: int | None = Field(
        None,
        gt=0,
        description="Policy to compare with. Omit to use the recorded prior term (renewal, "
        "rewrite or replaced policy); refused when policy_id has itself been renewed, since "
        "the renewal is then the newer policy.",
    )


def _bitrix_deal_id(value: str | None) -> int | None:
    text = str(value or "").strip()
    return int(text) if text.isdigit() and text != "0" else None


def policy_row(policy: Policy) -> dict:
    return {
        "policy_id": policy.id,
        "policy_number": policy.policy_number,
        "insured_name": policy.insured_name,
        "business_name": policy.business_name,
        "carrier_name": policy.carrier_name,
        "policy_type": policy.policy_type,
        "status": resolve_policy_status(policy),
        "effective_date": policy.effective_date,
        "expiration_date": policy.expiration_date,
        "customer_id": policy.customer_id,
        "bitrix_deal_id": _bitrix_deal_id(policy.bitrix_deal_id),
    }


def _match_item(policy: Policy, compact: str, fields: tuple[str, ...]) -> dict[str, Any]:
    num = PolicyQueryService._compact_policy_number(policy.policy_number or "")
    is_exact = bool(compact and num == compact)
    return {**policy_row(policy), "exact_policy_number_match": is_exact, "matched_on": list(fields)}


def _rank(policy: Policy, term: str) -> int:
    c_num = PolicyQueryService._compact_policy_number(term)
    num = PolicyQueryService._compact_policy_number(policy.policy_number or "")
    if c_num and c_num in num:
        return 0 if num == c_num else (1 if num.startswith(c_num) else 2)
    ins, needle = (policy.insured_name or "").strip().casefold(), term.strip().casefold()
    return 3 if ins.startswith(needle) else (4 if needle in ins else 5)


def policy_search(call: c.ToolCall, args: PolicySearchInput) -> c.ToolResult:
    qs = PolicyQueryService(call.session)
    dot_msg = "DOT and MC numbers are not searchable in this application."
    if args.queries is not None:
        uniq = list(dict.fromkeys(args.queries))
        cids_map = qs.contact_point_customer_ids_many(uniq)
        compacts = sorted({k for t in uniq if len(k := qs._compact_policy_number(t)) >= 3})
        order: list[Any] = [Policy.updated_at.desc(), Policy.id.desc()]
        if compacts:
            order.insert(0, case((qs._compact_policy_number_column().in_(compacts), 0), else_=1))
        scan_limit = max(300, len(uniq) * args.limit)
        clauses = (qs.database_policy_search_clause(t) for t in uniq)
        q = call.session.query(Policy).filter(or_(*clauses)).options(*_POLICY_EAGER)
        rows = q.order_by(*order).limit(scan_limit + 1).all()

        def rk(p):
            return (
                p.updated_at.replace(tzinfo=None) if p.updated_at else datetime.min,
                int(p.id or 0),
            )

        by_recency = sorted(rows[:scan_limit], key=rk, reverse=True)

        def _match(term: str):
            k, cids = qs._compact_policy_number(term), cids_map.get(term, frozenset())
            pairs = ((p, f) for p in by_recency if (f := qs.policy_search_matches(p, term, cids)))
            matched = sorted(pairs, key=lambda pair: _rank(pair[0], term))
            items = [_match_item(p, k, f) for p, f in matched[: args.limit]]
            ex = [
                p.id
                for p, _ in matched
                if k and qs._compact_policy_number(p.policy_number or "") == k
            ]
            extra = (
                {"exact_policy_number_match_id": ex[0]} if len(ex) == 1 and len(matched) > 1 else {}
            )
            return items, len(matched), len(matched) > args.limit, extra

        def dot(kept):
            return (
                [dot_msg]
                if any(r["status"] == "not_found" and _DOT_OR_MC.search(r["query"]) for r in kept)
                else []
            )

        scan = (scan_limit, len(rows) > scan_limit)
        return sizing.run_batch_search(
            args.queries,
            _match,
            "policies",
            _POLICY_RESULT_LIMIT,
            args.limit,
            scan=scan,
            ev_spec=("policy", "policy_id"),
            extra_lims=dot,
        )
    assert args.query is not None
    base = qs._database_policy_query(args.query)
    total, rank = base.count(), qs._relevance_rank(args.query)
    q = base.options(*_POLICY_EAGER).order_by(rank, Policy.updated_at.desc(), Policy.id.desc())
    rows = q.offset((args.page - 1) * args.limit).limit(args.limit).all()
    k, cids = qs._compact_policy_number(args.query), qs.contact_point_customer_ids(args.query)
    items = [_match_item(p, k, qs.policy_search_matches(p, args.query, cids)) for p in rows]
    data: dict = {"total_matches": total, "returned": len(items), "policies": items}
    lims, exact = [], []
    if k and total > 1:
        q_ex = base.filter(qs._compact_policy_number_column() == k)
        exact = q_ex.with_entities(Policy.id, Policy.policy_number).limit(2).all()
    if len(exact) == 1:
        e = exact[0]
        data["exact_policy_number_match_id"] = e.id
        lims.append(
            f"Only policy {e.policy_number} (policy_id {e.id}) has exactly this number; "
            f"the other {total - 1} matched on part of a field. Answer about it unless the person meant another."
        )
    elif total > 1:
        lims.append("Several records match. Confirm which one the person means.")
    if total == 0 and _DOT_OR_MC.search(args.query):
        lims.append(dot_msg)
    ev, more = [c.Evidence("policy", p.id) for p in rows], args.page * args.limit < total
    return c.ToolResult(data, ev, has_more=more, page=args.page, limitations=lims)


def _section_rows(d, name: str) -> list[dict]:
    if name == "coverages":
        return [
            {k: v for k, v in masking.mask_fields(asdict(i)).items() if v not in (None, "")}
            for i in d.coverages
        ]
    if name == "vehicles":
        return [
            {
                "vehicle_id": i.id,
                "year": i.year,
                "make": i.make,
                "model": i.model,
                "vin": masking.mask_vin(i.vin),
                "vehicle_type": i.vehicle_type,
                "gvw": i.gvw,
            }
            for i in d.vehicles
        ]
    if name == "drivers":
        return [sizing.pick(i, "full_name,is_excluded") for i in d.drivers]
    return [masking.mask_fields(asdict(i)) for i in d.additional_interests]


def policy_get(call: c.ToolCall, args: PolicyGetInput) -> c.ToolResult:
    qs = PolicyQueryService(call.session)
    if (d := qs.get_policy_detail_dto(args.policy_id)) is None:
        raise err.ResourceNotFoundError("Policy not found.")
    pol, svc = call.session.get(Policy, args.policy_id), d.servicing_contact
    sections = list(dict.fromkeys(args.sections))
    prior_id, succ_id = qs.renewal_links([d.id])[d.id]
    deal_id = _bitrix_deal_id(d.bitrix_deal_id)
    cols = ("coverages", "vehicles", "drivers", "additional_interests")
    counts = {n: len(getattr(d, n)) for n in cols}
    data: dict = {
        "policy_id": d.id,
        "record_version": d.version,
        "policy_term_id": pol.policy_term_id if pol else None,
        "bitrix_deal_id": deal_id,
        "renewal": {"prior_policy_id": prior_id, "renewed_by_policy_id": succ_id},
        "sections_retrieved": sections,
        "collection_counts": counts,
    }
    lims = ["An empty recorded value means not recorded, not that the coverage is absent."]
    if "summary" in sections:
        summary = {
            "policy_number": d.policy_number,
            "insured_name": d.insured_name,
            "business_name": d.business_name,
            "insured_street": d.insured_address,
            "insured_city": d.insured_city,
            "insured_state": d.insured_state_code,
            "insured_zip": d.insured_zip,
            "policy_state": (pol.state or None) if pol else None,
            "customer_id": svc.customer_id if svc else None,
            "customer_name": (svc.name or None) if svc else None,
            "carrier_name": d.carrier_name,
            "underwriter_name": d.underwriter_name,
            "naic_number": d.naic_number,
            "policy_type": d.policy_type,
            "status": d.status,
            "effective_date": d.effective_date,
            "expiration_date": d.expiration_date,
            "premium_as_recorded": d.premium,
            "premium_currency": pol.premium_currency if pol else None,
            "premium_source": pol.premium_source if pol else None,
            "bitrix_premium": pol.bitrix_premium if pol else None,
            "bitrix_deal_id": deal_id,
            "financial_responsibility_name": d.financial_responsibility_name,
            "sales_manager": d.bitrix_sales_manager_name,
            "responsible_agent": d.bitrix_responsible_agent_name,
        }
        data["summary"] = summary
        data["summary_not_recorded"] = sorted(k for k, v in summary.items() if v in (None, ""))
        if d.premium:
            lims.append("premium_as_recorded is shown exactly as stored.")
        if summary["bitrix_premium"]:
            lims.append("bitrix_premium is the Bitrix deal's premium at the last sync.")
    if "contacts" in sections:
        emails, seen = [], set()
        srcs = (
            (d.bitrix_contact_email, "bitrix_deal_contact"),
            (svc.email if svc else None, "servicing_customer"),
        )
        for val, src in srcs:
            if (key := str(val or "").strip().casefold()) and key not in seen:
                seen.add(key)
                emails.append({"value": masking.mask_email(val), "source": src})
        phone = svc.phone if svc else None
        phones = (
            [{"value": masking.mask_phone(phone), "source": "servicing_customer"}] if phone else []
        )
        data["contacts"] = {"emails": emails, "phones": phones}
        if (not emails or not phones) and d.bitrix_deal_id:
            lims.append("The linked Bitrix deal may hold more contact details: crm_deal_contacts.")
    start, paged = (args.page - 1) * args.limit, {}
    for name in cols:
        if name not in sections:
            continue
        all_rows = _section_rows(d, name)
        chunk = all_rows[start : start + args.limit]
        more_s = start + args.limit < len(all_rows)
        paged[name] = (
            chunk,
            {"total": len(all_rows), "returned": len(chunk), "page": args.page, "has_more": more_s},
        )

    def _build(cap: int) -> c.ToolResult:
        out, more, omitted = dict(data), False, {}
        for name, (rows, meta) in paged.items():
            kept, sm = rows[:cap], dict(meta)
            if (left := len(rows) - len(kept)) > 0:
                sm.update(returned=len(kept), omitted=left, has_more=True)
                omitted[name] = left
            out[name], more = {"items": kept, **sm}, more or sm["has_more"]
        out_lims = list(lims)
        if omitted:
            out["omitted"] = omitted
            parts = ", ".join(f"{k}: {v}" for k, v in omitted.items())
            cap_h = f" (at most {cap})" if cap else ""
            out_lims.append(
                f"{sum(omitted.values())} rows on this page were left out to fit the result size limit "
                f"({parts}); request fewer sections at once or a lower limit{cap_h} to read the rest without skipping."
            )
        ev = [c.Evidence("policy", d.id)]
        return c.ToolResult(out, ev, has_more=more, page=args.page, limitations=out_lims)

    max_rows = max((len(r) for r, _ in paged.values()), default=0)
    return sizing.fit_capped_result(max_rows, _build, _POLICY_RESULT_LIMIT, has_page=True)[0]


def _scrub_history(field: str, val: Any) -> Any:
    if field == "drivers" and isinstance(val, dict):
        return {k: val.get(k) for k in ("full_name", "is_excluded") if k in val}
    if field == "drivers" and isinstance(val, (list, tuple)):
        return [_scrub_history(field, x) for x in val]
    return masking.mask_fields(val, field)


def _item_id(field: str, item: Any) -> tuple[str, str] | None:
    if not isinstance(item, dict):
        return None
    if field == "vehicles":
        if not (vin := str(item.get("vin") or "").strip()):
            return None
        lbl = " ".join(str(item.get(p)) for p in ("year", "make", "model") if item.get(p))
        return vin, f"{lbl or 'Vehicle'} (VIN {vin})"
    if field == "coverages":
        if not (cn := str(item.get("name") or item.get("type") or "").strip()):
            return None
        vin = str(item.get("vehicle_vin") or "").strip()
        return f"{cn.casefold()}|{vin}", f"{cn} (VIN {vin})" if vin else cn
    k = {"drivers": "full_name", "additional_interests": "name"}.get(field)
    text = str(item.get(k) or "").strip() if k else ""
    return (text.casefold(), text) if text else None


def _pack_diff(field: str, cnts: tuple, buckets: dict, cap: int, sfx: str = "") -> tuple[dict, int]:
    s: dict[str, Any] = {
        f"{n}{sfx}_count": v for n, v in zip(("before", "after", "unchanged"), cnts, strict=True)
    }
    om = 0
    for k, b in buckets.items():
        s[f"{k}{sfx}_count"] = len(b)
        if b:
            if cap > 0:
                s[f"{k}{sfx}"] = b[:cap]
            if (left := max(0, len(b) - cap)) > 0:
                s[f"{k}{sfx}_omitted"] = left
                om += left
    return {"field": field, "summary": s}, om


def _summarize_change(change: dict[str, Any], cap: int) -> tuple[dict[str, Any], bool, int]:
    field, old, new = change["field"], change.get("old_value"), change.get("new_value")
    if isinstance(old, list) or isinstance(new, list):
        ol = old if isinstance(old, list) else ([] if old is None else [old])
        nl = new if isinstance(new, list) else ([] if new is None else [new])
        if len(ol) + len(nl) > 2 or sizing.json_bytes(change) > 600:
            ok = [json.dumps(x, sort_keys=True, default=str, ensure_ascii=False) for x in ol]
            nk = [json.dumps(x, sort_keys=True, default=str, ensure_ascii=False) for x in nl]
            matched = Counter(ok) & Counter(nk)

            def _minus(xs, ks):
                rem, out = Counter(matched), []
                for x, k in zip(xs, ks, strict=True):
                    if rem[k] > 0:
                        rem[k] -= 1
                    else:
                        out.append(x)
                return out

            r_raw, a_raw = _minus(ol, ok), _minus(nl, nk)
            r_ids, a_ids = [_item_id(field, x) for x in r_raw], [_item_id(field, x) for x in a_raw]
            rc, ac = Counter(p[0] for p in r_ids if p), Counter(p[0] for p in a_ids if p)
            paired = {k for k, n in rc.items() if n == 1 and ac.get(k) == 1}
            amap = {p[0]: x for x, p in zip(a_raw, a_ids, strict=True) if p and p[0] in paired}
            changed, removed = [], []
            for x, p in zip(r_raw, r_ids, strict=True):
                if p and p[0] in paired:
                    aft, ks = amap[p[0]], sorted(set(x) | set(amap[p[0]]))
                    diffs = {
                        k: {"before": x.get(k), "after": aft.get(k)}
                        for k in ks
                        if x.get(k) != aft.get(k)
                    }
                    changed.append({"item": p[1], "fields": diffs})
                else:
                    removed.append(x)
            added = [x for x, p in zip(a_raw, a_ids, strict=True) if not p or p[0] not in paired]
            b = {"added": added, "removed": removed, "changed": changed}
            s, om = _pack_diff(field, (len(ol), len(nl), sum(matched.values())), b, cap)
            return s, True, om
    if (isinstance(old, dict) or isinstance(new, dict)) and sizing.json_bytes(change) > 800:
        od, nd = (old if isinstance(old, dict) else {}), (new if isinstance(new, dict) else {})
        ak = sorted(set(od) | set(nd))
        add, rem = [k for k in ak if k not in od], [k for k in ak if k not in nd]
        chg = [k for k in ak if k in od and k in nd and od[k] != nd[k]]
        unch = len(ak) - len(add) - len(rem) - len(chg)
        b = {"added": add, "removed": rem, "changed": chg}
        s, om = _pack_diff(field, (len(od), len(nd), unch), b, cap, "_keys")
        return s, True, om
    shrunk, trimmed = dict(change), False
    for side in ("old_value", "new_value"):
        if isinstance(v := shrunk.get(side), str) and len(v) > _HISTORY_TEXT_LIMIT + 50:
            shrunk[side], trimmed = f"{v[:_HISTORY_TEXT_LIMIT]}… ({len(v)} chars total)", True
    return shrunk, trimmed, 0


def policy_history(call: c.ToolCall, args: PolicyHistoryInput) -> c.ToolResult:
    qs = PolicyQueryService(call.session)
    res = qs.list_policy_history(args.policy_id, page=args.page, page_size=args.limit)
    if res is None:
        raise err.ResourceNotFoundError("Policy not found.")
    entries = []
    for e in res.items:
        item = asdict(e)

        def sc(ch):
            return {
                **ch,
                "old_value": _scrub_history(ch["field"], ch["old_value"]),
                "new_value": _scrub_history(ch["field"], ch["new_value"]),
            }

        item["changes"] = [sc(ch) for ch in item["changes"]]
        item["authority"] = (
            "canonical_revision" if e.entry_key.startswith("revision") else "legacy_history"
        )
        entries.append(item)
    page_more = args.page * args.limit < res.total_items
    base_lims = [
        "History records what changed and when. It does not establish why.",
        "legacy_history entries predate revision tracking and may be incomplete.",
    ]

    def _build(kept: list[dict], om: int, *, summarized=False, om_items=0) -> c.ToolResult:
        data: dict[str, Any] = {"total_entries": res.total_items, "entries": kept}
        lims = list(base_lims)
        if summarized:
            data["summarized"] = True
            if om_items:
                data["omitted_change_items"] = om_items
            lims.append(
                "Large collection changes were summarized with before/after/added/removed/changed "
                "counts and bounded previews to fit the result size limit; use policy_get for current full collections."
            )
        if om:
            data.update(returned=len(kept), omitted=om)
            h = "pass a lower limit{cap} to read the rest without skipping."
            lims.append(
                sizing.omitted_note(om, len(entries), "history entries on this page", len(kept), h)
            )
        ev = [c.Evidence("policy_history", args.policy_id)]
        return c.ToolResult(
            data, ev, has_more=page_more or bool(om), page=args.page, limitations=lims
        )

    if sizing.envelope_bytes(raw := _build(entries, 0), has_page=True) <= _POLICY_RESULT_LIMIT:
        return raw

    def _br(rs, om):
        return _build(
            [r[0] for r in rs], om, summarized=any(r[1] for r in rs), om_items=sum(r[2] for r in rs)
        )

    rows: list[tuple[dict, bool, int]] = []
    for cap in (10, 5, 2, 0):
        rows = [
            ({**e, "changes": [p[0] for p in pts]}, any(p[1] for p in pts), sum(p[2] for p in pts))
            for e in entries
            for pts in ([_summarize_change(ch, cap) for ch in e["changes"]],)
        ]
        if (
            cap > 0
            and sizing.envelope_bytes(cand := _br(rows, 0), has_page=True) <= _POLICY_RESULT_LIMIT
        ):
            return cand
        if cap in (2, 0):
            fitted, om = sizing.fit_list_result(rows, _br, _POLICY_RESULT_LIMIT, has_page=True)
            if om < len(rows):
                return fitted
    if rows:
        first, _, base_om = rows[0]

        def _one(kc: list[dict], oc: int) -> c.ToolResult:
            entry = {**first, "changes": kc, **({"changes_omitted": oc} if oc else {})}
            return _build([entry], len(rows) - 1, summarized=True, om_items=base_om + oc)

        return sizing.fit_list_result(first["changes"], _one, _POLICY_RESULT_LIMIT, has_page=True)[
            0
        ]
    return fitted


def policy_compare(call: c.ToolCall, args: PolicyCompareInput) -> c.ToolResult:
    """Deterministic difference between two policies; the model only explains it."""
    qs = PolicyQueryService(call.session)
    if (new := qs.get_policy_detail_dto(args.policy_id)) is None:
        raise err.ResourceNotFoundError("Policy not found.")
    other_id = args.other_policy_id
    if other_id is None:
        prior_id, succ_id = qs.renewal_links([new.id])[new.id]
        if succ_id is not None:
            own = (
                f" To compare it with its own prior term, pass other_policy_id={prior_id}."
                if prior_id
                else ""
            )
            msg = f"Policy {new.id} was renewed or replaced by policy {succ_id}. To see what changed at that renewal, compare policy_id={succ_id}.{own}"
            raise err.ApplicationValidationError(msg, error_code="policy.has_successor")
        other_id = prior_id
    if other_id is None:
        msg = "No prior term is recorded for this policy. For changes recorded on this policy use policy_history; to compare with another policy, pass other_policy_id."
        raise err.ApplicationValidationError(msg, error_code="policy.no_prior_term")
    if (old := qs.get_policy_detail_dto(other_id)) is None:
        raise err.ResourceNotFoundError("Policy not found.")
    summary_changes = [
        {"field": f, "before": getattr(old, f), "after": getattr(new, f)}
        for f in _COMPARE_FIELDS.split(",")
        if getattr(old, f) != getattr(new, f)
    ]

    def ck(i):
        return f"{(i.name or '').strip().lower()}|{i.vehicle_vin or ''}"

    oc, nc = {ck(i): i for i in old.coverages}, {ck(i): i for i in new.coverages}
    cov_changes, lfields = [], _LIMIT_FIELDS.split(",")
    for k in sorted(set(oc) | set(nc)):
        b, a = oc.get(k), nc.get(k)
        cur = a or b
        vs = f" (VIN {masking.mask_vin(cur.vehicle_vin)})" if cur.vehicle_vin else ""
        lbl = (cur.name or "Coverage") + vs
        if b is None or a is None:
            cov_changes.append({"coverage": lbl, "change": "added" if b is None else "removed"})
            continue
        diffs = {
            f: {"before": getattr(b, f), "after": getattr(a, f)}
            for f in lfields
            if getattr(b, f) != getattr(a, f)
        }
        if diffs:
            cov_changes.append({"coverage": lbl, "change": "changed", "fields": diffs})

    def _vnm(v):
        return " ".join(str(p) for p in (v.year, v.make, v.model) if p) or "Vehicle"

    def _vl(v):
        return f"{_vnm(v)} (VIN {masking.mask_vin(v.vin)})" if v.vin else _vnm(v)

    nv = {v.vin or f"{v.year} {v.make} {v.model}": _vl(v) for v in new.vehicles}
    ov = {v.vin or f"{v.year} {v.make} {v.model}": _vl(v) for v in old.vehicles}
    nd, od = {d.full_name for d in new.drivers}, {d.full_name for d in old.drivers}
    diffs_map = {
        "coverage_changes": cov_changes,
        "vehicles_added": sorted(lbl for k, lbl in nv.items() if k not in ov),
        "vehicles_removed": sorted(lbl for k, lbl in ov.items() if k not in nv),
        "drivers_added": sorted(nd - od),
        "drivers_removed": sorted(od - nd),
    }
    base_lims = [
        "Coverages are matched by name and vehicle; a renamed coverage shows as removed and added.",
        "Values are compared exactly as recorded; the reason for a change is not recorded.",
    ]

    def _build(cap: int) -> c.ToolResult:
        head = {
            "newer_policy_id": new.id,
            "older_policy_id": old.id,
            "summary_changes": summary_changes,
        }
        data: dict[str, Any] = {**head, **{k: v[:cap] for k, v in diffs_map.items()}}
        om = {k: len(v) - cap for k, v in diffs_map.items() if len(v) > cap}
        lims = list(base_lims)
        if om:
            cc = Counter(x["change"] for x in cov_changes)
            cov_c = {
                "total": len(cov_changes),
                "added": cc["added"],
                "removed": cc["removed"],
                "changed": cc["changed"],
            }
            rest_c = {k: len(v) for k, v in diffs_map.items() if k != "coverage_changes"}
            data["counts"] = {
                "summary_changes": len(summary_changes),
                "coverage_changes": cov_c,
                **rest_c,
            }
            data["omitted"], data["omitted_total"] = om, (om_total := sum(om.values()))
            parts = ", ".join(f"{k}: {v}" for k, v in om.items())
            lims.append(
                f"{om_total} differences were left out to fit the result size limit ({parts}); counts holds the full totals. "
                "Use policy_get with sections (coverages, vehicles, drivers) and page/limit to inspect either policy in full."
            )
        ev = [c.Evidence("policy", new.id), c.Evidence("policy", old.id)]
        return c.ToolResult(data, ev, has_more=bool(om), limitations=lims)

    max_len = max((len(v) for v in diffs_map.values()), default=0)
    return sizing.fit_capped_result(max_len, _build, _POLICY_RESULT_LIMIT)[0]


INSTRUCTIONS = """\
Policies: history entries are canonical_revision or legacy_history; say which one
an answer relies on."""
_DS = (
    f"Find policies. Matches {SEARCH_FIELDS}; to filter or count by type, carrier, state, agent "
    "or dates use policy_list or policy_counts. Returns candidates with total_matches. Search "
    "with the full VIN, email or phone the person typed, or a VIN's last characters. Pass "
    "several at once with queries (up to 30)."
)
_DG = (
    "Read the CURRENT recorded policy, by section, with its recorded prior and renewal policy "
    "ids. VINs show their last 6 characters; contact emails and phone are masked and name their "
    "source."
)
_DC = (
    "Compare a policy with its prior term (renewal) or another policy: summary fields, coverage "
    "limits, vehicles and drivers added or removed."
)
_DH = (
    "Read recorded changes to a policy with before/after values, source and time. Does not "
    "explain why a change happened."
)
_TOOLS = (
    ("policy_search", "Searched policies", _DS, PolicySearchInput, policy_search),
    ("policy_get", "Read policy", _DG, PolicyGetInput, policy_get),
    ("policy_compare", "Compared policies", _DC, PolicyCompareInput, policy_compare),
    ("policy_history", "Read policy history", _DH, PolicyHistoryInput, policy_history),
)
FEATURE = c.FeatureSpec(
    "policy_read",
    tuple(sizing.tool(*row, result_byte_limit=_POLICY_RESULT_LIMIT) for row in _TOOLS),
    INSTRUCTIONS,
)
