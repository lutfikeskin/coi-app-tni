"""Top-level router for the versioned JSON API."""

from fastapi import APIRouter

from web.dto.errors import ErrorResponse
from web.api.v1.session import router as session_router

_ERROR_RESPONSES = {
    status_code: {"model": ErrorResponse}
    for status_code in (401, 403, 404, 409, 422, 429, 500, 503)
}

router = APIRouter(prefix="/api/v1", responses=_ERROR_RESPONSES)
router.include_router(session_router)
