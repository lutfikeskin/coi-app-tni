from types import SimpleNamespace

import pytest

from policyextract._util.vehicle import normalize_vin, parse_gvw_pounds, parse_vehicle_year
from utils import vehicle_utils
from utils.vehicle_display import normalize_vehicle_record

VALID_VIN = "1HGCM82633A004352"


@pytest.fixture(autouse=True)
def clear_vin_cache():
    vehicle_utils.clear_vin_decode_cache()
    yield
    vehicle_utils.clear_vin_decode_cache()


def test_normalize_vin_accepts_lowercase_valid_vin():
    assert normalize_vin(VALID_VIN.lower()) == VALID_VIN


@pytest.mark.parametrize(
    "vin",
    [
        None,
        "",
        "null",
        "N/A",
        "1HGCM82633A00435",
        "1HGCM82633A0043521",
        "1HGCM82633I004352",
        "1HGCM82633O004352",
        "1HGCM82633Q004352",
    ],
)
def test_normalize_vin_rejects_invalid_values(vin):
    assert normalize_vin(vin) is None


def test_decode_vin_nhtsa_does_not_call_api_for_invalid_vin(monkeypatch):
    def fail_get(*args, **kwargs):
        raise AssertionError("NHTSA should not be called for invalid VINs")

    monkeypatch.setattr(vehicle_utils.requests, "get", fail_get)

    assert vehicle_utils.decode_vin_nhtsa("VIN123") is None


def test_decode_vin_nhtsa_uses_normalized_vin_and_parses_values(monkeypatch):
    calls = []

    class FakeResponse:
        status_code = 200

        def json(self):
            return {
                "Results": [
                    {"Variable": "Make", "Value": "Honda"},
                    {"Variable": "Model", "Value": "Accord"},
                    {"Variable": "Empty", "Value": ""},
                    {"Variable": None, "Value": "ignored"},
                ]
            }

    def fake_get(url, timeout):
        calls.append((url, timeout))
        return FakeResponse()

    monkeypatch.setattr(vehicle_utils.requests, "get", fake_get)

    assert vehicle_utils.decode_vin_nhtsa(VALID_VIN.lower()) == {
        "Make": "Honda",
        "Model": "Accord",
    }
    assert calls == [
        (
            f"https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVin/{VALID_VIN}?format=json",
            3,
        )
    ]


def test_decode_vin_nhtsa_uses_cache_for_repeated_valid_vin(monkeypatch):
    calls = []

    class FakeResponse:
        status_code = 200

        def json(self):
            return {"Results": [{"Variable": "Make", "Value": "Honda"}]}

    def fake_get(url, timeout):
        calls.append(url)
        return FakeResponse()

    monkeypatch.setattr(vehicle_utils.requests, "get", fake_get)

    assert vehicle_utils.decode_vin_nhtsa(VALID_VIN) == {"Make": "Honda"}
    assert vehicle_utils.decode_vin_nhtsa(VALID_VIN.lower()) == {"Make": "Honda"}
    assert len(calls) == 1


@pytest.mark.parametrize(
    "response",
    [
        SimpleNamespace(status_code=500, json=dict),
        SimpleNamespace(status_code=200, json=lambda: {"Results": []}),
    ],
)
def test_decode_vin_nhtsa_returns_none_for_empty_or_failed_responses(monkeypatch, response):
    monkeypatch.setattr(vehicle_utils.requests, "get", lambda url, timeout: response)

    assert vehicle_utils.decode_vin_nhtsa(VALID_VIN) is None


def test_decode_vin_nhtsa_returns_none_for_network_or_json_errors(monkeypatch):
    monkeypatch.setattr(
        vehicle_utils.requests,
        "get",
        lambda url, timeout: (_ for _ in ()).throw(RuntimeError("offline")),
    )
    assert vehicle_utils.decode_vin_nhtsa(VALID_VIN) is None

    vehicle_utils.clear_vin_decode_cache()

    class BadJsonResponse:
        status_code = 200

        def json(self):
            raise ValueError("bad json")

    monkeypatch.setattr(
        vehicle_utils.requests,
        "get",
        lambda url, timeout: BadJsonResponse(),
    )
    assert vehicle_utils.decode_vin_nhtsa(VALID_VIN) is None


def test_refine_vehicle_type_uses_nhtsa_backfill_and_gvwr(monkeypatch):
    monkeypatch.setattr(
        vehicle_utils,
        "decode_vin_nhtsa",
        lambda vin: {
            "Make": "Freightliner",
            "Model": "M2 106",
            "Body Class": "Truck - Cab Chassis",
            "Gross Vehicle Weight Rating From": "14,001 lb",
        },
    )

    refined = vehicle_utils.refine_vehicle_type(
        year=2021,
        make=None,
        model=None,
        vin=VALID_VIN.lower(),
    )

    assert refined["make"] == "FREIGHTLINER"
    assert refined["model"] == "M2 106"
    assert refined["vin"] == VALID_VIN
    assert refined["gvw"] == 14001
    assert refined["chassis"] == "Cab Chassis"
    assert refined["final_type"] == "Straight Truck"


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("14,001 lb", 14001),
        ("Class 2H: 9,001 - 10,000 lb (4,082 - 4,536 kg)", 9001),
        ("Class 6: 19,501 - 26,000 lb (8,845 - 11,794 kg)", 19501),
        ("290011000040824536", None),
        (None, None),
    ],
)
def test_parse_gvw_pounds_handles_nhtsa_ranges(raw, expected):
    assert parse_gvw_pounds(raw) == expected


@pytest.mark.parametrize(
    "raw,expected",
    [
        (2020, 2020),
        ("2021", 2021),
        (1899, None),
        (2031, None),
        ("290011000040824536", None),
        (None, None),
    ],
)
def test_parse_vehicle_year(raw, expected):
    assert parse_vehicle_year(raw) == expected


def test_sanitize_vehicle_editor_rows_clears_overflow_gvw():
    rows = vehicle_utils.sanitize_vehicle_editor_rows(
        [
            {
                "year": 2020,
                "make": "RAM",
                "model": "PROMASTER 3500",
                "vin": "3C6URVJG1LE140982",
                "gvw": 290011000040824536,
            }
        ]
    )
    assert rows[0]["gvw"] is None
    assert rows[0]["year"] == 2020


def test_refine_vehicle_type_parses_nhtsa_gvwr_range_without_concatenating_digits(monkeypatch):
    monkeypatch.setattr(
        vehicle_utils,
        "decode_vin_nhtsa",
        lambda vin: {
            "Make": "RAM",
            "Model": "ProMaster 3500",
            "Body Class": "Cargo Van",
            "Gross Vehicle Weight Rating From": "Class 2H: 9,001 - 10,000 lb (4,082 - 4,536 kg)",
        },
    )

    refined = vehicle_utils.refine_vehicle_type(
        year=2020,
        make="RAM",
        model="PROMASTER 3500",
        vin=VALID_VIN,
    )

    assert refined["gvw"] == 9001
    assert refined["final_type"] == "Cargo Van"


def test_refine_vehicle_type_skip_nhtsa_keeps_keyword_fallback(monkeypatch):
    monkeypatch.setattr(
        vehicle_utils,
        "decode_vin_nhtsa",
        lambda vin: (_ for _ in ()).throw(AssertionError("decode should be skipped")),
    )

    refined = vehicle_utils.refine_vehicle_type(
        year=2022,
        make="Ford",
        model="Transit",
        vin=VALID_VIN,
        skip_nhtsa=True,
    )

    assert refined["make"] == "FORD"
    assert refined["model"] == "TRANSIT"
    assert refined["final_type"] == "Cargo Van"


def test_refine_vehicle_type_preserves_invalid_visible_vin_without_wmi(monkeypatch):
    monkeypatch.setattr(
        vehicle_utils,
        "decode_vin_nhtsa",
        lambda vin: (_ for _ in ()).throw(AssertionError("invalid VIN should not decode")),
    )

    refined = vehicle_utils.refine_vehicle_type(
        year=2020,
        make=None,
        model=None,
        vin="1hgcm82633i004352",
    )

    assert refined["vin"] == "1HGCM82633I004352"
    assert refined["make"] == ""


@pytest.mark.parametrize("vin", [None, "", "null", "N/A", "nan", "-"])
def test_refine_vehicle_type_returns_none_for_nullish_vins(vin):
    refined = vehicle_utils.refine_vehicle_type(
        year=2020,
        make=None,
        model=None,
        vin=vin,
        skip_nhtsa=True,
    )

    assert refined["vin"] is None


def test_normalize_vehicle_record_uses_refined_vin_contract(monkeypatch):
    monkeypatch.setattr(
        vehicle_utils,
        "decode_vin_nhtsa",
        lambda vin: (_ for _ in ()).throw(AssertionError("invalid VIN should not decode")),
    )

    refined = vehicle_utils.refine_vehicle_type(
        year=2020,
        make=None,
        model=None,
        vin="vin123",
    )
    normalized = normalize_vehicle_record(
        {"year": 2020, "make": None, "model": None, "vin": "vin123"}
    )

    assert refined["vin"] == "VIN123"
    assert normalized["vin"] == "VIN123"


def test_get_vehicle_model_for_display_leaves_decode_as_validity_gate(monkeypatch):
    monkeypatch.setattr(
        vehicle_utils.requests,
        "get",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("invalid VIN should not call NHTSA")
        ),
    )

    vehicle = SimpleNamespace(year=2020, make="Ford", model=None, vin="VIN123")

    assert vehicle_utils.get_vehicle_model_for_display(vehicle) == ""


def test_normalize_vehicle_record_persists_backfilled_make_model_and_vin(monkeypatch):
    monkeypatch.setattr(
        vehicle_utils,
        "decode_vin_nhtsa",
        lambda vin: {
            "Make": "Mercedes-Benz",
            "Model": "Sprinter",
            "Body Class": "Van",
        },
    )

    normalized = normalize_vehicle_record(
        {"year": 2020, "make": None, "model": None, "vin": "wd4pf0cd0kp000000"}
    )

    assert normalized["make"] == "MERCEDES-BENZ"
    assert normalized["model"] == "SPRINTER"
    assert normalized["vin"] == "WD4PF0CD0KP000000"
    assert normalized["type"] == "Cargo Van"
    assert normalized["vehicle_type"] == "Cargo Van"


def test_decode_vin_nhtsa_skips_network_when_disabled(monkeypatch):
    monkeypatch.setenv("VIN_DECODE_ENABLED", "false")
    monkeypatch.setattr(
        vehicle_utils.requests,
        "get",
        lambda url, timeout: (_ for _ in ()).throw(AssertionError("NHTSA must not be called")),
    )
    assert vehicle_utils.vin_decode_enabled() is False
    assert vehicle_utils.decode_vin_nhtsa(VALID_VIN) is None
    assert vehicle_utils.get_vehicle_model_for_display({"model": "", "vin": VALID_VIN}) == ""


@pytest.mark.parametrize("raw", ["true", "1", "yes", "", "TRUE"])
def test_vin_decode_enabled_defaults_to_on(monkeypatch, raw):
    monkeypatch.setenv("VIN_DECODE_ENABLED", raw)
    assert vehicle_utils.vin_decode_enabled() is True
    monkeypatch.delenv("VIN_DECODE_ENABLED")
    assert vehicle_utils.vin_decode_enabled() is True


def test_decode_vin_nhtsa_failure_log_omits_the_vin(monkeypatch, caplog):
    monkeypatch.setattr(
        vehicle_utils.requests,
        "get",
        lambda url, timeout: (_ for _ in ()).throw(RuntimeError(f"offline {VALID_VIN}")),
    )
    with caplog.at_level("DEBUG", logger=vehicle_utils.logger.name):
        assert vehicle_utils.decode_vin_nhtsa(VALID_VIN) is None
    assert VALID_VIN not in caplog.text
    assert "RuntimeError" in caplog.text


def test_vin_iso_3779_check_digit_and_synthetic_repeating_detection():
    from policyextract._util.vehicle import (
        inspect_vin_quality,
        is_synthetic_repeating_vin,
        is_valid_vin_check_digit,
        vin_check_digit,
    )

    # Real ISO 3779 check-digit examples: digit '3' and check digit 'X'.
    assert vin_check_digit(VALID_VIN) == "3"
    assert vin_check_digit(VALID_VIN.lower()) == "3"
    assert is_valid_vin_check_digit(VALID_VIN) is True
    assert is_synthetic_repeating_vin(VALID_VIN) is False

    x_check_vin = "1M8GDM9AXKP042788"
    assert vin_check_digit(x_check_vin) == "X"
    assert is_valid_vin_check_digit(x_check_vin) is True
    assert is_synthetic_repeating_vin(x_check_vin) is False

    # Mutated 9th digit fails check digit.
    assert is_valid_vin_check_digit("1HGCM82693A004352") is False
    assert is_valid_vin_check_digit("SHORTVIN") is False
    assert vin_check_digit("1HGCM82633I004352") is None

    # Synthetic repeating/placeholder VINs (note 11111111111111111 mathematically passes ISO 3779!).
    for synthetic in (
        "11111111111111111",
        "00000000000000000",
        "AAAAAAAAAAAAAAAAA",
        "1FT00000000000000",
        "12345678901234567",
    ):
        assert is_synthetic_repeating_vin(synthetic) is True, synthetic
    assert is_valid_vin_check_digit("11111111111111111") is True

    quality = inspect_vin_quality("11111111111111111")
    assert quality == {
        "valid_format": True,
        "check_digit_valid": True,
        "synthetic_repeating": True,
    }
    assert "11111111111111111" not in str(quality)
    assert inspect_vin_quality("BAD") == {
        "valid_format": False,
        "check_digit_valid": None,
        "synthetic_repeating": False,
    }
