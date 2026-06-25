from types import SimpleNamespace

import pytest

import utils.vehicle_utils as vehicle_utils
from utils.vehicle_display import normalize_vehicle_record


VALID_VIN = "1HGCM82633A004352"


@pytest.fixture(autouse=True)
def clear_vin_cache():
    vehicle_utils.clear_vin_decode_cache()
    yield
    vehicle_utils.clear_vin_decode_cache()


def test_normalize_vin_accepts_lowercase_valid_vin():
    assert vehicle_utils.normalize_vin(VALID_VIN.lower()) == VALID_VIN
    assert vehicle_utils.is_valid_vin(VALID_VIN.lower())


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
    assert vehicle_utils.normalize_vin(vin) is None
    assert not vehicle_utils.is_valid_vin(vin)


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


@pytest.mark.parametrize(
    "response",
    [
        SimpleNamespace(status_code=500, json=lambda: {}),
        SimpleNamespace(status_code=200, json=lambda: {"Results": []}),
    ],
)
def test_decode_vin_nhtsa_returns_none_for_empty_or_failed_responses(
    monkeypatch, response
):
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
