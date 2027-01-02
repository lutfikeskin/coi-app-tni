"""Read-only Socrata SODA client for FMCSA open data (errors never echo tokens/URLs/params)."""

from __future__ import annotations

import copy
import json
import re
import threading
import time
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from functools import partial, partialmethod
from typing import Any, NamedTuple

import requests

BASE_URL = "https://data.transportation.gov"
CARRIER_DATASET_ID, MOTUS_CARRIER_DATASET_ID = "6eyk-hxee", "inys-ebih"
CENSUS_DATASET_ID, FILINGS_DATASET_ID = "kjg3-diqy", "qh9u-swkp"
MOTUS_FILINGS_DATASET_ID, OOS_DATASET_ID = "c5y8-a4uz", "p2mt-9ige"
REVOCATION_DATASET_ID, SAFETY_DATASET_ID = "sa6p-acbp", "4y6x-dmck"
FILINGS_ORDER = "effective_date DESC, :id DESC"
MAX_RESPONSE_BYTES = 5 * 1024 * 1024


class DatasetSpec(NamedTuple):
    id: str
    select: str
    dot_col: str = "dot_number"
    padded: bool = False
    docket_col: str | None = "docket_number"
    order: str | None = None
    cap: str = "history"


_COMMON = "min_cov_amount,cargo_req,bond_req,bipd_file,cargo_file,bond_file,dba_name,legal_name,bus_street_po,bus_city,bus_state_code,bus_zip_code,bus_telno"
_AK = ("common", "contract", "broker")
_AF = ",".join(f"{k}_{s}" for s in ("stat", "app_pend", "rev_pend") for k in _AK)
_BS = ("unsafe_driv", "hos_driv", "driv_fit", "contr_subst", "veh_maint")
_BASICS = ",".join(f"{b}_insp_w_viol,{b}_measure,{b}_ac" for b in _BS)
_S = {
    "auth": f"docket_number,dot_number,{_AF},property_chk,passenger_chk,hhg_chk,private_auth_chk,enterprise_chk,undeliverable_mail,{_COMMON}",
    "m_car": f"docket_number,usdot_number,op_auth_type,op_auth_status,bus_undeliverable_mail,mail_undeliverable_mail,{_COMMON},mail_street_po,mail_city,mail_state_code,mail_zip_code",
    "census": "dot_number,legal_name,dba_name,carrier_operation,hm_flag,pc_flag,phy_street,phy_city,phy_state,phy_zip,telephone,email_address,mcs150_date,mcs150_mileage,mcs150_mileage_year,nbr_power_unit,driver_total,add_date",
    "filings": "docket_number,dot_number,ins_form_code,mod_col_1,name_company,policy_no,trans_date,underl_lim_amount,max_cov_amount,effective_date,cancl_effective_date",
    "m_fil": "docket_number,usdot_number,ins_form_code,ins_type_code,ins_class_code,max_cov_amount,underl_lim_amount,policy_no,effective_date,insurance_company_name,trans_date",
    "oos": "dot_number,legal_name,dba_name,oos_date,oos_reason,status,rescind_date",
    "rev": "docket_number,dot_number,type_license,order1_serve_date,order2_type_desc,order2_effective_date",
    "safety": f"dot_number,insp_total,driver_insp_total,driver_oos_insp_total,vehicle_insp_total,vehicle_oos_insp_total,{_BASICS}",
}
_M, _REV_ORD = "usdot_number", "order2_effective_date DESC, :id DESC"
# Schemas verified from /api/views/<id>.json; padded=True datasets store 8-digit zero-padded DOTs.
DATASET_SPECS: dict[str, DatasetSpec] = {
    "authority": DatasetSpec(CARRIER_DATASET_ID, _S["auth"], padded=True, cap="carrier"),
    "motus_carrier": DatasetSpec(MOTUS_CARRIER_DATASET_ID, _S["m_car"], _M, cap="carrier"),
    "census": DatasetSpec(CENSUS_DATASET_ID, _S["census"], docket_col=None, cap="single"),
    "filings": DatasetSpec(FILINGS_DATASET_ID, _S["filings"], padded=True, order=FILINGS_ORDER),
    "motus_filings": DatasetSpec(MOTUS_FILINGS_DATASET_ID, _S["m_fil"], _M, order=FILINGS_ORDER),
    "oos": DatasetSpec(OOS_DATASET_ID, _S["oos"], docket_col=None, order="oos_date DESC, :id DESC"),
    "revocations": DatasetSpec(REVOCATION_DATASET_ID, _S["rev"], padded=True, order=_REV_ORD),
    "safety": DatasetSpec(SAFETY_DATASET_ID, _S["safety"], docket_col=None, cap="single"),
}
_DOT_RE = re.compile(r"^(?:us\s*)?dot(?:\s*(?:no\.?|number|#))?\s*[-:]?\s*", re.IGNORECASE)
_MC_RE = re.compile(r"^mc(?:\s*(?:no\.?|number|#))?\s*[-:]?\s*", re.IGNORECASE)
_DIGITS_RE, _CTRL_RE = re.compile(r"^\d+(?:,\d{3})*$"), re.compile(r"[\x00-\x1f\x7f]")
_WORDS = re.compile(r"[a-z0-9]+").findall
_LEGAL_SUFFIXES = frozenset({"llc", "llp", "lp", "pllc", "pc", "inc", "incorporated"})
_LEGAL_SUFFIXES |= {"corp", "corporation", "co", "company", "ltd", "limited"}
_STOPWORDS, _CACHE_MISS = frozenset({"the", "of", "and", "a", "an"}), object()
_CRED = "FMCSA open data rejected the request credentials."
_STATUS_MSGS = {429: "FMCSA open data rate limit reached. Try again shortly.", 401: _CRED}
_STATUS_MSGS[403] = _CRED


class FmcsaApiError(RuntimeError):
    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def filings_query_limit(carrier_count: int) -> int:
    return min(max(int(carrier_count) * 50, 100), 1000)


def _norm_id(value: str, prefix_re: re.Pattern[str], label: str, extra: str = "") -> str:
    stripped = prefix_re.sub("", " ".join(str(value or "").split())).strip()
    if not _DIGITS_RE.match(stripped):
        raise ValueError(f"{label} must contain digits only{extra}.")
    digits = stripped.replace(",", "").lstrip("0")
    if not digits or len(digits) > 10:
        raise ValueError(f"{label} must be a positive number up to 10 digits.")
    return digits


normalize_dot = partial(_norm_id, prefix_re=_DOT_RE, label="USDOT number")
normalize_mc = partial(_norm_id, prefix_re=_MC_RE, label="MC number", extra=" (optional MC prefix)")


def escape_soql_string(value: str) -> str:
    return _CTRL_RE.sub(" ", value).replace("'", "''")


def escape_soql_like(value: str) -> str:
    return escape_soql_string(value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_"))


def normalize_name_query(name: str) -> str:
    if not (cleaned := " ".join(str(name or "").split())):
        raise ValueError("Carrier name must not be blank.")
    collapsed = re.sub(r"\b([A-Za-z])\.(?=[A-Za-z]\.|\s|$|[^A-Za-z0-9])", r"\1", cleaned)
    tokens = re.sub(r"[^\w\s']", " ", collapsed).split()
    while len(tokens) > 1 and tokens[-1].casefold() in _LEGAL_SUFFIXES:
        tokens.pop()
    return (" ".join(tokens) if tokens else cleaned).upper()


class FmcsaClient:
    def __init__(
        self,
        *,
        app_token: str = "",
        base_url: str = BASE_URL,
        http_session: Any = None,
        timeout: float = 10.0,
        cache_ttl_seconds: float = 900.0,
        meta_error_cache_ttl_seconds: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._app_token, self._base_url = (app_token or "").strip(), base_url.rstrip("/")
        self._http = http_session if http_session is not None else requests.Session()
        self._timeout, self.now = float(timeout), clock
        self._lock, self._cache = threading.Lock(), {}
        self._cache_ttl = max(0.0, float(cache_ttl_seconds))
        self._meta_error_ttl = max(0.0, float(meta_error_cache_ttl_seconds))

    def query(self, key: str, vals: Iterable[str], *, by="dot", limit=None, deadline=None) -> list:
        spec, is_dk = DATASET_SPECS[key], by == "docket"
        if is_dk and not spec.docket_col:
            raise ValueError(f"Dataset {key!r} does not support docket queries.")
        col, norm = (spec.docket_col, normalize_mc) if is_dk else (spec.dot_col, normalize_dot)
        if not (clean := list(dict.fromkeys(norm(v) for v in vals))):
            return []
        if is_dk:
            pairs = ((f"MC{d}", f"MC{d.zfill(6)}") for d in clean)
        else:
            pairs = (((d.zfill(8), d) if spec.padded else (d, d.zfill(8))) for d in clean)
        n = len(clean)
        caps = {"history": filings_query_limit(n), "carrier": max(n * 4, 25), "single": max(n, 20)}
        cands = dict.fromkeys(x for p in pairs for x in p)
        quoted = ", ".join(f"'{escape_soql_string(c)}'" for c in cands)
        lim = caps[spec.cap] if limit is None else max(1, int(limit))
        params = {"$select": spec.select, "$where": f"{col} in ({quoted})", "$limit": str(lim)}
        if spec.order:
            params["$order"] = spec.order
        return self._query_rows(spec.id, params, deadline=deadline)

    def search_name(
        self, key: str, name: str, *, fulltext=False, state=None, limit=10, deadline=None
    ) -> list:
        spec, norm = DATASET_SPECS[key], normalize_name_query(name)
        bounded, st = max(1, min(int(limit), 25)), None
        if state and (code := state.strip().upper()):
            if not re.match(r"^[A-Za-z]{2}$", code):
                raise ValueError("State must be a two-letter code.")
            st = f"upper(bus_state_code) = '{escape_soql_string(code)}'"
        params = {"$select": spec.select}
        if fulltext:
            params["$q"] = _CTRL_RE.sub(" ", norm).strip()
            params["$limit"] = str(min(max(bounded * 5, 25), 100))
            if st:
                params["$where"] = st
        else:
            n = escape_soql_like(norm)
            w = f"(upper(legal_name) like '{n}%' OR upper(dba_name) like '{n}%')"
            params["$where"], params["$limit"] = (f"({w}) AND {st}" if st else w), str(bounded)
        rows = self._query_rows(spec.id, params, deadline=deadline)
        if fulltext and (words := _WORDS(norm.casefold())):
            sig = [w for w in words if w not in _STOPWORDS] or words
            kept = []
            for r in rows:
                ts = [_WORDS(str(r.get(c) or "").casefold()) for c in ("legal_name", "dba_name")]
                if any(t and all(any(x.startswith(w) for x in t) for w in sig) for t in ts):
                    kept.append(r)
            rows = kept
        col = spec.dot_col
        rows.sort(key=lambda r: (str(r.get(col) or "").zfill(8), str(r.get("docket_number") or "")))
        return rows[:bounded]

    carrier_by_dot = partialmethod(query, "authority")
    census_by_dot = partialmethod(query, "census")
    filings_by_dot = partialmethod(query, "filings")
    filings_by_docket = partialmethod(query, "filings", by="docket")

    def carrier_by_name(self, name: str, **kw: Any) -> list[dict[str, Any]]:
        fn = self.search_name
        return fn("authority", name, **kw) or fn("authority", name, fulltext=True, **kw)

    def dataset_updated_date(self, dataset_id: str, *, deadline: float | None = None) -> str | None:
        key = ("meta", dataset_id)
        if (cached := self._cache_io(key)) is not _CACHE_MISS:
            return cached
        if deadline is not None and self.now() >= deadline:
            return None
        try:
            p = self._get_json(f"{self._base_url}/api/views/{dataset_id}.json", deadline=deadline)
        except FmcsaApiError:
            if deadline is None or self.now() < deadline:
                self._cache_io(key, None, ttl=self._meta_error_ttl)
            return None
        ts = p.get("rowsUpdatedAt") if isinstance(p, dict) else None
        ok = isinstance(ts, (int, float)) and ts > 0
        upd = datetime.fromtimestamp(float(ts), tz=UTC).date().isoformat() if ok else None
        return self._cache_io(key, upd)

    def _query_rows(self, dataset_id: str, params: dict[str, str], *, deadline=None) -> list:
        key = ("rows", dataset_id, tuple(sorted(params.items())))
        if (cached := self._cache_io(key)) is not _CACHE_MISS:
            return cached
        url = f"{self._base_url}/resource/{dataset_id}.json"
        if not isinstance(payload := self._get_json(url, params=params, deadline=deadline), list):
            raise FmcsaApiError("FMCSA returned an unexpected response shape.")
        return self._cache_io(key, [row for row in payload if isinstance(row, dict)])

    def _get_json(self, url: str, *, params: dict[str, str] | None = None, deadline=None) -> Any:
        if deadline is not None and (rem := deadline - self.now()) <= 0:
            raise FmcsaApiError("FMCSA open data timed out.")
        timeout = min(self._timeout, rem) if deadline is not None else self._timeout
        headers = {"Accept": "application/json"}
        if self._app_token:
            headers["X-App-Token"] = self._app_token
        resp, size_err = None, "FMCSA response exceeded the size limit."
        try:
            resp = self._http.get(url, params=params, headers=headers, timeout=timeout, stream=True)
            if (st := getattr(resp, "status_code", 0)) >= 400:
                kind = "is temporarily unavailable" if st >= 500 else "rejected the query"
                msg = _STATUS_MSGS.get(st, f"FMCSA open data {kind} (HTTP {st}).")
                raise FmcsaApiError(msg, status_code=st)
            hdrs = getattr(resp, "headers", None)
            cl = str(hdrs.get("Content-Length") or "") if hasattr(hdrs, "get") else ""
            if cl.isdigit() and int(cl) > MAX_RESPONSE_BYTES:
                raise FmcsaApiError(size_err)
            ic = getattr(resp, "iter_content", None)
            if (chunks := ic(chunk_size=65536) if callable(ic) else None) is None:
                body = getattr(resp, "content", None)
                if not isinstance(body, (bytes, bytearray)):
                    return resp.json()
                chunks = [body]
            buf = bytearray()
            for chunk in chunks:
                buf.extend(chunk)
                if len(buf) > MAX_RESPONSE_BYTES:
                    raise FmcsaApiError(size_err)
            return json.loads(buf.decode("utf-8"))
        except requests.Timeout as exc:
            raise FmcsaApiError("FMCSA open data timed out.") from exc
        except requests.RequestException as exc:
            raise FmcsaApiError("FMCSA open data did not answer.") from exc
        except (UnicodeDecodeError, ValueError) as exc:
            raise FmcsaApiError("FMCSA returned invalid JSON.") from exc
        finally:
            if callable(close := getattr(resp, "close", None)):
                close()

    def _cache_io(self, key: tuple[Any, ...], value: Any = _CACHE_MISS, *, ttl=None) -> Any:
        with self._lock:
            if value is _CACHE_MISS:
                if (entry := self._cache.get(key)) is None or self.now() >= entry[0]:
                    self._cache.pop(key, None)
                    return _CACHE_MISS
                return copy.deepcopy(entry[1])
            if (eff := self._cache_ttl if ttl is None else max(0.0, float(ttl))) > 0:
                if len(self._cache) >= 256 and key not in self._cache:
                    self._cache.pop(next(iter(self._cache)), None)
                self._cache[key] = (self.now() + eff, copy.deepcopy(value))
            return copy.deepcopy(value)
