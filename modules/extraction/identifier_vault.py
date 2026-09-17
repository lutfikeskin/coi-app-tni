"""Per-run identifier vault and provider guard.

The vault maps stable tokens (``POL-01K``) to original identifier values for
one extraction run, tokenizes outbound prompts, and restores tokens in
responses.  It lives only in process memory for the duration of the run.
Nothing in this module logs or persists identifier values.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import replace

from .identifier_detection import (
    EIN_FORMATTED_RE,
    EMAIL_RE,
    KIND_DOB,
    KIND_EIN,
    KIND_EMAIL,
    KIND_ID,
    KIND_PHONE,
    KIND_POL,
    KIND_SSN,
    KIND_VIN,
    KIND_DL,
    KINDS,
    PHONE_VALUE_RE,
    SSN_FORMATTED_RE,
    VIN_RE,
    compact,
    value_pattern,
    vin_check_digit_valid,
)
from .provider import StructuredGenerationRequest, StructuredGenerationResult

_TOKEN_CHECK_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ"
_TOKEN_BODY = r"(SSN|VIN|DL|POL|EIN|DOB|PHONE|EMAIL|ID)\s*-?\s*(\d{1,3})\s*([A-HJ-NP-Z])"
TOKEN_RE = re.compile(rf"(?<![A-Za-z0-9]){_TOKEN_BODY}(?![A-Za-z0-9])", re.IGNORECASE)
QUOTED_TOKEN_RE = re.compile(rf'"\s*{_TOKEN_BODY}\s*"', re.IGNORECASE)

PROTECTED_TOKEN_NOTICE = (
    "\n\n--- PROTECTED IDENTIFIERS ---\n"
    "Regulated identifiers in this document were replaced before you received it "
    "with protected tokens such as POL-01K (policy numbers), VIN-02R (vehicle "
    "identification numbers), DL-03A (driver license numbers), SSN-04C (social "
    "security numbers), EIN-06U (tax ID numbers), DOB-07B (dates of birth), "
    "PHONE-08J (phone numbers), EMAIL-09R (email addresses) and ID-05H (other "
    "identifiers). Treat each token as the literal value printed at that "
    "position: copy it exactly, character for character, into the corresponding "
    "field (policy_number, vin, vehicle_vin, license_number, "
    "parent_policy_number, phone, document_value). Never reconstruct, reformat, "
    "guess, or omit a token, and never produce a real-looking identifier in "
    "place of one.\n"
)

_KIND_LABELS = {
    KIND_POL: "policy number",
    KIND_VIN: "VIN",
    KIND_DL: "driver license number",
    KIND_SSN: "SSN",
    KIND_EIN: "tax ID number",
    KIND_DOB: "date of birth",
    KIND_PHONE: "phone number",
    KIND_EMAIL: "email address",
    KIND_ID: "other identifier",
}

# Patterns applied to prompts so that values the document pass did not see are
# still tokenized before anything reaches the provider.
_FRESH_VALUE_PATTERNS = (
    (KIND_SSN, SSN_FORMATTED_RE),
    (KIND_VIN, VIN_RE),
    (KIND_EIN, EIN_FORMATTED_RE),
    (KIND_EMAIL, EMAIL_RE),
    (KIND_PHONE, PHONE_VALUE_RE),
)

# High-precision identifier shapes scanned for in restored responses: a hit
# that is not a vault value means the response returned an identifier that was
# never protected.
_UNVAULTED_CHECKS = (
    (KIND_SSN, SSN_FORMATTED_RE, None),
    (KIND_EIN, EIN_FORMATTED_RE, None),
    (KIND_VIN, VIN_RE, vin_check_digit_valid),
    (KIND_EMAIL, EMAIL_RE, None),
)


def _token_check(number: int) -> str:
    return _TOKEN_CHECK_ALPHABET[(7 * number) % len(_TOKEN_CHECK_ALPHABET)]


def _format_token(kind: str, number: int) -> str:
    return f"{kind}-{number:02d}{_token_check(number)}"


class IdentifierVault:
    """In-memory, per-run mapping between protected tokens and original values."""

    def __init__(self) -> None:
        self._value_by_token: dict[str, str] = {}
        self._token_by_compact: dict[str, str] = {}
        self._kind_by_token: dict[str, str] = {}
        self._source_by_token: dict[str, str] = {}
        self._counters: dict[str, int] = {kind: 0 for kind in KINDS}
        self._patterns: dict[str, tuple[str, re.Pattern[str]]] = {}
        self._combined: re.Pattern[str] | None = None
        self._combined_dirty = False
        self.unresolved_tokens = 0
        self.prompt_detections = 0
        self.unvaulted_values = 0
        self.unvaulted_kinds: Counter = Counter()

    def token_for(self, kind: str, value: str, source: str = "native") -> str:
        key = compact(value)
        token = self._token_by_compact.get(key)
        if token is None:
            self._counters[kind] += 1
            token = _format_token(kind, self._counters[kind])
            self._token_by_compact[key] = token
            self._value_by_token[token] = value.strip()
            self._kind_by_token[token] = kind
            self._source_by_token[token] = source
            pattern = value_pattern(value)
            if pattern is not None:
                self._patterns[key] = (kind, pattern)
                self._combined_dirty = True
        elif source != "ocr" and self._source_by_token.get(token) == "ocr":
            # A value first seen by OCR and later confirmed by the text layer
            # upgrades to the native source.
            self._source_by_token[token] = source
        return token

    @property
    def token_count(self) -> int:
        return len(self._value_by_token)

    def kind_counts(self) -> dict[str, int]:
        return {kind: self._counters[kind] for kind in KINDS}

    @property
    def ocr_token_count(self) -> int:
        return sum(1 for source in self._source_by_token.values() if source == "ocr")

    def kind_for_value(self, text: str) -> str:
        """Kind of the vault value matching ``text``, or ``ID`` when unknown."""
        token = self._token_by_compact.get(compact(text))
        return self._kind_by_token.get(token, KIND_ID) if token else KIND_ID

    def combined_pattern(self) -> re.Pattern[str] | None:
        """One alternation matching any vaulted value in any spelling.

        Longest compact key first so a value containing another's digits wins
        the wider span.  Rebuilt lazily whenever a token is added.
        """
        if self._combined_dirty:
            parts = [
                self._patterns[key][1].pattern
                for key in sorted(self._patterns, key=lambda item: -len(item))
            ]
            self._combined = (
                re.compile("|".join(f"(?i:{part})" for part in parts)) if parts else None
            )
            self._combined_dirty = False
        return self._combined

    def _resolve(self, kind: str, number: str, check: str) -> str | None:
        token = _format_token(kind.upper(), int(number))
        if not token.endswith(check.upper()):
            return None
        return self._value_by_token.get(token)

    def protect_text(self, text: str) -> str:
        """Replace known values (any spelling) and fresh pattern hits with tokens."""
        if not text:
            return text
        combined = self.combined_pattern()
        if combined is not None:
            text = combined.sub(
                lambda match: self._token_by_compact.get(compact(match.group(0)), match.group(0)),
                text,
            )
        for kind, pattern in _FRESH_VALUE_PATTERNS:

            def _fresh(match: re.Match[str], kind: str = kind) -> str:
                self.prompt_detections += 1
                return self.token_for(kind, match.group(0), source="prompt")

            text = pattern.sub(_fresh, text)
        return text

    def restore_text(self, text: str) -> str:
        """Restore tokens in a JSON response; unresolvable tokens become null/empty."""
        if not text:
            return text
        if self.token_count:
            # Without issued tokens the model never saw the notice, so any
            # token-shaped string is document text and must stay untouched.

            def _quoted(match: re.Match[str]) -> str:
                value = self._resolve(match.group(1), match.group(2), match.group(3))
                if value is None:
                    self.unresolved_tokens += 1
                    return "null"
                return json.dumps(value, ensure_ascii=True)

            def _bare(match: re.Match[str]) -> str:
                value = self._resolve(match.group(1), match.group(2), match.group(3))
                if value is None:
                    self.unresolved_tokens += 1
                    return ""
                return json.dumps(value, ensure_ascii=True)[1:-1]

            text = QUOTED_TOKEN_RE.sub(_quoted, text)
            text = TOKEN_RE.sub(_bare, text)
        self._count_unvaulted(text)
        return text

    def _count_unvaulted(self, text: str) -> None:
        """Count identifier-shaped values in a response that are not vault values."""
        for kind, pattern, verify in _UNVAULTED_CHECKS:
            for match in pattern.finditer(text):
                if verify is not None and not verify(match.group(0)):
                    continue
                if compact(match.group(0)) not in self._token_by_compact:
                    self.unvaulted_values += 1
                    self.unvaulted_kinds[kind] += 1


class ProtectedProvider:
    """Per-run provider wrapper: tokenizes outbound prompts, restores responses."""

    def __init__(self, provider, vault: IdentifierVault):
        self._provider = provider
        self._vault = vault

    def generate_structured(self, request: StructuredGenerationRequest) -> StructuredGenerationResult:
        prompt = self._vault.protect_text(request.prompt)
        if self._vault.token_count:
            prompt = prompt + PROTECTED_TOKEN_NOTICE
        result = self._provider.generate_structured(replace(request, prompt=prompt))
        return replace(result, text=self._vault.restore_text(result.text))

    def __getattr__(self, name: str):
        return getattr(self._provider, name)


__all__ = [
    "IdentifierVault",
    "PROTECTED_TOKEN_NOTICE",
    "ProtectedProvider",
    "QUOTED_TOKEN_RE",
    "TOKEN_RE",
]
