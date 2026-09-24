"""Policy detail and Database page show Bitrix deal people."""

from __future__ import annotations

from fastapi.testclient import TestClient

from core.database import Policy, init_db
from core.platform.unit_of_work import UnitOfWork
from tests.test_web_database import _seed, _settings
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter

WEBHOOK = "https://tni.bitrix24.com/rest/7/secret-token/"
DEAL_HREF = "https://tni.bitrix24.com/crm/deal/details/102250/"


def _link_deal(engine, policy_number: str) -> int:
    with UnitOfWork(engine) as uow:
        policy = uow.session.query(Policy).filter_by(policy_number=policy_number).one()
        policy.bitrix_deal_id = "102250"
        policy.bitrix_contact_email = "owner@fleet.com"
        policy.bitrix_sales_manager_name = "Ari Galli"
        policy.bitrix_responsible_agent_name = "Austin Aldridge"
        uow.commit()
        return int(policy.id)


def test_policy_detail_shows_bitrix_card_and_deal_link(monkeypatch, tmp_path):
    db_path = tmp_path / "bitrix-detail.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("BITRIX_WEBHOOK_URL", WEBHOOK)
    engine = init_db(str(db_path))
    session = _seed(engine, count=3)
    linked_id = _link_deal(engine, "TNI-0002")
    with UnitOfWork(engine) as uow:
        unlinked_id = int(uow.session.query(Policy).filter_by(policy_number="TNI-0003").one().id)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        linked = client.get(f"/database/policies/{linked_id}")
        unlinked = client.get(f"/database/policies/{unlinked_id}")

    assert linked.status_code == 200
    assert 'id="policy-bitrix"' in linked.text
    assert 'href="mailto:owner@fleet.com"' in linked.text
    assert "Ari Galli" in linked.text
    assert "Austin Aldridge" in linked.text
    assert f'href="{DEAL_HREF}" target="_blank" rel="noopener"' in linked.text
    assert "Go to Deal on Bitrix" in linked.text
    assert "secret-token" not in linked.text
    assert 'id="policy-bitrix"' not in unlinked.text
    assert "Go to Deal on Bitrix" not in unlinked.text


def test_policy_detail_hides_deal_button_without_webhook(monkeypatch, tmp_path):
    db_path = tmp_path / "bitrix-detail-no-webhook.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.delenv("BITRIX_WEBHOOK_URL", raising=False)
    engine = init_db(str(db_path))
    session = _seed(engine, count=2)
    linked_id = _link_deal(engine, "TNI-0002")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        detail = client.get(f"/database/policies/{linked_id}")

    assert 'id="policy-bitrix"' in detail.text
    assert "Go to Deal on Bitrix" not in detail.text


def test_database_bitrix_columns_and_search(monkeypatch, tmp_path):
    db_path = tmp_path / "bitrix-columns.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("BITRIX_WEBHOOK_URL", WEBHOOK)
    engine = init_db(str(db_path))
    session = _seed(engine, count=3)
    _link_deal(engine, "TNI-0002")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        default = client.get("/database/policies")
        chosen = client.get(
            "/database/policies?cols=policy,customer_email,sales_manager,responsible_agent,bitrix_deal"
        )
        searched = client.get("/database/policies?query=Austin&cols=policy,responsible_agent")

    assert 'name="cols" value="sales_manager"' in default.text
    assert 'data-label="Sales Manager"' not in default.text
    assert 'data-label="Customer Email">owner@fleet.com<' in chosen.text
    assert 'data-label="Sales Manager">Ari Galli<' in chosen.text
    assert 'data-label="Responsible Agent">Austin Aldridge<' in chosen.text
    assert f'href="{DEAL_HREF}" target="_blank" rel="noopener"' in chosen.text
    assert "secret-token" not in chosen.text
    assert "TNI-0002" in searched.text
    assert "TNI-0003" not in searched.text


def test_search_covers_displayed_customer_email_and_reports_agree(monkeypatch, tmp_path):
    from core.application.policy_query import PolicyQueryService
    from core.database import Customer

    db_path = tmp_path / "bitrix-report-search.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=3)
    _link_deal(engine, "TNI-0002")
    with UnitOfWork(engine) as uow:
        policy = uow.session.query(Policy).filter_by(policy_number="TNI-0003").one()
        policy.customer = Customer(full_name="Office Fleet", primary_email="office@fleet.com")
        uow.commit()

    with UnitOfWork(engine) as uow:
        queries = PolicyQueryService(uow.session)
        assert queries.count_database_policies("Austin") == 1
        pages = list(queries.iter_policy_search_pages("Austin", page_size=10))
        assert [p.policy_number for page in pages for p in page] == ["TNI-0002"]
        assert queries.count_database_policies("office@fleet.com") == 1

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        searched = client.get(
            "/database/policies?query=office@fleet.com&cols=policy,customer_email"
        )

    assert "TNI-0003" in searched.text
    assert 'data-label="Customer Email">office@fleet.com<' in searched.text
