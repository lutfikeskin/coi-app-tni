"""Neutralize spreadsheet formula injection in exported cell values.

Spreadsheet applications treat a cell whose text starts with ``=``, ``+``,
``-`` or ``@`` as a formula, and a leading tab, carriage return or newline can
smuggle such a prefix past naive checks. Every CSV/XLSX sink that serializes
operator-, CRM- or provider-controlled strings must pass its values through
``neutralize_spreadsheet_cell`` (or ``spreadsheet_safe_row`` for dict rows) so
the text is stored as data, not executed when the export is opened.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

_FORMULA_LEADERS = frozenset("=+-@")
_CONTROL_LEADERS = ("\t", "\r", "\n")


def neutralize_spreadsheet_cell(value: Any) -> Any:
    """Prefix a string with an apostrophe when a spreadsheet would treat it as a formula."""
    if not isinstance(value, str) or not value:
        return value
    if value.startswith(_CONTROL_LEADERS):
        return f"'{value}"
    stripped = value.lstrip()
    if stripped and stripped[0] in _FORMULA_LEADERS:
        return f"'{value}"
    return value


def spreadsheet_safe_row(row: Mapping[str, Any]) -> dict[str, Any]:
    """Return a copy of ``row`` with every value neutralized for spreadsheet output."""
    return {key: neutralize_spreadsheet_cell(value) for key, value in row.items()}
