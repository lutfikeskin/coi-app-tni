"""Bitrix deal contact email, sales manager, and responsible agent."""

from __future__ import annotations

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import ClassVar
from unittest.mock import MagicMock

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text

from core.application.policy_service_support import policy_contact_email
from core.database import Customer, Policy
from integrations.bitrix.client import (
    RESPONSIBLE_AGENT_FIELD,
    SALES_MANAGER_FIELD,
    BitrixApiError,
    BitrixClient,
    deal_url,
    portal_base_url,
)
from integrations.bitrix.premium_import import (
    BitrixPremiumMatch,
    BitrixPremiumRecord,
    apply_bitrix_metadata,
    resolve_deal_people,
)

WEBHOOK = "https://tni.bitrix24.com/rest/7/secret-token/"


def _json_chunks(payload, chunk_size=None):
    import json as _json

    if payload is None:
        return iter(())
    body = _json.dumps(payload).encode("utf-8")
    size = chunk_size or len(body) or 1
    return iter(body[i : i + size] for i in range(0, len(body), size))


class _FakeResponse:
    headers: ClassVar[dict] = {}

    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload

    def iter_content(self, chunk_size=None):
        return _json_chunks(self._payload, chunk_size)

    def close(self):
        return None


class _FakeSession:
    def __init__(self, handler):
        self.handler = handler
        self.calls: list[tuple[str, dict]] = []

    def post(self, url, json=None, timeout=None, **kwargs):
        method = url.rsplit("/", 1)[-1].removesuffix(".json")
        self.calls.append((method, json))
        return _FakeResponse(self.handler(method, json))


def _record(**overrides) -> BitrixPremiumRecord:
    values = {
        "deal_id": "102250",
        "policy_number": "POL-1",
        "premium": "$10.00",
        "premium_amount": "10",
        "premium_currency": "USD",
        "contact_id": "501",
        "sales_manager_id": "342",
        "responsible_agent_id": "77",
    }
    values.update(overrides)
    return BitrixPremiumRecord(**values)


def test_portal_url_keeps_only_the_origin():
    assert portal_base_url(WEBHOOK) == "https://tni.bitrix24.com"
    assert portal_base_url("http://tni.bitrix24.com/rest/7/x/") == ""
    assert portal_base_url("") == ""
    assert (
        deal_url("https://tni.bitrix24.com", "102250")
        == "https://tni.bitrix24.com/crm/deal/details/102250/"
    )
    assert deal_url("https://tni.bitrix24.com", "../x") == ""
    assert deal_url("", "102250") == ""


def test_record_reads_first_contact_and_people_ids():
    record = BitrixPremiumRecord.from_item(
        {
            "id": 102250,
            "ufCrm_1666791591446": "POL-1",
            "contactIds": [501, 502],
            "contactId": 502,
            SALES_MANAGER_FIELD: 342,
            RESPONSIBLE_AGENT_FIELD: "77",
        }
    )
    assert record is not None
    assert record.contact_id == "501"
    assert record.sales_manager_id == "342"
    assert record.responsible_agent_id == "77"

    fallback = BitrixPremiumRecord.from_item(
        {"id": 1, "ufCrm_1666791591446": "POL-2", "contactIds": [], "contactId": 9}
    )
    assert fallback.contact_id == "9"
    assert fallback.sales_manager_id is None


def test_client_resolves_first_email_in_chunks_and_user_names():
    def handler(method, payload):
        if method == "crm.contact.list":
            return {
                "result": [
                    {"ID": contact_id, "EMAIL": [{"VALUE": ""}, {"VALUE": f"c{contact_id}@x.com"}]}
                    for contact_id in payload["filter"]["@ID"]
                ]
            }
        if method == "user.get":
            return {"result": [{"ID": payload["ID"], "NAME": "Ari", "LAST_NAME": "Galli"}]}
        raise AssertionError(method)

    session = _FakeSession(handler)
    client = BitrixClient(WEBHOOK, http_session=session, sleep=lambda _: None)

    emails = client.contact_emails([str(i) for i in range(1, 61)] + ["1", None, "0"])
    names = client.user_names(["342", "342", None])

    assert len(emails) == 60
    assert emails["1"] == "c1@x.com"
    contact_calls = [call for call in session.calls if call[0] == "crm.contact.list"]
    assert [len(call[1]["filter"]["@ID"]) for call in contact_calls] == [50, 10]
    assert names == {"342": "Ari Galli"}
    assert [call for call in session.calls if call[0] == "user.get"] == [
        ("user.get", {"ID": "342"})
    ]


def test_resolve_deal_people_only_looks_up_auto_matches():
    client = MagicMock()
    client.contact_emails.return_value = {"501": "owner@fleet.com"}
    client.user_names.return_value = {"342": "Ari Galli", "77": "Austin Aldridge"}
    matches = [
        BitrixPremiumMatch("auto_match", "ok", _record(), policy_id=1, links_policy=True),
        BitrixPremiumMatch("no_match", "none", _record(deal_id="2", contact_id="999")),
    ]

    enriched, lookup = resolve_deal_people(client, matches)

    assert enriched[0].bitrix.contact_email == "owner@fleet.com"
    assert enriched[0].bitrix.sales_manager_name == "Ari Galli"
    assert enriched[0].bitrix.responsible_agent_name == "Austin Aldridge"
    assert enriched[1].bitrix.contact_email is None
    assert list(client.contact_emails.call_args.args[0]) == ["501"]
    assert lookup.resolved == 1
    assert not lookup.user_lookup_failed


def test_missing_user_scope_keeps_email_and_does_not_fail():
    client = MagicMock()
    client.contact_emails.return_value = {"501": "owner@fleet.com"}
    client.user_names.side_effect = BitrixApiError("insufficient_scope")

    enriched, lookup = resolve_deal_people(
        client, [BitrixPremiumMatch("auto_match", "ok", _record(), policy_id=1, links_policy=True)]
    )

    assert lookup.user_lookup_failed
    assert enriched[0].bitrix.contact_email == "owner@fleet.com"
    assert enriched[0].bitrix.sales_manager_name is None


def _linked_policy() -> Policy:
    return Policy(
        policy_number="POL-1",
        bitrix_deal_id="102250",
        bitrix_contact_email="alice@example.com",
        bitrix_sales_manager_name="Old Manager",
        bitrix_responsible_agent_name="Old Agent",
    )


def _match(**record) -> BitrixPremiumMatch:
    return BitrixPremiumMatch("auto_match", "ok", _record(**record), policy_id=1, links_policy=True)


def test_apply_metadata_writes_people_from_successful_lookups():
    policy = _linked_policy()
    match = _match(
        contact_email="owner@fleet.com",
        sales_manager_name="Ari Galli",
        responsible_agent_name="Austin Aldridge",
        contact_lookup_ok=True,
        user_lookup_ok=True,
    )

    assert apply_bitrix_metadata(policy, match) is True
    assert policy.bitrix_contact_email == "owner@fleet.com"
    assert policy.bitrix_sales_manager_name == "Ari Galli"
    assert policy.bitrix_responsible_agent_name == "Austin Aldridge"


def test_successful_empty_lookup_clears_a_removed_contact():
    policy = _linked_policy()

    apply_bitrix_metadata(policy, _match(contact_lookup_ok=True, user_lookup_ok=True))

    assert policy.bitrix_contact_email is None
    assert policy.bitrix_sales_manager_name is None
    assert policy_contact_email(policy) == ""


def test_failed_lookup_keeps_known_values_for_the_same_deal():
    policy = _linked_policy()

    apply_bitrix_metadata(policy, _match(contact_email="owner@fleet.com", contact_lookup_ok=True))

    assert policy.bitrix_contact_email == "owner@fleet.com"
    assert policy.bitrix_sales_manager_name == "Old Manager"
    assert policy.bitrix_responsible_agent_name == "Old Agent"


def test_new_deal_drops_people_from_the_old_deal_even_when_lookups_fail():
    policy = _linked_policy()

    apply_bitrix_metadata(policy, _match(deal_id="777"))

    assert policy.bitrix_deal_id == "777"
    assert policy.bitrix_contact_email is None
    assert policy.bitrix_sales_manager_name is None
    assert policy.bitrix_responsible_agent_name is None


def test_policy_contact_email_prefers_bitrix_contact():
    customer = Customer(full_name="Fleet", primary_email="office@fleet.com")
    policy = Policy(policy_number="POL-1", customer=customer)
    assert policy_contact_email(policy) == "office@fleet.com"
    policy.bitrix_contact_email = " owner@fleet.com "
    assert policy_contact_email(policy) == "owner@fleet.com"
    assert policy_contact_email(Policy(policy_number="POL-2")) == ""


_PEOPLE_COLUMNS = {
    "bitrix_contact_email",
    "bitrix_sales_manager_name",
    "bitrix_responsible_agent_name",
}


def test_bitrix_deal_people_migration_upgrade_and_downgrade(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'migration.db'}")
    migration_path = (
        Path(__file__).parents[1]
        / "alembic"
        / "versions"
        / "u6v7w8x9y0z1_add_bitrix_deal_people.py"
    )
    spec = spec_from_file_location("bitrix_deal_people_migration", migration_path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)

    with engine.begin() as connection:
        connection.execute(
            text("CREATE TABLE policies (id INTEGER PRIMARY KEY, policy_number VARCHAR NOT NULL)")
        )
        migration.op = Operations(MigrationContext.configure(connection))
        migration.upgrade()
        columns = {column["name"] for column in inspect(connection).get_columns("policies")}
        assert _PEOPLE_COLUMNS <= columns

        migration.downgrade()
        columns = {column["name"] for column in inspect(connection).get_columns("policies")}
        assert not (_PEOPLE_COLUMNS & columns)


def test_sqlite_compatibility_upgrade_adds_people_columns(tmp_path):
    from core.database import init_db

    db_path = tmp_path / "legacy.db"
    engine = init_db(str(db_path))
    with engine.begin() as connection:
        for column in _PEOPLE_COLUMNS:
            connection.execute(text(f"ALTER TABLE policies DROP COLUMN {column}"))
    engine.dispose()

    engine = init_db(str(db_path))
    try:
        columns = {column["name"] for column in inspect(engine).get_columns("policies")}
    finally:
        engine.dispose()
    assert _PEOPLE_COLUMNS <= columns


def test_http_errors_do_not_expose_the_webhook_token():
    import pytest
    import requests

    class _Unauthorized:
        status_code = 401
        headers: ClassVar[dict] = {}

        def json(self):
            return {"error": "insufficient_scope"}

        def iter_content(self, chunk_size=None):
            return _json_chunks(self.json(), chunk_size)

        def raise_for_status(self):
            raise requests.HTTPError(
                f"401 Client Error: Unauthorized for url: {WEBHOOK}", response=self
            )

    session = MagicMock()
    session.post.return_value = _Unauthorized()
    client = BitrixClient(WEBHOOK, http_session=session, sleep=lambda _: None)

    with pytest.raises(BitrixApiError) as raised:
        client.user_names(["342"])

    assert str(raised.value) == "Bitrix user.get request failed: insufficient_scope"
    assert session.post.call_count == 1
    assert "secret-token" not in str(raised.value)
    assert raised.value.__cause__ is None


class _StatusResponse:
    def __init__(self, status_code, payload, headers=None):
        self.status_code = status_code
        self._payload = payload
        self.headers = dict(headers or {})

    def json(self):
        return self._payload

    def iter_content(self, chunk_size=None):
        return _json_chunks(self._payload, chunk_size)

    def close(self):
        return None

    def raise_for_status(self):
        import requests

        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} for url: {WEBHOOK}", response=self)


def test_client_backs_off_when_bitrix_throttles_then_succeeds():
    session = MagicMock()
    session.post.side_effect = [
        _StatusResponse(503, {"error": "QUERY_LIMIT_EXCEEDED"}),
        _StatusResponse(502, None),
        _StatusResponse(200, {"result": {"ok": True}}),
    ]
    sleeps: list[float] = []
    client = BitrixClient(WEBHOOK, http_session=session, sleep=sleeps.append, clock=lambda: 100.0)

    assert client.call("profile") == {"result": {"ok": True}}
    assert session.post.call_count == 3
    retry_sleeps = [delay for delay in sleeps if delay >= 1]
    assert retry_sleeps == [2.0, 5.0]


def test_client_gives_up_after_retries_without_leaking_the_token():
    import pytest
    import requests

    session = MagicMock()
    session.post.side_effect = requests.ConnectionError(f"cannot reach {WEBHOOK}")
    client = BitrixClient(WEBHOOK, http_session=session, sleep=lambda _: None)

    with pytest.raises(BitrixApiError) as raised:
        client.call("crm.item.list")

    assert session.post.call_count == 4
    assert str(raised.value) == "Bitrix crm.item.list request failed: ConnectionError"
    assert "secret-token" not in str(raised.value)


def test_client_spaces_requests_to_respect_the_rate_limit():
    now = [0.0]
    sleeps: list[float] = []

    def sleep(seconds):
        sleeps.append(seconds)
        now[0] += seconds

    session = MagicMock()
    session.post.return_value = _StatusResponse(200, {"result": []})
    client = BitrixClient(WEBHOOK, http_session=session, sleep=sleep, clock=lambda: now[0])

    client.call("crm.status.list")
    client.call("crm.status.list")
    now[0] += 2.0
    client.call("crm.status.list")

    assert sleeps == [0.5]


def test_deal_without_premium_still_links_policy_and_people(mock_db_session):
    from integrations.bitrix.premium_import import BitrixPremiumImportService

    policy = Policy(policy_number="LINK-1", insured_name="Link Insured", premium="$900.00")
    mock_db_session.add(policy)
    mock_db_session.commit()
    service = BitrixPremiumImportService(mock_db_session)
    record = _record(
        deal_id="555",
        policy_number="LINK-1",
        premium="",
        premium_amount="",
        premium_currency="",
        has_premium=False,
    )

    matches = service.preview([record, _record(deal_id="556", policy_number="UNKNOWN-9")])
    assert matches[0].status == "needs_review"
    assert matches[0].links_policy is True
    assert matches[1].links_policy is False

    client = MagicMock()
    client.contact_emails.return_value = {"501": "owner@fleet.com"}
    client.user_names.return_value = {"342": "Ari Galli", "77": "Austin Aldridge"}
    matches, lookup = resolve_deal_people(client, matches)
    result = service.apply_auto_matches(matches)

    mock_db_session.refresh(policy)
    assert lookup.resolved == 1
    assert result.metadata_updated_count == 1
    assert result.updated_count == 0
    assert policy.premium == "$900.00"
    assert policy.bitrix_deal_id == "555"
    assert policy.bitrix_contact_email == "owner@fleet.com"
    assert policy.bitrix_sales_manager_name == "Ari Galli"
    assert policy.bitrix_responsible_agent_name == "Austin Aldridge"


def test_duplicate_bitrix_deals_do_not_link_a_policy(mock_db_session):
    from integrations.bitrix.premium_import import BitrixPremiumImportService

    mock_db_session.add(Policy(policy_number="DUP-9", insured_name="Dup"))
    mock_db_session.commit()
    matches = BitrixPremiumImportService(mock_db_session).preview(
        [
            _record(deal_id="1", policy_number="DUP-9", has_premium=False),
            _record(deal_id="2", policy_number="DUP9"),
        ]
    )

    assert [match.links_policy for match in matches] == [False, False]


def test_capped_listing_never_links_policies(mock_db_session):
    from integrations.bitrix.premium_import import BitrixPremiumImportService

    mock_db_session.add(Policy(policy_number="CAP-1", insured_name="Cap"))
    mock_db_session.commit()
    matches = BitrixPremiumImportService(mock_db_session).preview(
        [_record(deal_id="1", policy_number="CAP-1")], complete=False
    )

    assert matches[0].status == "auto_match"
    assert matches[0].links_policy is False


def test_client_reports_when_max_records_cut_the_listing():
    session = MagicMock()
    session.post.return_value = _StatusResponse(
        200, {"result": {"items": [{"id": 1}, {"id": 2}]}, "next": 50}
    )
    client = BitrixClient(WEBHOOK, http_session=session, sleep=lambda _: None)

    assert len(list(client.iter_deal_items(select=["id"], max_records=1))) == 1
    assert client.last_list_truncated is True

    session.post.return_value = _StatusResponse(200, {"result": {"items": [{"id": 1}]}})
    assert len(list(client.iter_deal_items(select=["id"], max_records=5))) == 1
    assert client.last_list_truncated is False

    # The cap lands on the last deal of the last page: the listing is complete.
    session.post.return_value = _StatusResponse(200, {"result": {"items": [{"id": 1}, {"id": 2}]}})
    assert len(list(client.iter_deal_items(select=["id"], max_records=2))) == 2
    assert client.last_list_truncated is False

    # The cap lands on a page's last deal but another page exists.
    session.post.return_value = _StatusResponse(
        200, {"result": {"items": [{"id": 1}, {"id": 2}]}, "next": 2}
    )
    assert len(list(client.iter_deal_items(select=["id"], max_records=2))) == 2
    assert client.last_list_truncated is True


def test_sync_closes_the_read_transaction_before_people_lookups(mock_db_session):
    from core.application.bitrix_sync import BitrixSyncService

    mock_db_session.add(Policy(policy_number="TX-1", insured_name="Tx"))
    mock_db_session.commit()
    in_transaction: list[bool] = []

    client = MagicMock()
    client.webhook_url = WEBHOOK
    client.last_list_truncated = False
    client.sold_stage_ids.return_value = ["WON"]
    client.enum_options.return_value = {}
    client.stage_options.return_value = {}
    client.fetch_premium_deals.return_value = [
        {"id": "9", "ufCrm_1666791591446": "TX-1", "contactIds": [501]}
    ]

    def contact_emails(ids):
        in_transaction.append(mock_db_session.in_transaction())
        return {"501": "owner@fleet.com"}

    client.contact_emails.side_effect = contact_emails
    client.user_names.return_value = {}

    result = BitrixSyncService(mock_db_session).run_sync(client, skip_if_running=False)

    assert result.status == "success"
    assert in_transaction == [False]
    policy = mock_db_session.query(Policy).filter_by(policy_number="TX-1").one()
    assert policy.bitrix_contact_email == "owner@fleet.com"


def test_apply_rechecks_the_policy_number_after_provider_calls(mock_db_session):
    from integrations.bitrix.premium_import import BitrixPremiumImportService

    policy = Policy(policy_number="RE-1", insured_name="Recheck")
    mock_db_session.add(policy)
    mock_db_session.commit()
    service = BitrixPremiumImportService(mock_db_session)
    matches = service.preview([_record(deal_id="5", policy_number="RE-1", has_premium=False)])
    assert matches[0].links_policy is True

    policy.policy_number = "RE-2"
    mock_db_session.commit()
    result = service.apply_auto_matches(matches)

    mock_db_session.refresh(policy)
    assert result.metadata_updated_count == 0
    assert policy.bitrix_deal_id is None


def test_manual_preview_offers_link_only_deals():
    from integrations.bitrix.preview_support import importable_matches, link_only_matches

    premium = BitrixPremiumMatch(
        "auto_match", "ok", _record(), policy_id=1, premium_changed=True, links_policy=True
    )
    link_only = BitrixPremiumMatch(
        "needs_review",
        "Bitrix record has no premium price.",
        _record(deal_id="2", has_premium=False),
        policy_id=2,
        links_policy=True,
    )
    ambiguous = BitrixPremiumMatch("needs_review", "dup", _record(deal_id="3"), policy_id=3)

    matches = [premium, link_only, ambiguous]

    assert importable_matches(matches) == [premium]
    assert link_only_matches(matches) == [link_only]


def test_client_stops_following_a_cursor_that_repeats_or_does_not_advance():
    session = MagicMock()
    # The endpoint keeps answering the same page with the same cursor.
    session.post.return_value = _StatusResponse(
        200, {"result": {"items": [{"id": 1}, {"id": 2}]}, "next": 50}
    )
    client = BitrixClient(WEBHOOK, http_session=session, sleep=lambda _: None)

    items = list(client.iter_deal_items(select=["id"]))

    assert len(items) == 4  # start=0 then start=50, whose "next" is 50 again
    assert session.post.call_count == 2
    assert client.last_list_truncated is True

    # A cursor that moves backwards is refused too.
    session.post.side_effect = [
        _StatusResponse(200, {"result": {"items": [{"id": 1}]}, "next": 50}),
        _StatusResponse(200, {"result": {"items": [{"id": 2}]}, "next": 10}),
        _StatusResponse(200, {"result": {"items": [{"id": 3}]}, "next": 60}),
    ]
    assert len(list(client.iter_deal_items(select=["id"]))) == 2
    assert client.last_list_truncated is True


def test_client_stops_on_an_empty_page_that_still_advertises_more():
    session = MagicMock()
    session.post.side_effect = [
        _StatusResponse(200, {"result": {"items": [{"id": 1}]}, "next": 50}),
        _StatusResponse(200, {"result": {"items": []}, "next": 100}),
        _StatusResponse(200, {"result": {"items": [{"id": 9}]}}),
    ]
    client = BitrixClient(WEBHOOK, http_session=session, sleep=lambda _: None)

    assert [item["id"] for item in client.iter_deal_items(select=["id"])] == [1]
    assert session.post.call_count == 2
    assert client.last_list_truncated is True


def test_client_caps_pages_and_uncapped_record_requests(monkeypatch):
    from integrations.bitrix import client as client_module

    session = MagicMock()

    def _page(url, json=None, timeout=None, **kwargs):
        start = int(json["start"])
        return _StatusResponse(
            200, {"result": {"items": [{"id": start + 1}, {"id": start + 2}]}, "next": start + 2}
        )

    session.post.side_effect = _page
    client = BitrixClient(WEBHOOK, http_session=session, sleep=lambda _: None)

    assert len(list(client.iter_deal_items(select=["id"], max_pages=3))) == 6
    assert session.post.call_count == 3
    assert client.last_list_truncated is True

    # max_records=None is not "unbounded": the module ceiling applies.
    monkeypatch.setattr(client_module, "DEAL_LIST_MAX_RECORDS", 5)
    session.post.reset_mock()
    assert len(list(client.iter_deal_items(select=["id"], max_records=None))) == 5
    assert client.last_list_truncated is True
    assert len(list(client.iter_deal_items(select=["id"], max_records=50))) == 5


def test_client_refuses_oversized_responses_before_decoding():
    import pytest

    from integrations.bitrix.client import MAX_RESPONSE_BYTES

    session = MagicMock()
    client = BitrixClient(WEBHOOK, http_session=session, sleep=lambda _: None)

    session.post.return_value = _StatusResponse(
        200, {"result": []}, headers={"Content-Length": str(MAX_RESPONSE_BYTES + 1)}
    )
    with pytest.raises(BitrixApiError, match="exceeded"):
        client.call("profile")
    assert session.post.call_count == 1  # not retried

    class _Flood(_StatusResponse):
        def iter_content(self, chunk_size=None):
            while True:
                yield b"[" * (chunk_size or 65536)

    session.post.return_value = _Flood(200, None)
    with pytest.raises(BitrixApiError, match="exceeded"):
        client.call("profile")

    session.post.return_value = _StatusResponse(200, {"result": {"ok": True}})
    assert client.call("profile") == {"result": {"ok": True}}
    assert session.post.call_args.kwargs["stream"] is True
