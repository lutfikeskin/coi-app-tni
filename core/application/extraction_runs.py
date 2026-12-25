"""Framework-neutral extraction run audit and telemetry helpers."""

from __future__ import annotations

import hashlib
from datetime import datetime

from sqlalchemy import func
from sqlalchemy.orm import Session

from core.application.audit_telemetry_support import record_audit, record_telemetry_with_log
from core.application.dto.common import PageResult
from core.application.dto.extraction_runs import ExtractionRunDetail, ExtractionRunSummary
from core.audit import AuditActor
from core.database import ApiUsage, AppEvent, AuditEvent, ExtractionRun
from policyextract._util.ids import new_correlation_id
from policyextract.contract import (
    EXTRACTION_CONTRACT_VERSION,
    EXTRACTION_MODEL,
    ROUTING_MODEL,
    extraction_contract_fingerprint,
)
from policyextract.pipeline.cache_version import CACHE_VERSION, product_module_identity


def _sha256_short(value: str | None) -> str:
    text = (value or "").strip()
    if not text:
        return "—"
    if len(text) <= 12:
        return text
    return f"{text[:12]}…"


def _summary_from_row(run: ExtractionRun) -> ExtractionRunSummary:
    return ExtractionRunSummary(
        id=int(run.id),
        status=str(run.status or ""),
        correlation_id=str(run.correlation_id or ""),
        document_sha256_short=_sha256_short(run.document_sha256),
        started_at=run.started_at,
        completed_at=run.completed_at,
        duration_ms=run.duration_ms,
        document_type=run.document_type,
        resolved_policy_type=run.resolved_policy_type,
        extraction_model=run.extraction_model,
        contract_version=run.contract_version,
        policy_id=run.policy_id,
        document_id=run.document_id,
        total_tokens=run.total_tokens,
        cost=float(run.cost) if run.cost is not None else None,
        error_class=run.error_class,
    )


def _detail_from_row(run: ExtractionRun) -> ExtractionRunDetail:
    steps = run.steps_json if isinstance(run.steps_json, list) else []
    flags = run.quality_flags_json
    if isinstance(flags, (list, dict)):
        flag_count = len(flags)
    else:
        flag_count = 0
    sha = str(run.document_sha256 or "")
    return ExtractionRunDetail(
        id=int(run.id),
        status=str(run.status or ""),
        correlation_id=str(run.correlation_id or ""),
        document_sha256=sha,
        document_sha256_short=_sha256_short(sha),
        started_at=run.started_at,
        completed_at=run.completed_at,
        duration_ms=run.duration_ms,
        requested_policy_type=run.requested_policy_type,
        resolved_policy_type=run.resolved_policy_type,
        document_type=run.document_type,
        extraction_goal=run.extraction_goal,
        routing_source=run.routing_source,
        source=run.source,
        contract_version=run.contract_version,
        routing_model=run.routing_model,
        extraction_model=run.extraction_model,
        config_fingerprint=run.config_fingerprint,
        input_tokens=run.input_tokens,
        cached_input_tokens=run.cached_input_tokens,
        output_tokens=run.output_tokens,
        total_tokens=run.total_tokens,
        cost=float(run.cost) if run.cost is not None else None,
        retry_count=int(run.retry_count or 0),
        error_class=run.error_class,
        policy_id=run.policy_id,
        document_id=run.document_id,
        step_count=len(steps),
        quality_flag_count=flag_count,
    )


class ExtractionRunService:
    """Application service for extraction lifecycle audit and telemetry."""

    def __init__(self, session: Session, actor: AuditActor | None = None):
        self.session = session
        self.actor = actor

    def list_runs(
        self,
        *,
        page: int = 1,
        page_size: int = 25,
        restrict_to_actor_id: int | None = None,
    ) -> PageResult[ExtractionRunSummary]:
        """Return recent extraction runs as detached summaries (newest first).

        ``restrict_to_actor_id`` limits the page to runs started by that user.
        Callers without ``Capability.TELEMETRY_READ`` must pass their own id;
        ``None`` returns every run and is reserved for telemetry readers.
        """
        if page < 1:
            raise ValueError("page must be at least 1")
        if page_size < 1 or page_size > 100:
            raise ValueError("page_size must be between 1 and 100")
        query = self.session.query(ExtractionRun)
        count_query = self.session.query(func.count(ExtractionRun.id))
        if restrict_to_actor_id is not None:
            actor_filter = ExtractionRun.actor_user_id == int(restrict_to_actor_id)
            query = query.filter(actor_filter)
            count_query = count_query.filter(actor_filter)
        total_items = int(count_query.scalar() or 0)
        rows = (
            query.order_by(ExtractionRun.started_at.desc(), ExtractionRun.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
            .all()
        )
        return PageResult(
            items=tuple(_summary_from_row(row) for row in rows),
            page=page,
            page_size=page_size,
            total_items=total_items,
        )

    def get_run(
        self,
        run_id: int,
        *,
        restrict_to_actor_id: int | None = None,
    ) -> ExtractionRunDetail | None:
        """Return one extraction run detail DTO, or None when missing.

        With ``restrict_to_actor_id`` a run started by anyone else (or by no
        recorded user) is reported as missing, not forbidden, so the response
        does not confirm that the run exists.
        """
        run = self.session.get(ExtractionRun, int(run_id))
        if run is None:
            return None
        if restrict_to_actor_id is not None and run.actor_user_id != int(restrict_to_actor_id):
            return None
        return _detail_from_row(run)

    def start_pipeline_run(
        self,
        *,
        correlation_id: str,
        document_sha256: str,
        requested_policy_type: str | None,
        actor_user_id: int | None = None,
        provider: str | None = None,
        cache_version: str | None = None,
        product_version: str | None = None,
    ) -> ExtractionRun:
        """Create a durable operational record before any provider call.

        The run is attributed to ``actor_user_id`` when given, otherwise to the
        service's audit actor; background work without either leaves it NULL.
        """
        if actor_user_id is None and self.actor is not None:
            actor_user_id = self.actor.user_id
        if product_version is None and requested_policy_type:
            identity = product_module_identity(requested_policy_type)
            product_version = identity["version"] if identity is not None else None
        initial_flags: dict[str, object] | None = None
        if provider is not None or cache_version is not None or product_version is not None:
            initial_flags = {
                "run_identity": {
                    "provider": provider,
                    "model_version": None,
                    "product_version": product_version,
                    "cache_version": cache_version or CACHE_VERSION,
                    "retry_count": 0,
                }
            }
        run = ExtractionRun(
            correlation_id=correlation_id,
            document_sha256=document_sha256,
            requested_policy_type=requested_policy_type,
            actor_user_id=int(actor_user_id) if actor_user_id is not None else None,
            status="started",
            contract_version=EXTRACTION_CONTRACT_VERSION,
            routing_model=ROUTING_MODEL,
            extraction_model=EXTRACTION_MODEL,
            config_fingerprint=extraction_contract_fingerprint(),
            steps_json=[],
            quality_flags_json=initial_flags,
        )
        self.session.add(run)
        self.session.commit()
        self.session.refresh(run)
        return run

    def record_pipeline_step(
        self,
        run_id: int,
        step_name: str,
        status: str,
        *,
        duration_ms: int | None = None,
        metadata: dict | None = None,
    ) -> None:
        """Append a bounded, non-sensitive pipeline step to a run."""
        run = self.session.get(ExtractionRun, run_id)
        if run is None:
            return
        steps = list(run.steps_json or [])[-19:]
        entry = {"name": step_name, "status": status}
        if duration_ms is not None:
            entry["duration_ms"] = int(duration_ms)
        if metadata:
            entry["metadata"] = {
                str(k): v
                for k, v in metadata.items()
                if k
                in {
                    "source",
                    "routing_source",
                    "model",
                    "model_version",
                    "finish_reason",
                    "block_reason",
                    "provider",
                    "cache_version",
                    "product_version",
                    "count",
                    "error_class",
                    "goal",
                    "target_count",
                    "call_count",
                    "corrected_count",
                    "latency_ms",
                    "retries",
                    "extraction_strategy",
                    "strategy_reason_code",
                    "file_valid",
                    "file_size_bytes",
                    "page_count",
                    "native_text_available",
                    "native_text_char_count",
                    "document_kind_hint",
                    "mapping_pass_enabled",
                    "mapping_pass_call_count",
                }
            }
        steps.append(entry)
        run.steps_json = steps
        self.session.commit()

    def finish_pipeline_run(
        self,
        run_id: int,
        outcome: str,
        usage_metadata: dict | None,
        *,
        result_summary: dict | None = None,
    ) -> None:
        run = self.session.get(ExtractionRun, run_id)
        if run is None:
            return
        usage = usage_metadata or {}
        run.status = outcome
        if outcome != "failed":
            run.error_class = None
        run.source = usage.get("source") or run.source
        run.duration_ms = usage.get("duration_ms")
        usage_totals = (
            self.session.query(
                func.coalesce(func.sum(ApiUsage.input_tokens), 0),
                func.coalesce(func.sum(ApiUsage.cached_input_tokens), 0),
                func.coalesce(func.sum(ApiUsage.output_tokens), 0),
                func.coalesce(
                    func.sum(
                        func.coalesce(
                            ApiUsage.total_tokens,
                            func.coalesce(ApiUsage.input_tokens, 0)
                            + func.coalesce(ApiUsage.output_tokens, 0),
                        )
                    ),
                    0,
                ),
                func.coalesce(func.sum(ApiUsage.cost), 0.0),
            )
            .filter(ApiUsage.correlation_id == run.correlation_id)
            .one()
        )
        # Legacy usage rows did not persist cache or total token counts.  The
        # result metadata remains a useful fallback for a run with no rows.
        fallback_output = int(usage.get("output_tokens") or 0) + int(
            usage.get("thoughts_tokens") or 0
        )
        run.input_tokens = int(usage_totals[0] or usage.get("prompt_tokens") or 0)
        run.cached_input_tokens = int(usage_totals[1] or usage.get("cached_content_tokens") or 0)
        run.output_tokens = int(usage_totals[2] or fallback_output)
        fallback_total = usage.get("total_tokens") or (
            int(usage.get("prompt_tokens") or 0) + fallback_output
        )
        run.total_tokens = int(usage_totals[3] or fallback_total)
        run.retry_count = int(usage.get("llm_retries") or 0)
        run.completed_at = datetime.utcnow()
        existing_flags = (
            dict(run.quality_flags_json) if isinstance(run.quality_flags_json, dict) else {}
        )
        prior_identity = (
            dict(existing_flags["run_identity"])
            if isinstance(existing_flags.get("run_identity"), dict)
            else {}
        )
        if result_summary:
            run.resolved_policy_type = result_summary.get("policy_type")
            run.document_type = result_summary.get("document_type")
            run.extraction_goal = result_summary.get("extraction_goal")
            run.routing_source = result_summary.get("routing_source")
            summary_flags = result_summary.get("quality_flags")
            if isinstance(summary_flags, dict):
                flags = dict(summary_flags)
            else:
                flags = existing_flags
        else:
            flags = existing_flags
        usage_identity = (
            usage.get("run_identity") if isinstance(usage.get("run_identity"), dict) else {}
        )
        summary_identity = (
            flags.get("run_identity") if isinstance(flags.get("run_identity"), dict) else {}
        )
        effective_policy_type = run.resolved_policy_type or run.requested_policy_type
        derived_module = (
            product_module_identity(effective_policy_type) if effective_policy_type else None
        )
        merged_identity = {
            "provider": (
                summary_identity.get("provider")
                or usage_identity.get("provider")
                or prior_identity.get("provider")
            ),
            "model_version": (
                summary_identity.get("model_version")
                or usage_identity.get("model_version")
                or usage.get("model_version")
                or prior_identity.get("model_version")
            ),
            "product_version": (
                summary_identity.get("product_version")
                or usage_identity.get("product_version")
                or prior_identity.get("product_version")
                or (derived_module["version"] if derived_module is not None else None)
            ),
            "cache_version": (
                summary_identity.get("cache_version")
                or usage_identity.get("cache_version")
                or prior_identity.get("cache_version")
                or CACHE_VERSION
            ),
            "retry_count": int(run.retry_count or 0),
        }
        flags["run_identity"] = merged_identity
        run.quality_flags_json = flags
        run.cost = float(usage_totals[4] or usage.get("cost") or 0.0)
        self.session.commit()

    def fail_pipeline_run(
        self,
        run_id: int,
        error_class: str,
        usage_metadata: dict | None = None,
    ) -> None:
        self.finish_pipeline_run(run_id, "failed", usage_metadata)
        run = self.session.get(ExtractionRun, run_id)
        if run is not None:
            run.error_class = error_class[:120]
            self.session.commit()

    def apply_run_entity_links(
        self,
        run_id: int | None,
        document_id: int | None,
        policy_id: int | None,
        *,
        commit: bool = True,
    ) -> bool:
        """Link a run once; refuse to silently reassign it to another entity.

        When ``commit`` is False, only the in-session ORM state is updated so a
        mid-transaction caller (document provenance) can keep one unit of work.
        """
        if not run_id:
            return False
        run = self.session.get(ExtractionRun, int(run_id))
        if run is None:
            return False
        if policy_id is not None and run.policy_id not in (None, policy_id):
            raise ValueError("Extraction run is already linked to a different policy.")
        if document_id is not None and run.document_id not in (None, document_id):
            raise ValueError("Extraction run is already linked to a different document.")
        changed = False
        if policy_id is not None and run.policy_id != policy_id:
            run.policy_id = policy_id
            changed = True
        if document_id is not None and run.document_id != document_id:
            run.document_id = document_id
            changed = True
        if not changed:
            return False
        if commit:
            self.session.commit()
        return True

    def link_saved_entities(
        self,
        run_id: int | None,
        document_id: int | None,
        policy_id: int | None,
    ) -> bool:
        """Link a run and commit (noop / standalone callers)."""
        return self.apply_run_entity_links(
            run_id,
            document_id,
            policy_id,
            commit=True,
        )

    def record_noop_match(
        self,
        run_id: int | None,
        *,
        policy_id: int,
        document_id: int | None = None,
        commit: bool = True,
    ) -> bool:
        """Link an exact no-op run and optionally commit standalone callers."""
        if not run_id:
            return False
        run = self.session.get(ExtractionRun, int(run_id))
        if run is None:
            return False
        correlation_id = run.correlation_id
        linked = self.apply_run_entity_links(
            run.id,
            document_id,
            policy_id,
            commit=False,
        )

        audit_exists = (
            self.session.query(AuditEvent.id)
            .filter(
                AuditEvent.action == "extraction.noop_matched",
                AuditEvent.correlation_id == correlation_id,
                AuditEvent.object_type == "policy",
                AuditEvent.object_id == str(policy_id),
            )
            .first()
            is not None
        )
        if not audit_exists:
            record_audit(
                self.session,
                "extraction.noop_matched",
                category="extraction",
                outcome="success",
                actor=self.actor,
                correlation_id=correlation_id,
                object_type="policy",
                object_id=policy_id,
                metadata={"source": "exact_policy_match"},
                commit=False,
            )

        telemetry_exists = (
            self.session.query(AppEvent.id)
            .filter(
                AppEvent.event_name == "extraction_noop_matched",
                AppEvent.correlation_id == correlation_id,
                AppEvent.object_type == "policy",
                AppEvent.object_id == str(policy_id),
            )
            .first()
            is not None
        )
        if not telemetry_exists:
            record_telemetry_with_log(
                self.session,
                "extraction_noop_matched",
                category="extraction",
                status="success",
                correlation_id=correlation_id,
                object_type="policy",
                object_id=str(policy_id),
                metadata={"source": "exact_policy_match"},
                commit=False,
            )
        changed = linked or not audit_exists or not telemetry_exists
        if commit:
            self.session.commit()
        return changed

    @staticmethod
    def new_correlation_id(prefix: str) -> str:
        return new_correlation_id(prefix)

    @staticmethod
    def _document_hash(content: bytes) -> str:
        return hashlib.sha256(content).hexdigest()[:16]

    def record_audit(
        self,
        action: str,
        outcome: str,
        *,
        correlation_id: str,
        content: bytes,
        metadata: dict | None = None,
    ) -> None:
        document_hash = self._document_hash(content)
        record_audit(
            self.session,
            action,
            category="extraction",
            outcome=outcome,
            actor=self.actor,
            correlation_id=correlation_id,
            object_type="document",
            object_id=document_hash,
            metadata={"document_hash": document_hash, **(metadata or {})},
        )

    def record_started(
        self,
        *,
        correlation_id: str,
        content: bytes,
        metadata: dict | None = None,
    ) -> None:
        self.record_audit(
            "extraction.started",
            "started",
            correlation_id=correlation_id,
            content=content,
            metadata=metadata,
        )

    def record_completed(
        self,
        *,
        correlation_id: str,
        content: bytes,
        source: str = "",
        cache_hit: bool = False,
        metadata: dict | None = None,
    ) -> None:
        self.record_audit(
            "extraction.cache_hit" if cache_hit else "extraction.completed",
            "success",
            correlation_id=correlation_id,
            content=content,
            metadata={"source": source, "cache_hit": cache_hit, **(metadata or {})},
        )

    def record_failed(
        self,
        *,
        correlation_id: str,
        content: bytes,
        error_class: str = "",
        metadata: dict | None = None,
    ) -> None:
        self.record_audit(
            "extraction.failed",
            "failure",
            correlation_id=correlation_id,
            content=content,
            metadata={"error_class": error_class, **(metadata or {})},
        )

    def record_batch_event(
        self,
        event_name: str,
        *,
        correlation_id: str,
        status: str,
        duration_ms: int | None = None,
        count_value: int | None = None,
        metadata: dict | None = None,
        category: str = "batch",
    ) -> None:
        record_telemetry_with_log(
            self.session,
            event_name,
            category=category,
            status=status,
            correlation_id=correlation_id,
            duration_ms=duration_ms,
            count_value=count_value,
            metadata=metadata or {},
        )

    def record_batch_started(
        self,
        *,
        correlation_id: str,
        metadata: dict | None = None,
    ) -> None:
        self.record_batch_event(
            "extraction_batch_started",
            correlation_id=correlation_id,
            status="started",
            metadata=metadata,
        )

    def record_batch_summary(
        self,
        *,
        correlation_id: str,
        duration_ms: int,
        count_value: int,
        metadata: dict | None = None,
    ) -> None:
        self.record_batch_event(
            "extraction_batch_summary",
            correlation_id=correlation_id,
            status="success",
            duration_ms=duration_ms,
            count_value=count_value,
            metadata=metadata,
        )
