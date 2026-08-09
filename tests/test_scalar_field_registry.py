"""Contract tests for the ordered scalar-field registry refactor."""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

import core.extraction_service as extraction_service_module
from core.application import scalar_field_registry as registry
from core.application.candidate_persistence import (
    CANDIDATE_PERSISTENCE_SPECS,
    CARRIER_NAME_SPEC,
    EFFECTIVE_DATE_SPEC,
    EXPIRATION_DATE_SPEC,
    FORM_NUMBER_SPEC,
    INSURED_NAME_SPEC,
    NAIC_NUMBER_SPEC,
    POLICY_NUMBER_SPEC,
    UNDERWRITER_NAME_SPEC,
    VIN_SPEC,
)
from core.application.carrier_name_shadow import observe_carrier_name_shadow
from core.application.effective_date_shadow import observe_effective_date_shadow
from core.application.expiration_date_shadow import observe_expiration_date_shadow
from core.application.extraction_plan_shadow import (
    REGISTERED_DETERMINISTIC_EXTRACTOR_IDS,
)
from core.application.form_number_shadow import observe_form_number_shadow
from core.application.insured_name_shadow import observe_insured_name_shadow
from core.application.naic_number_shadow import observe_naic_number_shadow
from core.application.policy_number_shadow import observe_policy_number_shadow
from core.application.underwriter_name_shadow import observe_underwriter_name_shadow
from core.application.vin_shadow import observe_vin_shadow
from core.extraction_service import ExtractionService


EXPECTED_FIELDS = (
    "policy.policy_number",
    "policy.effective_date",
    "policy.expiration_date",
    "policy.insured_name",
    "policy.carrier_name",
    "policy.underwriter_name",
    "policy.naic_number",
    "endorsement.endorsement_form_number",
    "vehicles[].vin",
)
EXPECTED_SPECS = (
    POLICY_NUMBER_SPEC,
    EFFECTIVE_DATE_SPEC,
    EXPIRATION_DATE_SPEC,
    INSURED_NAME_SPEC,
    CARRIER_NAME_SPEC,
    UNDERWRITER_NAME_SPEC,
    NAIC_NUMBER_SPEC,
    FORM_NUMBER_SPEC,
    VIN_SPEC,
)
EXPECTED_OBSERVERS = (
    observe_policy_number_shadow,
    observe_effective_date_shadow,
    observe_expiration_date_shadow,
    observe_insured_name_shadow,
    observe_carrier_name_shadow,
    observe_underwriter_name_shadow,
    observe_naic_number_shadow,
    observe_form_number_shadow,
    observe_vin_shadow,
)


def test_registry_is_frozen_typed_ordered_and_bound_to_existing_behaviors():
    assert isinstance(registry.SCALAR_FIELD_REGISTRY, tuple)
    assert all(
        isinstance(item, registry.ScalarFieldRegistration)
        for item in registry.SCALAR_FIELD_REGISTRY
    )
    assert tuple(item.field_path for item in registry.SCALAR_FIELD_REGISTRY) == EXPECTED_FIELDS
    assert tuple(item.persistence_spec for item in registry.SCALAR_FIELD_REGISTRY) == EXPECTED_SPECS
    assert all(
        actual is expected
        for actual, expected in zip(
            registry.SCALAR_FIELD_DEFAULT_SHADOW_OBSERVERS,
            EXPECTED_OBSERVERS,
            strict=True,
        )
    )
    with pytest.raises(FrozenInstanceError):
        registry.SCALAR_FIELD_REGISTRY[0].persistence_spec = EFFECTIVE_DATE_SPEC


def test_registry_validator_rejects_duplicate_missing_and_reordered_definitions():
    registrations = registry.SCALAR_FIELD_REGISTRY
    with pytest.raises(ValueError, match="duplicate"):
        registry._validate_scalar_field_registry(registrations[:-1] + (registrations[0],))
    with pytest.raises(ValueError, match="missing"):
        registry._validate_scalar_field_registry(registrations[:-1])
    with pytest.raises(ValueError, match="reordered"):
        registry._validate_scalar_field_registry(
            (registrations[1], registrations[0], *registrations[2:])
        )


def test_compatibility_and_consumer_projections_match_registry_exactly():
    assert CANDIDATE_PERSISTENCE_SPECS == registry.SCALAR_FIELD_PERSISTENCE_SPECS
    assert all(
        compatibility is projected
        for compatibility, projected in zip(
            CANDIDATE_PERSISTENCE_SPECS,
            registry.SCALAR_FIELD_PERSISTENCE_SPECS,
            strict=True,
        )
    )
    assert REGISTERED_DETERMINISTIC_EXTRACTOR_IDS == registry.SCALAR_FIELD_EXTRACTOR_IDS


def test_named_runner_injections_execute_in_registry_order_and_contain_failure(monkeypatch):
    baseline = ({"policy_number": "BASELINE"}, "classification", None)
    monkeypatch.setattr(extraction_service_module, "process_pdf", lambda *args, **kwargs: baseline)
    calls: list[str] = []

    def runner(field_path: str, *, fail: bool = False):
        def observe(*args, **kwargs):
            calls.append(field_path)
            assert kwargs["compare"] is True
            assert kwargs["process"] is not None
            if fail:
                raise RuntimeError("contained")
        return observe

    injected = [runner(path, fail=path == EXPECTED_FIELDS[1]) for path in EXPECTED_FIELDS]
    service = ExtractionService(
        object(),
        candidate_generation_mode="shadow",
        shadow_field_comparison_mode="shadow",
        policy_number_shadow_runner=injected[0],
        effective_date_shadow_runner=injected[1],
        expiration_date_shadow_runner=injected[2],
        insured_name_shadow_runner=injected[3],
        carrier_name_shadow_runner=injected[4],
        underwriter_name_shadow_runner=injected[5],
        naic_number_shadow_runner=injected[6],
        form_number_shadow_runner=injected[7],
        vin_shadow_runner=injected[8],
    )

    assert service.process_pdf(b"pdf", "key") is baseline
    assert calls == list(EXPECTED_FIELDS)


def test_disabled_registry_consumers_leave_baseline_tuple_unchanged(monkeypatch):
    baseline = ({"policy_number": "BASELINE"}, "classification", None)
    monkeypatch.setattr(extraction_service_module, "process_pdf", lambda *args, **kwargs: baseline)

    def unexpected(*args, **kwargs):
        raise AssertionError("disabled observer ran")

    service = ExtractionService(
        object(),
        policy_number_shadow_runner=unexpected,
        effective_date_shadow_runner=unexpected,
        expiration_date_shadow_runner=unexpected,
        insured_name_shadow_runner=unexpected,
        carrier_name_shadow_runner=unexpected,
        underwriter_name_shadow_runner=unexpected,
        naic_number_shadow_runner=unexpected,
        form_number_shadow_runner=unexpected,
        vin_shadow_runner=unexpected,
    )
    assert service.process_pdf(b"pdf", "key") is baseline
