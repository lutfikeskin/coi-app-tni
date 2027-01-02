"""FMCSA motor carrier lookup (legacy L&I, Motus, SMS Census/Safety, OOS, Revocations)."""

from __future__ import annotations

import json
import re
from contextlib import suppress
from datetime import date, datetime
from typing import Any

from pydantic import Field, model_validator
from sqlalchemy import or_

from core import business_time
from core.application.agent import contracts as _c
from core.application.agent.executor import configure_tool_transaction
from core.application.agent.sizing import envelope_bytes, fit_list_result
from core.application.authorization import Capability
from core.application.errors import ProviderUnavailableError, ResourceNotFoundError
from core.application.policy_lifecycle import resolve_policy_status
from core.application.policy_query import PolicyQueryService
from core.database import Customer, Policy
from integrations import fmcsa as _fmcsa
from policyextract._util.policy_number import normalize_policy_number_for_matching as _npn

filings_query_limit = _fmcsa.filings_query_limit
FMCSA_BATCH_LIMIT, FMCSA_RESULT_LIMIT, FMCSA_TOOL_DEADLINE_SECONDS = 10, 24_576, 15.0
BOOK_NEEDLE_MIN_DIGITS, BOOK_SCAN_LIMIT = 5, 50
_AM, _AUTH_KINDS = ("authority", "motus_carrier"), ("common", "contract", "broker")
_AUTH_STATUS = {"A": "Active", "I": "Inactive", "N": "None"}
_OP_LABELS = {"A": "Interstate", "B": "Intrastate Hazmat", "C": "Intrastate Non-Hazmat"}
_FLAGS = {"Y": True, "TRUE": True, "N": False, "FALSE": False}
_AUTH_TYPES = {"property": "property", "passenger": "passenger", "hhg": "household_goods"}
_AUTH_TYPES |= {"private_auth": "private", "enterprise": "enterprise"}
_SAFETY_COLS = (
    ("inspections_total", "insp_total"),
    ("driver_inspections_total", "driver_insp_total"),
    ("driver_oos_inspections_total", "driver_oos_insp_total"),
    ("vehicle_inspections_total", "vehicle_insp_total"),
    ("vehicle_oos_inspections_total", "vehicle_oos_insp_total"),
)
_INS_FORMS = {"91": "BI&PD Liability", "34": "Cargo Liability", "83": "Cargo Surety Bond"}
_INS_FORMS |= {"91X": "BI&PD Liability — Multiple Insurers", "82": "Public Liability Surety Bond"}
_INS_FORMS |= {"91MX": "BI&PD Liability — Mexico-Domiciled Carrier"}
_INS_FORMS |= {"84": "Property Broker Surety Bond", "85": "Property Broker Trust Fund Agreement"}
_MOTUS_INS_TYPES = {"1": "BI&PD", "2": "Cargo", "3": "Bond", "4": "Trust Fund"}
_MOTUS_INS_CLASSES = {
    "P": "Primary",
    "E": "Excess",
    "1": "Full Security Limits (1043.2(b)(1))",
    "2": "Full Security Limits (1043.2(b)(2))",
}
_BASICS = (("unsafe_driv", "Unsafe Driving"), ("hos_driv", "Hours-of-Service (HOS) Compliance"))
_BASICS += (("driv_fit", "Driver Fitness"), ("contr_subst", "Controlled Substances and Alcohol"))
_BASICS += (("veh_maint", "Vehicle Maintenance"),)
_SRC_NAMES = {
    "authority": "legacy L&I authority/carrier data",
    "motus_carrier": "Motus carrier registration data",
    "census": "SMS census details",
    "filings": "legacy insurance filings",
    "motus_filings": "Motus insurance filings",
    "oos": "out-of-service orders",
    "revocations": "revocation history",
    "safety": "SMS safety BASIC alerts",
}
_TAG_PAT = r"\b(us\s*dot|dot|mc)(?:\s*(?:no\.?|number|#))?\s*[-:]?\s*(\d+(?:,\d{3})*)\b"
_TAG_RE = re.compile(_TAG_PAT, re.IGNORECASE)
_BARE_NUM_RE = re.compile(r"(?<![A-Za-z0-9])(\d+(?:,\d{3})*)(?![A-Za-z0-9])")
_DOCKET_RE = re.compile(r"^([A-Z]{2})\s*[-]?\s*(\d{1,10})$", re.IGNORECASE)
_WORDS = re.compile(r"[a-z0-9]+").findall
_CO_DROP = {"llc", "inc", "incorporated", "corp", "corporation", "co", "company", "ltd", "limited"}
_INS_DROP = _CO_DROP | {"insurance", "ins"}


class FmcsaCarrierInput(_c.ToolInput):
    dot_numbers: list[str] | None = Field(None, min_length=1, max_length=FMCSA_BATCH_LIMIT)
    mc_numbers: list[str] | None = Field(None, min_length=1, max_length=FMCSA_BATCH_LIMIT)
    name: str | None = Field(None, min_length=2, max_length=120)
    state: str | None = Field(None, min_length=2, max_length=2)
    policy_ids: list[int] | None = Field(None, min_length=1, max_length=FMCSA_BATCH_LIMIT)
    customer_id: int | None = Field(None, gt=0)

    @model_validator(mode="after")
    def _validate(self) -> FmcsaCarrierInput:
        modes = (self.dot_numbers, self.mc_numbers, self.name, self.policy_ids, self.customer_id)
        if sum(m is not None for m in modes) != 1:
            raise ValueError("Give one of dot_numbers, mc_numbers, name, policy_ids, customer_id.")
        if self.state is not None:
            if self.name is None or not re.match(r"^[A-Za-z]{2}$", st := self.state.strip()):
                raise ValueError("state requires name and must be a two-letter code.")
            self.state = st.upper()
        if self.name is not None:
            self.name = " ".join(self.name.split())
            if len(self.name) < 2:
                raise ValueError("name must be at least 2 non-space characters.")
        if self.dot_numbers:
            self.dot_numbers = _uniq(_fmcsa.normalize_dot(v) for v in self.dot_numbers)
        if self.mc_numbers:
            self.mc_numbers = _uniq(_fmcsa.normalize_mc(v) for v in self.mc_numbers)
        if self.policy_ids:
            if any(p <= 0 for p in self.policy_ids):
                raise ValueError("Each policy_id must be a positive integer.")
            self.policy_ids = _uniq(self.policy_ids)
        return self


def _uniq(items) -> list:
    return list(dict.fromkeys(items))


def _opt(d: dict[str, Any], **kw: Any) -> dict[str, Any]:
    d.update({k: v for k, v in kw.items() if v})
    return d


def _clean(v: Any) -> str | None:
    return " ".join(str(v or "").split()) or None


def _u(v: Any) -> str:
    return str(v or "").strip().upper()


def _num(v: Any, *, as_int: bool = True, scale: int = 0) -> int | float | None:
    with suppress(ValueError):
        f = float(str(v or "").strip())
        if scale:
            return round(f) * scale if round(f) >= 0 else None
        return round(f) if as_int else (int(f) if f.is_integer() else round(f, 2))
    return None


def _flag(v: Any, *, mail: bool = False) -> bool | str | None:
    return {"N": True, "Y": False}.get(_u(v)) if mail else _FLAGS.get(s := _u(v), s or None)


def _date(v: Any) -> tuple[date | None, str | None]:
    head = str(v or "").strip().split(" ", 1)[0]
    for fmt in ("%d-%b-%y", "%d-%b-%Y", "%m/%d/%Y", "%Y%m%d", "%Y-%m-%d"):
        with suppress(ValueError):
            return (d := datetime.strptime(head, fmt).date()), d.isoformat()
    return None, _clean(v)


def _docket(v: Any) -> tuple[str | None, str | None, str | None]:
    if m := _DOCKET_RE.match(raw := _u(v)):
        pfx, num = m.group(1), m.group(2).lstrip("0") or m.group(2)
        return f"{pfx}-{num}", pfx, num
    return (raw or None), None, (raw or None)


def _row_ids(r: dict[str, Any]) -> tuple[str | None, str | None]:
    s = str(r.get("dot_number") or r.get("usdot_number") or "").strip()
    _, p, n = _docket(r.get("docket_number"))
    d = (s.lstrip("0") or None) if s.isdigit() else None
    return d, (n.lstrip("0") or None) if p == "MC" and n else None


def _norm_words(value: str | None, drop: set[str], *, tail: bool = False) -> str:
    toks = _WORDS((value or "").casefold())
    while tail and toks and toks[-1] in drop:
        toks.pop()
    return " ".join(toks if tail else (t for t in toks if t not in drop))


def _snapshot(p: Policy) -> dict[str, Any]:
    raw: Any = {}
    with suppress(ValueError):
        raw = json.loads(getattr(p, "extraction_extras", None) or "{}")
    ex = raw if isinstance(raw, dict) else {}
    comp = ex.get("compliance") if isinstance(ex.get("compliance"), dict) else {}
    ids: dict[str, list[str]] = {"dot": [], "mc": []}
    for keys, dk in ((("dot_number", "dot"), "dot"), (("motor_carrier_id", "mc_number"), "mc")):
        for val in (v for s in (comp, ex) for k in keys if (v := str(s.get(k) or "").strip())):
            tagged = [("mc" if t.lower() == "mc" else "dot", n) for t, n in _TAG_RE.findall(val)]
            bare = [(dk, m) for m in _BARE_NUM_RE.findall(_TAG_RE.sub(" ", val))]
            for kind, x in [*tagged, *bare] if tagged else [(dk, val)]:
                with suppress(ValueError):
                    fn = _fmcsa.normalize_dot if kind == "dot" else _fmcsa.normalize_mc
                    ids[kind].append(fn(x))
    veh, rk = ex.get("vehicles_ontology"), "radius_of_operation"
    boxes = [*(veh if isinstance(veh, list) else ()), ex.get("policy_ontology")]
    radii = (v for b in boxes if isinstance(b, dict) and (v := _clean(b.get(rk))))
    brief = {"policy_id": int(p.id), "policy_number": p.policy_number}
    brief |= {"insured_name": p.insured_name, "carrier_name": p.carrier_name}
    brief["status"] = resolve_policy_status(p)
    d, m = tuple(_uniq(ids["dot"])), tuple(_uniq(ids["mc"]))
    out = {"brief": brief, "business_name": p.business_name, "underwriter_name": p.underwriter_name}
    return out | {"dots": d, "mcs": m, "radii": tuple(_uniq(radii))}


def _load_book_matches(session, tid: int, dots: set[str], mcs: set[str]):
    mn = BOOK_NEEDLE_MIN_DIGITS
    skipped = [f"DOT {d}" for d in sorted(dots) if len(d) < mn]
    skipped += [f"MC-{m}" for m in sorted(mcs) if len(m) < mn]
    if not (searchable := sorted(n for n in (dots | mcs) if len(n) >= mn)):
        return {}, False, skipped
    needles = _uniq(v for n in searchable for v in (n, f"{int(n):,}"))
    ex, tc = Policy.extraction_extras, PolicyQueryService.policy_tenant_clause(tid)
    ck = ('"dot_number"', '"dot"', '"motor_carrier_id"', '"mc_number"')
    has_k, has_n = or_(*(ex.contains(k) for k in ck)), or_(*(ex.contains(n) for n in needles))
    q = session.query(Policy).filter(ex.is_not(None), tc, has_k, has_n)
    rows = q.order_by(Policy.updated_at.desc(), Policy.id.desc()).limit(BOOK_SCAN_LIMIT + 1).all()
    matches: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for snap in (_snapshot(p) for p in rows[:BOOK_SCAN_LIMIT]):
        for kind, target in (("dot", dots), ("mc", mcs)):
            for val in target.intersection(snap[f"{kind}s"]):
                matches.setdefault((kind, val), []).append(snap)
    return matches, len(rows) > BOOK_SCAN_LIMIT, skipped


def _match_filings(dot: str | None, mcs: set[str], legacy: list, motus: list) -> list:
    seen: dict[tuple[Any, ...], tuple[tuple[str, str], dict[str, Any]]] = {}
    srcs = (("legacy", legacy, 1000, "name_company"), ("motus", motus, 1, "insurance_company_name"))
    for src, rows, sc, co_col in srcs:
        for r in rows:
            rd, rm = _row_ids(r)
            if not ((dot and rd == dot) or (rm and rm in mcs)):
                continue
            g = r.get
            code, ins, pol = _clean(g("ins_form_code")), _clean(g(co_col)), _clean(g("policy_no"))
            nc = code.upper().removeprefix("BMC-") if code else ""
            eff, eff_s = _date(g("effective_date"))
            cancl_s = _date(g("cancl_effective_date"))[1] if src == "legacy" else None
            npol, nins = _npn(pol) or "", _norm_words(ins, _INS_DROP)
            use_n = bool(npol and npol != "NONE" and nins)
            key = (nc, npol, nins, eff_s or "") if use_n else (nc, pol, eff_s, cancl_s, ins)
            # Legacy rows come first. Prefer a filed cancellation over its undated
            # duplicate, including when Motus also reports the same form.
            if key in seen and (not cancl_s or seen[key][1]["cancellation_filed"]):
                continue
            trans, _ = _date(g("trans_date"))
            t = _MOTUS_INS_TYPES.get(str(g("ins_type_code") or "").strip())
            c = _MOTUS_INS_CLASSES.get(_u(g("ins_class_code")))
            tdesc = _clean(g("mod_col_1")) if src == "legacy" else "/".join(filter(None, (t, c)))
            lbl = f"BMC-{nc} ({d})" if (d := _INS_FORMS.get(nc)) else code
            ul, mc = _num(g("underl_lim_amount"), scale=sc), _num(g("max_cov_amount"), scale=sc)
            e: dict[str, Any] = {"source": src, "form_code": code, "form_label": lbl}
            e |= {"type_description": tdesc or None, "insurer": ins, "policy_number": pol}
            e |= {"underlying_limit_usd": ul, "max_coverage_usd": mc, "effective_date": eff_s}
            e |= {"cancellation_effective_date": cancl_s, "cancellation_filed": bool(cancl_s)}
            seen[key] = ((eff.isoformat() if eff else "", trans.isoformat() if trans else ""), e)
    return [e for _, e in sorted(seen.values(), key=lambda p: p[0], reverse=True)]


def _collect_alerts(rec: dict[str, Any], filings: list, revs: list) -> list[str]:
    motus, add = rec.get("motus") or {}, (alerts := []).append
    for o in (rec.get("out_of_service") or {}).get("active_orders", ()):
        d, rsn = o.get("oos_date") or "date unknown", o.get("oos_reason") or "reason unlisted"
        add(f"Active Out-of-Service order ({d}: {rsn})")
    if revs:
        d, rt = revs[0].get("effective_date") or "date unknown", revs[0].get("revocation_type")
        add(f"{len(revs)} revocation(s) on record (latest {d}: {rt or 'revocation'})")
    for a in motus.get("authorities", ()):
        if (st := str(a.get("op_auth_status") or "")).casefold() in ("inactive", "withdrawn"):
            add(f"Motus authority {st} ({a.get('op_auth_type') or 'authority'})")
    for dk in rec.get("dockets", ()):
        for k in _AUTH_KINDS:
            if str(dk.get(f"{k}_status") or "").casefold() == "inactive":
                add(f"Legacy {k} authority Inactive ({dk.get('docket') or 'docket'})")
    reqs = [(a["insurance_requirements"], "Motus") for a in motus.get("authorities", ())]
    reqs += [(r0, "legacy")] if (r0 := rec.get("insurance_requirements")) else []
    for r, src in reqs:
        req, have = r.get("min_bipd_required_usd"), r.get("bipd_on_file_usd")
        if req and (have is None or have < req):
            add(f"BI&PD on file (${have or 0:,}) below required minimum (${req:,}) ({src})")
        for fld, lbl in (("cargo", "Cargo insurance"), ("bond", "Bond")):
            if r.get(f"{fld}_required") is True and r.get(f"{fld}_on_file") is False:
                add(f"{lbl} required but not on file ({src})")
    for f in (x for x in filings if x.get("cancellation_filed")):
        p, cd = f.get("policy_number") or "unknown", f.get("cancellation_effective_date")
        add(f"Cancellation filed on policy {p} (effective {cd or 'date unknown'})")
    m = (
        (rec.get("undeliverable_mail"), "mail flagged (legacy L&I)"),
        (motus.get("business_mail_undeliverable"), "business mail flagged (Motus)"),
        (motus.get("mailing_mail_undeliverable"), "mailing address flagged (Motus)"),
    )
    alerts.extend(f"Undeliverable {txt}" for flag, txt in m if flag is True)
    for ba in (rec.get("safety") or {}).get("basic_alerts", ()):
        add(f"SMS BASIC alert: {ba['basic']} (measure {ba.get('measure')})")
    return _uniq(alerts)


def _book_crosscheck(rec: dict, filings: list, policies: list, *, filings_ok: bool) -> dict:
    legal, dba = rec.get("legal_name"), rec.get("dba_name")
    n_l, n_d = _norm_words(legal, _CO_DROP, tail=True), _norm_words(dba, _CO_DROP, tail=True)
    raw = (n for p in policies for n in (p["brief"]["insured_name"], p["business_name"]))
    our_names = _uniq(n for n in raw if n and n.strip())
    our_norm = {_norm_words(n, _CO_DROP, tail=True) for n in our_names} - {""}
    if not n_l or not our_norm:
        nc: dict[str, Any] = {"status": "unknown"}
    elif n_l in our_norm:
        nc = {"status": "match"}
    elif n_d and n_d in our_norm:
        nc = {"status": "dba_match", "fmcsa_legal_name": legal, "fmcsa_dba_name": dba}
    else:
        nc = {"status": "mismatch", "fmcsa_legal_name": legal, "our_insured_names": our_names}
    radii = _uniq(r for p in policies for r in p["radii"])
    scope = {"our_recorded_radius": radii, "carrier_operation": rec.get("carrier_operation")}
    checks: dict[str, Any] = {"name_match": nc, "operation_scope": scope}
    f_keys = ("our_policy_on_file", "different_insurer_on_file")
    f_keys += ("cancellation_filed_on_our_policy", "any_cancellation_filed")
    if not filings_ok:
        return checks | dict.fromkeys(f_keys)
    by_num = {n: p for x in policies if (p := x["brief"]["policy_number"]) and (n := _npn(p))}
    matched, cancls = [], []
    for f in filings:
        if orig := by_num.get(_npn(f.get("policy_number"))):
            matched.append(orig)
            if f.get("cancellation_filed"):
                cd = f.get("cancellation_effective_date")
                cancls.append({"policy_number": orig, "cancellation_effective_date": cd})
    in_force = [p for p in policies if p["brief"]["status"] in ("active", "future")]
    our_ins = [
        n for p in in_force for n in (p["brief"]["carrier_name"], p["underwriter_name"]) if n
    ]
    other = []
    for f in [f for f in filings if not f.get("cancellation_filed")] or filings:
        ins = f.get("insurer")
        if not (our_ins and ins):
            continue
        left = _norm_words(ins, _INS_DROP)
        matched_ins = False
        for name in our_ins if left else ():
            if not (right := _norm_words(name, _INS_DROP)):
                continue
            short, long = (left, right) if len(left) <= len(right) else (right, left)
            if left == right or (len(short) >= 4 and re.search(rf"\b{re.escape(short)}\b", long)):
                matched_ins = True
                break
        if not matched_ins and ins not in other:
            other.append(ins)
    matched, other = _uniq(matched), _uniq(other)
    any_c = any(f.get("cancellation_filed") for f in filings)
    checks.update(zip(f_keys, (bool(matched), bool(other), bool(cancls), any_c), strict=True))
    _opt(checks, matched_policy_numbers=matched, other_insurers_on_file=other)
    return _opt(checks, our_policy_cancellations=cancls)


def _addr(row: dict[str, Any], pfx: str) -> dict[str, Any] | None:
    cols = ("street", "city", "state", "zip")
    sfx = cols if pfx == "phy" else ("street_po", "city", "state_code", "zip_code")
    out = {k: _clean(row.get(f"{pfx}_{c}")) for k, c in zip(cols, sfx, strict=True)}
    return out if any(out.values()) else None


def _phone(v: Any) -> str | None:
    raw, digits = _clean(v), re.sub(r"\D", "", str(v or ""))
    return raw if len(digits) >= 7 and set(digits) != {"0"} else None


def _ins_req(r: dict[str, Any], s: int = 1) -> dict[str, Any]:
    g = r.get
    a, b = _num(g("min_cov_amount"), scale=s), _num(g("bipd_file"), scale=s)
    d: dict[str, Any] = {"min_bipd_required_usd": a, "bipd_on_file_usd": b}
    d["cargo_required"], d["cargo_on_file"] = _flag(g("cargo_req")), _flag(g("cargo_file"))
    d["bond_required"], d["bond_on_file"] = _flag(g("bond_req")), _flag(g("bond_file"))
    return d


def _build_carrier(group, filings, policies, today, cap, filings_ok, as_of) -> dict[str, Any]:
    auth_rows, motus_rows, oos_rows = group["authority"], group["motus_carrier"], group["oos"]
    c_row, auth = group.get("census"), (auth_rows[0] if auth_rows else None)
    p_keys = (("app_pend", "pending_applications"), ("rev_pend", "pending_revocations"))
    dmap: dict[str, dict[str, Any]] = {}
    for r in auth_rows:
        if (dk := _docket(r.get("docket_number")))[0]:
            e: dict[str, Any] = {"docket": dk[0], "prefix": dk[1], "number": dk[2]}
            for k in _AUTH_KINDS:
                if c := _u(r.get(f"{k}_stat")):
                    e[f"{k}_status"], e[f"{k}_status_code"] = _AUTH_STATUS.get(c, c), c
                for sfx, key in p_keys:
                    if (v := _flag(r.get(f"{k}_{sfx}"))) is True or isinstance(v, str):
                        e.setdefault(key, []).append(k if v is True else f"{k} ({v})")
            dmap[dk[0]] = e
    dockets = list(dmap.values())
    if not dockets and group["mcs"]:
        dockets = [{"docket": f"MC-{(fb := min(group['mcs']))}", "prefix": "MC", "number": fb}]
    srcs = [auth, *motus_rows[:1], c_row, *oos_rows[:1]]
    legal = next((v for s in srcs if s and (v := _clean(s.get("legal_name")))), None)
    dba = next((v for s in srcs if s and (v := _clean(s.get("dba_name")))), None)
    rec: dict[str, Any] = {"dot_number": group["dot"], "dockets": dockets}
    if legal or dba:
        rec["legal_name"], rec["dba_name"] = legal, dba
    if auth is not None:
        g = auth.get
        rec["authority_types"] = [v for k, v in _AUTH_TYPES.items() if _flag(g(f"{k}_chk")) is True]
        rec["insurance_requirements"] = _ins_req(auth, 1000)
        _opt(rec, business_address=_addr(auth, "bus"))
        if (undel := _flag(g("undeliverable_mail"), mail=True)) is not None:
            rec["undeliverable_mail"] = undel
    else:
        rec["authority_found"] = False
    if motus_rows:
        f0, auths = motus_rows[0], []
        for r in motus_rows:
            g = r.get
            auths.append(
                {
                    "docket": _docket(g("docket_number"))[0],
                    "op_auth_type": _clean(g("op_auth_type")),
                    "op_auth_status": _clean(g("op_auth_status")),
                    "insurance_requirements": _ins_req(r),
                }
            )
        motus: dict[str, Any] = {"authorities": auths}
        motus["business_mail_undeliverable"] = _flag(f0.get("bus_undeliverable_mail"), mail=True)
        motus["mailing_mail_undeliverable"] = _flag(f0.get("mail_undeliverable_mail"), mail=True)
        _opt(motus, business_address=_addr(f0, "bus"), mailing_address=_addr(f0, "mail"))
        rec["motus"] = _opt(motus, phone=_phone(f0.get("bus_telno")))
        if auth and dockets:
            vals = (d.get(f"{k}_status") for d in dockets for k in _AUTH_KINDS)
            leg = _uniq(v for v in vals if v not in (None, "None"))
            mot = _uniq(a["op_auth_status"] for a in auths if a.get("op_auth_status"))
            if leg and mot and {s.casefold() for s in leg} != {s.casefold() for s in mot}:
                ld, md = as_of.get("authority"), as_of.get("motus_carrier")
                newer = "unknown"
                if ld and md:
                    newer = "motus_carrier" if md > ld else "authority" if ld > md else "same_date"
                sd = {"legacy_statuses": leg, "legacy_data_as_of": ld, "motus_statuses": mot}
                rec["status_disagreement"] = sd | {"motus_data_as_of": md, "newer_source": newer}
    if c_row is not None:
        g = c_row.get
        oc, (m150, _) = _u(g("carrier_operation")) or None, _date(g("mcs150_date"))
        day = min(m150.day, 28) if m150 and m150.month == 2 else (m150.day if m150 else 1)
        cut = m150.replace(year=m150.year + 2, day=day) if m150 else None  # Feb 29 -> 28 exact
        _opt(rec, physical_address=_addr(c_row, "phy"))
        rec["carrier_operation"], rec["carrier_operation_code"] = _OP_LABELS.get(oc, oc), oc
        rec["fleet"] = {
            "power_units": _num(g("nbr_power_unit")),
            "total_drivers": _num(g("driver_total")),
        }
        rec["hazmat"], rec["passenger"] = _flag(g("hm_flag")), _flag(g("pc_flag"))
        rec["email"] = _clean(g("email_address"))
        d150 = m150.isoformat() if m150 else None
        rec["mcs150_date"], rec["mcs150_outdated"] = d150, (today > cut if cut else None)
        rec |= {k: _num(g(k)) for k in ("mcs150_mileage", "mcs150_mileage_year")}
    else:
        rec["census_found"] = False
    ph = _phone((c_row or {}).get("telephone")) or _phone((auth or {}).get("bus_telno"))
    if ph := ph or (rec.get("motus") or {}).get("phone"):
        rec["phone"] = ph
    if oos_rows:
        act = []
        for r in oos_rows:
            st = _u(r.get("status")) or None
            if not (_date(r.get("rescind_date"))[1] or st == "INACTIVE"):
                dt, s = _date(r.get("oos_date"))
                item = {"oos_date": s, "oos_reason": _clean(r.get("oos_reason")), "status": st}
                act.append((dt.isoformat() if dt else "", item))
        oa = [x for _, x in sorted(act, key=lambda p: p[0], reverse=True)]
        rec["out_of_service"] = {"active_orders": oa, "rescinded_count": len(oos_rows) - len(act)}
    rev_by_k: dict[tuple[Any, ...], tuple[str, dict[str, Any]]] = {}
    for r in group["revocations"]:
        g = r.get
        dk, lic = _docket(g("docket_number"))[0], _clean(g("type_license"))
        rt, eff_s = _clean(g("order2_type_desc")), _date(g("order2_effective_date"))[1]
        srv_s = _date(g("order1_serve_date"))[1]
        item = {"docket": dk, "license_type": lic, "revocation_type": rt}
        item |= {"effective_date": eff_s, "serve_date": srv_s}
        rev_by_k.setdefault((dk, lic, rt, eff_s), (eff_s or srv_s or "", item))
    revs = [x for _, x in sorted(rev_by_k.values(), key=lambda p: p[0], reverse=True)]
    if sr := group.get("safety"):
        g, ba = sr.get, []
        for p, lbl in _BASICS:
            if _flag(g(f"{p}_ac")) is True:
                m, v = _num(g(f"{p}_measure"), as_int=False), _num(g(f"{p}_insp_w_viol"))
                ba.append(
                    {
                        "basic": lbl,
                        "measure": m,
                        "inspections_with_violations": v,
                        "acute_critical": True,
                    }
                )
        s_out = {out_key: _num(g(col)) for out_key, col in _SAFETY_COLS}
        rec["safety"] = s_out | {"basic_alerts": ba}
    for key, items in (("revocations", revs or None), ("filings", filings if filings_ok else None)):
        if items is not None:
            kept = items if cap is None else items[: max(cap, 0)]
            rec[f"{key}_total"], rec[key] = len(items), kept
            if om := len(items) - len(kept):
                rec[f"{key}_omitted"] = om
        elif key == "filings":
            rec["filings_total"], rec["filings"] = None, None
    rec["on_our_book"], rec["our_policies"] = bool(policies), [p["brief"] for p in policies]
    if policies:
        rec["checks"] = _book_crosscheck(rec, filings, policies, filings_ok=filings_ok)
    return {"alerts": a, **rec} if (a := _collect_alerts(rec, filings, revs)) else rec


def _fetch_fmcsa(client, mode: str, args: FmcsaCarrierInput, dots: list[str], mcs: list[str]):
    dl, lim_b = client.now() + FMCSA_TOOL_DEADLINE_SECONDS, FMCSA_BATCH_LIMIT
    data: dict[str, list[dict[str, Any]]] = {k: [] for k in _SRC_NAMES}
    capped, attempted, errors, fb_errs = set(), set(), {}, []
    primary_ok = any_ok = prefix_hit = pure_mc = only_att = False

    def _call(src: str, vals: list[str], *, by: str = "dot", hist: bool = False) -> list:
        if not vals:
            return []
        attempted.add(src)
        lim = filings_query_limit(len(vals)) if hist else None
        try:
            rows = client.query(src, vals, by=by, limit=lim, deadline=dl)
        except _fmcsa.FmcsaApiError as exc:
            errors.setdefault(src, str(exc))
            return []
        if lim and len(rows) >= lim:
            capped.add(src)
        return rows

    def _pull(src: str, d_vals: list[str], m_vals: list[str]) -> None:
        have_d = {d for r in data[src] if (d := _row_ids(r)[0])}
        data[src].extend(_call(src, [d for d in d_vals if d not in have_d]))
        have_m = {m for r in data[src] if (m := _row_ids(r)[1])}
        seen_k = {(_row_ids(r)[0], r.get("docket_number")) for r in data[src]}
        rem = _call(src, [m for m in m_vals if m not in have_m], by="docket")
        data[src].extend(r for r in rem if (_row_ids(r)[0], r.get("docket_number")) not in seen_k)

    if mode == "name":
        nkw = {"state": args.state, "limit": lim_b, "deadline": dl}
        for src, ft in (("authority", False), ("authority", True), ("motus_carrier", True)):
            if ft and (prefix_hit or (src == "authority" and not primary_ok)):
                continue
            attempted.add(src)
            try:
                data[src] = client.search_name(src, str(args.name), fulltext=ft, **nkw)
                any_ok, primary_ok = True, primary_ok or not ft
                prefix_hit = prefix_hit or (not ft and bool(data[src]))
            except _fmcsa.FmcsaApiError as exc:
                if ft and src == "authority" and primary_ok:
                    fb_errs.append(src)
                else:
                    errors.setdefault(src, str(exc))
        am_ids = [_row_ids(r) for r in (*data["authority"], *data["motus_carrier"])]
        if not (only_att := not am_ids):
            hist_dots = _uniq(d for d, _ in am_ids if d)[:lim_b]
            hist_mcs = _uniq(m for d, m in am_ids if not d and m)[:lim_b]
            for src in _AM:
                # A full-text timeout need not prevent a lookup by the other source's IDs.
                if src not in errors:
                    _pull(src, hist_dots, hist_mcs)
    else:
        for src in _AM:
            _pull(src, dots, mcs)
        am_ids = [_row_ids(r) for r in (*data["authority"], *data["motus_carrier"])]
        hist_dots = _uniq([*dots, *(d for d, _ in am_ids if d)])
        seen_m = {m for d, m in am_ids if d and m} - {m for d, m in am_ids if not d and m}
        hist_mcs, pure_mc = (mcs if not dots else [m for m in mcs if m not in seen_m]), not dots
    if not only_att:
        for src in ("filings", "motus_filings", "revocations"):
            if not pure_mc:
                data[src].extend(_call(src, hist_dots, hist=True))
            data[src].extend(_call(src, hist_mcs, by="docket", hist=True))
        fl_dots = [d for r in (*data["filings"], *data["motus_filings"]) if (d := _row_ids(r)[0])]
        if all_dots := (hist_dots if mode == "name" else _uniq([*hist_dots, *fl_dots])):
            data["census"], data["safety"] = _call("census", all_dots), _call("safety", all_dots)
            data["oos"] = _call("oos", all_dots, hist=True)
        if attempted and set(errors) >= attempted:
            raise _fmcsa.FmcsaApiError(next(iter(errors.values())))
    skip = set(errors) | (set(fb_errs) if only_att else set())
    meta, sp = client.dataset_updated_date, _fmcsa.DATASET_SPECS
    as_of = {
        s: None if s in skip or (only_att and s not in attempted) else meta(sp[s].id, deadline=dl)
        for s in _SRC_NAMES
    }
    return data, as_of, capped, errors, (primary_ok, any_ok, fb_errs)


def _merge_groups(data: dict[str, list], dots: list[str], mcs: list[str]):
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    lists = (*_AM, "oos", "revocations")

    def _slot(key: tuple[str, str], dot: str | None = None, mc: str | None = None):
        g = groups.setdefault(key, {k: [] for k in lists} | {"dot": dot, "mcs": set()})
        g["dot"] = g["dot"] or dot
        g["mcs"].update((mc,) if mc else ())
        return g

    for src in (*_AM, "census", "oos", "revocations", "safety"):
        for r in data[src]:
            dot, rmc = _row_ids(r)
            mc = rmc if src in (*_AM, "revocations") else None
            if dot or mc or src in _AM:
                dk = str(r.get("docket_number"))
                g = _slot(("dot", dot) if dot else (("mc", mc) if mc else ("dk", dk)), dot, mc)
                g[src] = r if src in ("census", "safety") else [*g[src], r]
    f_dots = {g["dot"] for g in groups.values() if g["dot"]}
    f_mcs = {m for g in groups.values() for m in g["mcs"]}
    fl_ids = [_row_ids(r) for r in (*data["filings"], *data["motus_filings"])]
    for idx, wanted, seen in ((0, dots, f_dots), (1, mcs, f_mcs)):
        for val in wanted:
            if val not in seen and (hits := [p[1 - idx] for p in fl_ids if p[idx] == val]):
                other = next((x for x in hits if x), None)
                dot, mc = (other, val) if idx else (val, other)
                _slot(("dot", dot) if dot else ("mc", mc), dot, mc)
                f_dots.update((dot,) if dot else ())
                f_mcs.update((mc,) if mc else ())
    return list(groups.values()), f_dots, f_mcs


def _run_remote(runtime, tid: int, today: date, args: FmcsaCarrierInput, local) -> _c.ToolResult:
    if runtime is None or getattr(runtime, "agent", None) is None:
        raise ProviderUnavailableError("FMCSA lookup unavailable.", error_code="fmcsa.unavailable")
    mode, dots, mcs, base_ev, missing_id, not_found_pids, omitted_ids = local
    try:
        cl = runtime.agent.fmcsa_client()
        raw_data, as_of, capped, errors, nm = _fetch_fmcsa(cl, mode, args, dots, mcs)
    except _fmcsa.FmcsaApiError as exc:
        raise ProviderUnavailableError(str(exc), error_code="fmcsa.unavailable") from exc
    primary_ok, any_ok, fb_errs = nm
    sp, lim_b = _fmcsa.DATASET_SPECS, FMCSA_BATCH_LIMIT
    fb_names = ", ".join(f"{_SRC_NAMES[s]} ({sp[s].id})" for s in fb_errs)
    if mode == "name" and not any(raw_data[k] for k in _AM):
        if not any_ok:
            lims = [
                "FMCSA name search is unavailable right now; try searching by USDOT or MC number."
            ]
        else:
            lims = [
                "No carrier found under that name; try searching by USDOT or MC number, "
                "or a different legal or DBA name."
            ]
            if "authority" in fb_errs:
                lims.append(
                    f"Broader full-text name search did not finish on {fb_names}. "
                    "Only prefix matches were checked for legacy L&I."
                )
            if not primary_ok:
                lims.append(
                    "FMCSA legacy name search (6eyk-hxee) is unavailable right now; "
                    "Motus checked with no match."
                )
        if "motus_carrier" in errors:
            lims.append("Motus carrier name search is unavailable right now.")
        out = {"query_mode": mode, "data_as_of": as_of, "returned": 0, "carriers": []}
        return _c.ToolResult(data=out, evidence=base_ev, limitations=lims)
    groups, found_dots, found_mcs = _merge_groups(raw_data, dots, mcs)
    with runtime.unit_of_work() as uow:
        configure_tool_transaction(uow.session, read_only=True)
        q_d, q_m = found_dots | set(dots), found_mcs | set(mcs)
        matches, book_capped, skipped_short = _load_book_matches(uow.session, tid, q_d, q_m)
    filings_ok = ("filings" not in errors) or ("motus_filings" not in errors)
    entries = []
    for g in groups:
        keys = ([("dot", g["dot"])] if g["dot"] else []) + [("mc", m) for m in sorted(g["mcs"])]
        pols = {p["brief"]["policy_id"]: p for k in keys for p in matches.get(k, ())}
        fl = _match_filings(g["dot"], g["mcs"], raw_data["filings"], raw_data["motus_filings"])
        entries.append((g, fl if filings_ok else [], list(pols.values())))
    not_found = [f"DOT {d}" for d in dots if d not in found_dots]
    not_found += [f"MC-{m}" for m in mcs if m not in found_mcs]
    name_hit_cap = mode == "name" and max(len(raw_data[k]) for k in _AM) >= lim_b
    om_parts = ", ".join(f"{n} {k.replace('_', ' ')}" for k, n in omitted_ids.items())
    miss_meta = any(as_of[s] is None for s in _SRC_NAMES if s not in errors)
    fl_only = not errors and any(not any(g.get(k) for k in (*_AM, "census")) for g, _, _ in entries)
    sk, cap_s = ", ".join(skipped_short), ", ".join(sorted(capped))
    lim_pairs = (
        (fb_errs, f"Broader full-text name search did not finish on {fb_names}."),
        (miss_meta, "Dataset update date could not be read from FMCSA metadata."),
        (missing_id, f"{len(missing_id)} policy/policies lack a stored USDOT or MC number."),
        (
            omitted_ids,
            f"Stored carrier IDs exceeded the batch limit of {lim_b}; omitted {om_parts}.",
        ),
        (capped, f"FMCSA {cap_s} query reached its row limit; older rows may be omitted."),
        (
            skipped_short,
            f"Our-book cross-check skipped short (<{BOOK_NEEDLE_MIN_DIGITS}-digit) carrier ID(s): {sk}.",
        ),
        (
            book_capped,
            f"Our-book cross-check stopped after scanning {BOOK_SCAN_LIMIT} candidate policies; some matching policies may be omitted.",
        ),
        (
            fl_only,
            "Some carrier(s) had FMCSA insurance filings without an authority or census row.",
        ),
        (name_hit_cap, f"At most {lim_b} name matches shown; narrow with state."),
    )
    lag = (
        "FMCSA open data can lag (registration, filings, OOS & revocations update daily; "
        "SMS census & safety update monthly); filings are not proof of coverage."
    )
    base_lims = [lag]
    add_l = base_lims.append
    for s, lbl in _SRC_NAMES.items():
        if s in errors:
            add_l(f"FMCSA {lbl} ({sp[s].id}) unavailable right now; showing other sources.")
    base_lims.extend(msg for cond, msg in lim_pairs if cond)
    opt_meta = _opt({}, not_found=not_found, policies_without_carrier_id=missing_id)
    _opt(opt_meta, not_found_policy_ids=not_found_pids, omitted_carrier_ids=omitted_ids)
    _opt(opt_meta, customer_id=args.customer_id)

    def _build(kept, omitted: int, *, cap: int | None) -> _c.ToolResult:
        carriers = [_build_carrier(g, fl, ps, today, cap, filings_ok, as_of) for g, fl, ps in kept]
        pol_ev = [_c.Evidence("policy", p["brief"]["policy_id"]) for _, _, ps in kept for p in ps]
        out: dict[str, Any] = {"query_mode": mode, "data_as_of": as_of, "returned": len(carriers)}
        out |= {"carriers": carriers} | opt_meta
        lims = list(base_lims)
        om_h = any(c.get("filings_omitted") or c.get("revocations_omitted") for c in carriers)
        if cap is not None and om_h:
            lims.append(
                f"Showing at most {cap} newest filings/revocations per carrier to fit size limit."
            )
        if omitted:
            out["omitted"] = omitted
            lims.append(f"{omitted} carrier(s) left out to fit size limit; check fewer at once.")
        has_more = bool(omitted or omitted_ids or capped or book_capped or name_hit_cap)
        ev = _uniq([*base_ev, *pol_ev])
        return _c.ToolResult(data=out, evidence=ev, has_more=has_more, limitations=lims)

    for cap in (None, 10, 5, 2, 0):
        if envelope_bytes(cand := _build(entries, 0, cap=cap)) <= FMCSA_RESULT_LIMIT:
            return cand
    return fit_list_result(
        entries, lambda kept, omitted: _build(kept, omitted, cap=0), FMCSA_RESULT_LIMIT
    )[0]


def fmcsa_carrier(call: _c.ToolCall, args: FmcsaCarrierInput) -> _c.ToolResult | _c.RemoteStep:
    """Resolve local ids inside UoW, query FMCSA in RemoteStep, then cross-check in SQL."""
    if call.context.tenant_id is None or int(call.context.tenant_id) < 1:
        raise ResourceNotFoundError("Record not found.")
    tid, lim = int(call.context.tenant_id), FMCSA_BATCH_LIMIT
    modes = ("dot_numbers", "mc_numbers", "name", "policy_ids", "customer_id")
    mode = next(k for k in modes if getattr(args, k) is not None)
    dots, mcs = list(args.dot_numbers or ()), list(args.mc_numbers or ())
    ev, missing, nf_pids, om = [], [], [], {}
    if mode in ("policy_ids", "customer_id"):
        pc = PolicyQueryService.policy_tenant_clause(tid)
        if (pids := args.policy_ids) is not None:
            rows = call.session.query(Policy).filter(Policy.id.in_(pids), pc).all()
            if not (by_id := {int(p.id): p for p in rows}):
                raise ResourceNotFoundError("Policy not found.")
            pols = [by_id[i] for i in pids if i in by_id]
            nf_pids = [i for i in pids if i not in by_id]
        else:
            cc = PolicyQueryService.customer_tenant_clause(tid)
            q_c = call.session.query(Customer).filter(Customer.id == args.customer_id, cc)
            if (cust := q_c.one_or_none()) is None:
                raise ResourceNotFoundError("Customer not found.")
            ev = [_c.Evidence("customer", int(cust.id))]
            pols = call.session.query(Policy).filter(Policy.customer_id == cust.id, pc).all()
        snaps = [_snapshot(p) for p in pols]
        keep_ev = [s for s in snaps if mode == "policy_ids" or s["dots"] or s["mcs"]]
        ev += [_c.Evidence("policy", s["brief"]["policy_id"]) for s in keep_ev]
        ad = _uniq(d for s in snaps for d in s["dots"])
        am = _uniq(m for s in snaps for m in s["mcs"])
        om = _opt({}, dot_numbers=max(0, len(ad) - lim), mc_numbers=max(0, len(am) - lim))
        dots, mcs = ad[:lim], am[:lim]
        missing = [s["brief"] for s in snaps if not s["dots"] and not s["mcs"]]
        if not dots and not mcs:
            data = {"query_mode": mode, "carriers": [], "policies_without_carrier_id": missing}
            _opt(data, not_found_policy_ids=nf_pids, customer_id=args.customer_id)
            msg = "No USDOT or MC number is stored; ask again with the carrier's DOT or MC number."
            return _c.ToolResult(data=data, evidence=ev, limitations=[msg])
    rt, today = call.runtime, business_time.today()
    local = (mode, dots, mcs, ev, missing, nf_pids, om)
    return _c.RemoteStep(lambda: _run_remote(rt, tid, today, args, local))


FEATURE = _c.FeatureSpec(
    name="fmcsa_read",
    instructions=(
        "FMCSA: use fmcsa_carrier to check any motor carrier (prospect or client) by USDOT, "
        "MC number, company name, or our policy_ids / customer_id. Lead with any alerts, show "
        "both Motus and legacy statuses when they disagree, state each source's data-as-of date, "
        "and never treat filings as proof of active coverage."
    ),
    tools=(
        _c.ToolSpec(
            name="fmcsa_carrier",
            label="Checked FMCSA carrier",
            description=(
                "Look up motor carriers in FMCSA open data (legacy L&I and new Motus registration, "
                "SMS census and safety BASIC alerts, out-of-service orders, revocations, and "
                "insurance filings) for any prospect or client, and automatically cross-check "
                "against our policies when matched. Pass up to 10 dot_numbers, mc_numbers, or "
                "policy_ids in one call, or a company name (+ optional 2-letter state), or "
                "a customer_id."
            ),
            input_model=FmcsaCarrierInput,
            handler=fmcsa_carrier,
            capabilities=(Capability.POLICY_READ,),
            result_byte_limit=FMCSA_RESULT_LIMIT,
        ),
    ),
)
