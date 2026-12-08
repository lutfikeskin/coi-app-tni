"""Safe framework-neutral errors raised by application use cases."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from policyextract import errors as library_errors


@dataclass(frozen=True)
class FieldError:
    field: str
    message: str
    code: str = "invalid"


class ApplicationError(Exception):
    """Base error containing only client-safe application information."""

    default_error_code = "application.error"

    def __init__(
        self,
        detail: str,
        *,
        error_code: str | None = None,
        field_errors: Iterable[FieldError] = (),
    ) -> None:
        super().__init__(detail)
        self.detail = detail
        self.error_code = error_code or self.default_error_code
        self.field_errors = tuple(field_errors)


class ApplicationValidationError(ApplicationError):
    default_error_code = "validation.failed"


class UnauthorizedError(ApplicationError):
    default_error_code = "auth.unauthorized"


class ForbiddenError(ApplicationError):
    default_error_code = "auth.forbidden"


class ReauthenticationRequiredError(ForbiddenError):
    """The session is valid but its sign-in is too old for this action."""

    default_error_code = "auth.reauthentication_required"


class ResourceNotFoundError(ApplicationError):
    default_error_code = "resource.not_found"


class ConflictError(ApplicationError):
    default_error_code = "resource.conflict"


class StaleVersionError(ConflictError):
    default_error_code = "resource.stale_version"


class IdempotencyConflictError(ConflictError):
    default_error_code = "idempotency.conflict"


class CanonicalNoOpError(ApplicationError):
    default_error_code = "policy_revision.canonical_noop"


class PayloadTooLargeError(ApplicationError):
    default_error_code = "payload.too_large"


class TooManyRequestsError(ApplicationError):
    """The caller has too much work outstanding; retry after some of it finishes."""

    default_error_code = "rate_limit.exceeded"


class UnsupportedMediaError(ApplicationError, library_errors.UnsupportedMediaError):
    """Also the library's ``UnsupportedMediaError``, so library ``except`` clauses catch it.

    ``ApplicationError`` comes first in the bases, so its ``__init__``, ``detail`` and
    ``error_code`` apply unchanged.
    """

    default_error_code = "upload.unsupported_media"


class ProviderUnavailableError(ApplicationError):
    default_error_code = "provider.unavailable"


class OperationNotCancellableError(ConflictError):
    default_error_code = "operation.not_cancellable"


class OperationNotRetryableError(ConflictError):
    default_error_code = "operation.not_retryable"
