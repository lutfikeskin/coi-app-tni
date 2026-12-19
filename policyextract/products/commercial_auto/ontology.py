"""Commercial Auto coverage-family constraint.

The Commercial Auto manifest is the authority for which coverage families
Commercial Auto may emit. ``COMMERCIAL_AUTO_CONSTRAINT`` is the
``POLICY_TYPE_CONSTRAINTS['commercial_auto']`` entry the shared view generates
from that manifest, the same object, not a copy. The product module reads the
shared view; the shared ontology never imports this module.
"""

from policyextract.ontology.registry import POLICY_TYPE_CONSTRAINTS

from .manifest import PRODUCT_ID

COMMERCIAL_AUTO_CONSTRAINT = POLICY_TYPE_CONSTRAINTS[PRODUCT_ID]

COMMERCIAL_AUTO_ALLOWED_FAMILIES = COMMERCIAL_AUTO_CONSTRAINT["allowed_families"]
