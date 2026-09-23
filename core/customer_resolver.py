import re
from typing import ClassVar

from sqlalchemy import or_

from core.database import Account, Customer, CustomerEntity, Party, Policy
from core.insured_entity import infer_entity_type_for_insured_name, is_organization_name


class CustomerResolver:
    COMPANY_TOKENS: ClassVar[set[str]] = {
        "llc",
        "inc",
        "corp",
        "corporation",
        "company",
        "co",
        "ltd",
        "trucking",
        "transport",
        "logistics",
        "services",
        "service",
        "enterprises",
    }

    def __init__(self, session, *, tenant_id: int = 1):
        self.session = session
        self.tenant_id = tenant_id

    def _customers(self):
        # Unbridged legacy customers belong only to the default tenant.
        return self.session.query(Customer).filter(
            or_(Customer.party_id.is_(None), Customer.party.has(Party.tenant_id == self.tenant_id)),
            or_(
                Customer.account_id.is_(None),
                Customer.account.has(Account.tenant_id == self.tenant_id),
            ),
            or_(
                self.tenant_id == 1,
                Customer.party_id.is_not(None),
                Customer.account_id.is_not(None),
            ),
        )

    def resolve(self, extraction_result: dict) -> dict:
        p = extraction_result.get("policy", {})
        insured_name = (p.get("insured_name") or "").strip()
        policy_type = extraction_result.get("classification", {}).get("policy_type", "")

        if not insured_name:
            return self._no_match("No insured name extracted")

        if policy_type == "personal_auto":
            return self._resolve_personal(insured_name)
        return self._resolve_commercial(insured_name, extraction_result)

    def _resolve_personal(self, insured_name: str) -> dict:
        exact = self._customers().filter(Customer.full_name.ilike(insured_name)).first()
        if exact:
            return self._matched(exact, "confirmed", f"Exact name match: '{insured_name}'")

        entity_match = (
            self._customers()
            .join(CustomerEntity)
            .filter(
                CustomerEntity.entity_name.ilike(insured_name),
                CustomerEntity.entity_type == "personal",
            )
            .first()
        )
        if entity_match:
            return self._matched(entity_match, "suggested", f"Known name variant: '{insured_name}'")

        fuzzy = self._fuzzy_name_match(insured_name, entity_type="personal")
        if fuzzy:
            return self._matched(fuzzy["customer"], "suggested", fuzzy["reason"])

        return self._no_match(f"No match found for '{insured_name}'")

    def _resolve_commercial(self, insured_name: str, extraction_result: dict) -> dict:
        # Reuse an operator-confirmed policy/contact link in this tenant.
        # A name match suggests a contact; it never assigns ownership.
        business = (
            extraction_result.get("policy", {}).get("business_name") or insured_name
        ).strip()
        contacts = (
            self._customers()
            .join(Policy, Policy.customer_id == Customer.id)
            .join(Account, Policy.account_id == Account.id)
            .filter(
                Account.tenant_id == self.tenant_id,
                or_(
                    Policy.insured_name.ilike(insured_name),
                    Policy.business_name.ilike(business),
                ),
            )
            .distinct()
            .limit(2)
            .all()
        )
        if len(contacts) == 1:
            return self._matched(
                contacts[0],
                "suggested",
                "This business already has a policy linked to this customer. Confirm to use the same customer.",
            )
        if len(contacts) > 1:
            return self._no_match(
                "This business has policies linked to different customers. Select the appropriate customer."
            )
        entity_match = (
            self._customers()
            .join(CustomerEntity)
            .filter(CustomerEntity.entity_name.ilike(insured_name))
            .first()
        )
        if entity_match:
            return self._matched(
                entity_match, "suggested", f"Known business entity: '{insured_name}'"
            )

        embedded_owner = self.extract_embedded_owner_name(insured_name)
        if embedded_owner:
            owner_name = embedded_owner["owner_name"]
            owner_match = self._customers().filter(Customer.full_name.ilike(owner_name)).first()
            if owner_match:
                return self._matched(
                    owner_match,
                    "suggested",
                    f"DBA owner match: '{owner_name}' from '{insured_name}'",
                )
            fuzzy_owner = self._fuzzy_name_match(owner_name, entity_type="personal")
            if fuzzy_owner:
                return self._matched(fuzzy_owner["customer"], "suggested", fuzzy_owner["reason"])

        drivers = extraction_result.get("drivers", [])
        for driver in drivers:
            driver_name = (driver.get("full_name") or "").strip()
            if not driver_name:
                continue
            driver_match = self._customers().filter(Customer.full_name.ilike(driver_name)).first()
            if driver_match:
                return self._matched(
                    driver_match,
                    "suggested",
                    (
                        f"Driver '{driver_name}' matches existing customer. "
                        f"Business '{insured_name}' likely owned by them."
                    ),
                )

        return self._no_match(f"Business '{insured_name}' not linked to any known customer")

    @classmethod
    def extract_embedded_owner_name(cls, insured_name: str) -> dict | None:
        """
        Detect sole-proprietor/DBA insured names where the personal owner is before DBA.
        Returns None for corporate-looking prefixes to avoid false customer anchors.
        """
        if not insured_name:
            return None
        match = re.search(
            r"\b(?:d\s*/\s*b\s*/\s*a|dba|doing business as)\b", insured_name, flags=re.IGNORECASE
        )
        if not match:
            return None
        owner = " ".join(insured_name[: match.start()].split()).strip(" ,-/")
        entity = " ".join(insured_name[match.end() :].split()).strip(" ,-/") or insured_name.strip()
        if not cls._looks_like_person_name(owner):
            return None
        return {
            "owner_name": owner,
            "entity_name": entity,
            "full_insured_name": insured_name.strip(),
        }

    @classmethod
    def _looks_like_person_name(cls, value: str) -> bool:
        tokens = [t for t in re.split(r"\s+", value or "") if t]
        if len(tokens) < 2 or len(tokens) > 5:
            return False
        normalized = [re.sub(r"[^A-Za-z'-]", "", t).lower() for t in tokens]
        if any(not t for t in normalized):
            return False
        return not any(t in cls.COMPANY_TOKENS for t in normalized)

    def _fuzzy_name_match(self, name: str, entity_type=None):
        tokens = [token for token in name.lower().split() if len(token) > 2]
        if not tokens:
            return None
        last_name = tokens[-1]

        query = (
            self._customers()
            .join(CustomerEntity)
            .filter(CustomerEntity.entity_name.ilike(f"%{last_name}%"))
        )
        if entity_type:
            query = query.filter(CustomerEntity.entity_type == entity_type)

        candidates = query.all()
        if not candidates:
            return None

        best = None
        best_score = 0
        for candidate in candidates:
            for entity in candidate.entities:
                entity_tokens = (entity.entity_name or "").lower().split()
                matches = sum(
                    1
                    for token in tokens
                    if any(token in entity_token for entity_token in entity_tokens)
                )
                score = matches / len(tokens)
                if score > best_score and score >= 0.6:
                    best_score = score
                    best = {
                        "customer": candidate,
                        "reason": f"Name token match ({int(score * 100)}%): '{name}' ~ '{entity.entity_name}'",
                    }
        return best

    def create_customer(
        self,
        full_name: str,
        entity_name: str | None = None,
        entity_type: str = "personal",
    ) -> Customer:
        customer = Customer(full_name=full_name)
        self.session.add(customer)
        self.session.flush()

        normalized_type = entity_type if entity_type in {"business", "organization"} else "personal"
        primary_entity_name = full_name
        self.session.add(
            CustomerEntity(
                customer_id=customer.id,
                entity_name=primary_entity_name,
                entity_type=normalized_type,
                is_primary=True,
                source="extraction",
            )
        )

        if entity_name and entity_name.lower() != full_name.lower():
            self.session.add(
                CustomerEntity(
                    customer_id=customer.id,
                    entity_name=entity_name,
                    entity_type=entity_type
                    if entity_type in {"business", "organization", "dba"}
                    else normalized_type,
                    is_primary=False,
                    source="extraction",
                )
            )
        return customer

    def create_customer_for_commercial(
        self,
        insured_name: str,
        *,
        business_name: str | None = None,
        owner_name_override: str | None = None,
    ) -> Customer:
        owner = (owner_name_override or "").strip()
        business = (business_name or "").strip()
        insured = (insured_name or "").strip()

        embedded_owner = self.extract_embedded_owner_name(insured)
        if embedded_owner:
            customer = self.create_customer(
                full_name=embedded_owner["owner_name"],
                entity_name=embedded_owner["full_insured_name"],
                entity_type="business",
            )
            customer.needs_real_name_entry = False
            return customer

        if is_organization_name(insured) or is_organization_name(business):
            display_name = insured or business
            customer = self.create_customer(
                full_name=display_name,
                entity_name=display_name,
                entity_type="organization",
            )
            customer.needs_real_name_entry = False
            if business and business.lower() != display_name.lower():
                self.add_entity(customer, business, "organization", source="extraction")
            if owner:
                self.add_entity(customer, owner, "personal", source="manual")
            return customer

        if owner:
            customer = self.create_customer(
                full_name=owner,
                entity_name=insured or business or owner,
                entity_type="business",
            )
            customer.needs_real_name_entry = False
            for entity in customer.entities:
                if entity.is_primary:
                    entity.source = "manual"
                    break
            return customer

        customer = self.create_customer(
            full_name=insured,
            entity_name=insured,
            entity_type="business",
        )
        customer.needs_real_name_entry = True
        return customer

    def entity_type_for_insured_name(self, insured_name: str) -> str:
        return infer_entity_type_for_insured_name(insured_name)

    def add_entity(
        self,
        customer: Customer,
        entity_name: str,
        entity_type: str,
        source: str = "manual",
    ):
        if not entity_name:
            return
        exists = (
            self.session.query(CustomerEntity)
            .filter_by(
                customer_id=customer.id,
                entity_name=entity_name,
            )
            .first()
        )
        if not exists:
            self.session.add(
                CustomerEntity(
                    customer_id=customer.id,
                    entity_name=entity_name,
                    entity_type=entity_type,
                    is_primary=False,
                    source=source,
                )
            )

    def merge_customers(self, keep_id: int, merge_id: int) -> dict:
        keep = self.session.query(Customer).get(keep_id)
        merge = self.session.query(Customer).get(merge_id)
        if not keep or not merge:
            return {"success": False, "message": "Customer not found"}

        for policy in merge.policies:
            policy.customer_id = keep.id
        for alias in merge.entities:
            alias.customer_id = keep.id

        self.session.delete(merge)
        self.session.commit()
        return {"success": True, "message": f"Merged into customer {keep_id}"}

    def _matched(self, customer, confidence, reason):
        return {
            "customer": customer,
            "confidence": confidence,
            "match_reason": reason,
            "needs_review": confidence == "suggested",
        }

    def _no_match(self, reason):
        return {
            "customer": None,
            "confidence": "none",
            "match_reason": reason,
            "needs_review": False,
        }
