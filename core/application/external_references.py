"""Links between records in outside systems and local parties."""

from __future__ import annotations

from datetime import datetime

from core.database import ExternalReference, Party


class ExternalReferenceConflict(ValueError):
    """The outside record is already linked to a different local record."""


class ExternalReferenceService:
    def __init__(self, session):
        self.session = session

    def _find(
        self, *, tenant_id: int, source_system: str, external_type: str, external_id: str
    ) -> ExternalReference | None:
        return (
            self.session.query(ExternalReference)
            .filter_by(
                tenant_id=int(tenant_id),
                source_system=source_system,
                external_type=external_type,
                external_id=str(external_id),
            )
            .one_or_none()
        )

    def find_party(
        self, *, tenant_id: int, source_system: str, external_type: str, external_id: str
    ) -> Party | None:
        reference = self._find(
            tenant_id=tenant_id,
            source_system=source_system,
            external_type=external_type,
            external_id=external_id,
        )
        if reference is None or reference.party_id is None:
            return None
        party = self.session.get(Party, reference.party_id)
        if party is None or int(party.tenant_id) != int(tenant_id):
            return None
        return party

    def link_party(
        self,
        *,
        tenant_id: int,
        party_id: int,
        source_system: str,
        external_type: str,
        external_id: str,
        seen_at: datetime,
    ) -> ExternalReference:
        """Create the link, or refresh ``last_seen_at`` when it already names this party."""
        party = self.session.get(Party, party_id)
        if party is None or int(party.tenant_id) != int(tenant_id):
            raise ValueError("Party is outside the active tenant.")
        reference = self._find(
            tenant_id=tenant_id,
            source_system=source_system,
            external_type=external_type,
            external_id=external_id,
        )
        if reference is not None:
            if reference.party_id != party.id:
                raise ExternalReferenceConflict(
                    "This outside record is already linked to another local record."
                )
            reference.last_seen_at = seen_at
            return reference
        reference = ExternalReference(
            tenant_id=int(tenant_id),
            source_system=source_system,
            external_type=external_type,
            external_id=str(external_id),
            party_id=party.id,
            first_seen_at=seen_at,
            last_seen_at=seen_at,
        )
        self.session.add(reference)
        self.session.flush()
        return reference

    def party_refs(
        self, *, tenant_id: int, party_id: int, source_system: str, external_type: str
    ) -> list[ExternalReference]:
        return (
            self.session.query(ExternalReference)
            .filter_by(
                tenant_id=int(tenant_id),
                party_id=int(party_id),
                source_system=source_system,
                external_type=external_type,
            )
            .order_by(ExternalReference.id)
            .all()
        )
