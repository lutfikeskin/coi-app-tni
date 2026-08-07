"""Shared extraction entry point for UI and integration callers."""

from typing import Callable, Optional

from core.application.document_core_shadow import (
    DocumentCoreShadowOutcome,
    observe_document_core_shadow,
)
from core.application.effective_date_shadow import (
    EffectiveDateShadowOutcome,
    observe_effective_date_shadow,
)
from core.application.expiration_date_shadow import (
    ExpirationDateShadowOutcome,
    observe_expiration_date_shadow,
)
from core.application.insured_name_shadow import (
    InsuredNameShadowOutcome,
    observe_insured_name_shadow,
)
from core.application.carrier_name_shadow import (
    CarrierNameShadowOutcome,
    observe_carrier_name_shadow,
)
from core.application.underwriter_name_shadow import (
    UnderwriterNameShadowOutcome,
    observe_underwriter_name_shadow,
)
from core.application.naic_number_shadow import (
    NaicNumberShadowOutcome,
    observe_naic_number_shadow,
)
from core.application.form_number_shadow import (
    FormNumberShadowOutcome,
    observe_form_number_shadow,
)
from core.application.vin_shadow import (
    VinShadowOutcome,
    observe_vin_shadow,
)
from core.application.policy_number_shadow import (
    PolicyNumberShadowOutcome,
    observe_policy_number_shadow,
)
from modules.extraction.pipeline import process_pdf


class ExtractionService:
    def __init__(
        self,
        session,
        *,
        document_core_mode: str = "disabled",
        candidate_generation_mode: str = "disabled",
        shadow_field_comparison_mode: str = "disabled",
        shadow_runner: Callable[[bytes], DocumentCoreShadowOutcome] = observe_document_core_shadow,
        policy_number_shadow_runner: Callable[
            ..., PolicyNumberShadowOutcome
        ] = observe_policy_number_shadow,
        effective_date_shadow_runner: Callable[
            ..., EffectiveDateShadowOutcome
        ] = observe_effective_date_shadow,
        expiration_date_shadow_runner: Callable[
            ..., ExpirationDateShadowOutcome
        ] = observe_expiration_date_shadow,
        insured_name_shadow_runner: Callable[
            ..., InsuredNameShadowOutcome
        ] = observe_insured_name_shadow,
        carrier_name_shadow_runner: Callable[
            ..., CarrierNameShadowOutcome
        ] = observe_carrier_name_shadow,
        underwriter_name_shadow_runner: Callable[
            ..., UnderwriterNameShadowOutcome
        ] = observe_underwriter_name_shadow,
        naic_number_shadow_runner: Callable[
            ..., NaicNumberShadowOutcome
        ] = observe_naic_number_shadow,
        form_number_shadow_runner: Callable[
            ..., FormNumberShadowOutcome
        ] = observe_form_number_shadow,
        vin_shadow_runner: Callable[..., VinShadowOutcome] = observe_vin_shadow,
    ):
        self.session = session
        self.document_core_mode = document_core_mode
        self.candidate_generation_mode = candidate_generation_mode
        self.shadow_field_comparison_mode = shadow_field_comparison_mode
        self._shadow_runner = shadow_runner
        self._policy_number_shadow_runner = policy_number_shadow_runner
        self._effective_date_shadow_runner = effective_date_shadow_runner
        self._expiration_date_shadow_runner = expiration_date_shadow_runner
        self._insured_name_shadow_runner = insured_name_shadow_runner
        self._carrier_name_shadow_runner = carrier_name_shadow_runner
        self._underwriter_name_shadow_runner = underwriter_name_shadow_runner
        self._naic_number_shadow_runner = naic_number_shadow_runner
        self._form_number_shadow_runner = form_number_shadow_runner
        self._vin_shadow_runner = vin_shadow_runner

    def process_pdf(
        self,
        file_bytes,
        api_key,
        status_callback=None,
        force_refresh: bool = False,
        user_policy_type: Optional[str] = None,
        correlation_id: Optional[str] = None,
    ):
        baseline_result = process_pdf(
            file_bytes,
            api_key,
            status_callback=status_callback,
            force_refresh=force_refresh,
            user_policy_type=user_policy_type,
            correlation_id=correlation_id,
            session=self.session,
        )
        if self.document_core_mode == "shadow" and _baseline_succeeded(baseline_result):
            try:
                self._shadow_runner(file_bytes)
            except Exception:
                # The production runner contains its own failures. This additional
                # boundary preserves the baseline tuple for any injected runner too.
                pass
        if self.candidate_generation_mode == "shadow" and _baseline_succeeded(
            baseline_result
        ):
            try:
                self._policy_number_shadow_runner(
                    file_bytes,
                    baseline_result[0],
                    compare=self.shadow_field_comparison_mode == "shadow",
                )
            except Exception:
                # Contained identically to the document-core shadow boundary above.
                pass
            try:
                self._effective_date_shadow_runner(
                    file_bytes,
                    baseline_result[0],
                    compare=self.shadow_field_comparison_mode == "shadow",
                )
            except Exception:
                # Independent containment: one field shadow must not suppress the others.
                pass
            try:
                self._expiration_date_shadow_runner(
                    file_bytes,
                    baseline_result[0],
                    compare=self.shadow_field_comparison_mode == "shadow",
                )
            except Exception:
                # Independent containment: one field shadow must not suppress the others.
                pass
            try:
                self._insured_name_shadow_runner(
                    file_bytes,
                    baseline_result[0],
                    compare=self.shadow_field_comparison_mode == "shadow",
                )
            except Exception:
                # Independent containment: one field shadow must not suppress the others.
                pass
            try:
                self._carrier_name_shadow_runner(
                    file_bytes,
                    baseline_result[0],
                    compare=self.shadow_field_comparison_mode == "shadow",
                )
            except Exception:
                # Independent containment: one field shadow must not suppress the others.
                pass
            try:
                self._underwriter_name_shadow_runner(
                    file_bytes,
                    baseline_result[0],
                    compare=self.shadow_field_comparison_mode == "shadow",
                )
            except Exception:
                # Independent containment: one field shadow must not suppress the others.
                pass
            try:
                self._naic_number_shadow_runner(
                    file_bytes,
                    baseline_result[0],
                    compare=self.shadow_field_comparison_mode == "shadow",
                )
            except Exception:
                # Independent containment: one field shadow must not suppress the others.
                pass
            try:
                self._form_number_shadow_runner(
                    file_bytes,
                    baseline_result[0],
                    compare=self.shadow_field_comparison_mode == "shadow",
                )
            except Exception:
                # Independent containment: one field shadow must not suppress the others.
                pass
            try:
                self._vin_shadow_runner(
                    file_bytes,
                    baseline_result[0],
                    compare=self.shadow_field_comparison_mode == "shadow",
                )
            except Exception:
                # Independent containment: one field shadow must not suppress the others.
                pass
        return baseline_result


def _baseline_succeeded(result: object) -> bool:
    """Only a normal three-tuple with no error can trigger post-baseline shadowing."""

    return isinstance(result, tuple) and len(result) == 3 and result[2] is None
