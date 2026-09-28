from types import SimpleNamespace

from core.application.coi_workflow import _format_vehicle_for_description
from core.coi_payload import format_coi_vehicle_label
from utils import vehicle_utils


def test_coi_vehicle_label_includes_stored_model():
    vehicle = SimpleNamespace(year=2019, make="FORD", model="TRANSIT", vin="VIN123")

    assert format_coi_vehicle_label(vehicle) == "2019 FORD Transit VIN123"


def test_coi_vehicle_label_decodes_missing_model(monkeypatch):
    vehicle = SimpleNamespace(year=2020, make="MERCEDES-BENZ", model=None, vin="WD4PF0CD0KP000000")

    monkeypatch.setattr(vehicle_utils, "decode_vin_nhtsa", lambda vin: {"Model": "SPRINTER"})

    assert format_coi_vehicle_label(vehicle) == "2020 MERCEDES-BENZ Sprinter WD4PF0CD0KP000000"


def test_lienholder_vehicle_description_includes_decoded_model(monkeypatch):
    vehicle = SimpleNamespace(year=2020, make="MERCEDES-BENZ", model="", vin="WD4PF0CD0KP000000")

    monkeypatch.setattr(vehicle_utils, "decode_vin_nhtsa", lambda vin: {"Model": "SPRINTER"})

    assert (
        _format_vehicle_for_description(vehicle)
        == "2020 MERCEDES-BENZ Sprinter (VIN: WD4PF0CD0KP000000)"
    )


def test_coi_vehicle_label_does_not_decode_invalid_vin(monkeypatch):
    vehicle = SimpleNamespace(year=2020, make="MERCEDES-BENZ", model=None, vin="VIN123")

    monkeypatch.setattr(
        vehicle_utils.requests,
        "get",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("invalid VIN should not call NHTSA")
        ),
    )

    assert format_coi_vehicle_label(vehicle) == "2020 MERCEDES-BENZ VIN123"


def test_format_coi_vehicle_option_label_streamlit_parity():
    from core.application.coi_query import (
        format_coi_vehicle_option_label,
        list_coi_vehicle_options,
    )

    vehicle = SimpleNamespace(id=7, year=2024, make="Volvo", model="VNL", vin="1" * 17)
    label = format_coi_vehicle_option_label(vehicle)
    assert label.startswith("2024 Volvo")
    assert label.endswith(f" - {'1' * 17}")
    assert "VNL" in label.upper() or "Vnl" in label

    policy = SimpleNamespace(vehicles=[vehicle])
    options = list_coi_vehicle_options(policy, selected_ids=(7,))
    assert len(options) == 1
    assert options[0].id == 7
    assert options[0].selected is True
    assert options[0].label == label


def test_coi_vehicle_label_skips_decode_when_vin_decode_disabled(monkeypatch):
    vehicle = SimpleNamespace(year=2020, make="MERCEDES-BENZ", model=None, vin="WD4PF0CD0KP000000")
    monkeypatch.setenv("VIN_DECODE_ENABLED", "false")
    monkeypatch.setattr(
        vehicle_utils.requests,
        "get",
        lambda url, timeout: (_ for _ in ()).throw(AssertionError("NHTSA must not be called")),
    )

    assert format_coi_vehicle_label(vehicle) == "2020 MERCEDES-BENZ WD4PF0CD0KP000000"
