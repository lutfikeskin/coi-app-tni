"""Old library path of the Personal Auto validator, kept as a re-export.

The validator moved to ``policyextract.products.personal_auto.validators`` in
Milestone 3d Phase 3. Since Milestone 4 the Personal Auto profile imports it from
there and no cache digest hashes this file; it stays for callers of the old path.
Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.products.personal_auto.validators import validate_personal_auto

__all__ = ["validate_personal_auto"]
