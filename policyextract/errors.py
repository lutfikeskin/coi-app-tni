"""Exceptions the library raises.

The classes define no ``__init__`` and no ``code`` or ``status_code`` attribute. Run
records store ``type(exc).__name__`` and ``error_summary`` appends a numeric ``code``
or ``status_code`` when one exists, so adding either would change what hosts record.
A host may subclass these to add its own fields; the application's
``UnsupportedMediaError`` does, so ``except policyextract.errors.UnsupportedMediaError``
also catches the application's errors.
"""

from __future__ import annotations

__all__ = [
    "ExtractionError",
    "InvalidRequestError",
    "PageLimitExceeded",
    "ProviderBudgetExceeded",
    "ProviderError",
    "UnsafePdfError",
    "UnsupportedMediaError",
]


class ExtractionError(Exception):
    """Base class of every library exception."""


class InvalidRequestError(ExtractionError, ValueError):
    """The caller named a product or document type the library does not know.

    Also a ``ValueError``, so code that catches bad arguments the usual way catches it.
    """


class UnsupportedMediaError(ExtractionError):
    """The input is not a document the library accepts (not a PDF, encrypted, unreadable)."""


class PageLimitExceeded(UnsupportedMediaError):
    """The PDF has more pages than the configured maximum."""


class UnsafePdfError(UnsupportedMediaError):
    """The PDF ran past the sandbox deadline or limits, or crashed its reader."""


class ProviderError(ExtractionError):
    """The AI provider failed or refused the request."""


class ProviderBudgetExceeded(ProviderError):
    """The usage meter refused the call because the budget is spent; nothing was sent."""
