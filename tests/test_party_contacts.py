"""Party contact points: each source manages only its own rows."""

from datetime import datetime, timedelta

import pytest

from core.application.party_contacts import PartyContactService
from core.contact_points import contact_point_inputs
from core.database import Party, PartyContactPoint

T0 = datetime(2026, 9, 29, 12, 0, 0)


def _party(session, *, tenant_id: int = 1) -> Party:
    party = Party(
        tenant_id=tenant_id,
        party_type="person",
        legal_name="Dana Reyes",
        display_name="Dana Reyes",
        status="active",
    )
    session.add(party)
    session.flush()
    return party


def _sync(session, party, points, *, source="bitrix", at=T0, complete=True, tenant_id=1):
    return PartyContactService(session).sync_source_points(
        tenant_id=tenant_id,
        party_id=party.id,
        source=source,
        points=points,
        seen_at=at,
        complete=complete,
    )


def _active(session, party):
    return {
        (row.kind, row.normalized_value, row.source): row
        for row in PartyContactService(session).active_points(tenant_id=1, party_id=party.id)
    }


def test_sync_inserts_then_second_run_changes_nothing(mock_db_session):
    party = _party(mock_db_session)
    points = contact_point_inputs(
        [("555-201-7788", "WORK"), ("555-201-0000", "MOBILE")],
        [("dana@example.com", "WORK")],
    )

    first = _sync(mock_db_session, party, points)
    second = _sync(mock_db_session, party, points, at=T0 + timedelta(days=1))

    assert (first.added, first.updated, first.ended) == (3, 0, 0)
    assert (second.added, second.updated, second.ended, second.unchanged) == (0, 0, 0, 3)
    assert second.changed is False
    active = _active(mock_db_session, party)
    assert active[("phone", "+15552017788", "bitrix")].is_primary is True
    assert active[("phone", "+15552010000", "bitrix")].is_primary is False
    assert active[("email", "dana@example.com", "bitrix")].is_primary is True
    assert active[("phone", "+15552017788", "bitrix")].last_seen_at == T0 + timedelta(days=1)
    ordered = PartyContactService(mock_db_session).active_points(tenant_id=1, party_id=party.id)
    assert [row.is_primary for row in ordered][:2] == [True, True]


def test_label_change_updates_in_place(mock_db_session):
    party = _party(mock_db_session)
    _sync(mock_db_session, party, contact_point_inputs([("555-201-7788", "WORK")], []))
    result = _sync(mock_db_session, party, contact_point_inputs([("(555) 201-7788", "MOBILE")], []))

    assert (result.added, result.updated) == (0, 1)
    row = _active(mock_db_session, party)[("phone", "+15552017788", "bitrix")]
    assert (row.value, row.label) == ("(555) 201-7788", "mobile")
    assert mock_db_session.query(PartyContactPoint).count() == 1


def test_removed_values_end_only_when_the_answer_was_complete(mock_db_session):
    party = _party(mock_db_session)
    _sync(
        mock_db_session,
        party,
        contact_point_inputs([("555-201-7788", None), ("555-201-0000", None)], []),
    )
    later = contact_point_inputs([("555-201-0000", None)], [])

    partial = _sync(mock_db_session, party, later, complete=False)
    assert partial.ended == 0
    assert len(_active(mock_db_session, party)) == 2

    full = _sync(mock_db_session, party, later, at=T0 + timedelta(hours=1))
    assert full.ended == 1
    active = _active(mock_db_session, party)
    assert set(active) == {("phone", "+15552010000", "bitrix")}
    # The survivor becomes primary once the old primary ended.
    assert active[("phone", "+15552010000", "bitrix")].is_primary is True
    ended = (
        mock_db_session.query(PartyContactPoint)
        .filter(PartyContactPoint.ended_at.isnot(None))
        .one()
    )
    assert (ended.normalized_value, ended.is_primary) == ("+15552017788", False)


def test_bitrix_sync_never_touches_manual_rows_and_manual_primary_wins(mock_db_session):
    party = _party(mock_db_session)
    _sync(
        mock_db_session,
        party,
        contact_point_inputs([("555-999-0000", None)], [("staff@typed.example", None)]),
        source="manual",
    )

    _sync(
        mock_db_session,
        party,
        contact_point_inputs([("555-201-7788", None)], [("dana@example.com", None)]),
    )
    result = _sync(mock_db_session, party, [])

    assert result.ended == 2
    active = _active(mock_db_session, party)
    assert set(active) == {
        ("phone", "+15559990000", "manual"),
        ("email", "staff@typed.example", "manual"),
    }
    assert all(row.is_primary for row in active.values())


def test_bitrix_rows_are_never_primary_while_a_manual_primary_exists(mock_db_session):
    party = _party(mock_db_session)
    _sync(
        mock_db_session, party, contact_point_inputs([("555-999-0000", None)], []), source="manual"
    )
    _sync(mock_db_session, party, contact_point_inputs([("555-201-7788", None)], []))

    active = _active(mock_db_session, party)
    assert active[("phone", "+15559990000", "manual")].is_primary is True
    assert active[("phone", "+15552017788", "bitrix")].is_primary is False


def test_sync_refuses_a_party_in_another_tenant(mock_db_session):
    party = _party(mock_db_session, tenant_id=2)
    with pytest.raises(ValueError, match="tenant"):
        _sync(mock_db_session, party, contact_point_inputs([("555-201-7788", None)], []))
    assert mock_db_session.query(PartyContactPoint).count() == 0
