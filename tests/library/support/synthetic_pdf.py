"""Compatibility re-export; the implementation lives in `policyextract.testing`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.testing.synthetic_pdf import build_text_pdf

__all__ = ["build_text_pdf"]
