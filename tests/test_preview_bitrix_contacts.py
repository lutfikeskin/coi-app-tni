"""Read-only Bitrix contact discovery prints aggregate counts only."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from core.database import Account, Customer, Policy, init_db
from core.platform.unit_of_work import UnitOfWork
from integrations.bitrix.contacts import parse_contact_row, parse_deal_contacts
from tests.bitrix_contact_fakes import FakeBitrixContacts

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "preview_bitrix_contacts.py"
_spec = importlib.util.spec_from_file_location("preview_bitrix_contacts", _SCRIPT)
preview = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = preview
_spec.loader.exec_module(preview)

SECRETS = (
    "Dana",
    "Reyes",
    "Acme",
    "555-201-7788",
    "5552017788",
    "dana@example.com",
    "ops@acme.example",
    "POL-100",
    "90001",
    "7001",
)


def _fake() -> FakeBitrixContacts:
    return FakeBitrixContacts(
        deals={
            "90001": {"contactId": 7001, "contactIds": [7001], "companyId": 51},
            "90002": {"contactId": 7002, "contactIds": [7002, 7003], "companyId": None},
            "90003": {"contactId": None, "contactIds": [], "companyId": 51},
        },
        contacts={
            "7001": {
                "NAME": "Dana",
                "LAST_NAME": "Reyes",
                "POST": "Owner",
                "PHONE": [
                    {"VALUE": "555-201-7788", "VALUE_TYPE": "WORK"},
                    {"VALUE": "(555) 201-0000", "VALUE_TYPE": "MOBILE"},
                ],
                "EMAIL": [{"VALUE": "dana@example.com", "VALUE_TYPE": "WORK"}],
            },
            "7002": {
                "NAME": "Acme",
                "LAST_NAME": "Trucking LLC",
                "EMAIL": [{"VALUE": "ops@acme.example", "VALUE_TYPE": "WORK"}],
            },
        },
    )


def _seed(tmp_path, monkeypatch) -> str:
    db_path = tmp_path / "discovery.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    with UnitOfWork(engine) as uow:
        commercial = Account(
            tenant_id=1, account_type="commercial", display_name="C", status="active"
        )
        personal = Account(tenant_id=1, account_type="personal", display_name="P", status="active")
        customer = Customer(full_name="Assigned Person")
        uow.session.add_all([commercial, personal, customer])
        uow.session.flush()
        rows = [
            ("POL-100", "90001", commercial.id, None),
            ("POL-101", "90001", commercial.id, customer.id),
            ("POL-102", "90002", commercial.id, None),
            ("POL-103", "90003", commercial.id, None),
            ("POL-104", "90404", commercial.id, None),
            ("POL-105", None, commercial.id, None),
            ("POL-106", "90001", personal.id, None),
        ]
        for number, deal_id, account_id, customer_id in rows:
            uow.session.add(
                Policy(
                    policy_number=number,
                    bitrix_deal_id=deal_id,
                    account_id=account_id,
                    customer_id=customer_id,
                )
            )
        uow.commit()
    engine.dispose()
    return f"sqlite:///{db_path}"


def test_parsers_read_primary_contact_company_and_multi_values():
    link = parse_deal_contacts(
        {"id": 12, "contactId": None, "contactIds": ["8", 9, "0"], "companyId": 3}
    )
    assert link.deal_id == "12"
    assert link.primary_contact_id == "8"
    assert link.contact_ids == ("8", "9")
    assert link.company_id == "3"
    assert parse_deal_contacts({"id": "abc"}) is None

    contact = parse_contact_row(
        {
            "ID": "5",
            "NAME": "  Dana  ",
            "LAST_NAME": "Reyes",
            "PHONE": [{"VALUE": " 555 ", "VALUE_TYPE": "WORK"}, {"VALUE": ""}, "junk"],
            "EMAIL": None,
        }
    )
    assert contact.first_name == "Dana"
    assert contact.phones == (("555", "work"),)
    assert contact.emails == ()


def test_summary_counts_outcomes_for_unassigned_policies(tmp_path, monkeypatch):
    url = _seed(tmp_path, monkeypatch)
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    engine = create_engine(url)
    with Session(engine) as session:
        policies = preview.load_local_policies(session)
    engine.dispose()
    fake = _fake()
    counts = preview.summarize(policies, fake.client())

    assert counts["policies"] == 7
    assert counts["unassigned"] == 6
    assert counts["unassigned_no_deal"] == 1
    assert counts["unassigned_personal_account_with_deal"] == 1
    assert counts["deals_requested"] == 4
    assert counts["deals_found"] == 3
    assert counts["deals_missing"] == 1
    assert counts["deal_listing_complete"] is True
    assert counts["deals_with_2+_contacts"] == 1
    assert counts["deals_with_company"] == 2
    assert counts["distinct_companies"] == 1
    assert counts["primary_sample_agree"] == 2
    assert counts["primary_sample_no_flag"] == 1
    assert counts["contacts_usable_name"] == 1
    assert counts["contacts_organization_shaped"] == 1
    assert counts["phones_per_contact_max"] == 2
    assert counts["contacts_on_2_policies"] == 0
    assert counts["contacts_on_3_to_5_policies"] == 1
    assert counts["unassigned_outcome_ready"] == 1
    assert counts["unassigned_outcome_no_deal"] == 1
    assert counts["unassigned_outcome_deal_missing_in_bitrix"] == 1
    assert counts["unassigned_outcome_no_contact"] == 1
    assert counts["unassigned_outcome_account_not_commercial"] == 1
    assert counts["unassigned_outcome_contact_name_unusable"] == 1


def test_main_prints_only_counts(tmp_path, monkeypatch, capsys):
    url = _seed(tmp_path, monkeypatch)
    monkeypatch.delenv("BITRIX_WEBHOOK_URL", raising=False)
    assert preview.main(["--db-url", url], client=_fake().client()) == preview.EXIT_COMPLETED
    out = capsys.readouterr()
    assert "unassigned_outcome_ready" in out.out
    for secret in SECRETS:
        assert secret not in out.out
        assert secret not in out.err


@pytest.mark.parametrize(
    ("argv", "env"),
    [([], "https://tni.bitrix24.com/rest/7/x/"), (["--db-url", "sqlite:///x.db"], "")],
)
def test_main_requires_db_url_and_webhook(argv, env, monkeypatch, capsys):
    monkeypatch.setenv("BITRIX_WEBHOOK_URL", env)
    assert preview.main(argv) == preview.EXIT_ENVIRONMENT
    assert "x.db" not in capsys.readouterr().err


def test_bitrix_failure_aborts_without_detail(tmp_path, monkeypatch, capsys):
    url = _seed(tmp_path, monkeypatch)
    fake = _fake()
    fake.fail_methods.add("crm.contact.list")
    assert preview.main(["--db-url", url], client=fake.client()) == preview.EXIT_ABORTED
    out = capsys.readouterr()
    assert out.out == ""
    assert "secret-token" not in out.err
