"""Text helpers for the application.

parse_currency lives in policyextract._util.text.
"""

__all__ = ["normalize_string"]


def normalize_string(val):
    """
    Normalizes a string for comparison:
    - None/Empty -> None
    - Strips whitespace
    - Lowercases
    - 'None' string -> None
    """
    if val is None:
        return None

    if isinstance(val, bool):
        return val

    if isinstance(val, (int, float)):
        return val

    s = str(val).strip()
    if not s or s.lower() == "none":
        return None

    return s.lower()
