"""External references map one outside record to exactly one local party."""

from datetime import datetime, timedelta

import pytest

from core.application.external_references import (
    ExternalReferenceConflict,
    ExternalReferenceService,
)
from core.database import ExternalReference, Party

T0 = datetime(2026, 9, 29, 12, 0, 0)
BITRIX = {"source_system": "bitrix", "external_type": "contact"}


def _party(session, *, tenant_id: int = 1, name: str = "Dana Reyes") -> Party:
    party = Party(
        tenant_id=tenant_id,
        party_type="person",
        legal_name=name,
        display_name=name,
        status="active",
    )
    session.add(party)
    session.flush()
    return party


def test_link_creates_then_refreshes_and_find_returns_the_party(mock_db_session):
    service = ExternalReferenceService(mock_db_session)
    party = _party(mock_db_session)

    created = service.link_party(
        tenant_id=1, party_id=party.id, external_id="7001", seen_at=T0, **BITRIX
    )
    refreshed = service.link_party(
        tenant_id=1, party_id=party.id, external_id="7001", seen_at=T0 + timedelta(days=1), **BITRIX
    )

    assert refreshed.id == created.id
    assert (refreshed.first_seen_at, refreshed.last_seen_at) == (T0, T0 + timedelta(days=1))
    assert service.find_party(tenant_id=1, external_id="7001", **BITRIX).id == party.id
    assert service.find_party(tenant_id=1, external_id="7002", **BITRIX) is None
    assert [
        ref.external_id for ref in service.party_refs(tenant_id=1, party_id=party.id, **BITRIX)
    ] == ["7001"]


def test_linking_the_same_outside_record_to_another_party_conflicts(mock_db_session):
    service = ExternalReferenceService(mock_db_session)
    first = _party(mock_db_session)
    second = _party(mock_db_session, name="Other Person")
    service.link_party(tenant_id=1, party_id=first.id, external_id="7001", seen_at=T0, **BITRIX)

    with pytest.raises(ExternalReferenceConflict):
        service.link_party(
            tenant_id=1, party_id=second.id, external_id="7001", seen_at=T0, **BITRIX
        )
    assert mock_db_session.query(ExternalReference).count() == 1


def test_tenant_mismatch_is_refused_and_never_found(mock_db_session):
    service = ExternalReferenceService(mock_db_session)
    foreign = _party(mock_db_session, tenant_id=2)

    with pytest.raises(ValueError, match="tenant"):
        service.link_party(
            tenant_id=1, party_id=foreign.id, external_id="7001", seen_at=T0, **BITRIX
        )
    service.link_party(tenant_id=2, party_id=foreign.id, external_id="7001", seen_at=T0, **BITRIX)
    assert service.find_party(tenant_id=1, external_id="7001", **BITRIX) is None
    assert service.find_party(tenant_id=2, external_id="7001", **BITRIX).id == foreign.id
