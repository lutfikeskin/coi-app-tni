"""Read-only policy and customer query service."""

from __future__ import annotations

import calendar
import re
from collections.abc import Iterator
from datetime import date, timedelta

from google import genai
from google.genai import types
from sqlalchemy import func, or_, text
from sqlalchemy.orm import Session, selectinload

from core.application.policy_factory import normalize_policy_data
from core.collection_compare import policy_collection_payload
from core.application.policy_normalization import SQL_SCHEMA_CONTEXT
from core.application.policy_service_support import (
    RELATIONSHIP_CANDIDATE_LIMIT,
    RELATIONSHIP_SCORE_THRESHOLD,
    score_policy_relationship,
)
from core.application.usage_service import UsageService
from core.audit import AuditActor
from core.database import (
    Account,
    AdditionalInterest,
    Customer,
    CustomerEntity,
    Party,
    PartyAlias,
    Policy,
    PolicyRelationship,
    Vehicle,
)
from core.duplicate_detection import DuplicateDetectionService
from core.history_service import HistoryService
from utils.naic_utils import normalize_policy_naic_fields


class PolicyQueryService:
    """Read-only policy and customer queries for UI/API callers."""

    def __init__(self, session: Session, actor: AuditActor | None = None):
        self.session = session
        self.actor = actor

    def get_dashboard_metrics(self):
        total_policies = self.session.query(Policy).count()
        total_vehicles = self.session.query(Vehicle).count()

        all_premiums = self.session.query(Policy.premium).all()
        total_premium = 0.0
        for (p_str,) in all_premiums:
            if p_str:
                try:
                    clean_val = re.sub(r"[^\d.]", "", p_str)
                    if clean_val:
                        total_premium += float(clean_val)
                except ValueError:
                    pass

        return total_policies, total_vehicles, total_premium

    def get_recent_policies(self, limit=10):
        return (
            self.session.query(Policy)
            .order_by(Policy.updated_at.desc(), Policy.id.desc())
            .limit(limit)
            .all()
        )

    @staticmethod
    def _literal_policy_search_pattern(term: str) -> str:
        escaped = str(term).strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        return f"%{escaped}%"

    def _policy_search_query(self, term: str | None = None):
        q = self.session.query(Policy)
        if term and str(term).strip():
            pattern = self._literal_policy_search_pattern(term)
            q = q.filter(
                or_(
                    Policy.policy_number.ilike(pattern, escape="\\"),
                    Policy.insured_name.ilike(pattern, escape="\\"),
                    Policy.vehicles.any(Vehicle.vin.ilike(pattern, escape="\\")),
                    Policy.additional_interests.any(
                        or_(
                            AdditionalInterest.name.ilike(pattern, escape="\\"),
                            AdditionalInterest.interest_type.ilike(pattern, escape="\\"),
                        )
                    ),
                )
            )
        return q

    def search_policies(
        self,
        term: str | None = None,
        *,
        limit: int = 100,
        offset: int = 0,
        eager: bool = False,
    ):
        q = self._policy_search_query(term)
        if eager:
            q = q.options(
                selectinload(Policy.vehicles),
                selectinload(Policy.drivers),
                selectinload(Policy.coverages),
                selectinload(Policy.additional_interests),
            )
        return (
            q.order_by(Policy.updated_at.desc(), Policy.id.desc())
            .offset(offset)
            .limit(limit)
            .all()
        )

    def iter_policy_search_pages(
        self,
        term: str | None,
        *,
        page_size: int,
    ) -> Iterator[list[Policy]]:
        total = self.count_policies(term)
        if total <= 0 or page_size <= 0:
            return
        for offset in range(0, total, page_size):
            page = self.search_policies(
                term,
                limit=page_size,
                offset=offset,
                eager=True,
            )
            if not page:
                break
            yield page

    def count_policies(self, term: str | None = None) -> int:
        return self._policy_search_query(term).count()

    def _customer_query(self, term: str | None = None, *, orphan_filter: str = "active"):
        q = self.session.query(Customer)
        if term and str(term).strip():
            t = f"%{str(term).strip()}%"
            q = q.filter(
                or_(
                    Customer.full_name.ilike(t),
                    Customer.entities.any(CustomerEntity.entity_name.ilike(t)),
                    Customer.account.has(Account.display_name.ilike(t)),
                    Customer.party.has(
                        or_(
                            Party.legal_name.ilike(t),
                            Party.display_name.ilike(t),
                            Party.aliases.any(PartyAlias.alias_text.ilike(t)),
                        )
                    ),
                )
            )
        if orphan_filter == "active":
            q = q.filter(Customer.policies.any())
        elif orphan_filter == "orphans":
            q = q.filter(~Customer.policies.any())
        return q

    def search_customers(
        self,
        term: str | None = None,
        *,
        orphan_filter: str = "active",
        limit: int = 25,
        offset: int = 0,
        eager: bool = False,
    ):
        q = self._customer_query(term, orphan_filter=orphan_filter)
        if eager:
            q = q.options(
                selectinload(Customer.policies),
                selectinload(Customer.entities),
                selectinload(Customer.account),
                selectinload(Customer.party).selectinload(Party.aliases),
            )
        return (
            q.order_by(Customer.full_name)
            .offset(offset)
            .limit(limit)
            .all()
        )

    def iter_customer_pages(
        self,
        term: str | None,
        *,
        orphan_filter: str = "all",
        page_size: int,
    ) -> Iterator[list[Customer]]:
        total = self.count_customers(term, orphan_filter=orphan_filter)
        if total <= 0 or page_size <= 0:
            return
        for offset in range(0, total, page_size):
            page = self.search_customers(
                term,
                orphan_filter=orphan_filter,
                limit=page_size,
                offset=offset,
                eager=True,
            )
            if not page:
                break
            yield page

    def count_customers(self, term: str | None = None, *, orphan_filter: str = "active") -> int:
        return self._customer_query(term, orphan_filter=orphan_filter).count()

    def get_all_policies(self):
        return self.search_policies(None, limit=10000, offset=0)

    def get_policy_by_number(self, policy_number):
        return DuplicateDetectionService(self.session).find_policy_by_normalized_number(policy_number)

    def get_policy_by_id(self, policy_id):
        return self.session.get(Policy, policy_id)

    def get_policy_for_edit(self, policy_id: int):
        return (
            self.session.query(Policy)
            .options(
                selectinload(Policy.vehicles),
                selectinload(Policy.drivers),
                selectinload(Policy.coverages),
                selectinload(Policy.additional_interests),
                selectinload(Policy.history),
            )
            .filter(Policy.id == policy_id)
            .one_or_none()
        )

    def get_policy(self, policy_id):
        """Alias for get_policy_by_id used by database views."""
        return self.get_policy_by_id(policy_id)

    def get_policy_relationships(self, policy_id: int):
        return (
            self.session.query(PolicyRelationship)
            .filter(
                or_(
                    PolicyRelationship.policy_id == policy_id,
                    PolicyRelationship.related_policy_id == policy_id,
                )
            )
            .all()
        )

    def get_expiring_policies(self, days=30):
        today = date.today()
        cutoff = today + timedelta(days=days)
        return (
            self.session.query(Policy)
            .filter(
                Policy.expiration_date != None,
                Policy.expiration_date >= today,
                Policy.expiration_date <= cutoff,
            )
            .order_by(Policy.expiration_date.asc())
            .all()
        )

    def check_duplicate(self, policy_number):
        if not policy_number:
            return None
        return self.get_policy_by_number(policy_number)

    def detect_duplicate_for_extraction(self, extraction_result: dict, include_policy: bool = False) -> dict:
        return DuplicateDetectionService(self.session).analyze_payload(extraction_result).to_dict(
            include_policy=include_policy
        )

    def preview_update_from_extraction(self, existing_policy: Policy, extraction_result: dict) -> dict:
        normalized = normalize_policy_data(extraction_result)
        normalize_policy_naic_fields(normalized["policy"], existing_policy)
        is_changed, changes, collection_changes = HistoryService(self.session).preview_changes(
            existing_policy,
            normalized,
        )
        return {
            "is_changed": is_changed,
            "changes": changes,
            "collection_changes": collection_changes,
            "current_payload": policy_collection_payload(existing_policy),
        }

    def get_carrier_distribution(self):
        results = (
            self.session.query(Policy.carrier_name, func.count(Policy.id))  # pylint: disable=not-callable
            .group_by(Policy.carrier_name)
            .all()
        )
        return {name or "Unknown": count for name, count in results}

    def get_expiration_timeline(self, months=6):
        today = date.today()
        cutoff = today + timedelta(days=months * 30)

        expiring = (
            self.session.query(Policy.expiration_date)
            .filter(
                Policy.expiration_date != None,
                Policy.expiration_date >= today,
                Policy.expiration_date <= cutoff,
            )
            .all()
        )

        monthly = {}
        for i in range(months):
            future = today + timedelta(days=i * 30)
            label = f"{calendar.month_abbr[future.month]} {future.year}"
            monthly[label] = 0

        for (exp_date,) in expiring:
            if exp_date:
                label = f"{calendar.month_abbr[exp_date.month]} {exp_date.year}"
                if label in monthly:
                    monthly[label] += 1

        return monthly

    def find_related_policies(self, extraction_result: dict) -> list:
        p = extraction_result.get("policy", {})
        insured_name = p.get("insured_name", "")
        new_policy_number = p.get("policy_number", "")
        if not insured_name:
            return []

        candidates = []
        direct = (
            self.session.query(Policy)
            .filter(
                Policy.insured_name.ilike(f"%{insured_name}%"),
                Policy.policy_number != new_policy_number,
            )
            .all()
        )
        candidates.extend(direct)

        entity_policies = (
            self.session.query(Policy)
            .join(Customer)
            .join(CustomerEntity)
            .filter(
                CustomerEntity.entity_name.ilike(f"%{insured_name}%"),
                Policy.policy_number != new_policy_number,
            )
            .all()
        )
        candidates.extend(entity_policies)

        seen_ids = set()
        unique = []
        for candidate in candidates:
            if candidate.id in seen_ids:
                continue
            seen_ids.add(candidate.id)
            unique.append(candidate)

        scored = []
        for candidate in unique:
            rel_score, rel_type = score_policy_relationship(candidate, extraction_result)
            if rel_score >= RELATIONSHIP_SCORE_THRESHOLD:
                scored.append(
                    {
                        "policy": {
                            "id": candidate.id,
                            "policy_number": candidate.policy_number,
                            "insured_name": candidate.insured_name,
                            "policy_type": candidate.policy_type,
                            "effective_date": str(candidate.effective_date) if candidate.effective_date else None,
                            "expiration_date": str(candidate.expiration_date) if candidate.expiration_date else None,
                            "policy_status": candidate.policy_status,
                            "carrier_name": candidate.carrier_name,
                            "underwriter_name": candidate.underwriter_name,
                        },
                        "score": round(rel_score, 2),
                        "relationship_type": rel_type,
                    }
                )

        return sorted(scored, key=lambda item: item["score"], reverse=True)[:RELATIONSHIP_CANDIDATE_LIMIT]

    def ask_your_data(self, user_query, api_key):
        if not api_key:
            return None, "API Key missing."

        client = genai.Client(api_key=api_key)

        try:
            response = client.models.generate_content(
                model="gemini-3.1-flash-lite",
                contents=[
                    SQL_SCHEMA_CONTEXT,
                    f"User Question: {user_query}\nSQL:",
                ],
                config=types.GenerateContentConfig(
                    thinking_config=types.ThinkingConfig(thinking_budget=0)
                ),
            )
            usage_md = getattr(response, "usage_metadata", None)
            if usage_md:
                UsageService(self.session).log_usage(
                    model_name="gemini-3.1-flash-lite",
                    input_tokens=usage_md.prompt_token_count or 0,
                    output_tokens=usage_md.candidates_token_count or 0,
                    request_type="query_sql",
                )
            generated_sql = response.text.strip()

            generated_sql = generated_sql.replace("```sql", "").replace("```", "").strip()
            if generated_sql.endswith(";"):
                generated_sql = generated_sql[:-1].strip()

            if not generated_sql.lower().startswith("select"):
                return None, f"Safety Error: Only SELECT queries are allowed. Generated: {generated_sql}"
            if ";" in generated_sql:
                return None, f"Safety Error: Multiple statements (;) are not allowed. Generated: {generated_sql}"

            result = self.session.execute(text(generated_sql))
            columns = result.keys()
            rows = [dict(zip(columns, row)) for row in result.fetchall()]

            return rows, generated_sql

        except Exception as e:
            return None, f"Error: {e}"
