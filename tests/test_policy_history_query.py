from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from core.application.policy_query import PolicyQueryService
from core.database import Policy
from core.history_model import PolicyHistory


def test_policy_history_query_is_detached_ordered_and_paginated(mock_db_session):
    policy = Policy(policy_number="HIST-1", insured_name="History LLC")
    other = Policy(policy_number="HIST-2", insured_name="Other LLC")
    mock_db_session.add_all([policy, other])
    mock_db_session.flush()
    now = datetime.utcnow()
    for index in range(12):
        mock_db_session.add(
            PolicyHistory(
                policy_id=policy.id,
                timestamp=now - timedelta(minutes=index),
                source="Manual_Edit",
                event_type="MANUAL_EDIT",
                policy_version=index + 1,
                changes=[{"field": "insured_name", "old_value": f"old-{index}", "new_value": f"new-{index}"}],
            )
        )
    mock_db_session.add(
        PolicyHistory(
            policy_id=other.id,
            timestamp=now + timedelta(minutes=1),
            source="Manual_Edit",
            event_type="MANUAL_EDIT",
            policy_version=1,
            changes=[],
        )
    )
    mock_db_session.commit()

    first = PolicyQueryService(mock_db_session).list_policy_history(policy.id, page=1, page_size=10)
    second = PolicyQueryService(mock_db_session).list_policy_history(policy.id, page=2, page_size=10)

    assert first is not None and second is not None
    assert first.total_items == 12
    assert first.total_pages == 2
    assert [item.policy_version for item in first.items] == list(range(1, 11))
    assert [item.policy_version for item in second.items] == [11, 12]
    assert isinstance(first.items[0].changes, tuple)
    assert first.items[0].changes[0].new_value == "new-0"


def test_policy_history_query_classifies_bitrix_premium_only_entries(mock_db_session):
    policy = Policy(policy_number="HIST-BITRIX-1", insured_name="Bitrix History LLC")
    mock_db_session.add(policy)
    mock_db_session.flush()
    mock_db_session.add_all(
        [
            PolicyHistory(
                policy_id=policy.id,
                timestamp=datetime.utcnow(),
                source="Bitrix_Premium_Import",
                event_type="BITRIX_PREMIUM_IMPORT",
                policy_version=2,
                changes=[
                    {"field": "premium", "old_value": "$100.00", "new_value": "$125.00"},
                    {"field": "premium_amount", "old_value": "100", "new_value": "125"},
                    {"field": "premium_currency", "old_value": "USD", "new_value": "USD"},
                    {"field": "premium_source", "old_value": None, "new_value": "bitrix"},
                ],
            ),
            PolicyHistory(
                policy_id=policy.id,
                timestamp=datetime.utcnow() - timedelta(minutes=1),
                source="Bitrix_Premium_Import",
                event_type="BITRIX_PREMIUM_IMPORT",
                policy_version=3,
                changes=[
                    {"field": "premium", "old_value": "$125.00", "new_value": "$150.00"},
                    {"field": "carrier_name", "old_value": "Old", "new_value": "New"},
                ],
            ),
        ]
    )
    mock_db_session.commit()

    result = PolicyQueryService(mock_db_session).list_policy_history(policy.id)

    assert result is not None
    assert result.items[0].display_kind == "bitrix_premium_sync"
    assert result.items[1].display_kind == "material_change"
    assert len(result.items[0].changes) == 4


def test_policy_history_query_validates_bounds_and_missing_policy(mock_db_session):
    service = PolicyQueryService(mock_db_session)

    assert service.list_policy_history(999999) is None
    with pytest.raises(ValueError, match="page must"):
        service.list_policy_history(1, page=0)
    with pytest.raises(ValueError, match="page_size"):
        service.list_policy_history(1, page_size=101)
