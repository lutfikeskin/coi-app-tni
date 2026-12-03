"""Old library path of the Personal Auto validator, kept as a re-export.

The validator moved to ``policyextract.products.personal_auto.validators`` in
Milestone 3d Phase 3. The Personal Auto profile still imports it from here, and the
product digest hashes this file (the profile's ``external_hash_files``).
"""

from policyextract.products.personal_auto.validators import validate_personal_auto

__all__ = ["validate_personal_auto"]
