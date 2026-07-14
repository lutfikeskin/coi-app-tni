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


def test_policy_history_query_validates_bounds_and_missing_policy(mock_db_session):
    service = PolicyQueryService(mock_db_session)

    assert service.list_policy_history(999999) is None
    with pytest.raises(ValueError, match="page must"):
        service.list_policy_history(1, page=0)
    with pytest.raises(ValueError, match="page_size"):
        service.list_policy_history(1, page_size=101)
