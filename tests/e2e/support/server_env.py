"""Allowlisted environment for the spawned E2E web server.

The browser suite starts a real uvicorn process. Building its environment
from a copy of ``os.environ`` would hand the server whatever S3, Redis,
provider, or CRM configuration the developer shell or CI runner happens to
carry, and the artifact/job factories prefer those settings over the local
test directories. Only process-level plumbing crosses over; every service
setting must be passed explicitly as an override.
"""

from __future__ import annotations

import os

ALLOWED_KEYS = frozenset(
    {
        "PATH",
        "SYSTEMROOT",
        "SYSTEMDRIVE",
        "COMSPEC",
        "TEMP",
        "TMP",
        "HOME",
        "USERPROFILE",
        "LOCALAPPDATA",
        "APPDATA",
        "PYTHONPATH",
        "PYTHONIOENCODING",
        "VIRTUAL_ENV",
    }
)
ALLOWED_PREFIXES = ("PLAYWRIGHT_",)

# Never inherited: these select external services or carry credentials. The
# allowlist above already excludes them; this list documents the intent and
# protects against a future allowlist entry that overlaps.
NEVER_INHERITED_PREFIXES = (
    "DATABASE_URL",
    "REDIS_URL",
    "WEB_S3_",
    "GEMINI_API_KEY",
    "BITRIX_",
    "GOOGLE_",
    "GMAIL_",
    "TELEMETRY_",
)


def _inherited(key: str) -> bool:
    upper = key.upper()
    if upper.startswith(NEVER_INHERITED_PREFIXES):
        return False
    return upper in ALLOWED_KEYS or upper.startswith(ALLOWED_PREFIXES)


def server_env(**overrides: object) -> dict[str, str]:
    """Return the subprocess environment: allowlisted inheritance plus overrides."""
    env = {key: value for key, value in os.environ.items() if _inherited(key)}
    env.update({key: str(value) for key, value in overrides.items()})
    return env
