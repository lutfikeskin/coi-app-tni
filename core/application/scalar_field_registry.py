"""Provider-neutral ordered registry for the existing scalar-field shadows.

The registry combines existing persistence specifications and shadow observers;
it does not redefine extraction or persistence behavior.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from core.application.candidate_persistence import (
    CARRIER_NAME_SPEC,
    EFFECTIVE_DATE_SPEC,
    EXPIRATION_DATE_SPEC,
    FORM_NUMBER_SPEC,
    INSURED_NAME_SPEC,
    NAIC_NUMBER_SPEC,
    POLICY_NUMBER_SPEC,
    UNDERWRITER_NAME_SPEC,
    VIN_SPEC,
    FieldExtractorSpec,
)
from core.application.carrier_name_shadow import observe_carrier_name_shadow
from core.application.effective_date_shadow import observe_effective_date_shadow
from core.application.expiration_date_shadow import observe_expiration_date_shadow
from core.application.form_number_shadow import observe_form_number_shadow
from core.application.insured_name_shadow import observe_insured_name_shadow
from core.application.naic_number_shadow import observe_naic_number_shadow
from core.application.policy_number_shadow import observe_policy_number_shadow
from core.application.underwriter_name_shadow import observe_underwriter_name_shadow
from core.application.vin_shadow import observe_vin_shadow


ShadowObserver = Callable[..., object]


@dataclass(frozen=True)
class ScalarFieldRegistration:
    """Existing behavior bindings for one scalar field."""

    persistence_spec: FieldExtractorSpec
    default_shadow_observer: ShadowObserver

    @property
    def field_path(self) -> str:
        return self.persistence_spec.field_name

    @property
    def extractor_id(self) -> str:
        return self.persistence_spec.extractor_name


_EXPECTED_FIELD_PATHS: tuple[str, ...] = (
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


def _validate_scalar_field_registry(
    registrations: Sequence[ScalarFieldRegistration],
) -> None:
    """Reject incomplete, duplicate, or reordered registry definitions."""

    actual = tuple(registration.field_path for registration in registrations)
    if len(set(actual)) != len(actual):
        raise ValueError("scalar field registry contains duplicate field paths")
    if set(actual) != set(_EXPECTED_FIELD_PATHS):
        raise ValueError("scalar field registry is missing or has unexpected field paths")
    if actual != _EXPECTED_FIELD_PATHS:
        raise ValueError("scalar field registry field paths are reordered")


SCALAR_FIELD_REGISTRY: tuple[ScalarFieldRegistration, ...] = (
    ScalarFieldRegistration(POLICY_NUMBER_SPEC, observe_policy_number_shadow),
    ScalarFieldRegistration(EFFECTIVE_DATE_SPEC, observe_effective_date_shadow),
    ScalarFieldRegistration(EXPIRATION_DATE_SPEC, observe_expiration_date_shadow),
    ScalarFieldRegistration(INSURED_NAME_SPEC, observe_insured_name_shadow),
    ScalarFieldRegistration(CARRIER_NAME_SPEC, observe_carrier_name_shadow),
    ScalarFieldRegistration(UNDERWRITER_NAME_SPEC, observe_underwriter_name_shadow),
    ScalarFieldRegistration(NAIC_NUMBER_SPEC, observe_naic_number_shadow),
    ScalarFieldRegistration(FORM_NUMBER_SPEC, observe_form_number_shadow),
    ScalarFieldRegistration(VIN_SPEC, observe_vin_shadow),
)
_validate_scalar_field_registry(SCALAR_FIELD_REGISTRY)

SCALAR_FIELD_PERSISTENCE_SPECS: tuple[FieldExtractorSpec, ...] = tuple(
    registration.persistence_spec for registration in SCALAR_FIELD_REGISTRY
)
SCALAR_FIELD_EXTRACTOR_IDS: tuple[str, ...] = tuple(
    registration.extractor_id for registration in SCALAR_FIELD_REGISTRY
)
SCALAR_FIELD_DEFAULT_SHADOW_OBSERVERS: tuple[ShadowObserver, ...] = tuple(
    registration.default_shadow_observer for registration in SCALAR_FIELD_REGISTRY
)
