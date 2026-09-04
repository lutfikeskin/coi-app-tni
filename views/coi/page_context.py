# Streamlit UI (pre-HTMX-migration) — new UI work goes in web/presenters +
# web/templates; do not extend this module.

"""Create COI page context — bundles runtime services for one page render."""

from __future__ import annotations

from dataclasses import dataclass

from core.application.coi_delivery import COIDeliveryService
from core.application.coi_workflow import COIWorkflowService
from core.application.policy_query import PolicyQueryService
from core.audit import AuditActor
from core.platform.runtime import AppRuntime
from views.coi.gmail_draft_ui import CreateCOIServices, create_coi_services_from_streamlit


@dataclass(frozen=True)
class CreateCOPageContext:
    runtime: AppRuntime
    services: CreateCOIServices
    coi_workflow: COIWorkflowService
    policy_queries: PolicyQueryService
    delivery: COIDeliveryService

    def fresh_delivery(self, session) -> COIDeliveryService:
        return self.runtime.coi_delivery(session, actor=self.services.actor)

    def fresh_coi_workflow(self, session) -> COIWorkflowService:
        return self.runtime.coi_workflow(session, actor=self.services.actor)


def build_create_coi_context(
    app_runtime: AppRuntime,
    session,
    *,
    actor: AuditActor | None,
) -> CreateCOPageContext:
    return CreateCOPageContext(
        runtime=app_runtime,
        services=create_coi_services_from_streamlit(app_runtime),
        coi_workflow=app_runtime.coi_workflow(session, actor=actor),
        policy_queries=app_runtime.policy_queries(session),
        delivery=app_runtime.coi_delivery(session, actor=actor),
    )
