"""The Bitrix deal index through a full and a changed-only sync on PostgreSQL."""

from __future__ import annotations

from datetime import datetime
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from core.application.bitrix_sync import CHANGED, FULL, SUCCESS, BitrixSyncService
from core.database import BitrixDealIndex, Policy
from integrations.bitrix.client import NEW_POLICY_NUMBER_FIELD

pytestmark = pytest.mark.postgres


def _client(*, full=(), changed=()):
    client = MagicMock()
    client.webhook_url = "https://example.bitrix24.com/rest/1/token"
    client.last_list_truncated = False
    client.sold_stage_ids.return_value = ["WON"]
    client.canceled_stage_ids.return_value = ["LOSE"]
    client.enum_options.return_value = {}
    client.stage_options.return_value = {}
    client.contact_emails.return_value = {}
    client.user_names.return_value = {}
    client.user_emails.return_value = {}
    client.fetch_premium_deals.return_value = list(full)
    client.fetch_changed_deals.return_value = list(changed)
    client.fetch_deals_by_ids.return_value = []
    return client


def _deal(deal_id, number, stage="WON"):
    return {"id": deal_id, "stageId": stage, NEW_POLICY_NUMBER_FIELD: number}


def test_full_then_changed_sync_keep_the_index_on_postgres(postgres_engine):
    Session = sessionmaker(bind=postgres_engine)
    token = uuid4().hex[:10].upper()
    base = int(uuid4().int % 10**8)
    ids = [str(base + offset) for offset in range(3)]

    with Session() as session:
        session.add(Policy(policy_number=f"PG-{token}", insured_name="PG Insured"))
        session.commit()
        full = BitrixSyncService(session).run_sync(
            _client(full=[_deal(ids[0], f"PG-{token}"), _deal(ids[1], f"OLD-{token}")]),
            skip_if_running=False,
        )
        assert full.status == SUCCESS
        assert full.kind == FULL

    with Session() as session:
        changed = BitrixSyncService(session).run_changed_sync(
            _client(
                changed=[
                    _deal(ids[1], f"OLD-{token}", stage="NEW"),
                    _deal(ids[2], f"PG {token}"),
                ]
            ),
            skip_if_running=False,
        )
        assert changed.status == SUCCESS
        assert changed.kind == CHANGED
        indexed = {
            row.deal_id: row.policy_number_normalized
            for row in session.query(BitrixDealIndex).filter(BitrixDealIndex.deal_id.in_(ids))
        }
        assert indexed == {ids[0]: f"PG{token}", ids[2]: f"PG{token}"}
        # The full sync linked the then-unique deal; a second deal with the
        # same number needs review and does not take the link over.
        policy = session.query(Policy).filter_by(policy_number=f"PG-{token}").one()
        assert policy.bitrix_deal_id == ids[0]
        assert changed.needs_review == 1

    with Session() as session:
        session.add(
            BitrixDealIndex(
                deal_id=ids[0], policy_number_normalized="DUP", seen_at=datetime.utcnow()
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()
        session.query(BitrixDealIndex).filter(BitrixDealIndex.deal_id.in_(ids)).delete(
            synchronize_session=False
        )
        session.query(Policy).filter_by(policy_number=f"PG-{token}").delete(
            synchronize_session=False
        )
        session.commit()
