"""Top-level router for the versioned JSON API."""

from fastapi import APIRouter

from web.api.v1.audit import router as audit_router
from web.api.v1.coi import router as coi_router
from web.api.v1.dashboard import router as dashboard_router
from web.api.v1.database import router as database_router
from web.api.v1.process_policies import router as process_policies_router
from web.api.v1.session import router as session_router
from web.api.v1.shell import router as shell_router
from web.api.v1.telemetry import router as telemetry_router
from web.dto.errors import ErrorResponse

_ERROR_RESPONSES = {
    status_code: {"model": ErrorResponse}
    for status_code in (401, 403, 404, 409, 422, 429, 500, 503)
}

router = APIRouter(prefix="/api/v1", responses=_ERROR_RESPONSES)
router.include_router(audit_router)
router.include_router(coi_router)
router.include_router(dashboard_router)
router.include_router(database_router)
router.include_router(process_policies_router)
router.include_router(session_router)
router.include_router(shell_router)
router.include_router(telemetry_router)
