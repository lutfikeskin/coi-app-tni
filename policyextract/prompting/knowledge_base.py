import json
from importlib.resources import files

from policyextract._logging import logger

DEFAULT_HINTS = {
    "GEICO": [
        "Effective dates for GEICO are often found on the top right corner of the 'Declarations' page.",
        "Drivers are often listed on a separate page titled 'Driver Information' or 'Operator Schedule'.",
    ],
    "PROGRESSIVE": [
        "Vehicle VINs are often listed in a horizontal table on the first page.",
        "Policy number usually starts with 0 or 1 and is 8-10 digits.",
    ],
    "LIBERTY MUTUAL": [
        "Differentiate between 'Policy Mailing Date' and 'Policy Effective Date'.",
        "Coverages are often split across 'Auto' and 'General Liability' sections clearly.",
    ],
}


class CarrierKnowledgeBase:
    """Static, versioned carrier prompt hints only.

    Reviewer correction deltas live in document provenance and are reported by
    ``ExtractionQualityService``.  Model confidence must never create prompt
    feedback or a runtime ``carrier_profiles.json`` file.

    With no ``kb_path`` the hints come from the packaged
    ``policyextract/resources/carrier_hints.json``, the file the contract
    fingerprint digests. An explicit ``kb_path`` is read as given. Either way the
    knowledge base only reads: it creates no directory and writes no file.
    """

    def __init__(self, kb_path=None):
        self.kb_path = kb_path
        self.hints = self._load_hints()

    def _load_hints(self) -> dict[str, list[str]]:
        try:
            if self.kb_path is None:
                resource = files("policyextract.resources").joinpath("carrier_hints.json")
                with resource.open("r", encoding="utf-8") as f:
                    return json.load(f)
            with open(self.kb_path, "r") as f:
                return json.load(f)
        except Exception as e:
            logger.error(f"Failed to load Knowledge Base: {e}")
            return DEFAULT_HINTS

    def get_hints(self, carrier_name: str) -> str:
        """
        Returns a formatted string of hints for the prompt, or empty string.
        """
        if not carrier_name:
            return ""

        normalized_target = carrier_name.lower()

        found_hints = []
        for name, hints in self.hints.items():
            if name.lower() in normalized_target or normalized_target in name.lower():
                found_hints.extend(hints)

        if not found_hints:
            return ""

        return (
            "\nCARRIER KNOWLEDGE BASE HINTS:\n" + "\n".join([f"- {h}" for h in found_hints]) + "\n"
        )

    def get_hints_capped(self, carrier_name: str, max_bullets: int = 2) -> str:
        """
        Same as get_hints but limits bullets for one-shot prompt token budget.
        Returns empty string if no carrier match or no hints.
        """
        full = self.get_hints(carrier_name)
        if not full.strip():
            return ""
        bullets: list[str] = []
        for line in full.splitlines():
            line = line.strip()
            if line.startswith("- "):
                bullets.append(line)
            if len(bullets) >= max_bullets:
                break
        if not bullets:
            return ""
        return "\nCARRIER HINTS (document-specific):\n" + "\n".join(bullets) + "\n"
