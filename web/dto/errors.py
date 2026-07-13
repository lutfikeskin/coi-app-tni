"""Safe HTTP error response models."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class FieldErrorResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: str
    message: str
    code: str


class ErrorResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str
    error_code: str
    correlation_id: str
    field_errors: tuple[FieldErrorResponse, ...] = ()
