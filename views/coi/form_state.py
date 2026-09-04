# Streamlit UI (pre-HTMX-migration) — new UI work goes in web/presenters +
# web/templates; do not extend this module.

"""COI form state dataclasses and shared form constants."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

COI_TYPE_OPTIONS = ("Additional Insured", "Certificate Holder", "Lienholder")
LIENHOLDER_HOLDER_PLACEHOLDER = "[Certificate Holder Name]"


@dataclass
class HolderFormState:
    coi_type: str
    selected_vehicle_objs: list[Any]
    h_name: str = ""
    h_addr: str = ""
    h_city: str = ""
    h_state: str = ""
    h_zip: str = ""
    h_email: str = ""
    h_desc: str = ""
    h_desc_font_size: int = 8
    selected_companies: list[str] | None = None


@dataclass
class InsuredFormState:
    i_name: str
    i_addr: str
    i_city: str
    i_state: str
    i_zip: str
    i_naic: str
    i_insurer_name: str


@dataclass
class CoverageFormState:
    ui_has_gl: bool
    gl_limits_choice: str
    gl_custom_values: dict[str, str]
    ui_has_auto: bool
    auto_limit: str
    ui_has_cargo: bool
    cargo_limit: str
    cargo_deductible: str
    ui_has_reefer: bool
    reefer_limit: str
    reefer_deductible: str
    comp_deductible: str
    coll_deductible: str
