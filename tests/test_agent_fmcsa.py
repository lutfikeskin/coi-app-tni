"""Tests for integrations/fmcsa and the fmcsa_carrier assistant tool (offline fake HTTP)."""

from __future__ import annotations

import json
import re
from datetime import timedelta
from typing import Any

import pytest
import requests

from core import business_time
from core.application.agent.executor import ToolExecutor
from core.application.agent.registry import build_default_registry
from core.application.artifact_storage import InMemoryArtifactStore
from core.application.authorization import UserRole
from core.database import Account, Customer, Policy, get_session
from core.platform.runtime import AppRuntime
from core.platform.unit_of_work import UnitOfWork
from integrations.fmcsa import (
    CARRIER_DATASET_ID,
    CENSUS_DATASET_ID,
    FILINGS_DATASET_ID,
    MOTUS_CARRIER_DATASET_ID,
    MOTUS_FILINGS_DATASET_ID,
    OOS_DATASET_ID,
    REVOCATION_DATASET_ID,
    SAFETY_DATASET_ID,
    FmcsaApiError,
    FmcsaClient,
    escape_soql_like,
    escape_soql_string,
    normalize_dot,
    normalize_mc,
)
from tests.agent_support import add_user, context_for, make_engine, seed_policies

ALL_TOOLS = set(build_default_registry().manifest()["tools"])


class FakeResponse:
    def __init__(
        self,
        payload: Any,
        *,
        status_code: int = 200,
        raw_text: str | None = None,
        headers: dict[str, str] | None = None,
    ):
        self.status_code = status_code
        self._payload = payload
        self._raw_text = raw_text
        self.headers = dict(headers or {})
        self.closed = False
        if raw_text is not None:
            self.content = raw_text.encode("utf-8")
        else:
            self.content = json.dumps(payload).encode("utf-8")

    def iter_content(self, chunk_size: int = 65536):
        data = self.content
        for i in range(0, len(data), chunk_size):
            yield data[i : i + chunk_size]

    def close(self) -> None:
        self.closed = True

    def json(self) -> Any:
        if self._raw_text is not None:
            return json.loads(self._raw_text)
        return self._payload


class FakeFmcsaHttp:
    """In-memory fake HTTP session recording every request made by FmcsaClient."""

    def __init__(
        self,
        *,
        carriers: list[dict[str, Any]] | None = None,
        motus_carriers: list[dict[str, Any]] | None = None,
        census: list[dict[str, Any]] | None = None,
        filings: list[dict[str, Any]] | None = None,
        motus_filings: list[dict[str, Any]] | None = None,
        oos: list[dict[str, Any]] | None = None,
        revocations: list[dict[str, Any]] | None = None,
        safety: list[dict[str, Any]] | None = None,
        carrier_updated_at: int = 1795612342,
        motus_carrier_updated_at: int = 1795598483,
        census_updated_at: int = 1794554024,
        filings_updated_at: int = 1795525389,
        motus_filings_updated_at: int = 1795598459,
        oos_updated_at: int = 1795606154,
        revocations_updated_at: int = 1795612222,
        safety_updated_at: int = 1794553517,
        error: Exception | None = None,
        errors: dict[str, Exception] | None = None,
        q_errors: dict[str, Exception] | None = None,
        status_code: int = 200,
        status_codes: dict[str, int] | None = None,
        raw_text: str | None = None,
    ) -> None:
        self.carriers = list(carriers or [])
        self.motus_carriers = list(motus_carriers or [])
        self.census = list(census or [])
        self.filings = list(filings or [])
        self.motus_filings = list(motus_filings or [])
        self.oos = list(oos or [])
        self.revocations = list(revocations or [])
        self.safety = list(safety or [])
        self.updated_at = {
            CARRIER_DATASET_ID: carrier_updated_at,
            MOTUS_CARRIER_DATASET_ID: motus_carrier_updated_at,
            CENSUS_DATASET_ID: census_updated_at,
            FILINGS_DATASET_ID: filings_updated_at,
            MOTUS_FILINGS_DATASET_ID: motus_filings_updated_at,
            OOS_DATASET_ID: oos_updated_at,
            REVOCATION_DATASET_ID: revocations_updated_at,
            SAFETY_DATASET_ID: safety_updated_at,
        }
        self.error = error
        self.errors = dict(errors or {})
        self.q_errors = dict(q_errors or {})
        self.status_code = status_code
        self.status_codes = dict(status_codes or {})
        self.raw_text = raw_text
        self.requests: list[dict[str, Any]] = []

    def _dataset_for(self, url: str) -> str | None:
        for ds in self.updated_at:
            if ds in url:
                return ds
        return None

    def get(self, url: str, params=None, headers=None, timeout=None, stream=False) -> FakeResponse:
        self.requests.append(
            {
                "url": url,
                "params": dict(params or {}),
                "headers": dict(headers or {}),
                "timeout": timeout,
                "stream": stream,
            }
        )
        ds = self._dataset_for(url)
        if ds and (params or {}).get("$q") and ds in self.q_errors:
            raise self.q_errors[ds]
        if ds and ds in self.errors:
            raise self.errors[ds]
        if self.error is not None:
            raise self.error
        code = self.status_codes.get(ds, self.status_code) if ds else self.status_code
        if code != 200:
            return FakeResponse({"message": "error"}, status_code=code)
        if self.raw_text is not None:
            return FakeResponse(None, status_code=200, raw_text=self.raw_text)
        if ds and f"/api/views/{ds}.json" in url:
            return FakeResponse({"rowsUpdatedAt": self.updated_at[ds]})
        where = (params or {}).get("$where", "")
        q = (params or {}).get("$q")
        raw_limit = (params or {}).get("$limit")
        limit = int(raw_limit) if raw_limit is not None else None
        table_map = {
            CARRIER_DATASET_ID: self.carriers,
            MOTUS_CARRIER_DATASET_ID: self.motus_carriers,
            CENSUS_DATASET_ID: self.census,
            FILINGS_DATASET_ID: self.filings,
            MOTUS_FILINGS_DATASET_ID: self.motus_filings,
            OOS_DATASET_ID: self.oos,
            REVOCATION_DATASET_ID: self.revocations,
            SAFETY_DATASET_ID: self.safety,
        }
        if ds and f"/resource/{ds}.json" in url:
            rows = self._filter_rows(table_map[ds], where, q=q)
            return FakeResponse(rows[:limit] if limit is not None else rows)
        return FakeResponse([])

    def _filter_rows(
        self, rows: list[dict[str, Any]], where: str, *, q: str | None = None
    ) -> list[dict[str, Any]]:
        if q is not None:
            state_match = re.search(r"upper\(bus_state_code\) = '([A-Z]{2})'", where)
            want_state = state_match.group(1) if state_match else None
            terms = re.findall(r"[a-z0-9]+", q.casefold())
            out = []
            for row in rows:
                if want_state and str(row.get("bus_state_code") or "").upper() != want_state:
                    continue
                # Simulate loose Socrata $q full-text matching across columns (any word hits).
                blob = " ".join(str(v or "") for v in row.values()).casefold()
                if any(t in blob for t in terms):
                    out.append(row)
            return out
        if "upper(legal_name) like" in where:
            return self._filter_name(rows, where, "bus_state_code")
        for col in ("dot_number", "usdot_number", "docket_number"):
            if where.startswith(f"{col} in ("):
                quoted = set(re.findall(r"'([^']+)'", where))
                return [r for r in rows if str(r.get(col) or "") in quoted]
        return list(rows)

    def _filter_name(
        self, rows: list[dict[str, Any]], where: str, state_col: str
    ) -> list[dict[str, Any]]:
        like_match = re.search(r"like '((?:[^']|'')*)'", where)
        raw_pat = (like_match.group(1) if like_match else "").replace("''", "'")
        is_contains = raw_pat.startswith("%") and raw_pat.endswith("%")
        raw_needle = raw_pat[1:-1] if is_contains else raw_pat.rstrip("%")
        needle = raw_needle.replace("\\%", "%").replace("\\_", "_").replace("\\\\", "\\")
        state_match = re.search(rf"upper\({state_col}\) = '([A-Z]{{2}})'", where)
        want_state = state_match.group(1) if state_match else None
        out = []
        for row in rows:
            if want_state and str(row.get(state_col) or "").upper() != want_state:
                continue
            legal = str(row.get("legal_name") or "").upper()
            dba = str(row.get("dba_name") or "").upper()
            matched = (
                (needle in legal or needle in dba)
                if is_contains
                else (legal.startswith(needle) or dba.startswith(needle))
            )
            if matched:
                out.append(row)
        return out

    def _filter_carriers(self, where: str) -> list[dict[str, Any]]:
        if where.startswith("dot_number in ("):
            quoted = set(re.findall(r"'([^']+)'", where))
            return [r for r in self.carriers if str(r.get("dot_number") or "") in quoted]
        if where.startswith("docket_number in ("):
            quoted = set(re.findall(r"'([^']+)'", where))
            return [r for r in self.carriers if str(r.get("docket_number") or "") in quoted]
        if "upper(legal_name) like" in where:
            return self._filter_name(self.carriers, where, "bus_state_code")
        return list(self.carriers)

    def _filter_census(self, where: str) -> list[dict[str, Any]]:
        if where.startswith("dot_number in ("):
            quoted = set(re.findall(r"'([^']+)'", where))
            return [r for r in self.census if str(r.get("dot_number") or "") in quoted]
        if "upper(legal_name) like" in where:
            return self._filter_name(self.census, where, "phy_state")
        return list(self.census)

    def _filter_filings(self, where: str) -> list[dict[str, Any]]:
        quoted = set(re.findall(r"'([^']+)'", where))
        if where.startswith("dot_number in ("):
            return [r for r in self.filings if str(r.get("dot_number") or "") in quoted]
        if where.startswith("docket_number in ("):
            return [r for r in self.filings if str(r.get("docket_number") or "") in quoted]
        return list(self.filings)


def _sample_carrier(
    dot: str = "1234567",
    *,
    legal_name: str = "ABC TRUCKING LLC",
    dba_name: str = "",
    mc: str = "765432",
    common_stat: str = "A",
    contract_stat: str = "N",
    broker_stat: str = "N",
    common_app_pend: str = "N",
    contract_app_pend: str = "N",
    broker_app_pend: str = "N",
    common_rev_pend: str = "N",
    contract_rev_pend: str = "N",
    broker_rev_pend: str = "N",
    property_chk: str = "Y",
    passenger_chk: str = "N",
    hhg_chk: str = "N",
    min_cov_amount: str = "00750",
    bipd_file: str = "01000",
    cargo_req: str = "N",
    cargo_file: str = "N",
    bond_req: str = "N",
    bond_file: str = "N",
    undeliverable_mail: str = "Y",
    bus_street_po: str = "100 MAIN ST",
    bus_city: str = "HOUSTON",
    bus_state_code: str = "TX",
    bus_zip_code: str = "77001",
    bus_telno: str = "7135550199",
) -> dict[str, Any]:
    return {
        "docket_number": f"MC{mc}" if mc else "",
        "dot_number": dot.zfill(8) if dot else "00000000",
        "common_stat": common_stat,
        "contract_stat": contract_stat,
        "broker_stat": broker_stat,
        "common_app_pend": common_app_pend,
        "contract_app_pend": contract_app_pend,
        "broker_app_pend": broker_app_pend,
        "common_rev_pend": common_rev_pend,
        "contract_rev_pend": contract_rev_pend,
        "broker_rev_pend": broker_rev_pend,
        "property_chk": property_chk,
        "passenger_chk": passenger_chk,
        "hhg_chk": hhg_chk,
        "private_auth_chk": "N",
        "enterprise_chk": "N",
        "min_cov_amount": min_cov_amount,
        "cargo_req": cargo_req,
        "bond_req": bond_req,
        "bipd_file": bipd_file,
        "cargo_file": cargo_file,
        "bond_file": bond_file,
        "undeliverable_mail": undeliverable_mail,
        "dba_name": dba_name,
        "legal_name": legal_name,
        "bus_street_po": bus_street_po,
        "bus_city": bus_city,
        "bus_state_code": bus_state_code,
        "bus_zip_code": bus_zip_code,
        "bus_telno": bus_telno,
    }


def _sample_census(
    dot: str = "1234567",
    *,
    legal_name: str = "ABC TRUCKING LLC",
    dba_name: str = "",
    carrier_operation: str = "A",
    phy_street: str = "100 MAIN ST",
    phy_city: str = "HOUSTON",
    phy_state: str = "TX",
    phy_zip: str = "77001",
    telephone: str = "(713) 555-0199",
    email_address: str = "OPS@ABCTRUCKING.COM",
    mcs150_date: str = "01-JUN-25",
    nbr_power_unit: str = "6",
    driver_total: str = "7",
    hm_flag: str = "false",
    pc_flag: str = "false",
) -> dict[str, Any]:
    return {
        "dot_number": dot.lstrip("0") or dot,
        "legal_name": legal_name,
        "dba_name": dba_name,
        "carrier_operation": carrier_operation,
        "hm_flag": hm_flag,
        "pc_flag": pc_flag,
        "phy_street": phy_street,
        "phy_city": phy_city,
        "phy_state": phy_state,
        "phy_zip": phy_zip,
        "telephone": telephone,
        "email_address": email_address,
        "mcs150_date": mcs150_date,
        "mcs150_mileage": "250000",
        "mcs150_mileage_year": "2025",
        "nbr_power_unit": nbr_power_unit,
        "driver_total": driver_total,
        "add_date": "15-MAR-19",
    }


def _sample_filing(
    dot: str = "1234567",
    *,
    mc: str = "765432",
    form_code: str = "91X",
    ins_type_desc: str = "BIPD/Primary",
    insurer: str = "PROGRESSIVE COMMERCIAL",
    policy_no: str = "9300217157",
    effective_date: str = "05/01/2026",
    trans_date: str = "04/20/2026",
    cancl_effective_date: str = "",
    underl_lim: str = "0",
    max_cov: str = "1000",
) -> dict[str, Any]:
    return {
        "docket_number": f"MC{mc}",
        "dot_number": dot.zfill(8),
        "ins_form_code": form_code,
        "mod_col_1": ins_type_desc,
        "name_company": insurer,
        "policy_no": policy_no,
        "trans_date": trans_date,
        "underl_lim_amount": underl_lim,
        "max_cov_amount": max_cov,
        "effective_date": effective_date,
        "cancl_effective_date": cancl_effective_date,
    }


# ---------------------------------------------------------------------------
# Client tests
# ---------------------------------------------------------------------------


def test_normalization_and_soql_escaping():
    assert normalize_dot("00123456") == "123456"
    assert normalize_dot("USDOT 1234567") == "1234567"
    assert normalize_dot("DOT-7654321") == "7654321"
    with pytest.raises(ValueError):
        normalize_dot("0000")
    with pytest.raises(ValueError):
        normalize_dot("12345; DROP TABLE")

    assert normalize_mc("MC-123456") == "123456"
    assert normalize_mc("MC 123456") == "123456"
    assert normalize_mc("mc001234") == "1234"
    assert normalize_mc("123456") == "123456"
    with pytest.raises(ValueError):
        normalize_mc("FF-123456")

    assert escape_soql_string("O'Connor") == "O''Connor"
    assert escape_soql_like("O'Connor 100%_A\\B") == "O''Connor 100\\%\\_A\\\\B"


def test_client_batches_lists_into_one_query_per_dataset_and_caches():
    now = [100.0]
    http = FakeFmcsaHttp(
        carriers=[
            _sample_carrier("1111111"),
            _sample_carrier("2222222", mc="888888"),
        ],
        census=[_sample_census("1111111"), _sample_census("2222222")],
        filings=[_sample_filing("1111111"), _sample_filing("2222222", mc="888888")],
    )
    client = FmcsaClient(
        app_token="secret-app-token",
        http_session=http,
        cache_ttl_seconds=900,
        clock=lambda: now[0],
    )

    carriers = client.carrier_by_dot(["1111111", "002222222"])
    rows = client.census_by_dot(["1111111", "002222222"])
    filings = client.filings_by_dot(["1111111", "2222222"])
    assert len(carriers) == 2 and len(rows) == 2 and len(filings) == 2
    assert len(http.requests) == 3

    # 6eyk-hxee and qh9u-swkp dot_number are 8-digit zero-padded text; kjg3-diqy is unpadded text.
    assert "'01111111'" in http.requests[0]["params"]["$where"]
    assert "'02222222'" in http.requests[0]["params"]["$where"]
    assert "'1111111'" in http.requests[1]["params"]["$where"]
    assert "'2222222'" in http.requests[1]["params"]["$where"]
    assert "'01111111'" in http.requests[2]["params"]["$where"]
    assert http.requests[0]["headers"]["X-App-Token"] == "secret-app-token"

    # Cached within TTL: zero additional HTTP calls.
    assert len(client.carrier_by_dot(["1111111", "2222222"])) == 2
    assert len(http.requests) == 3

    # Past TTL: fetches again.
    now[0] += 901.0
    assert len(client.carrier_by_dot(["1111111", "2222222"])) == 2
    assert len(http.requests) == 4


def test_client_without_token_omits_header_and_escapes_name_quotes():
    http = FakeFmcsaHttp(
        carriers=[
            _sample_carrier("5555555", legal_name="O'CONNOR'S FREIGHT LLC", bus_state_code="TX")
        ]
    )
    client = FmcsaClient(app_token="", http_session=http)

    rows = client.carrier_by_name("O'Connor's", state="tx")
    assert len(rows) == 1
    req = http.requests[0]
    assert "X-App-Token" not in req["headers"]
    assert f"/resource/{CARRIER_DATASET_ID}.json" in req["url"]
    assert "O''CONNOR''S" in req["params"]["$where"]
    assert "upper(bus_state_code) = 'TX'" in req["params"]["$where"]


@pytest.mark.parametrize(
    ("kwargs", "expected_fragment"),
    [
        ({"error": requests.Timeout("https://data.transportation.gov/?token=LEAK")}, "timed out"),
        ({"status_code": 429}, "rate limit"),
        ({"status_code": 503}, "HTTP 503"),
        ({"status_code": 400}, "HTTP 400"),
        ({"raw_text": "not-json"}, "invalid JSON"),
    ],
)
def test_client_errors_are_typed_and_never_echo_token_or_url(kwargs, expected_fragment):
    http = FakeFmcsaHttp(**kwargs)
    client = FmcsaClient(app_token="super-secret-token-xyz", http_session=http)
    with pytest.raises(FmcsaApiError) as caught:
        client.census_by_dot(["1234567"])
    msg = str(caught.value)
    assert expected_fragment in msg
    assert "super-secret-token-xyz" not in msg
    assert "data.transportation.gov" not in msg
    assert "LEAK" not in msg


# ---------------------------------------------------------------------------
# Agent tool tests
# ---------------------------------------------------------------------------


def _make_world(tmp_path, monkeypatch, http: FakeFmcsaHttp, *, token: str = ""):
    monkeypatch.setenv("AGENT_ENABLED", "true")
    monkeypatch.setenv("AGENT_MODEL", "fake-model")
    if token:
        monkeypatch.setenv("FMCSA_SOCRATA_APP_TOKEN", token)
    else:
        monkeypatch.delenv("FMCSA_SOCRATA_APP_TOKEN", raising=False)
    engine = make_engine(tmp_path)
    ids = seed_policies(engine)
    user_id = add_user(engine)
    runtime = AppRuntime(engine=engine, artifact_store=InMemoryArtifactStore())
    client = FmcsaClient(app_token=token, http_session=http)
    runtime.agent.fmcsa_client = lambda: client
    executor = ToolExecutor(build_default_registry(), lambda: UnitOfWork(engine), runtime)
    return engine, ids, context_for(user_id), runtime, executor


def test_prospect_dot_and_mc_lookup_and_unconfirmed_codes(tmp_path, monkeypatch):
    http = FakeFmcsaHttp(
        carriers=[
            _sample_carrier(
                "9000001",
                legal_name="PROSPECT HAULING INC",
                dba_name="PROSPECT EXPRESS",
                mc="444555",
                common_stat="Z",  # unconfirmed code: must be returned raw
                common_rev_pend="Y",
            )
        ],
        census=[
            _sample_census(
                "9000001",
                legal_name="PROSPECT HAULING INC",
                dba_name="PROSPECT EXPRESS",
                carrier_operation="Q",  # unconfirmed code: must be returned raw
                mcs150_date="01-JAN-21",  # > 24 months old
                hm_flag="true",
            )
        ],
        filings=[
            _sample_filing(
                "9000001",
                mc="444555",
                form_code="91X",
                insurer="GREAT WEST CASUALTY CO.",
                policy_no="GW-999",
                effective_date="06/01/2026",
                max_cov="1000",
                underl_lim="0",
            ),
            _sample_filing(
                "9000001",
                mc="444555",
                form_code="77",  # unconfirmed form code: returned raw
                ins_type_desc="OTHER",
                insurer="OLD INSURER",
                policy_no="OLD-1",
                effective_date="01/01/2024",
                cancl_effective_date="05/31/2026",
            ),
        ],
    )
    _, _, ctx, _, executor = _make_world(tmp_path, monkeypatch, http)

    # Works with missing token and MC normalization variants.
    outcome = executor.execute(
        "fmcsa_carrier",
        {"mc_numbers": ["MC-444555", "MC 999999"]},
        context=ctx,
        allowed=ALL_TOOLS,
    )
    assert outcome.status == "ok", outcome.envelope
    data = outcome.envelope["data"]
    assert data["data_as_of"]["authority"] is not None
    assert data["data_as_of"]["census"] is not None
    assert data["data_as_of"]["filings"] is not None
    assert data["not_found"] == ["MC-999999"]

    (carrier,) = data["carriers"]
    assert carrier["dot_number"] == "9000001"
    assert carrier["dockets"][0]["common_status"] == "Z"
    assert carrier["dockets"][0]["common_status_code"] == "Z"
    assert carrier["dockets"][0]["pending_revocations"] == ["common"]
    assert carrier["carrier_operation"] == "Q"
    assert carrier["mcs150_outdated"] is True
    assert carrier["hazmat"] is True
    assert carrier["on_our_book"] is False
    assert carrier["our_policies"] == []
    assert "checks" not in carrier

    # Filings sorted newest first; limits converted from thousands to USD; cancellation flagged.
    assert len(carrier["filings"]) == 2
    assert carrier["filings"][0]["policy_number"] == "GW-999"
    assert carrier["filings"][0]["form_label"] == "BMC-91X (BI&PD Liability — Multiple Insurers)"
    assert carrier["filings"][0]["max_coverage_usd"] == 1_000_000
    assert carrier["filings"][0]["cancellation_filed"] is False
    assert carrier["filings"][1]["form_label"] == "77"
    assert carrier["filings"][1]["cancellation_filed"] is True
    assert carrier["filings"][1]["cancellation_effective_date"] == "2026-05-31"

    # Batched: at most one resource query per dataset.
    resource_reqs = [r for r in http.requests if "/resource/" in r["url"]]
    assert len(resource_reqs) == len({r["url"] for r in resource_reqs})


def test_our_book_crosscheck_flags_all_mismatches_and_matches(tmp_path, monkeypatch):
    http = FakeFmcsaHttp(
        carriers=[
            _sample_carrier(
                "3456789",
                legal_name="COMPLETELY DIFFERENT LEGAL NAME LLC",
                mc="765432",
            )
        ],
        census=[
            _sample_census(
                "3456789",
                legal_name="COMPLETELY DIFFERENT LEGAL NAME LLC",
                mcs150_date="01-JAN-22",
                carrier_operation="A",
            )
        ],
        filings=[
            _sample_filing(
                "3456789",
                mc="765432",
                insurer="PROGRESSIVE COMMERCIAL",
                policy_no="9300-217157",  # matches 9300217157 after normalization
                effective_date="01/01/2026",
                cancl_effective_date="12/20/2026",
            ),
            _sample_filing(
                "3456789",
                mc="765432",
                insurer="GREAT WEST CASUALTY CO.",
                policy_no="GW-NEW-1",
                effective_date="11/01/2026",
                cancl_effective_date="",
            ),
        ],
    )
    engine, ids, ctx, _, executor = _make_world(tmp_path, monkeypatch, http)

    # Store DOT/MC + local radius on our seeded auto policy (9300217157, Rebber United Group LLC).
    session = get_session(engine)
    try:
        auto = session.get(Policy, ids["auto"])
        auto.extraction_extras = json.dumps(
            {
                "compliance": {"dot_number": "3456789", "motor_carrier_id": "MC-765432"},
                "vehicles_ontology": [{"vin": "1FUJHHDR0LLLH1234", "radius_of_operation": "local"}],
            }
        )
        session.commit()
    finally:
        session.close()

    outcome = executor.execute(
        "fmcsa_carrier", {"dot_numbers": ["3456789"]}, context=ctx, allowed=ALL_TOOLS
    )
    assert outcome.status == "ok", outcome.envelope
    (carrier,) = outcome.envelope["data"]["carriers"]
    assert carrier["on_our_book"] is True
    assert carrier["our_policies"][0]["policy_id"] == ids["auto"]
    assert {"kind": "policy", "id": ids["auto"]} in outcome.envelope["evidence"]

    checks = carrier["checks"]
    assert checks["name_match"]["status"] == "mismatch"
    assert checks["our_policy_on_file"] is True
    assert checks["matched_policy_numbers"] == ["9300217157"]
    assert checks["cancellation_filed_on_our_policy"] is True
    assert checks["different_insurer_on_file"] is True
    assert checks["other_insurers_on_file"] == ["GREAT WEST CASUALTY CO."]
    assert checks["operation_scope"]["our_recorded_radius"] == ["local"]
    assert checks["operation_scope"]["carrier_operation"] == "Interstate"
    assert carrier["mcs150_outdated"] is True


def test_policy_and_customer_resolution_with_tenant_scoping_and_no_name_leak(tmp_path, monkeypatch):
    http = FakeFmcsaHttp(
        carriers=[_sample_carrier("3456789", legal_name="REBBER UNITED GROUP LLC", mc="765432")],
        census=[_sample_census("3456789", legal_name="REBBER UNITED GROUP LLC")],
        filings=[
            _sample_filing(
                "3456789",
                mc="765432",
                insurer="PROGRESSIVE",
                policy_no="9300217157",
                effective_date="06/01/2026",
            )
        ],
    )
    engine, ids, ctx, _, executor = _make_world(tmp_path, monkeypatch, http)

    # Seed DOT on auto policy; leave cargo policy without DOT/MC; add tenant-2 policy & customer.
    session = get_session(engine)
    try:
        auto = session.get(Policy, ids["auto"])
        auto.extraction_extras = json.dumps(
            {
                "compliance": {"dot_number": "3456789"},
                "vehicles_ontology": [{"radius_of_operation": "long distance"}],
            }
        )
        t2_account = Account(
            tenant_id=2,
            display_name="Secret Tenant 2 Account",
            account_type="commercial",
            status="active",
        )
        session.add(t2_account)
        session.flush()
        t2_customer = Customer(full_name="Secret Tenant 2 Carrier", account_id=t2_account.id)
        session.add(t2_customer)
        session.flush()
        t2_policy = Policy(
            customer_id=t2_customer.id,
            account_id=t2_account.id,
            policy_number="T2-POL-1",
            insured_name="Secret Tenant 2 Carrier",
            carrier_name="Northland",
            effective_date=business_time.today() - timedelta(days=10),
            expiration_date=business_time.today() + timedelta(days=355),
            extraction_extras=json.dumps({"compliance": {"dot_number": "3456789"}}),
        )
        session.add(t2_policy)
        session.commit()
        t2_policy_id = t2_policy.id
        t2_customer_id = t2_customer.id
    finally:
        session.close()

    # Tenant 1 policy_ids batch: auto has DOT, cargo has none, t2_policy is invisible.
    outcome = executor.execute(
        "fmcsa_carrier",
        {"policy_ids": [ids["auto"], ids["cargo"], t2_policy_id]},
        context=ctx,
        allowed=ALL_TOOLS,
    )
    assert outcome.status == "ok", outcome.envelope
    data = outcome.envelope["data"]
    assert data["not_found_policy_ids"] == [t2_policy_id]
    assert [p["policy_id"] for p in data["policies_without_carrier_id"]] == [ids["cargo"]]
    (carrier,) = data["carriers"]
    # Tenant 2's policy sharing DOT 3456789 MUST NOT leak into our_policies!
    assert [p["policy_id"] for p in carrier["our_policies"]] == [ids["auto"]]
    assert carrier["checks"]["name_match"]["status"] == "match"
    assert carrier["checks"]["different_insurer_on_file"] is False
    assert carrier["checks"]["operation_scope"]["our_recorded_radius"] == ["long distance"]
    assert carrier["checks"]["operation_scope"]["carrier_operation"] == "Interstate"

    # Cross-tenant single policy_id and customer_id fail closed as not_found.
    assert (
        executor.execute(
            "fmcsa_carrier", {"policy_ids": [t2_policy_id]}, context=ctx, allowed=ALL_TOOLS
        ).status
        == "not_found"
    )
    assert (
        executor.execute(
            "fmcsa_carrier", {"customer_id": t2_customer_id}, context=ctx, allowed=ALL_TOOLS
        ).status
        == "not_found"
    )

    # Customer with no stored DOT/MC makes ZERO FMCSA requests (never sends customer name!).
    http.requests.clear()
    delta_out = executor.execute(
        "fmcsa_carrier", {"customer_id": ids["delta"]}, context=ctx, allowed=ALL_TOOLS
    )
    assert delta_out.status == "ok"
    assert delta_out.envelope["data"]["carriers"] == []
    assert len(http.requests) == 0
    assert any("USDOT or MC" in note for note in delta_out.envelope["limitations"])


def test_api_errors_become_clean_tool_failure_and_permissions_match_policy_search(
    tmp_path, monkeypatch
):
    http = FakeFmcsaHttp(status_code=503)
    engine, _, ctx, _, executor = _make_world(tmp_path, monkeypatch, http, token="tok-secret")

    failed = executor.execute(
        "fmcsa_carrier", {"dot_numbers": ["1234567"]}, context=ctx, allowed=ALL_TOOLS
    )
    assert failed.status == "unavailable"
    assert failed.envelope["error_code"] == "fmcsa.unavailable"
    assert "tok-secret" not in str(failed.envelope)

    # Chat role sees fmcsa_carrier (same read capability as policy_search); operator cannot use it.
    registry = build_default_registry()
    chat_ctx = context_for(
        add_user(engine, email="chat@example.com", role=UserRole.CHAT.value),
        role=UserRole.CHAT,
    )
    assert "fmcsa_carrier" in {t.name for t in registry.visible_tools(chat_ctx)}
    op_ctx = context_for(
        add_user(engine, email="op@example.com", role=UserRole.OPERATOR.value),
        role=UserRole.OPERATOR,
    )
    assert (
        executor.execute(
            "fmcsa_carrier", {"dot_numbers": ["1234567"]}, context=op_ctx, allowed=ALL_TOOLS
        ).status
        == "unavailable"
    )

    # Strict input validation: cannot pass two modes or state without name.
    assert (
        executor.execute(
            "fmcsa_carrier",
            {"dot_numbers": ["1234567"], "mc_numbers": ["765432"]},
            context=ctx,
            allowed=ALL_TOOLS,
        ).status
        == "invalid_arguments"
    )
    assert (
        executor.execute(
            "fmcsa_carrier",
            {"dot_numbers": ["1234567"], "state": "TX"},
            context=ctx,
            allowed=ALL_TOOLS,
        ).status
        == "invalid_arguments"
    )


def test_oversized_response_shrinks_to_fit_byte_limit(tmp_path, monkeypatch):
    carriers = [
        _sample_carrier(
            str(1000000 + i),
            legal_name=f"LONG MOTOR CARRIER LOGISTICS ENTERPRISES NUMBER {i} LLC",
            mc=str(500000 + i),
        )
        for i in range(10)
    ]
    census = [
        _sample_census(
            str(1000000 + i),
            legal_name=f"LONG MOTOR CARRIER LOGISTICS ENTERPRISES NUMBER {i} LLC",
        )
        for i in range(10)
    ]
    filings = [
        _sample_filing(
            str(1000000 + i),
            mc=str(500000 + i),
            insurer=f"NATIONAL COMMERCIAL MOTOR CARRIER INSURANCE COMPANY {j}",
            policy_no=f"POL-{i}-{j:03d}-LONG-IDENTIFIER",
            effective_date=f"{(j % 12) + 1:02d}/01/2026",
        )
        for i in range(10)
        for j in range(15)
    ]
    http = FakeFmcsaHttp(carriers=carriers, census=census, filings=filings)
    _, _, ctx, _, executor = _make_world(tmp_path, monkeypatch, http)

    outcome = executor.execute(
        "fmcsa_carrier",
        {"dot_numbers": [str(1000000 + i) for i in range(10)]},
        context=ctx,
        allowed=ALL_TOOLS,
    )
    assert outcome.status == "ok", outcome.envelope
    raw_bytes = len(json.dumps(outcome.envelope, ensure_ascii=False).encode("utf-8"))
    assert raw_bytes <= 24_576
    assert envelope_bytes_within_limit(outcome.envelope, 24_576)


def envelope_bytes_within_limit(envelope: dict[str, Any], limit: int) -> bool:
    return len(json.dumps(envelope, ensure_ascii=False).encode("utf-8")) <= limit


def test_name_search_with_quotes_and_host_works_without_token(tmp_path, monkeypatch):
    http = FakeFmcsaHttp(
        carriers=[
            _sample_carrier(
                "7770001",
                legal_name="O'MALLEY LOGISTICS INC",
                dba_name="O'MALLEY FREIGHT",
                mc="770001",
                bus_state_code="TX",
            )
        ],
        census=[
            _sample_census(
                "7770001",
                legal_name="O'MALLEY LOGISTICS INC",
                dba_name="O'MALLEY FREIGHT",
                phy_state="TX",
            )
        ],
        filings=[
            _sample_filing(
                "7770001",
                mc="770001",
                insurer="NORTHLAND INSURANCE COMPANY",
                policy_no="NL-7700",
            )
        ],
    )
    engine, _, ctx, _, executor = _make_world(tmp_path, monkeypatch, http, token="")

    outcome = executor.execute(
        "fmcsa_carrier",
        {"name": "O'Malley", "state": "TX"},
        context=ctx,
        allowed=ALL_TOOLS,
    )
    assert outcome.status == "ok", outcome.envelope
    (carrier,) = outcome.envelope["data"]["carriers"]
    assert carrier["dot_number"] == "7770001"
    assert carrier["filings"][0]["insurer"] == "NORTHLAND INSURANCE COMPANY"
    assert "X-App-Token" not in http.requests[0]["headers"]

    # Default AgentHost builds and caches FmcsaClient cleanly when FMCSA_SOCRATA_APP_TOKEN is unset.
    fresh_runtime = AppRuntime(engine=engine, artifact_store=InMemoryArtifactStore())
    c1 = fresh_runtime.agent.fmcsa_client()
    c2 = fresh_runtime.agent.fmcsa_client()
    assert c1 is c2


def test_cross_tenant_and_unrelated_policies_are_never_loaded_from_sql(tmp_path, monkeypatch):
    """Cross-check filters by tenant and queried DOT/MC in SQL, never loading other tenants."""

    from core.application.agent.features import fmcsa as fmcsa_mod

    http = FakeFmcsaHttp(
        carriers=[_sample_carrier("3456789", legal_name="REBBER UNITED GROUP LLC", mc="765432")],
        census=[_sample_census("3456789", legal_name="REBBER UNITED GROUP LLC")],
        filings=[
            _sample_filing("3456789", mc="765432", insurer="PROGRESSIVE", policy_no="9300217157")
        ],
    )
    engine, ids, ctx, _, executor = _make_world(tmp_path, monkeypatch, http)

    session = get_session(engine)
    try:
        auto = session.get(Policy, ids["auto"])
        auto.extraction_extras = json.dumps({"compliance": {"dot_number": "3456789"}})
        # Unrelated tenant-1 policy containing "anecdote" (has "dot" substring, not 3456789).
        cargo = session.get(Policy, ids["cargo"])
        cargo.extraction_extras = json.dumps({"notes": "anecdote only"})
        # Tenant-2 policy sharing the exact same DOT 3456789.
        t2_account = Account(
            tenant_id=2, display_name="Other Tenant", account_type="commercial", status="active"
        )
        session.add(t2_account)
        session.flush()
        t2_policy = Policy(
            account_id=t2_account.id,
            policy_number="T2-DOT-MATCH",
            insured_name="Other Tenant Trucking",
            carrier_name="Northland",
            effective_date=business_time.today() - timedelta(days=5),
            expiration_date=business_time.today() + timedelta(days=360),
            extraction_extras=json.dumps({"compliance": {"dot_number": "3456789"}}),
        )
        session.add(t2_policy)
        session.commit()
        t2_policy_id = t2_policy.id
    finally:
        session.close()

    loaded_policy_ids: list[int] = []
    real_snapshot = fmcsa_mod._snapshot

    def spy_snapshot(policy: Policy):
        loaded_policy_ids.append(int(policy.id))
        return real_snapshot(policy)

    monkeypatch.setattr(fmcsa_mod, "_snapshot", spy_snapshot)

    outcome = executor.execute(
        "fmcsa_carrier", {"dot_numbers": ["3456789"]}, context=ctx, allowed=ALL_TOOLS
    )
    assert outcome.status == "ok", outcome.envelope
    # Neither tenant 2's matching policy nor tenant 1's "anecdote" policy was loaded from SQL!
    assert loaded_policy_ids == [ids["auto"]]
    assert t2_policy_id not in loaded_policy_ids
    assert ids["cargo"] not in loaded_policy_ids
    (carrier,) = outcome.envelope["data"]["carriers"]
    assert [p["policy_id"] for p in carrier["our_policies"]] == [ids["auto"]]


# ---------------------------------------------------------------------------
# Round 3 review fixes — each test fails on the pre-fix implementation
# ---------------------------------------------------------------------------


def test_postgresql_book_cross_check_applies_read_only_and_statement_timeout(tmp_path, monkeypatch):
    from core.application.agent.executor import STATEMENT_TIMEOUT_MS

    http = FakeFmcsaHttp(census=[_sample_census("3456789")])
    _, _, ctx, runtime, executor = _make_world(tmp_path, monkeypatch, http)

    recorded_sql: list[str] = []
    real_uow_factory = runtime.unit_of_work

    class _FakePgBind:
        class dialect:
            name = "postgresql"

    class _SpySession:
        def __init__(self, inner):
            self._inner = inner

        def get_bind(self):
            return _FakePgBind()

        def execute(self, stmt, *args, **kwargs):
            sql = str(stmt)
            if sql.startswith("SET "):
                recorded_sql.append(sql)
                return None
            return self._inner.execute(stmt, *args, **kwargs)

        def __getattr__(self, name):
            return getattr(self._inner, name)

    class _SpyUow:
        def __init__(self, inner):
            self._inner = inner
            self.session = None

        def __enter__(self):
            entered = self._inner.__enter__()
            self.session = _SpySession(entered.session)
            return self

        def __exit__(self, *exc):
            return self._inner.__exit__(*exc)

    monkeypatch.setattr(runtime, "unit_of_work", lambda: _SpyUow(real_uow_factory()))

    outcome = executor.execute(
        "fmcsa_carrier", {"dot_numbers": ["3456789"]}, context=ctx, allowed=ALL_TOOLS
    )
    assert outcome.status == "ok", outcome.envelope
    assert "SET TRANSACTION READ ONLY" in recorded_sql
    assert f"SET LOCAL statement_timeout = {STATEMENT_TIMEOUT_MS}" in recorded_sql


def test_short_needle_skips_book_sql_scan_and_book_scan_limit_reports_limitation(
    tmp_path, monkeypatch
):
    from core.application.agent.features import fmcsa as fmcsa_mod

    http = FakeFmcsaHttp(
        carriers=[
            _sample_carrier("123", legal_name="SHORT DOT LLC", mc="456"),
            _sample_carrier("3456789", legal_name="REBBER UNITED GROUP LLC", mc="765432"),
        ],
        census=[
            _sample_census("123", legal_name="SHORT DOT LLC"),
            _sample_census("3456789", legal_name="REBBER UNITED GROUP LLC"),
        ],
    )
    engine, ids, ctx, _, executor = _make_world(tmp_path, monkeypatch, http)

    session = get_session(engine)
    try:
        auto = session.get(Policy, ids["auto"])
        auto.extraction_extras = json.dumps({"compliance": {"dot_number": "3456789"}})
        # Unrelated policy containing "123" in a coverage limit and "3456789" in another policy.
        cargo = session.get(Policy, ids["cargo"])
        cargo.extraction_extras = json.dumps({"notes": "limit 123000"})
        for idx in range(2):
            session.add(
                Policy(
                    customer_id=auto.customer_id,
                    account_id=auto.account_id,
                    policy_number=f"EXTRA-DOT-{idx}",
                    insured_name="Rebber United Group LLC",
                    carrier_name="Progressive",
                    effective_date=business_time.today() - timedelta(days=5),
                    expiration_date=business_time.today() + timedelta(days=360),
                    extraction_extras=json.dumps({"compliance": {"dot_number": "3456789"}}),
                )
            )
        session.commit()
    finally:
        session.close()

    loaded_ids: list[int] = []
    real_snapshot = fmcsa_mod._snapshot

    def spy_snapshot(policy: Policy):
        loaded_ids.append(int(policy.id))
        return real_snapshot(policy)

    monkeypatch.setattr(fmcsa_mod, "_snapshot", spy_snapshot)

    # 1) Short 3-digit DOT/MC skips SQL substring scan completely and reports a limitation.
    short_out = executor.execute(
        "fmcsa_carrier", {"dot_numbers": ["123"]}, context=ctx, allowed=ALL_TOOLS
    )
    assert short_out.status == "ok", short_out.envelope
    assert loaded_ids == []
    assert any("short" in note.lower() for note in short_out.envelope["limitations"])

    # 2) Book scan cap stops at BOOK_SCAN_LIMIT and reports has_more + limitation.
    monkeypatch.setattr(fmcsa_mod, "BOOK_SCAN_LIMIT", 2)
    capped_out = executor.execute(
        "fmcsa_carrier", {"dot_numbers": ["3456789"]}, context=ctx, allowed=ALL_TOOLS
    )
    assert capped_out.status == "ok", capped_out.envelope
    assert len(loaded_ids) == 2
    assert capped_out.envelope["has_more"] is True
    assert any(
        "scanning 2 candidate policies" in note for note in capped_out.envelope["limitations"]
    )


def test_filings_queries_send_order_and_report_when_row_limit_is_hit(tmp_path, monkeypatch):
    from core.application.agent.features import fmcsa as fmcsa_mod
    from integrations.fmcsa import FILINGS_ORDER

    filings = [
        _sample_filing("1234567", mc="765432", policy_no=f"POL-{i}", effective_date=f"0{i}/01/2026")
        for i in range(1, 5)
    ]
    http = FakeFmcsaHttp(
        carriers=[_sample_carrier("1234567", mc="765432")],
        census=[_sample_census("1234567")],
        filings=filings,
    )
    client = FmcsaClient(http_session=http)

    client.filings_by_dot(["1234567"])
    client.filings_by_docket(["765432"])
    assert http.requests[0]["params"]["$order"] == FILINGS_ORDER
    assert http.requests[1]["params"]["$order"] == FILINGS_ORDER
    assert "effective_date" in FILINGS_ORDER and ":id" in FILINGS_ORDER

    _, _, ctx, _, executor = _make_world(tmp_path, monkeypatch, http)
    monkeypatch.setattr(fmcsa_mod, "filings_query_limit", lambda _n: 2)
    outcome = executor.execute(
        "fmcsa_carrier", {"dot_numbers": ["1234567"]}, context=ctx, allowed=ALL_TOOLS
    )
    assert outcome.status == "ok", outcome.envelope
    assert outcome.envelope["has_more"] is True
    assert any("row limit" in note.lower() for note in outcome.envelope["limitations"])


def test_snapshot_and_normalize_handle_mixed_tags_no_prefix_and_commas(tmp_path, monkeypatch):
    from core.application.agent.features.fmcsa import _snapshot

    assert normalize_dot("USDOT No. 1,234,567") == "1234567"
    assert normalize_dot("1,234,567") == "1234567"
    assert normalize_mc("MC No. 123,456") == "123456"

    def _pol(extras: dict[str, Any]) -> Policy:
        return Policy(
            id=1,
            policy_number="P-1",
            insured_name="Carrier LLC",
            carrier_name="Progressive",
            effective_date=business_time.today() - timedelta(days=5),
            expiration_date=business_time.today() + timedelta(days=360),
            extraction_extras=json.dumps(extras),
        )

    # Untagged DOT alongside MC tag in the same field must not drop the DOT.
    s1 = _snapshot(_pol({"compliance": {"dot_number": "1234567 / MC-765432"}}))
    assert s1["dots"] == ("1234567",)
    assert s1["mcs"] == ("765432",)

    # "USDOT No." and "MC No." formats are parsed cleanly.
    s2 = _snapshot(
        _pol(
            {"compliance": {"dot_number": "USDOT No. 2345678", "motor_carrier_id": "MC No. 654321"}}
        )
    )
    assert s2["dots"] == ("2345678",)
    assert s2["mcs"] == ("654321",)

    # Comma-formatted DOT parses in _snapshot AND matches in SQL book cross-check.
    s3 = _snapshot(_pol({"compliance": {"dot_number": "1,234,567"}}))
    assert s3["dots"] == ("1234567",)

    http = FakeFmcsaHttp(census=[_sample_census("1234567", legal_name="REBBER UNITED GROUP LLC")])
    engine, ids, ctx, _, executor = _make_world(tmp_path, monkeypatch, http)
    session = get_session(engine)
    try:
        auto = session.get(Policy, ids["auto"])
        auto.extraction_extras = json.dumps({"compliance": {"dot_number": "USDOT No. 1,234,567"}})
        session.commit()
    finally:
        session.close()
    outcome = executor.execute(
        "fmcsa_carrier", {"dot_numbers": ["1234567"]}, context=ctx, allowed=ALL_TOOLS
    )
    assert outcome.status == "ok", outcome.envelope
    (carrier,) = outcome.envelope["data"]["carriers"]
    assert carrier["on_our_book"] is True
    assert [p["policy_id"] for p in carrier["our_policies"]] == [ids["auto"]]


def test_resolve_local_reports_omitted_stored_carrier_ids_above_batch_limit(tmp_path, monkeypatch):
    dots = [str(2000000 + i) for i in range(12)]
    http = FakeFmcsaHttp(
        carriers=[_sample_carrier(d, mc=str(600000 + i)) for i, d in enumerate(dots)],
        census=[_sample_census(d) for d in dots],
    )
    engine, ids, ctx, _, executor = _make_world(tmp_path, monkeypatch, http)

    session = get_session(engine)
    try:
        auto = session.get(Policy, ids["auto"])
        auto.extraction_extras = json.dumps({"compliance": {"dot_number": dots[0]}})
        for i, d in enumerate(dots[1:], start=1):
            session.add(
                Policy(
                    customer_id=auto.customer_id,
                    account_id=auto.account_id,
                    policy_number=f"BATCH-{i}",
                    insured_name="Rebber United Group LLC",
                    carrier_name="Progressive",
                    effective_date=business_time.today() - timedelta(days=5),
                    expiration_date=business_time.today() + timedelta(days=360),
                    extraction_extras=json.dumps({"compliance": {"dot_number": d}}),
                )
            )
        session.commit()
        customer_id = auto.customer_id
    finally:
        session.close()

    outcome = executor.execute(
        "fmcsa_carrier", {"customer_id": customer_id}, context=ctx, allowed=ALL_TOOLS
    )
    assert outcome.status == "ok", outcome.envelope
    assert outcome.envelope["data"]["omitted_carrier_ids"] == {"dot_numbers": 2}
    assert outcome.envelope["has_more"] is True
    assert any("omitted 2 dot numbers" in note for note in outcome.envelope["limitations"])


def test_filings_without_census_row_are_shown_under_mc_not_dropped(tmp_path, monkeypatch):
    http = FakeFmcsaHttp(
        census=[],
        filings=[
            _sample_filing(
                "00190356",
                mc="504352",
                insurer="NORTHLAND INSURANCE COMPANY",
                policy_no="NL-504352",
            )
        ],
    )
    engine, ids, ctx, _, executor = _make_world(tmp_path, monkeypatch, http)

    # Direct MC lookup with no census row returns a minimal carrier entry instead of not_found.
    mc_out = executor.execute(
        "fmcsa_carrier", {"mc_numbers": ["504352"]}, context=ctx, allowed=ALL_TOOLS
    )
    assert mc_out.status == "ok", mc_out.envelope
    assert "not_found" not in mc_out.envelope["data"]
    (carrier,) = mc_out.envelope["data"]["carriers"]
    assert carrier["census_found"] is False
    assert carrier["dockets"] == [{"docket": "MC-504352", "prefix": "MC", "number": "504352"}]
    assert carrier["dot_number"] == "190356"
    assert carrier["filings"][0]["policy_number"] == "NL-504352"
    assert any(
        "without an authority or census row" in note for note in mc_out.envelope["limitations"]
    )

    # Local policy_ids lookup with an MC that has filings but no census row keeps those filings too.
    session = get_session(engine)
    try:
        auto = session.get(Policy, ids["auto"])
        auto.extraction_extras = json.dumps({"compliance": {"motor_carrier_id": "MC-504352"}})
        session.commit()
    finally:
        session.close()

    pol_out = executor.execute(
        "fmcsa_carrier", {"policy_ids": [ids["auto"]]}, context=ctx, allowed=ALL_TOOLS
    )
    assert pol_out.status == "ok", pol_out.envelope
    assert "not_found" not in pol_out.envelope["data"]
    (pol_carrier,) = pol_out.envelope["data"]["carriers"]
    assert pol_carrier["census_found"] is False
    assert pol_carrier["on_our_book"] is True
    assert pol_carrier["filings"][0]["policy_number"] == "NL-504352"


@pytest.mark.parametrize("motus_has_dot", [False, True])
def test_mixed_policy_ids_keep_history_for_dotless_authority(tmp_path, monkeypatch, motus_has_dot):
    http = FakeFmcsaHttp(
        carriers=[_sample_carrier("", mc="1700002")],
        motus_carriers=[_sample_motus_carrier()] if motus_has_dot else [],
        filings=[_sample_filing("", mc="1700002")],
        motus_filings=[_sample_motus_filing("")],
        revocations=[_sample_revocation("")],
    )
    engine, ids, ctx, _, executor = _make_world(tmp_path, monkeypatch, http)
    with get_session(engine) as db:
        db.get(Policy, ids["auto"]).extraction_extras = json.dumps({"dot_number": "1234567"})
        db.get(Policy, ids["cargo"]).extraction_extras = json.dumps({"mc_number": "1700002"})
        db.commit()
    out = executor.execute(
        "fmcsa_carrier", {"policy_ids": [ids["auto"], ids["cargo"]]}, context=ctx, allowed=ALL_TOOLS
    )
    assert out.status == "ok", out.envelope
    carrier = next(c for c in out.envelope["data"]["carriers"] if c["dot_number"] is None)
    assert {f["source"] for f in carrier["filings"]} == {"legacy", "motus"}
    assert carrier["revocations"][0]["docket"] == "MC-1700002"


def test_single_carrier_filings_are_not_artificially_capped_at_10(tmp_path, monkeypatch):
    filings = [
        _sample_filing(
            "1234567",
            mc="765432",
            policy_no=f"POL-{i:02d}",
            effective_date=f"{(i % 12) + 1:02d}/01/2026",
        )
        for i in range(12)
    ]
    http = FakeFmcsaHttp(
        carriers=[_sample_carrier("1234567", mc="765432")],
        census=[_sample_census("1234567")],
        filings=filings,
    )
    _, _, ctx, _, executor = _make_world(tmp_path, monkeypatch, http)

    outcome = executor.execute(
        "fmcsa_carrier", {"dot_numbers": ["1234567"]}, context=ctx, allowed=ALL_TOOLS
    )
    assert outcome.status == "ok", outcome.envelope
    (carrier,) = outcome.envelope["data"]["carriers"]
    assert carrier["filings_total"] == 12
    assert len(carrier["filings"]) == 12
    assert "filings_omitted" not in carrier
    assert not any("to fit size limit" in note for note in outcome.envelope["limitations"])


def test_different_insurer_on_file_ignores_expired_and_replaced_policies(tmp_path, monkeypatch):
    http = FakeFmcsaHttp(
        carriers=[_sample_carrier("3456789", legal_name="REBBER UNITED GROUP LLC", mc="765432")],
        census=[_sample_census("3456789", legal_name="REBBER UNITED GROUP LLC")],
        filings=[
            _sample_filing(
                "3456789",
                mc="765432",
                insurer="NORTHLAND INSURANCE COMPANY",
                policy_no="NL-OLD-99",
            )
        ],
    )
    engine, ids, ctx, _, executor = _make_world(tmp_path, monkeypatch, http)

    session = get_session(engine)
    try:
        # Active policy is with Progressive; expired prior term was with Northland.
        auto = session.get(Policy, ids["auto"])
        auto.carrier_name = "Progressive"
        auto.extraction_extras = json.dumps({"compliance": {"dot_number": "3456789"}})
        session.add(
            Policy(
                customer_id=auto.customer_id,
                account_id=auto.account_id,
                policy_number="NL-EXPIRED-1",
                insured_name="Rebber United Group LLC",
                carrier_name="Northland",
                effective_date=business_time.today() - timedelta(days=400),
                expiration_date=business_time.today() - timedelta(days=35),
                extraction_extras=json.dumps({"compliance": {"dot_number": "3456789"}}),
            )
        )
        session.commit()
    finally:
        session.close()

    outcome = executor.execute(
        "fmcsa_carrier", {"dot_numbers": ["3456789"]}, context=ctx, allowed=ALL_TOOLS
    )
    assert outcome.status == "ok", outcome.envelope
    (carrier,) = outcome.envelope["data"]["carriers"]
    assert carrier["checks"]["different_insurer_on_file"] is True
    assert carrier["checks"]["other_insurers_on_file"] == ["NORTHLAND INSURANCE COMPANY"]


def test_shared_tool_deadline_and_metadata_negative_cache(tmp_path, monkeypatch):
    now = [100.0]

    class _SlowHttp(FakeFmcsaHttp):
        def __init__(self, clock_ref: list[float], advance_by: float, **kwargs):
            super().__init__(**kwargs)
            self._clock_ref = clock_ref
            self._advance_by = advance_by

        def get(self, url, params=None, headers=None, timeout=None, stream=False):
            resp = super().get(url, params=params, headers=headers, timeout=timeout, stream=stream)
            self._clock_ref[0] += self._advance_by
            return resp

    # 1) Shared tool deadline shrinks per-request timeout and stops further calls once exhausted.
    http = _SlowHttp(
        now,
        12.0,
        carriers=[_sample_carrier("1234567")],
        census=[_sample_census("1234567")],
        filings=[_sample_filing("1234567")],
    )
    client = FmcsaClient(http_session=http, timeout=10.0, clock=lambda: now[0])
    _, _, ctx, runtime, executor = _make_world(tmp_path, monkeypatch, http)
    monkeypatch.setattr(runtime.agent, "fmcsa_client", lambda: client)

    outcome = executor.execute(
        "fmcsa_carrier", {"dot_numbers": ["1234567"]}, context=ctx, allowed=ALL_TOOLS
    )
    assert outcome.status == "ok", outcome.envelope
    # 1st request (authority) had full 10s cap; 2nd (motus_carrier) saw 3s left of the 15s deadline;
    # after 24s elapsed, remaining dataset and metadata requests did not hit HTTP.
    assert http.requests[0]["timeout"] == 10.0
    assert http.requests[1]["timeout"] == pytest.approx(3.0)
    assert len(http.requests) == 2
    assert any("census" in note.lower() for note in outcome.envelope["limitations"])

    # When every source fails (e.g. first request errors and exhausts the deadline), tool fails.
    now2 = [200.0]
    http2 = _SlowHttp(
        now2,
        16.0,
        status_code=503,
        census=[_sample_census("7654321")],
        filings=[_sample_filing("7654321")],
    )
    client2 = FmcsaClient(http_session=http2, timeout=10.0, clock=lambda: now2[0])
    monkeypatch.setattr(runtime.agent, "fmcsa_client", lambda: client2)
    timed_out = executor.execute(
        "fmcsa_carrier", {"dot_numbers": ["7654321"]}, context=ctx, allowed=ALL_TOOLS
    )
    assert timed_out.status == "unavailable"
    assert len(http2.requests) == 1

    # 2) dataset_updated_date negative-caches HTTP errors for meta_error_cache_ttl_seconds.
    meta_http = FakeFmcsaHttp(status_code=503)
    meta_now = [500.0]
    meta_client = FmcsaClient(
        http_session=meta_http,
        meta_error_cache_ttl_seconds=60.0,
        clock=lambda: meta_now[0],
    )
    assert meta_client.dataset_updated_date(CENSUS_DATASET_ID) is None
    assert len(meta_http.requests) == 1
    meta_now[0] += 30.0
    assert meta_client.dataset_updated_date(CENSUS_DATASET_ID) is None
    assert len(meta_http.requests) == 1  # served from negative cache
    meta_now[0] += 35.0
    meta_http.status_code = 200
    assert meta_client.dataset_updated_date(CENSUS_DATASET_ID) == "2026-11-13"
    assert len(meta_http.requests) == 2


def test_streaming_response_stops_at_max_response_bytes_without_reading_rest():
    from integrations.fmcsa.client import MAX_RESPONSE_BYTES

    chunks_yielded = 0
    chunk_size = 128 * 1024
    total_chunks = 100  # 12.8 MB >> 5 MB MAX_RESPONSE_BYTES

    class _StreamingBigResponse:
        status_code = 200

        @property
        def content(self):
            pytest.fail("Reading Response.content buffers the entire stream")

        def __init__(self) -> None:
            self.headers: dict[str, str] = {}
            self.closed = False

        def iter_content(self, chunk_size: int = 65536):
            nonlocal chunks_yielded
            payload_chunk = b"x" * (128 * 1024)
            for _ in range(total_chunks):
                chunks_yielded += 1
                yield payload_chunk

        def close(self) -> None:
            self.closed = True

    big_resp = _StreamingBigResponse()
    recorded_stream: list[bool] = []

    class _StreamHttp:
        def get(self, url, params=None, headers=None, timeout=None, stream=False):
            recorded_stream.append(bool(stream))
            return big_resp

    client = FmcsaClient(http_session=_StreamHttp())
    with pytest.raises(FmcsaApiError, match="size limit"):
        client.census_by_dot(["1234567"])

    assert recorded_stream == [True]
    assert big_resp.closed is True
    # Stopped right after crossing MAX_RESPONSE_BYTES, without reading all 100 chunks.
    assert chunks_yielded == (MAX_RESPONSE_BYTES // chunk_size) + 1
    assert chunks_yielded < total_chunks


# ---------------------------------------------------------------------------
# Round 4: 6eyk-hxee (L&I) + kjg3-diqy (SMS Census) + partial answers
# ---------------------------------------------------------------------------


def test_zero_padded_dot_query_on_li_carrier_and_unpadded_on_sms_census(tmp_path, monkeypatch):
    # 6eyk-hxee stores 8-digit zero-padded '07654321'; kjg3-diqy stores unpadded '7654321'.
    http = FakeFmcsaHttp(
        carriers=[_sample_carrier("7654321", legal_name="SAMPLEHAUL EXPRESS LLC", mc="1700002")],
        census=[_sample_census("7654321", legal_name="SAMPLEHAUL EXPRESS LLC")],
        filings=[_sample_filing("7654321", mc="1700002", insurer="PROGRESSIVE", policy_no="P-1")],
    )
    _, _, ctx, _, executor = _make_world(tmp_path, monkeypatch, http)

    outcome = executor.execute(
        "fmcsa_carrier", {"dot_numbers": ["7654321"]}, context=ctx, allowed=ALL_TOOLS
    )
    assert outcome.status == "ok", outcome.envelope
    (carrier,) = outcome.envelope["data"]["carriers"]
    assert carrier["dot_number"] == "7654321"
    assert carrier["legal_name"] == "SAMPLEHAUL EXPRESS LLC"

    carrier_req = next(
        r for r in http.requests if f"/resource/{CARRIER_DATASET_ID}.json" in r["url"]
    )
    census_req = next(r for r in http.requests if f"/resource/{CENSUS_DATASET_ID}.json" in r["url"])
    assert "'07654321'" in carrier_req["params"]["$where"]
    assert "'7654321'" in census_req["params"]["$where"]


def test_name_search_normalization_prefix_first_q_fallback_and_honest_reporting(
    tmp_path, monkeypatch
):
    from integrations.fmcsa import normalize_name_query

    # 0) Suffix and punctuation normalization (preserving apostrophes like O'Connor's).
    assert normalize_name_query("Sparrow Interstate, LLC") == "SPARROW INTERSTATE"
    assert normalize_name_query("Sparrow Interstate, L.L.C.") == "SPARROW INTERSTATE"
    assert normalize_name_query("Sparrow Interstate Inc.") == "SPARROW INTERSTATE"
    assert normalize_name_query("Sparrow Interstate Co., Corp.") == "SPARROW INTERSTATE"
    assert normalize_name_query("O'Connor's Freight, Ltd.") == "O'CONNOR'S FREIGHT"

    # 1) Prefix hit -> single 6eyk-hxee request, no $order param, sorted in Python.
    http = FakeFmcsaHttp(
        carriers=[
            _sample_carrier(
                "7654321", legal_name="SAMPLEHAUL EXPRESS LLC", mc="1700002", bus_state_code="TX"
            ),
            _sample_carrier(
                "1000001", legal_name="SAMPLEHAUL LOGISTICS INC", mc="111111", bus_state_code="TX"
            ),
            # Unrelated carrier sharing only one word ("SPARROW"): must be filtered out of $q.
            _sample_carrier(
                "5550001", legal_name="SPARROW TRANSPORT LLC", mc="555001", bus_state_code="TX"
            ),
        ],
        motus_carriers=[
            _sample_motus_carrier(
                "6660002", legal_name="BLUE SPARROW INTERSTATE EXPRESS LLC", mc="666002"
            ),
            # Unrelated Motus carrier sharing only "INTERSTATE": must be filtered out of $q.
            _sample_motus_carrier(
                "6660003", legal_name="INTERSTATE FREIGHT LINES LLC", mc="666003"
            ),
        ],
        census=[
            _sample_census("7654321", legal_name="SAMPLEHAUL EXPRESS LLC", phy_state="TX"),
            _sample_census("1000001", legal_name="SAMPLEHAUL LOGISTICS INC", phy_state="TX"),
        ],
        filings=[_sample_filing("7654321", mc="1700002", insurer="PROGRESSIVE", policy_no="P-1")],
    )
    dir1 = tmp_path / "prefix_q"
    dir1.mkdir()
    _, _, ctx, _, executor = _make_world(dir1, monkeypatch, http)

    outcome = executor.execute(
        "fmcsa_carrier",
        {"name": "samplehaul, L.L.C.", "state": "TX"},
        context=ctx,
        allowed=ALL_TOOLS,
    )
    assert outcome.status == "ok", outcome.envelope
    assert [c["dot_number"] for c in outcome.envelope["data"]["carriers"]] == ["1000001", "7654321"]
    name_reqs = [r for r in http.requests if f"/resource/{CARRIER_DATASET_ID}.json" in r["url"]]
    assert len(name_reqs) == 1
    assert "like 'SAMPLEHAUL%'" in name_reqs[0]["params"]["$where"]
    assert "$q" not in name_reqs[0]["params"]
    assert "upper(bus_state_code) = 'TX'" in name_reqs[0]["params"]["$where"]
    assert "$order" not in name_reqs[0]["params"]

    # 2) Prefix miss -> Socrata $q fallback on BOTH 6eyk-hxee and inys-ebih with word filtering.
    http.requests.clear()
    sub_q = executor.execute(
        "fmcsa_carrier",
        {"name": "Sparrow Interstate, LLC", "state": "TX"},
        context=ctx,
        allowed=ALL_TOOLS,
    )
    assert sub_q.status == "ok", sub_q.envelope
    # Only the carrier containing BOTH "sparrow" and "interstate" survives word filtering!
    assert [c["dot_number"] for c in sub_q.envelope["data"]["carriers"]] == ["6660002"]
    prefix_reqs = [
        r
        for r in http.requests
        if f"/resource/{CARRIER_DATASET_ID}.json" in r["url"]
        and "like 'SPARROW INTERSTATE%'" in r["params"].get("$where", "")
    ]
    q_reqs = [r for r in http.requests if r["params"].get("$q") == "SPARROW INTERSTATE"]
    assert len(prefix_reqs) == 1
    assert {r["url"].split("/")[-1] for r in q_reqs} == {
        f"{CARRIER_DATASET_ID}.json",
        f"{MOTUS_CARRIER_DATASET_ID}.json",
    }
    for req in [*prefix_reqs, *q_reqs]:
        assert "$order" not in req["params"]

    # 3) Fallback timeout after a successful prefix query -> "no carrier found" + broader-search
    # limitation, NEVER "name search is unavailable"!
    http_fb_timeout = FakeFmcsaHttp(
        carriers=[
            _sample_carrier(
                "5550001", legal_name="SPARROW TRANSPORT LLC", mc="555001", bus_state_code="TX"
            )
        ],
        q_errors={CARRIER_DATASET_ID: requests.Timeout("slow fulltext")},
    )
    dir2 = tmp_path / "fb_timeout"
    dir2.mkdir()
    _, _, ctx2, _, executor2 = _make_world(dir2, monkeypatch, http_fb_timeout)
    not_found = executor2.execute(
        "fmcsa_carrier", {"name": "Sparrow Interstate LLC"}, context=ctx2, allowed=ALL_TOOLS
    )
    assert not_found.status == "ok", not_found.envelope
    assert not_found.envelope["data"]["carriers"] == []
    lims_lower = [n.lower() for n in not_found.envelope["limitations"]]
    assert any("no carrier found under that name" in n for n in lims_lower)
    assert any("broader full-text name search did not finish" in n for n in lims_lower)
    assert not any("name search is unavailable" in n for n in lims_lower)

    # 4) Both 6eyk-hxee and inys-ebih fail (no name query succeeded at all) -> "unavailable",
    # and kjg3-diqy is never scanned.
    http_all_429 = FakeFmcsaHttp(
        status_codes={CARRIER_DATASET_ID: 429, MOTUS_CARRIER_DATASET_ID: 429},
        census=[_sample_census("7654321", legal_name="SAMPLEHAUL EXPRESS LLC", phy_state="TX")],
    )
    dir3 = tmp_path / "name_429"
    dir3.mkdir()
    _, _, ctx3, _, executor3 = _make_world(dir3, monkeypatch, http_all_429)
    unavailable = executor3.execute(
        "fmcsa_carrier", {"name": "samplehaul", "state": "TX"}, context=ctx3, allowed=ALL_TOOLS
    )
    assert unavailable.status == "ok", unavailable.envelope
    assert unavailable.envelope["data"]["carriers"] == []
    assert any(
        "name search is unavailable" in note.lower() for note in unavailable.envelope["limitations"]
    )
    assert not any(CENSUS_DATASET_ID in r["url"] for r in http_all_429.requests)


def test_name_search_recovers_authority_by_motus_dot_after_fulltext_timeout(tmp_path, monkeypatch):
    http = FakeFmcsaHttp(
        carriers=[_sample_carrier("7654321", mc="1700002", legal_name="OLD NAME LLC")],
        motus_carriers=[_sample_motus_carrier()],
        q_errors={CARRIER_DATASET_ID: requests.Timeout()},
    )
    _, _, ctx, _, executor = _make_world(tmp_path, monkeypatch, http)
    out = executor.execute("fmcsa_carrier", {"name": "Samplehaul"}, context=ctx, allowed=ALL_TOOLS)
    assert out.status == "ok", out.envelope
    (carrier,) = out.envelope["data"]["carriers"]
    assert carrier["dockets"][0]["common_status"] == "Active"
    assert out.envelope["data"]["data_as_of"]["authority"] is not None
    assert any("full-text" in note and "legacy" in note for note in out.envelope["limitations"])


def test_name_search_reports_motus_timeout_without_claiming_prefix_search(tmp_path, monkeypatch):
    http = FakeFmcsaHttp(q_errors={MOTUS_CARRIER_DATASET_ID: requests.Timeout()})
    _, _, ctx, _, executor = _make_world(tmp_path, monkeypatch, http)
    out = executor.execute("fmcsa_carrier", {"name": "Samplehaul"}, context=ctx, allowed=ALL_TOOLS)
    assert out.status == "ok", out.envelope
    assert out.envelope["data"]["data_as_of"]["motus_carrier"] is None
    notes = out.envelope["limitations"]
    assert any("Motus" in note and "unavailable" in note for note in notes)
    assert not any("prefix" in note for note in notes)


def test_partial_answer_when_sources_429_and_clean_failure_when_all_fail(tmp_path, monkeypatch):
    def _dir(name: str):
        p = tmp_path / name
        p.mkdir()
        return p

    # A) Census (kjg3-diqy) returns 429 while authority + filings work -> partial answer.
    http_no_census = FakeFmcsaHttp(
        status_codes={CENSUS_DATASET_ID: 429},
        carriers=[_sample_carrier("7654321", legal_name="SAMPLEHAUL EXPRESS LLC", mc="1700002")],
        filings=[_sample_filing("7654321", mc="1700002", insurer="PROGRESSIVE", policy_no="P-1")],
    )
    _, _, ctx, _, executor = _make_world(_dir("a"), monkeypatch, http_no_census)
    out_a = executor.execute(
        "fmcsa_carrier", {"dot_numbers": ["7654321"]}, context=ctx, allowed=ALL_TOOLS
    )
    assert out_a.status == "ok", out_a.envelope
    (ca,) = out_a.envelope["data"]["carriers"]
    assert ca["legal_name"] == "SAMPLEHAUL EXPRESS LLC"
    assert ca["census_found"] is False
    assert ca["filings"][0]["policy_number"] == "P-1"
    assert out_a.envelope["data"]["data_as_of"]["census"] is None
    assert out_a.envelope["data"]["data_as_of"]["authority"] is not None
    assert out_a.envelope["data"]["data_as_of"]["filings"] is not None
    assert any("census details" in note.lower() for note in out_a.envelope["limitations"])

    # B) Both authority and census return 429 while filings work -> filings still returned!
    http_filings_only = FakeFmcsaHttp(
        status_codes={CARRIER_DATASET_ID: 429, CENSUS_DATASET_ID: 429},
        filings=[_sample_filing("7654321", mc="1700002", insurer="PROGRESSIVE", policy_no="P-1")],
    )
    _, _, ctx_b, _, executor_b = _make_world(_dir("b"), monkeypatch, http_filings_only)
    out_b = executor_b.execute(
        "fmcsa_carrier", {"dot_numbers": ["7654321"]}, context=ctx_b, allowed=ALL_TOOLS
    )
    assert out_b.status == "ok", out_b.envelope
    (cb,) = out_b.envelope["data"]["carriers"]
    assert cb["dot_number"] == "7654321"
    assert cb["authority_found"] is False and cb["census_found"] is False
    assert cb["filings"][0]["policy_number"] == "P-1"
    assert any("authority" in note.lower() for note in out_b.envelope["limitations"])
    assert any("census" in note.lower() for note in out_b.envelope["limitations"])

    # C) Both filings sources return 429 while authority + census work -> cross-check does not
    # falsely claim our policy is missing from filings (reports None + limitation).
    http_no_filings = FakeFmcsaHttp(
        status_codes={FILINGS_DATASET_ID: 429, MOTUS_FILINGS_DATASET_ID: 429},
        carriers=[_sample_carrier("3456789", legal_name="REBBER UNITED GROUP LLC", mc="765432")],
        census=[_sample_census("3456789", legal_name="REBBER UNITED GROUP LLC")],
    )
    engine_c, ids_c, ctx_c, _, executor_c = _make_world(_dir("c"), monkeypatch, http_no_filings)
    session = get_session(engine_c)
    try:
        auto = session.get(Policy, ids_c["auto"])
        auto.extraction_extras = json.dumps({"compliance": {"dot_number": "3456789"}})
        session.commit()
    finally:
        session.close()
    out_c = executor_c.execute(
        "fmcsa_carrier", {"dot_numbers": ["3456789"]}, context=ctx_c, allowed=ALL_TOOLS
    )
    assert out_c.status == "ok", out_c.envelope
    (cc,) = out_c.envelope["data"]["carriers"]
    assert cc["filings"] is None and cc["filings_total"] is None
    assert cc["checks"]["name_match"]["status"] == "match"
    assert cc["checks"]["our_policy_on_file"] is None
    assert any("insurance filings" in note.lower() for note in out_c.envelope["limitations"])

    # D) Every source returns 429 -> clean tool failure.
    http_all_429 = FakeFmcsaHttp(status_code=429)
    _, _, ctx_d, _, executor_d = _make_world(_dir("d"), monkeypatch, http_all_429)
    out_d = executor_d.execute(
        "fmcsa_carrier", {"dot_numbers": ["7654321"]}, context=ctx_d, allowed=ALL_TOOLS
    )
    assert out_d.status == "unavailable"
    assert out_d.envelope["error_code"] == "fmcsa.unavailable"


def test_authority_status_pending_flags_and_insurance_requirements_mapping(tmp_path, monkeypatch):
    http = FakeFmcsaHttp(
        carriers=[
            _sample_carrier(
                "7654321",
                legal_name="SAMPLEHAUL EXPRESS LLC",
                mc="1700002",
                common_stat="A",
                contract_stat="I",
                broker_stat="N",
                common_app_pend="Y",
                contract_rev_pend="Y",
                min_cov_amount="00750",
                bipd_file="01000",
                cargo_req="Y",
                cargo_file="N",
                bond_req="N",
                bond_file="N",
                undeliverable_mail="N",  # FMCSA 6eyk-hxee uses Y=Deliverable, N=Undeliverable
            )
        ],
        census=[
            _sample_census(
                "7654321",
                legal_name="SAMPLEHAUL EXPRESS LLC",
                mcs150_date="07-MAY-26",
                hm_flag="true",
                pc_flag="false",
                nbr_power_unit="12",
                driver_total="14",
            )
        ],
    )
    _, _, ctx, _, executor = _make_world(tmp_path, monkeypatch, http)

    outcome = executor.execute(
        "fmcsa_carrier", {"dot_numbers": ["7654321"]}, context=ctx, allowed=ALL_TOOLS
    )
    assert outcome.status == "ok", outcome.envelope
    (carrier,) = outcome.envelope["data"]["carriers"]
    dk = carrier["dockets"][0]
    assert dk["common_status"] == "Active" and dk["common_status_code"] == "A"
    assert dk["contract_status"] == "Inactive" and dk["contract_status_code"] == "I"
    assert dk["broker_status"] == "None" and dk["broker_status_code"] == "N"
    assert dk["pending_applications"] == ["common"]
    assert dk["pending_revocations"] == ["contract"]
    assert carrier["insurance_requirements"] == {
        "min_bipd_required_usd": 750_000,
        "bipd_on_file_usd": 1_000_000,
        "cargo_required": True,
        "cargo_on_file": False,
        "bond_required": False,
        "bond_on_file": False,
    }
    assert carrier["undeliverable_mail"] is True
    assert carrier["mcs150_date"] == "2026-05-07"
    assert carrier["mcs150_outdated"] is False
    assert carrier["hazmat"] is True
    assert carrier["passenger"] is False
    assert carrier["fleet"] == {"power_units": 12, "total_drivers": 14}


# ---------------------------------------------------------------------------
# Round 6: Motus registration/filings, OOS, revocations, SMS BASIC alerts
# ---------------------------------------------------------------------------


def _sample_motus_carrier(
    dot: str = "7654321",
    *,
    mc: str = "1700002",
    legal_name: str = "SAMPLEHAUL EXPRESS LLC",
    dba_name: str = "",
    op_auth_type: str = "Motor Carrier of Property (Except Household Goods)",
    op_auth_status: str = "Active",
    min_cov_amount: str = "750000.000000000000000000",
    bipd_file: str = "1000000.000000000000000000",
    cargo_req: str = "N",
    cargo_file: str = "N",
    bond_req: str = "N",
    bond_file: str = "N",
    bus_undeliverable_mail: str = "Y",
    mail_undeliverable_mail: str = "Y",
) -> dict[str, Any]:
    return {
        "docket_number": f"MC{mc}" if mc else "",
        "usdot_number": dot.lstrip("0") or dot,
        "op_auth_type": op_auth_type,
        "op_auth_status": op_auth_status,
        "min_cov_amount": min_cov_amount,
        "cargo_req": cargo_req,
        "bond_req": bond_req,
        "bipd_file": bipd_file,
        "cargo_file": cargo_file,
        "bond_file": bond_file,
        "bus_undeliverable_mail": bus_undeliverable_mail,
        "mail_undeliverable_mail": mail_undeliverable_mail,
        "dba_name": dba_name,
        "legal_name": legal_name,
        "bus_street_po": "200 MOTUS AVE",
        "bus_city": "HOUSTON",
        "bus_state_code": "TX",
        "bus_zip_code": "77002",
        "bus_telno": "7135550100",
        "mail_street_po": "PO BOX 100",
        "mail_city": "HOUSTON",
        "mail_state_code": "TX",
        "mail_zip_code": "77002",
    }


def _sample_motus_filing(
    dot: str = "7654321",
    *,
    mc: str = "1700002",
    form_code: str = "BMC-91X",
    ins_type_code: str = "1",
    ins_class_code: str = "P",
    insurer: str = "GREAT WEST CASUALTY CO",
    policy_no: str = "GW-MOTUS-1",
    effective_date: str = "20260601",
    trans_date: str = "20260525",
    max_cov: str = "750000.00",
    underl_lim: str = "0.00",
) -> dict[str, Any]:
    return {
        "docket_number": f"MC{mc}" if mc else "",
        "usdot_number": dot.lstrip("0") or dot,
        "ins_form_code": form_code,
        "ins_type_code": ins_type_code,
        "ins_class_code": ins_class_code,
        "max_cov_amount": max_cov,
        "underl_lim_amount": underl_lim,
        "policy_no": policy_no,
        "effective_date": effective_date,
        "insurance_company_name": insurer,
        "trans_date": trans_date,
    }


def _sample_oos(
    dot: str = "7654321",
    *,
    oos_date: str = "2026-03-01",
    oos_reason: str = "New Entrant Revoked - Failure of Safety Audit",
    status: str = "ACTIVE",
    rescind_date: str = "",
) -> dict[str, Any]:
    return {
        "dot_number": dot.lstrip("0") or dot,
        "legal_name": "SAMPLEHAUL EXPRESS LLC",
        "dba_name": "",
        "oos_date": oos_date,
        "oos_reason": oos_reason,
        "status": status,
        "rescind_date": rescind_date,
    }


def _sample_revocation(
    dot: str = "7654321",
    *,
    mc: str = "1700002",
    type_license: str = "COMMON",
    order1_serve_date: str = "09/09/2025",
    order2_type_desc: str = "INVOLUNTARY REVOCATION",
    order2_effective_date: str = "09/23/2025",
) -> dict[str, Any]:
    return {
        "docket_number": f"MC{mc}" if mc else "",
        "dot_number": dot.zfill(8) if dot else "00000000",
        "type_license": type_license,
        "order1_serve_date": order1_serve_date,
        "order2_type_desc": order2_type_desc,
        "order2_effective_date": order2_effective_date,
    }


def _sample_safety(
    dot: str = "7654321",
    *,
    insp_total: str = "12",
    driver_insp_total: str = "10",
    driver_oos_insp_total: str = "1",
    vehicle_insp_total: str = "8",
    vehicle_oos_insp_total: str = "2",
    veh_maint_ac: str = "Y",
    veh_maint_measure: str = "14.5",
    veh_maint_insp_w_viol: str = "4",
) -> dict[str, Any]:
    return {
        "dot_number": dot.lstrip("0") or dot,
        "insp_total": insp_total,
        "driver_insp_total": driver_insp_total,
        "driver_oos_insp_total": driver_oos_insp_total,
        "vehicle_insp_total": vehicle_insp_total,
        "vehicle_oos_insp_total": vehicle_oos_insp_total,
        "unsafe_driv_insp_w_viol": "0",
        "unsafe_driv_measure": "0",
        "unsafe_driv_ac": "N",
        "hos_driv_insp_w_viol": "0",
        "hos_driv_measure": "0",
        "hos_driv_ac": "N",
        "driv_fit_insp_w_viol": "0",
        "driv_fit_measure": "0",
        "driv_fit_ac": "N",
        "contr_subst_insp_w_viol": "0",
        "contr_subst_measure": "0",
        "contr_subst_ac": "N",
        "veh_maint_insp_w_viol": veh_maint_insp_w_viol,
        "veh_maint_measure": veh_maint_measure,
        "veh_maint_ac": veh_maint_ac,
    }


def test_motus_status_disagreement_and_book_crosscheck_via_motus(tmp_path, monkeypatch):
    # Legacy says Active (2026-11-24); Motus says Inactive (2026-11-25) with $0 on file and
    # mailing undeliverable ('N'). Both must be shown + status_disagreement naming Motus newer.
    http = FakeFmcsaHttp(
        carriers=[
            _sample_carrier(
                "7654321", legal_name="SAMPLEHAUL EXPRESS LLC", mc="1700002", common_stat="A"
            )
        ],
        motus_carriers=[
            _sample_motus_carrier(
                "7654321",
                mc="1700002",
                legal_name="SAMPLEHAUL EXPRESS LLC",
                op_auth_status="Inactive",
                min_cov_amount="750000.000000000000000000",
                bipd_file="0E-18",
                mail_undeliverable_mail="N",
            )
        ],
        carrier_updated_at=1795478400,  # 2026-11-24
        motus_carrier_updated_at=1795564800,  # 2026-11-25
    )
    dir_a = tmp_path / "disagree"
    dir_a.mkdir()
    _, _, ctx, _, executor = _make_world(dir_a, monkeypatch, http)

    out = executor.execute(
        "fmcsa_carrier", {"dot_numbers": ["7654321"]}, context=ctx, allowed=ALL_TOOLS
    )
    assert out.status == "ok", out.envelope
    (carrier,) = out.envelope["data"]["carriers"]
    assert carrier["dockets"][0]["common_status"] == "Active"
    assert carrier["motus"]["authorities"][0]["op_auth_status"] == "Inactive"
    assert (
        carrier["motus"]["authorities"][0]["insurance_requirements"]["min_bipd_required_usd"]
        == 750_000
    )
    assert carrier["motus"]["authorities"][0]["insurance_requirements"]["bipd_on_file_usd"] == 0
    assert carrier["motus"]["mailing_mail_undeliverable"] is True
    assert carrier["motus"]["business_mail_undeliverable"] is False
    disagree = carrier["status_disagreement"]
    assert disagree["legacy_statuses"] == ["Active"]
    assert disagree["motus_statuses"] == ["Inactive"]
    assert disagree["newer_source"] == "motus_carrier"
    assert any("Motus authority Inactive" in a for a in carrier["alerts"])
    assert any("below required minimum" in a for a in carrier["alerts"])
    assert any("Undeliverable mailing address" in a for a in carrier["alerts"])

    # Motus-only carrier + Motus-only filing still cross-checks our book by Motus DOT/filing!
    http_m = FakeFmcsaHttp(
        motus_carriers=[
            _sample_motus_carrier("3456789", mc="765432", legal_name="REBBER UNITED GROUP LLC")
        ],
        motus_filings=[
            _sample_motus_filing(
                "3456789",
                mc="765432",
                insurer="PROGRESSIVE COMMERCIAL",
                policy_no="9300217157",
                max_cov="1000000.00",
            )
        ],
    )
    dir_b = tmp_path / "motus_book"
    dir_b.mkdir()
    engine_b, ids_b, ctx_b, _, executor_b = _make_world(dir_b, monkeypatch, http_m)
    session = get_session(engine_b)
    try:
        auto = session.get(Policy, ids_b["auto"])
        auto.extraction_extras = json.dumps({"compliance": {"dot_number": "3456789"}})
        session.commit()
    finally:
        session.close()
    out_b = executor_b.execute(
        "fmcsa_carrier", {"mc_numbers": ["765432"]}, context=ctx_b, allowed=ALL_TOOLS
    )
    assert out_b.status == "ok", out_b.envelope
    (cb,) = out_b.envelope["data"]["carriers"]
    assert cb["on_our_book"] is True
    assert cb["checks"]["our_policy_on_file"] is True
    assert cb["checks"]["different_insurer_on_file"] is False
    assert cb["filings"][0]["source"] == "motus"
    assert cb["filings"][0]["max_coverage_usd"] == 1_000_000


def test_oos_active_vs_rescinded_revocations_safety_and_alert_ordering(tmp_path, monkeypatch):
    http = FakeFmcsaHttp(
        carriers=[
            _sample_carrier(
                "7654321",
                legal_name="SAMPLEHAUL EXPRESS LLC",
                mc="1700002",
                common_stat="I",
                min_cov_amount="00750",
                bipd_file="00000",
                undeliverable_mail="N",
            )
        ],
        filings=[
            _sample_filing(
                "7654321",
                mc="1700002",
                policy_no="POL-CANCL",
                cancl_effective_date="12/31/2026",
            )
        ],
        oos=[
            _sample_oos("7654321", oos_date="2026-03-01", status="ACTIVE", rescind_date=""),
            _sample_oos(
                "7654321",
                oos_date="2024-01-10",
                status="INACTIVE",
                rescind_date="2024-02-01",
            ),
            _sample_oos(
                "7654321",
                oos_date="2023-05-05",
                status="INACTIVE",
                rescind_date="2023-06-01",
            ),
        ],
        revocations=[_sample_revocation("7654321", mc="1700002")],
        safety=[_sample_safety("7654321", veh_maint_ac="Y", veh_maint_measure="14.5")],
    )
    _, _, ctx, _, executor = _make_world(tmp_path, monkeypatch, http)

    out = executor.execute(
        "fmcsa_carrier", {"dot_numbers": ["7654321"]}, context=ctx, allowed=ALL_TOOLS
    )
    assert out.status == "ok", out.envelope
    (carrier,) = out.envelope["data"]["carriers"]

    # alerts MUST be the first key in the carrier dict.
    assert next(iter(carrier)) == "alerts"
    assert len(carrier["out_of_service"]["active_orders"]) == 1
    assert carrier["out_of_service"]["active_orders"][0]["oos_date"] == "2026-03-01"
    assert carrier["out_of_service"]["rescinded_count"] == 2
    assert carrier["revocations"][0]["revocation_type"] == "INVOLUNTARY REVOCATION"
    assert carrier["revocations"][0]["effective_date"] == "2025-09-23"
    assert carrier["safety"]["inspections_total"] == 12
    assert carrier["safety"]["vehicle_oos_inspections_total"] == 2
    assert carrier["safety"]["basic_alerts"] == [
        {
            "basic": "Vehicle Maintenance",
            "measure": 14.5,
            "inspections_with_violations": 4,
            "acute_critical": True,
        }
    ]

    # Severity order: OOS -> revocation -> authority inactive -> ins below min -> cancel -> mail -> BASIC.
    alerts = carrier["alerts"]
    idx = [
        next(i for i, a in enumerate(alerts) if needle in a)
        for needle in (
            "Active Out-of-Service",
            "revocation(s)",
            "Legacy common authority Inactive",
            "below required minimum",
            "Cancellation filed",
            "Undeliverable mail",
            "SMS BASIC alert: Vehicle Maintenance",
        )
    ]
    assert idx == sorted(idx)


def test_filings_dedupe_across_legacy_and_motus_and_partial_on_oos_429(tmp_path, monkeypatch):
    http = FakeFmcsaHttp(
        status_codes={OOS_DATASET_ID: 429},
        carriers=[_sample_carrier("7654321", legal_name="SAMPLEHAUL EXPRESS LLC", mc="1700002")],
        motus_carriers=[_sample_motus_carrier("7654321", mc="1700002")],
        filings=[
            _sample_filing(
                "7654321",
                mc="1700002",
                insurer="PROGRESSIVE COMMERCIAL",
                policy_no="9300-217157",
                effective_date="05/01/2026",
                cancl_effective_date="12/15/2026",
            )
        ],
        motus_filings=[
            # Duplicate of legacy filing (same normalized policy + insurer + effective date): dropped.
            _sample_motus_filing(
                "7654321",
                mc="1700002",
                insurer="Progressive Commercial Insurance Co.",
                policy_no="9300217157",
                effective_date="20260501",
                max_cov="1000000.00",
            ),
            # Distinct Motus-only filing: kept with source="motus" and full-dollar limit.
            _sample_motus_filing(
                "7654321",
                mc="1700002",
                insurer="GREAT WEST CASUALTY CO",
                policy_no="GW-777",
                effective_date="20260601",
                max_cov="750000.00",
            ),
        ],
    )
    _, _, ctx, _, executor = _make_world(tmp_path, monkeypatch, http)

    out = executor.execute(
        "fmcsa_carrier", {"dot_numbers": ["7654321"]}, context=ctx, allowed=ALL_TOOLS
    )
    assert out.status == "ok", out.envelope
    (carrier,) = out.envelope["data"]["carriers"]
    assert carrier["filings_total"] == 2
    assert [(f["source"], f["policy_number"]) for f in carrier["filings"]] == [
        ("motus", "GW-777"),
        ("legacy", "9300-217157"),
    ]
    assert carrier["filings"][0]["max_coverage_usd"] == 750_000
    assert carrier["filings"][0]["form_label"] == "BMC-91X (BI&PD Liability — Multiple Insurers)"
    # Legacy row preserved cancellation date during cross-source deduplication.
    assert carrier["filings"][1]["cancellation_filed"] is True
    assert out.envelope["data"]["data_as_of"]["oos"] is None
    assert any("out-of-service" in note.lower() for note in out.envelope["limitations"])


def test_filings_distinguish_forms_and_keep_later_legacy_cancellation(tmp_path, monkeypatch):
    http = FakeFmcsaHttp(
        carriers=[_sample_carrier()],
        filings=[
            _sample_filing(),
            _sample_filing(cancl_effective_date="12/15/2026"),
            _sample_filing(form_code="34"),
        ],
        motus_filings=[
            _sample_motus_filing(
                "1234567",
                mc="765432",
                insurer="Progressive Commercial Insurance Co.",
                policy_no="9300-217157",
                effective_date="20260501",
            )
        ],
    )
    _, _, ctx, _, executor = _make_world(tmp_path, monkeypatch, http)
    out = executor.execute(
        "fmcsa_carrier", {"dot_numbers": ["1234567"]}, context=ctx, allowed=ALL_TOOLS
    )
    assert out.status == "ok", out.envelope
    (carrier,) = out.envelope["data"]["carriers"]
    assert carrier["filings_total"] == 2
    assert {f["form_code"]: f["cancellation_effective_date"] for f in carrier["filings"]} == {
        "91X": "2026-12-15",
        "34": None,
    }
    assert any("Cancellation filed" in alert for alert in carrier["alerts"])


@pytest.mark.parametrize("cancel_first", [False, True])
def test_filing_without_policy_number_keeps_legacy_cancellation(cancel_first):
    from core.application.agent.features.fmcsa import _match_filings

    legacy = [
        _sample_filing(policy_no="NONE"),
        _sample_filing(policy_no="NONE", cancl_effective_date="12/15/2026"),
    ]
    if cancel_first:
        legacy.reverse()
    motus = _sample_motus_filing(
        "1234567",
        mc="765432",
        insurer="PROGRESSIVE COMMERCIAL",
        policy_no="NONE",
        effective_date="20260501",
    )
    (filing,) = _match_filings("1234567", set(), legacy, [motus])
    assert filing["source"] == "legacy"
    assert filing["cancellation_effective_date"] == "2026-12-15"


def test_byte_limit_trimming_trims_history_first_and_never_drops_alerts(tmp_path, monkeypatch):
    dots = [str(3000000 + i) for i in range(6)]
    http = FakeFmcsaHttp(
        carriers=[
            _sample_carrier(
                d, legal_name=f"LONG ALERT CARRIER ENTERPRISES {i} LLC", mc=str(700000 + i)
            )
            for i, d in enumerate(dots)
        ],
        filings=[
            _sample_filing(
                d,
                mc=str(700000 + i),
                insurer=f"VERY LONG COMMERCIAL INSURANCE COMPANY NUMBER {j}",
                policy_no=f"POL-{i}-{j:03d}-HISTORY-ITEM",
                effective_date=f"{(j % 12) + 1:02d}/01/2026",
            )
            for i, d in enumerate(dots)
            for j in range(18)
        ],
        revocations=[
            _sample_revocation(
                d,
                mc=str(700000 + i),
                order2_effective_date=f"{(j % 12) + 1:02d}/15/2025",
                order2_type_desc=f"INVOLUNTARY REVOCATION #{j}",
            )
            for i, d in enumerate(dots)
            for j in range(15)
        ],
        oos=[_sample_oos(d, oos_date="2026-04-01", status="ACTIVE") for d in dots],
        safety=[_sample_safety(d, veh_maint_ac="Y", veh_maint_measure="12.0") for d in dots],
    )
    _, _, ctx, _, executor = _make_world(tmp_path, monkeypatch, http)

    out = executor.execute("fmcsa_carrier", {"dot_numbers": dots}, context=ctx, allowed=ALL_TOOLS)
    assert out.status == "ok", out.envelope
    assert envelope_bytes_within_limit(out.envelope, 24_576)
    carriers = out.envelope["data"]["carriers"]
    assert len(carriers) == 6
    assert any(c.get("filings_omitted") or c.get("revocations_omitted") for c in carriers)
    # Alerts are NEVER dropped even when history lists are trimmed to fit the byte limit.
    for c in carriers:
        assert next(iter(c)) == "alerts"
        assert any("Active Out-of-Service" in a for a in c["alerts"])
        assert any("revocation(s)" in a for a in c["alerts"])
        assert any("SMS BASIC alert" in a for a in c["alerts"])


def test_fmcsa_carrier_preserves_census_before_oos_output_order(tmp_path, monkeypatch):
    """S3: carrier group order follows authority -> motus -> census -> oos -> revocations -> safety."""
    http = FakeFmcsaHttp(
        census=[_sample_census("1111111", legal_name="ALPHA CENSUS CARRIER LLC")],
        oos=[_sample_oos("2222222", oos_date="2026-04-01", status="ACTIVE")],
    )
    _, _, ctx, _, executor = _make_world(tmp_path, monkeypatch, http)

    out = executor.execute(
        "fmcsa_carrier",
        {"dot_numbers": ["1111111", "2222222"]},
        context=ctx,
        allowed=ALL_TOOLS,
    )
    assert out.status == "ok", out.envelope
    assert [c["dot_number"] for c in out.envelope["data"]["carriers"]] == ["1111111", "2222222"]


def test_fmcsa_different_insurer_flag_raised_when_filing_insurer_normalizes_empty(
    tmp_path, monkeypatch
):
    """S4: an insurer name that normalizes to empty ('INSURANCE COMPANY') still flags different_insurer_on_file."""
    http = FakeFmcsaHttp(
        carriers=[_sample_carrier("9300111", legal_name="Rebber United Group LLC", mc="445566")],
        filings=[
            _sample_filing(
                "9300111",
                mc="445566",
                insurer="INSURANCE COMPANY",
                policy_no="OTHER-999",
            )
        ],
    )
    engine, ids, ctx, _, executor = _make_world(tmp_path, monkeypatch, http)
    with get_session(engine) as session:
        pol = session.get(Policy, ids["auto"])
        pol.extraction_extras = json.dumps({"compliance": {"dot_number": "9300111"}})
        session.commit()

    out = executor.execute(
        "fmcsa_carrier", {"dot_numbers": ["9300111"]}, context=ctx, allowed=ALL_TOOLS
    )
    assert out.status == "ok", out.envelope
    carrier = out.envelope["data"]["carriers"][0]
    assert carrier["checks"]["different_insurer_on_file"] is True
    assert carrier["checks"]["other_insurers_on_file"] == ["INSURANCE COMPANY"]


def test_fmcsa_client_invalid_url_reports_did_not_answer_not_invalid_json():
    """N7: RequestException (including InvalidURL/InvalidHeader) is caught before ValueError."""
    import requests

    from integrations.fmcsa.client import FmcsaApiError, FmcsaClient

    class BadUrlHttp:
        def get(self, *args, **kwargs):
            raise requests.exceptions.InvalidURL("bad url")

    client = FmcsaClient(http_session=BadUrlHttp())
    with pytest.raises(FmcsaApiError) as exc:
        client.query("authority", ["1234567"], by="dot")
    assert "did not answer" in str(exc.value)
    assert "invalid JSON" not in str(exc.value)
